import requests

from src.updates import DAY, due, latest, newer, parse_release, parse_version


def test_versions():
    assert parse_version("v1.18.0") == (1, 18, 0) and parse_version("x") is None
    assert newer("v1.19.0", "1.18.0") and newer("1.18.1", "1.18")
    assert not newer("v1.18.0", "1.18.0") and not newer("1.9.9", "1.18.0")
    assert not newer("nightly", "1.0")


def test_parse_release():
    release = parse_release({"tag_name": "v1.19.0", "body": " notes ", "html_url": "https://x"})
    assert release.version == "1.19.0" and release.notes == "notes"
    assert parse_release({"tag_name": "v2.0.0", "prerelease": True}) is None
    assert parse_release({"tag_name": "beta"}) is None


def test_due():
    assert due(None, 0) and not due({"auto": False}, 0)
    assert not due({"last": 100}, 100 + DAY - 1) and due({"last": 100}, 100 + DAY)


class Session:
    def __init__(self, status, data=None):
        self.status, self.data, self.calls = status, data, 0

    def get(self, url, timeout=None, headers=None):
        self.calls += 1
        session = self

        class Response:
            status_code = session.status

            def raise_for_status(self):
                if session.status >= 400:
                    raise requests.HTTPError(str(session.status))

            def json(self):
                return session.data

        return Response()


def test_latest():
    assert latest(Session(200, {"tag_name": "v3.0.0"})).version == "3.0.0"
    assert latest(Session(404)) is None
    try:
        latest(Session(500))
    except requests.HTTPError:
        pass
    else:
        raise AssertionError("server errors must surface")
