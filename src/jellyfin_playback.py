"""Jellyfin playback capability declarations and validated stream responses."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

PREFIX_JELLYFIN = "xcljf:"
TICKS_PER_SECOND = 10_000_000
ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
DEVICE_PROFILE = {
    "Name": "xCinemaLab (libmpv)",
    "MaxStreamingBitrate": 50_000_000,
    "MaxStaticBitrate": 160_000_000,
    "DirectPlayProfiles": [
        {"Type": "Video", "Container": "mkv,mp4,mov,webm,mpegts,ts,avi",
         "VideoCodec": "h264,hevc,mpeg2video,mpeg4,vp8,vp9",
         "AudioCodec": "aac,mp3,ac3,eac3,dts,truehd,flac,opus,vorbis,pcm_s16le"},
    ],
    "TranscodingProfiles": [
        {"Type": "Video", "Container": "ts", "Protocol": "hls", "Context": "Streaming",
         "VideoCodec": "h264", "AudioCodec": "aac", "MaxAudioChannels": "6",
         "MinSegments": 2, "BreakOnNonKeyFrames": True},
    ],
    "SubtitleProfiles": [{"Format": kind, "Method": "Embed"} for kind in
                         ("srt", "ass", "ssa", "pgssub", "dvdsub", "subrip", "webvtt")],
}


def valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(ID.fullmatch(value))


@dataclass(frozen=True)
class SessionInfo:
    item: str
    source: str
    session: str
    method: str

    @classmethod
    def parse(cls, data: object) -> SessionInfo | None:
        if not isinstance(data, dict):
            return None
        item, source, session, method = (data.get(key) for key in ("item", "source", "session", "method"))
        if not valid_id(item) or not valid_id(source) or not valid_id(session):
            return None
        if method not in ("DirectPlay", "DirectStream", "Transcode"):
            return None
        return cls(item, source, session, method)


def playback_url(server: str, target: str, value: object) -> str:
    """Accept playback paths for this Jellyfin instance and keep auth out of URLs."""
    if not isinstance(value, str) or not valid_id(target):
        return ""
    try:
        base, route = urlsplit(server), urlsplit(value)
        if (route.scheme or route.netloc) and (route.scheme, route.netloc) != (
                base.scheme, base.netloc):
            return ""
        subpath = base.path.rstrip("/")
        path = route.path
        if subpath and path.startswith(subpath + "/"):
            path = path[len(subpath):]
        if not path.lower().startswith(f"/videos/{target.lower()}/"):
            return ""
        if any(segment in (".", "..") for segment in path.split("/")) or "%" in path:
            return ""
        params = [(key, value) for key, value in parse_qsl(route.query, max_num_fields=120)
                  if key.lower() not in {"api_key", "apikey", "token", "authorization"}]
        return urlunsplit((base.scheme, base.netloc, subpath + path, urlencode(params), ""))
    except ValueError:
        return ""


def streams(reply: dict[str, Any], server: str, target: str, auth: str,
            *, compatibility: bool = False) -> list[dict[str, Any]]:
    session = reply.get("PlaySessionId")
    sources = reply.get("MediaSources")
    if not valid_id(session) or not isinstance(sources, list):
        return []
    output = []
    for source in sources[:12]:
        if not isinstance(source, dict) or not valid_id(source.get("Id")):
            continue
        source_id = source["Id"]
        if source.get("SupportsDirectPlay") is True and not compatibility:
            method, title = "DirectPlay", "Direct play"
            params = {"static": "true", "MediaSourceId": source_id, "PlaySessionId": session}
            url = f"{server}/Videos/{quote(target, safe='')}/stream?{urlencode(params)}"
        else:
            url = playback_url(server, target, source.get("TranscodingUrl"))
            if not url:
                continue
            if source.get("SupportsDirectStream") is True and not compatibility:
                method, title = "DirectStream", "Direct stream"
            elif source.get("SupportsTranscoding") is True:
                method, title = "Transcode", "Compatible transcode"
            else:
                continue
        output.append({"name": "Jellyfin", "title": title, "url": url, "behaviorHints": {
            "notWebReady": True, "proxyHeaders": {"request": {"Authorization": auth}},
            "xcinemaJellyfin": {"item": target, "source": source_id,
                                "session": session, "method": method},
        }})
    return output
