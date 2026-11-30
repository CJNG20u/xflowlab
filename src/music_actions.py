"""Subsonic playlist, favorites and playback-reporting calls."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from time import time

from .music_library import MusicItem, group, rows, text
from .subsonic import MusicError, SubsonicClient

HISTORY = "music_scrobble"


@dataclass(frozen=True)
class MusicAccess:
    username: str = ""
    playlists: bool = False

    def owns(self, playlist: MusicItem) -> bool:
        return self.playlists and bool(self.username) and playlist.owner == self.username


def access(client: SubsonicClient) -> MusicAccess:
    user = client.config.user
    if not user and client.config.api_key:
        try:
            user = text(group(client.call("tokenInfo", retry=False), "tokenInfo").get("username"))
        except MusicError:
            return MusicAccess()
    if not user:
        return MusicAccess()
    answer = group(client.call("getUser", {"username": user}, retry=False), "user")
    if text(answer.get("username")) != user:
        return MusicAccess()
    role = answer.get("playlistRole")
    return MusicAccess(user, role is True or role == "true")


def edit_playlist(client: SubsonicClient, action: str, playlist: MusicItem | None = None, *,
                  name: str = "", track: MusicItem | None = None, index: int = 0) -> None:
    rights = access(client)
    if action == "create":
        if not rights.playlists or not name.strip():
            raise MusicError("This account cannot create the playlist.")
        client.call("createPlaylist", {"name": name.strip()[:100]}, retry=False)
        return
    if playlist is None:
        raise MusicError("Select a playlist first.")
    current = group(client.call("getPlaylist", {"id": playlist.id}), "playlist")
    if not rights.playlists or not rights.username or current.get("owner") != rights.username:
        raise MusicError("This account cannot change that playlist.")
    params: dict[str, str | int] = {"playlistId": playlist.id}
    if action == "delete":
        client.call("deletePlaylist", {"id": playlist.id}, retry=False)
        return
    if action == "rename" and name.strip():
        params["name"] = name.strip()[:100]
    elif action == "add" and track is not None:
        params["songIdToAdd"] = track.id
    elif action == "remove" and track is not None:
        entries = rows(current.get("entry"))
        if not 0 <= index < len(entries) or entries[index].get("id") != track.id:
            raise MusicError("The playlist changed on the server. Reopen it and try again.")
        params["songIndexToRemove"] = index
    else:
        raise MusicError("Choose a valid playlist change.")
    client.call("updatePlaylist", params, retry=False)


def set_favorite(client: SubsonicClient, item: MusicItem, enabled: bool) -> None:
    param = {"song": "id", "album": "albumId", "artist": "artistId"}.get(item.kind)
    if param is None:
        raise MusicError("This music item cannot be favorited.")
    client.call("star" if enabled else "unstar", {param: item.id}, retry=False)


def scrobble(client: SubsonicClient, track: MusicItem, *, submission: bool) -> None:
    client.call("scrobble", {"id": track.id, "submission": "true" if submission else "false",
                             "time": int(time() * 1000)}, retry=False)


@dataclass
class Listen:
    """One intention to play a song. A reconnect continues that same listen."""

    seconds: float = 0
    previous: tuple[float, float] | None = None
    reported: bool = False
    submitted: bool = False

    def sample(self, position: float, wall: float, *, paused: bool = False) -> None:
        if paused or not isfinite(position):
            self.previous = None
            return
        prior, self.previous = self.previous, (position, wall)
        if prior is not None:
            played, elapsed = position - prior[0], wall - prior[1]
            if 0 < elapsed <= 2 and 0 < played <= elapsed * 2 + .3:
                self.seconds += played

    def ready(self, duration: float) -> bool:
        if self.submitted or not isfinite(duration) or not 0 < duration:
            return False
        if self.seconds < duration * .8:
            return False
        self.submitted = True
        return True
