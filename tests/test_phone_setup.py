import http.client
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, urlsplit

import pytest

from src.phone_setup import Changes, PhoneSetup, parse_form


def request(setup, method, path, body=None, cookie="", **extra_headers):
    host, port = setup.server.server_address[:2]
    conn = http.client.HTTPConnection(host, port, timeout=5)
    headers = {"Cookie": cookie} if cookie else {}
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    headers.update(extra_headers)
    conn.request(method, path, body=body, headers=headers)
    response = conn.getresponse()
    text = response.read().decode()
    conn.close()
    return response.status, response.getheader("Set-Cookie") or "", text


@pytest.fixture
def setup():
    received = []
    server = PhoneSetup(received.append, ["Cinemeta", "<b>Torrentio</b>"], host="127.0.0.1",
                        allow_loopback=True)
    server.received = received
    server.start()
    yield server
    server.stop()


def test_token_cookie_csrf_and_submit(setup):
    path = urlsplit(setup.url)
    status, cookie, page = request(setup, "GET", f"{path.path}?{path.query}")
    assert status == 200 and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert "&lt;b&gt;Torrentio" in page  # names escaped; links never shown
    session = cookie.split(";")[0]
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    # The link works once.
    assert request(setup, "GET", f"{path.path}?{path.query}")[0] == 403
    form = {"csrf": csrf, "addons": "https://a.test/key=1/manifest.json\n",
            "audio": "eng, spa", "subtitles": "", "resolution": "1080p"}
    assert request(setup, "POST", "/apply", urlencode({**form, "csrf": "x"}), session)[0] == 403
    status, _, page = request(setup, "POST", "/apply", urlencode(form), session,
                              Origin=f"http://{setup.authority}")
    assert status == 200 and "Check the TV" in page
    assert setup.received == [Changes(("https://a.test/key=1/manifest.json",), "eng,spa",
                                      "", "1080p")]
    # Wrong CSRF token or no cookie: refused, nothing sent.
    assert request(setup, "POST", "/apply", urlencode({**form, "csrf": "x"}), session)[0] == 403
    assert request(setup, "POST", "/apply", urlencode(form))[0] == 403
    assert len(setup.received) == 1


def test_bad_tokens_lock_out(setup):
    for _ in range(8):
        assert request(setup, "GET", "/?t=wrong")[0] == 403
    path = urlsplit(setup.url)
    assert request(setup, "GET", f"{path.path}?{path.query}")[0] == 403  # locked out


def test_loopback_refused_by_default():
    setup = PhoneSetup(lambda _: None, [], host="127.0.0.1")
    setup.start()
    try:
        path = urlsplit(setup.url)
        assert request(setup, "GET", f"{path.path}?{path.query}")[0] == 403
    finally:
        setup.stop()


def test_parse_form_validation():
    csrf, changes = parse_form("csrf=a&addons=stremio%3A%2F%2Fx.test%2Fmanifest.json&audio=&"
                               "subtitles=fre&resolution=")
    assert csrf == "a" and changes.addon_hosts() == ["x.test"] and changes.subtitle_languages == "fre"
    assert "Install addon: x.test" in changes.summary()
    for bad in ("csrf=a&addons=javascript:alert(1)&audio=&subtitles=&resolution=",
                "csrf=a&addons=&audio=e1g&subtitles=&resolution=",
                "csrf=a&addons=&audio=&subtitles=&resolution=8K"):
        with pytest.raises(ValueError):
            parse_form(bad)
    assert Changes().empty


def test_parse_form_media_folders():
    _, changes = parse_form(urlencode({"csrf": "a", "folders": "/home/uli/Videos\n\n~/Movies"}))
    assert changes.folders == ("/home/uli/Videos", "~/Movies")
    assert not changes.empty
    with pytest.raises(ValueError):
        parse_form(urlencode({"csrf": "a", "folders": "Videos"}))


def test_parse_form_simkl_client_id():
    _, changes = parse_form(urlencode({"csrf": "a", "simkl": " " + "b" * 32 + " "}))
    assert changes.simkl_client_id == "b" * 32 and not changes.empty
    assert any(line.endswith("bbbb") for line in changes.summary())
    with pytest.raises(ValueError):
        parse_form(urlencode({"csrf": "a", "simkl": "short"}))



def test_concurrent_submission_and_browser_authority(setup):
    path = urlsplit(setup.url)
    link = f"{path.path}?{path.query}"
    assert request(setup, "GET", link, Host="setup.test")[0] == 403
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: request(setup, "GET", link), range(2)))
    assert sorted(response[0] for response in results) == [200, 403]
    _, cookie, page = next(response for response in results if response[0] == 200)
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    session = cookie.split(";")[0]
    body = urlencode({"csrf": csrf, "audio": "eng"})
    assert request(setup, "POST", "/apply", body, session, Origin="https://setup.test")[0] == 403
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: request(setup, "POST", "/apply", body, session),
                                range(2)))
    assert sorted(response[0] for response in results) == [200, 403]
    assert setup.received == [Changes(audio_languages="eng")]



def test_optional_credentials_are_masked_and_validated():
    fields = {"trakt_id": "id" * 24, "trakt_secret": "secret" * 8, "mdblist": "mdb" * 8,
              "fanart_personal": "fanart" * 8}
    _, changes = parse_form(urlencode(fields))
    assert changes.trakt.client_id == fields["trakt_id"] and not changes.empty
    for value in fields.values():
        assert value not in repr(changes.summary())
        assert value not in repr(changes)
    with pytest.raises(ValueError, match="both Trakt"):
        parse_form(urlencode({"trakt_id": fields["trakt_id"]}))
