"""Decode server-provided OpenSubsonic lyric lines or plain Subsonic lyrics."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass

from .music_library import MusicItem, group, rows
from .subsonic import MusicError, SubsonicClient


@dataclass(frozen=True)
class Lyrics:
    text: str = ""
    starts: tuple[int, ...] = ()
    lines: tuple[str, ...] = ()
    ends: tuple[int | None, ...] = ()

    def current(self, seconds: float) -> str:
        stamp = int(seconds * 1000)
        index = bisect_right(self.starts, stamp) - 1
        if index < 0 or self.ends[index] is not None and stamp >= self.ends[index]:
            return ""
        return self.lines[index]


def structured_lyrics(payload: dict) -> Lyrics:
    candidates = rows(group(payload, "lyricsList").get("structuredLyrics"))
    candidates.sort(key=lambda entry: entry.get("synced") is not True)
    for entry in candidates:
        lines = rows(entry.get("line"))[:1024]
        offset = entry.get("offset")
        offset = offset if type(offset) is int else 0
        if entry.get("synced") is True:
            timed = sorted([
                (line["start"] - offset, str(line["value"])[:500],
                 line["end"] - offset if type(line.get("end")) is int else None)
                for line in lines if type(line.get("start")) is int
                and isinstance(line.get("value"), str)
            ], key=lambda line: line[0])
            if timed:
                starts, values, ends = zip(*timed)
                return Lyrics(starts=starts, lines=values, ends=ends)
        plain = "\n".join(line["value"] for line in lines if isinstance(line.get("value"), str))
        if plain.strip():
            return Lyrics(text=plain[:24000])
    return Lyrics()


def fetch_lyrics(client: SubsonicClient, track: MusicItem) -> Lyrics:
    try:
        result = structured_lyrics(client.call("getLyricsBySongId", {"id": track.id}, retry=False))
        if result.text or result.starts:
            return result
    except MusicError:
        pass
    if track.artist:
        result = group(client.call("getLyrics", {"artist": track.artist, "title": track.title},
                                   retry=False), "lyrics")
        value = result.get("value")
        if isinstance(value, str):
            return Lyrics(text=value[:24000])
    return Lyrics()
