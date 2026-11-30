"""Mocked protocol coverage for standard and OpenSubsonic accounts."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlencode

import requests

from src.db import Database
from src.diagnostics import sanitize
from src.phone_setup import parse_form
from src.subsonic import SETTING, MusicError, MusicServer, SubsonicClient


def reply(http_status=200, **values):
    response = Mock(spec=requests.Response, status_code=http_status)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.iter_content.return_value = [json.dumps(
        {"subsonic-response": {"status": "ok", **values}}).encode()]
    return response


class SubsonicTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock(spec=requests.Session)
        self.config = MusicServer.from_input("https://music.example:8666/proxy/music/rest/",
                                             "listener", "sample password")
        self.client = SubsonicClient(self.config, self.session)

    def test_password_token_and_reverse_proxy_path(self):
        self.session.get.return_value = reply(version="1.16.1")
        self.assertEqual(self.client.ping().api_version, "1.16.1")
        self.client.ping()
        first, second = self.session.get.call_args_list
        self.assertEqual(first.args, ("https://music.example:8666/proxy/music/rest/ping.view",))
        params = first.kwargs["params"]
        self.assertEqual(params["u"], "listener")
        self.assertEqual(params["t"], hashlib.md5(
            (self.config.password + params["s"]).encode(), usedforsecurity=False).hexdigest())
        self.assertNotEqual(params["s"], second.kwargs["params"]["s"])
        self.assertFalse(first.kwargs["allow_redirects"])
        self.assertNotIn("p", params)
        self.assertNotIn("sample password", repr(self.config))

    def test_open_subsonic_api_key_and_capabilities(self):
        self.session.get.side_effect = [
            reply(version="1.16.1", serverVersion="0.6", openSubsonic=True),
            reply(openSubsonicExtensions=[{"name": "songLyrics", "versions": [1]}]),
        ]
        config = MusicServer.from_input("https://music.example", api_key="example-key")
        caps = SubsonicClient(config, self.session).ping()
        self.assertTrue(caps.open_subsonic)
        self.assertEqual(caps.server_version, "0.6")
        self.assertEqual(caps.extensions, {"songLyrics"})
        params = self.session.get.call_args.kwargs["params"]
        self.assertEqual(params["apiKey"], "example-key")
        self.assertTrue({"u", "p", "s", "t"}.isdisjoint(params))

    def test_bounded_retry_tls_and_safe_errors(self):
        self.session.get.side_effect = [reply(503), reply(version="1.16.1")]
        self.assertEqual(self.client.ping().api_version, "1.16.1")
        self.assertEqual(self.session.get.call_count, 2)
        self.session.get.reset_mock(side_effect=True)
        self.session.get.side_effect = requests.exceptions.SSLError("secret-url")
        with self.assertRaisesRegex(MusicError, "could not be verified"):
            self.client.ping()
        self.session.get.assert_called_once()
        self.session.get.side_effect = None
        self.session.get.return_value = reply(status="failed", error={"code": 40, "message": "secret"})
        with self.assertRaisesRegex(MusicError, "rejected the credentials"):
            self.client.ping()
        self.session.get.return_value = reply(302)
        with self.assertRaisesRegex(MusicError, "redirected"):
            self.client.ping()

    def test_config_is_profile_scoped_and_phone_masks_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "music.sqlite")
            first = db.for_profile(db.initialize()[0].id)
            second = db.for_profile(db.add_profile("Other listener").id)
            first.set_setting(SETTING, self.config.dump())
            self.assertEqual(MusicServer.load(first.get_setting(SETTING)), self.config)
            self.assertEqual(MusicServer.load(second.get_setting(SETTING)), MusicServer())
            first.set_setting(SETTING, None)
            self.assertEqual(MusicServer.load(first.get_setting(SETTING)), MusicServer())
        form = {"music_server": "http://192.168.1.22:4533", "music_user": "owner",
                "music_password": "example-password"}
        with self.assertRaisesRegex(MusicError, "unencrypted"):
            parse_form(urlencode(form))
        _, changes = parse_form(urlencode({**form, "music_http": "1"}))
        self.assertIn("unencrypted HTTP", changes.summary()[0])
        self.assertNotIn("example-password", repr(changes))
        logged = sanitize('GET /proxy/rest/ping.view?u=owner&s=longsalt&t=abcdef HTTP/1.1')
        self.assertNotIn("longsalt", logged)
        self.assertNotIn("abcdef", logged)

    def test_only_supported_server_url(self):
        for url in ("https://in:secret@example.test", "https://example.test?key=hidden",
                    "ftp://example.test", "https://example.test:0", "https://example.test x"):
            with self.subTest(url=url), self.assertRaises(MusicError):
                MusicServer.from_input(url, "user", "password")
