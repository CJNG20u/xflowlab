"""Redirect policy shared by untrusted HTTP resource downloads."""
from urllib.parse import urljoin, urlsplit

import requests


class ResourceSession(requests.Session):
    def get_redirect_target(self, response: requests.Response) -> str | None:
        target = super().get_redirect_target(response)
        if target is None:
            return None
        try:
            previous = urlsplit(response.url)
            destination = urlsplit(urljoin(response.url, target))
            allowed = (destination.scheme in ("http", "https") and destination.hostname
                       and destination.username is None
                       and (previous.scheme != "https" or destination.scheme == "https"))
        except ValueError:
            allowed = False
        if not allowed:
            raise requests.exceptions.InvalidURL("Resource redirect was refused.")
        return target
