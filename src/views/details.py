"""Movie and series details with profile-specific playback state."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Gtk

from ..addons import Json
from ..db import Progress
from ..images import ImageLoader
from .common import ScrollBody, label, picture, string, title
from .home import resumable


@dataclass(frozen=True)
class Playback:
    type: str
    meta_id: str
    video_id: str
    position_s: float


def episode_number(video: Json, key: str) -> int:
    value = video.get(key)
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def episodes_by_season(meta: Json) -> dict[int, list[Json]]:
    videos = meta.get("videos")
    if not isinstance(videos, list):
        return {}
    seasons: dict[int, list[Json]] = {}
    for video in videos:
        if isinstance(video, dict) and string(video.get("id")):
            seasons.setdefault(episode_number(video, "season"), []).append(video)
    for episodes in seasons.values():
        episodes.sort(key=lambda video: episode_number(video, "episode"))
    # Season zero contains specials. Default to the first regular season.
    return dict(sorted(seasons.items(), key=lambda item: (item[0] == 0, item[0])))


def names(value: object) -> str:
    if isinstance(value, list):
        return ", ".join(filter(None, (string(item) for item in value)))
    return string(value)


def text(value: object) -> str:
    return string(value) if not isinstance(value, (int, float)) else str(value)


class DetailsView(ScrollBody):
    def __init__(self, meta: Json, images: ImageLoader, play: Callable[[Playback], None],
                 toggle_library: Callable[[], None], focus_ready: Callable[[], None]) -> None:
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        super().__init__(self.body)
        self.meta = meta
        self.images = images
        self.play = play
        self.focus_ready = focus_ready
        self.saved = False
        self.retry_handler: int | None = None
        self.progress: dict[str, Progress] = {}
        self.resume: Progress | None = None
        self.seasons: dict[int, list[Json]] = {}
        self.season_buttons: dict[int, Gtk.Button] = {}
        self.episode_buttons: list[Gtk.Button] = []
        self.hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.body.append(self.hero)
        self.status = label("Loading details…")
        self.body.append(self.status)
        actions = Gtk.Box(spacing=10)
        self.body.append(actions)
        self.play_button = Gtk.Button(label="Play")
        self.play_button.set_sensitive(False)
        self.play_button.connect("clicked", lambda _: self.play_default())
        actions.append(self.play_button)
        self.library_button = Gtk.Button(label="Add to Library")
        self.library_button.set_sensitive(False)
        self.library_button.connect("clicked", lambda _: toggle_library())
        actions.append(self.library_button)
        self.retry_button = Gtk.Button(label="Retry")
        self.retry_button.set_visible(False)
        actions.append(self.retry_button)
        self.season_box = Gtk.Box(spacing=10, margin_start=5, margin_top=5, margin_bottom=5)
        self.body.append(ScrollBody(self.season_box, horizontal=True))
        self.episode_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.body.append(self.episode_box)
        self.render_hero()

    def focus_rows(self) -> list[list[Gtk.Button]]:
        actions = [button for button in (self.play_button, self.library_button, self.retry_button)
                   if button.get_visible() and button.get_sensitive()]
        return [row for row in [actions, list(self.season_buttons.values()),
                                *([button] for button in self.episode_buttons)] if row]

    def render_hero(self) -> None:
        while child := self.hero.get_first_child():
            self.hero.remove(child)
        meta = self.meta
        name = title(meta)
        backdrop = string(meta.get("background")) or string(meta.get("backdrop"))
        if backdrop:
            art = picture(0, 235)
            frame = Gtk.Overlay(child=Gtk.Box(height_request=235))
            frame.add_overlay(art)
            self.hero.append(frame)
            self.images.show(art, backdrop, 1280, 720)
        heading = label(name, "section-title")
        if string(meta.get("logo")):
            logo = picture(240, 84, cover=False)
            logo.set_halign(Gtk.Align.START)
            logo.set_visible(False)
            self.hero.append(logo)

            def logo_ready(*_: object) -> None:
                logo.set_visible(True)
                heading.set_visible(False)

            logo.connect("notify::paintable", logo_ready)
            self.images.show(logo, meta["logo"], 480, 168)
        self.hero.append(heading)
        year = text(meta.get("releaseInfo")) or text(meta.get("year"))
        runtime = meta.get("runtime")
        duration = f"{runtime} min" if isinstance(runtime, (int, float)) else string(runtime)
        rating = text(meta.get("imdbRating")) or text(meta.get("rating"))
        info = "  ·  ".join(filter(None, [
            year, duration, names(meta.get("genres") or meta.get("genre")),
            f"Rating {rating}" if rating else "",
        ]))
        if info:
            self.hero.append(label(info))
        if description := string(meta.get("description")):
            self.hero.append(label(description))
        if cast := names(meta.get("cast") or meta.get("actors")):
            self.hero.append(label(f"Cast: {cast}"))

    def loaded(self, meta: Json, progress: list[Progress], saved: bool) -> None:
        self.meta = {**self.meta, **meta}
        self.render_hero()
        self.set_saved(saved)
        self.library_button.set_sensitive(True)
        self.status.set_visible(False)
        self.retry_button.set_visible(False)
        self.progress = {item.video_id: item for item in progress}
        self.seasons = episodes_by_season(self.meta)
        available = {video["id"] for videos in self.seasons.values() for video in videos}
        is_series = self.meta["type"] == "series"
        self.resume = next((item for item in progress if resumable(item)
                            and (not is_series or item.video_id in available)), None)
        self.play_button.set_label("Resume" if self.resume else "Play")
        self.play_button.set_sensitive(not is_series or bool(self.seasons))
        for season in self.seasons:
            if season not in self.season_buttons:
                button = Gtk.Button(label=f"Season {season}" if season else "Specials")
                button.connect("clicked", lambda _, season=season: self.show_season(season))
                self.season_box.append(button)
                self.season_buttons[season] = button
        if self.seasons:
            selected = next((season for season, videos in self.seasons.items()
                             if self.resume and any(v["id"] == self.resume.video_id for v in videos)),
                            next(iter(self.seasons)))
            self.show_season(selected)
        elif is_series:
            self.message("No episodes available.")
        self.focus_ready()

    def message(self, message: str) -> None:
        self.status.set_label(message)
        self.status.set_visible(True)

    def set_saved(self, saved: bool) -> None:
        self.saved = saved
        self.library_button.set_label("Remove from Library" if saved else "Add to Library")

    def offer_retry(self, message: str, retry: Callable[[], None]) -> None:
        self.message(message)
        self.retry_button.set_visible(True)
        self.retry_button.set_sensitive(True)
        if self.retry_handler is not None:
            self.retry_button.disconnect(self.retry_handler)
        self.retry_handler = self.retry_button.connect("clicked", lambda _: retry())
        self.focus_ready()

    def show_season(self, season: int) -> None:
        for number, button in self.season_buttons.items():
            if number == season:
                button.add_css_class("suggested-action")
            else:
                button.remove_css_class("suggested-action")
        while child := self.episode_box.get_first_child():
            self.episode_box.remove(child)
        self.episode_buttons.clear()
        for video in self.seasons[season]:
            self.append_episode(video)

    def append_episode(self, video: Json) -> None:
        video_id = video["id"]
        item = self.progress.get(video_id)
        number = episode_number(video, "episode")
        name = string(video.get("title")) or string(video.get("name"))
        caption = f"Episode {number}" if number else "Episode"
        if name:
            caption += f" · {name}"
        if item and item.watched:
            caption += " · ✓ Watched"
        button = Gtk.Button()
        row = Gtk.Box(spacing=14)
        art = picture(144, 81)
        frame = Gtk.Overlay(child=Gtk.Box(width_request=144, height_request=81),
                            valign=Gtk.Align.CENTER)
        frame.add_css_class("episode-art")
        frame.add_overlay(art)
        row.append(frame)
        summary = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                          hexpand=True, valign=Gtk.Align.CENTER)
        summary.append(label(caption))
        if item and item.duration_s > 0:
            bar = Gtk.ProgressBar()
            bar.set_fraction(1 if item.watched else min(1, max(0, item.position_s / item.duration_s)))
            summary.append(bar)
        row.append(summary)
        button.set_child(row)
        button.connect("clicked", lambda _: self.play_video(video_id, item))
        self.episode_box.append(button)
        self.episode_buttons.append(button)
        if string(video.get("thumbnail")):
            self.when_visible(art, lambda: self.images.show(art, video["thumbnail"], 288, 162))

    def play_default(self) -> None:
        if self.resume:
            self.play_video(self.resume.video_id or self.meta["id"], self.resume)
        elif self.seasons:
            video = next((video for videos in self.seasons.values() for video in videos
                          if not (self.progress.get(video["id"]) and
                                  self.progress[video["id"]].watched)),
                         next(iter(self.seasons.values()))[0])
            self.play_video(video["id"], None)
        else:
            self.play_video(self.meta["id"], None)

    def play_video(self, video_id: str, item: Progress | None) -> None:
        position = item.position_s if item and resumable(item) else 0
        self.play(Playback(self.meta["type"], self.meta["id"], video_id, position))
