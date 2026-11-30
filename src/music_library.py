"""Small, validated view models for Subsonic music browsing and playback."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .subsonic import MusicError, SubsonicClient

PAGE_SIZE = 16
ALBUM_ROWS = {
    "Recently added": "newest", "Recently played": "recent", "Frequently played": "frequent",
    "Random albums": "random", "Albums": "alphabeticalByName",
}


def text(value: object) -> str:
    return value.strip()[:300] if isinstance(value, str) else ""


def count(value: object) -> int:
    return value if type(value) is int and 0 <= value <= 10_000_000 else 0


def rows(value: object) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def group(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key)
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True)
class MusicItem:
    kind: str
    id: str
    title: str
    artist: str = ""
    album: str = ""
    artwork: str = ""
    duration: int = 0
    track: int = 0
    year: int = 0
    genre: str = ""
    songs: int = 0
    starred: bool = False
    artist_id: str = ""
    album_id: str = ""
    owner: str = ""

    @classmethod
    def parse(cls, kind: str, data: dict[str, Any]) -> MusicItem | None:
        item_id = text(data.get("id"))
        title = text(data.get("title") or data.get("name"))
        if kind == "genre":
            item_id = title = text(data.get("value"))
        if not item_id or not title:
            return None
        return cls(kind, item_id, title, text(data.get("artist")), text(data.get("album")),
                   text(data.get("coverArt")), count(data.get("duration")), count(data.get("track")),
                   count(data.get("year")), text(data.get("genre")), count(data.get("songCount")),
                   bool(data.get("starred")), text(data.get("artistId")), text(data.get("albumId")), text(data.get("owner")))


def items(kind: str, value: object) -> list[MusicItem]:
    return [item for data in rows(value) if (item := MusicItem.parse(kind, data)) is not None]


def albums(client: SubsonicClient, name: str, offset: int = 0) -> list[MusicItem]:
    answer = client.call("getAlbumList2", {"type": ALBUM_ROWS[name], "size": PAGE_SIZE,
                                           "offset": offset})
    return items("album", group(answer, "albumList2").get("album"))


def search(client: SubsonicClient, query: str, offset: int = 0,
           *, only_songs: bool = False) -> list[MusicItem]:
    params = {"query": query, "songCount": PAGE_SIZE, "songOffset": offset,
              "albumCount": 0 if only_songs else PAGE_SIZE, "albumOffset": offset,
              "artistCount": 0 if only_songs else PAGE_SIZE, "artistOffset": offset}
    answer = group(client.call("search3", params), "searchResult3")
    return [item for kind in ("artist", "album", "song") for item in items(kind, answer.get(kind))]


def collection(client: SubsonicClient, name: str, offset: int = 0) -> list[MusicItem]:
    if name in ALBUM_ROWS:
        return albums(client, name, offset)
    if name == "Artists":
        answer = group(client.call("getArtists"), "artists")
        found = [artist for index in rows(answer.get("index"))
                 for artist in items("artist", index.get("artist"))]
    elif name == "Playlists":
        found = items("playlist", group(client.call("getPlaylists"), "playlists").get("playlist"))
    elif name == "Genres":
        found = items("genre", group(client.call("getGenres"), "genres").get("genre"))
    elif name == "Songs":
        return search(client, "", offset, only_songs=True)
    else:
        answer = group(client.call("getStarred2"), "starred2")
        found = [item for kind in ("album", "song") for item in items(kind, answer.get(kind))]
    return found[offset:offset + PAGE_SIZE]


def details(client: SubsonicClient, item: MusicItem, offset: int = 0
            ) -> tuple[MusicItem, list[MusicItem], str]:
    params = {"id": item.id}
    if item.kind == "album":
        answer = group(client.call("getAlbum", params), "album")
        return MusicItem.parse("album", answer) or item, items("song", answer.get("song")), ""
    if item.kind == "playlist":
        answer = group(client.call("getPlaylist", params), "playlist")
        return MusicItem.parse("playlist", answer) or item, items("song", answer.get("entry")), ""
    if item.kind == "artist":
        answer = group(client.call("getArtist", params), "artist")
        try:
            bio = group(client.call("getArtistInfo2", params, retry=False), "artistInfo2")
        except MusicError:
            bio = {}
        return MusicItem.parse("artist", answer) or item, items("album", answer.get("album")), \
            text(bio.get("biography"))
    if item.kind == "genre":
        answer = group(client.call("getSongsByGenre", {"genre": item.id, "count": PAGE_SIZE,
                                                       "offset": offset}), "songsByGenre")
        return item, items("song", answer.get("song")), ""
    return item, [], ""
