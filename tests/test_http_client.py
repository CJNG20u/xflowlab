import pytest
import requests

from src.http_client import ResourceSession


def test_redirect_policy_keeps_relative_and_https_redirects():
    response = requests.Response()
    response.url = "https://media.example/catalog"
    response.status_code = 302
    with ResourceSession() as session:
        for target in ("/new", "https://cdn.example/a"):
            response.headers["Location"] = target
            assert session.get_redirect_target(response) == target
        for target in ("http://cdn.example/a", "file:///test", "https://user@cdn.example/a"):
            response.headers["Location"] = target
            with pytest.raises(requests.exceptions.InvalidURL):
                session.get_redirect_target(response)
        response.url = "http://media.example/catalog"
        response.headers["Location"] = "http://lan.example/catalog"
        assert session.get_redirect_target(response) == "http://lan.example/catalog"
