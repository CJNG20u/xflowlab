"""Bounded, profile-local queue state for the audio player."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from math import isfinite
from random import shuffle

from .music_library import MusicItem

SETTING = "music_queue"
LIMIT = 500
REPEAT = ("Off", "All", "One")


@dataclass
class MusicQueue:
    tracks: list[MusicItem] = field(default_factory=list)
    index: int = 0
    repeat: str = "Off"
    shuffled: bool = False
    position: float = 0

    @property
    def current(self) -> MusicItem | None:
        return self.tracks[self.index] if 0 <= self.index < len(self.tracks) else None

    def replace(self, tracks: list[MusicItem], *, shuffled: bool = False) -> None:
        self.tracks = [track for track in tracks if track.kind == "song"][:LIMIT]
        if shuffled:
            shuffle(self.tracks)
        self.shuffled = shuffled
        self.index = 0
        self.position = 0

    def add(self, item: MusicItem, *, next_: bool = False) -> None:
        if len(self.tracks) >= LIMIT or item.kind != "song":
            return
        if next_ and self.current is not None:
            self.tracks.insert(self.index + 1, item)
        else:
            self.tracks.append(item)

    def remove(self, index: int) -> None:
        if not 0 <= index < len(self.tracks):
            return
        was_current = index == self.index
        del self.tracks[index]
        if index < self.index or self.index >= len(self.tracks):
            self.index = max(0, self.index - 1)
        if was_current:
            self.position = 0

    def move(self, index: int, offset: int) -> None:
        target = index + offset
        if offset not in (-1, 1) or not (0 <= index < len(self.tracks) and 0 <= target < len(self.tracks)):
            return
        self.tracks[index], self.tracks[target] = self.tracks[target], self.tracks[index]
        if self.index == index:
            self.index = target
        elif self.index == target:
            self.index = index

    def advance(self, offset: int, *, automatic: bool = False) -> bool:
        if not self.tracks:
            return False
        if automatic and self.repeat == "One":
            self.position = 0
            return True
        target = self.index + offset
        if self.repeat == "All":
            target %= len(self.tracks)
        if not 0 <= target < len(self.tracks):
            return False
        self.index, self.position = target, 0
        return True

    def toggle_shuffle(self) -> None:
        self.shuffled = not self.shuffled
        if self.shuffled:
            next_index = self.index + 1
            upcoming = self.tracks[next_index:]
            shuffle(upcoming)
            self.tracks[next_index:] = upcoming

    @classmethod
    def load(cls, raw: object, scope: str) -> MusicQueue:
        if not isinstance(raw, dict) or raw.get("scope") != scope:
            return cls()
        stored = raw.get("tracks")
        tracks = []
        for value in (stored if isinstance(stored, list) else [])[:LIMIT]:
            try:
                track = MusicItem(**value)
            except TypeError:
                continue
            fields = (track.id, track.title, track.artist, track.album, track.artwork, track.genre,
                      track.artist_id, track.album_id, track.owner)
            lengths = (track.duration, track.track, track.year, track.songs)
            if (track.kind == "song" and track.id and track.title
                    and all(isinstance(field, str) and len(field) <= 300 for field in fields)
                    and all(type(value) is int and value >= 0 for value in lengths)
                    and type(track.starred) is bool):
                tracks.append(track)
        index = raw.get("index")
        index = index if type(index) is int and 0 <= index < len(tracks) else 0
        repeat = raw.get("repeat") if raw.get("repeat") in REPEAT else "Off"
        position = raw.get("position")
        position = position if type(position) in (int, float) and isfinite(position) and position >= 0 else 0
        return cls(tracks, index, repeat, raw.get("shuffled") is True, position)

    def dump(self, scope: str) -> dict:
        return {"scope": scope, "tracks": [asdict(track) for track in self.tracks],
                "index": self.index, "repeat": self.repeat, "shuffled": self.shuffled,
                "position": self.position}
