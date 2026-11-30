"""Movie and series details with profile-specific playback state."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Gtk

from ..addons import Json
from ..metadata import trailer_id
from ..db import Progress
from ..images import ImageLoader
from .common import PosterCard, ScrollBody, label, picture, skeleton, string, title
from .. import parental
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
                 toggle_library: Callable[[], None], focus_ready: Callable[[], None],
                 mark_watched: Callable[[], None] | None = None,
                 series_marks: Callable[[Gtk.Button], None] | None = None,
                 play_trailer: Callable[[str], None] | None = None) -> None:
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
        self.shown_episodes: list[Json] = []
        self.hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.body.append(self.hero)
        self.extra_ratings = label("", "secondary")
        self.extra_ratings.set_visible(False)
        self.status = label("Loading details…")
        self.body.append(self.status)
        self.placeholder = skeleton()
        self.body.append(self.placeholder)
        actions = Gtk.Box(spacing=10)
        self.body.append(actions)
        self.play_button = Gtk.Button(label="Play")
        self.play_button.set_sensitive(False)
        self.play_button.connect("clicked", lambda _: self.play_default())
        actions.append(self.play_button)
        self.watched_label = label("Watched")
        self.watched_label.set_visible(False)
        actions.append(self.watched_label)
        self.library_button = Gtk.Button(label="Add to Library")
        self.library_button.set_sensitive(False)
        self.library_button.connect("clicked", lambda _: toggle_library())
        actions.append(self.library_button)
        self.trakt_watchlist = Gtk.Button(label="Trakt watchlist…", visible=False)
        actions.append(self.trakt_watchlist)
        self.mark_button = Gtk.Button(label="Mark watched", visible=False)
        if mark_watched is not None:
            self.mark_button.connect("clicked", lambda _: mark_watched())
        self.can_mark = mark_watched is not None
        actions.append(self.mark_button)
        # Series: one "Watched…" menu for the shown season or the whole series.
        self.current_season: int | None = None
        self.series_button = Gtk.Button(label="Watched…", visible=False)
        if series_marks is not None:
            self.series_button.connect("clicked", series_marks)
        self.can_mark_series = series_marks is not None
        actions.append(self.series_button)
        self.trailer_button = Gtk.Button(label="Trailer", visible=False)
        self.play_trailer = play_trailer
        if play_trailer is not None:
            self.trailer_button.connect("clicked", lambda _: play_trailer(trailer_id(self.meta)))
        actions.append(self.trailer_button)
        self.retry_button = Gtk.Button(label="Retry")
        self.retry_button.set_visible(False)
        actions.append(self.retry_button)
        self.ratings_retry = Gtk.Button(label="Retry ratings", visible=False)
        actions.append(self.ratings_retry)
        self.ratings_retry_handler: int | None = None
        self.artwork_status = label("", "secondary")
        self.artwork_status.set_visible(False)
        self.body.append(self.artwork_status)
        self.artwork_retry = Gtk.Button(label="Retry artwork", visible=False)
        actions.append(self.artwork_retry)
        self.artwork_retry_handler: int | None = None
        self.season_box = Gtk.Box(spacing=10, margin_start=5, margin_top=5, margin_bottom=5)
        self.body.append(ScrollBody(self.season_box, horizontal=True))
        self.episode_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.body.append(self.episode_box)
        # Cast and "More like this" (Trakt), added once they arrive.
        self.extras = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.body.append(self.extras)
        self.cast_buttons: list[Gtk.Button] = []
        self.related_cards: list[Gtk.Button] = []
        self.render_hero()

    def focus_rows(self) -> list[list[Gtk.Button]]:
        actions = [button for button in (self.play_button, self.library_button,
                                         self.mark_button, self.series_button, self.trakt_watchlist,
                                         self.trailer_button, self.retry_button,
                                         self.ratings_retry, self.artwork_retry)
                   if button.get_visible() and button.get_sensitive()]
        return [row for row in [actions, list(self.season_buttons.values()),
                                *([button] for button in self.episode_buttons),
                                self.cast_buttons, self.related_cards] if row]

    def extra_row(self, name: str) -> Gtk.Box:
        self.extras.append(label(name, "row-title"))
        box = Gtk.Box(spacing=12, margin_start=5, margin_top=5, margin_bottom=5)
        self.extras.append(ScrollBody(box, horizontal=True))
        return box

    def set_people(self, people: list[dict[str, str]],
                   open_person: Callable[[dict[str, str]], None]) -> None:
        if self.cast_buttons or not people:
            return
        box = self.extra_row("Cast")
        for person in people:
            text = person["name"] + (f"\n{person['character']}" if person.get("character") else "")
            button = Gtk.Button(label=text)
            button.add_css_class("person-chip")
            button.connect("clicked", lambda _, person=person: open_person(person))
            box.append(button)
            self.cast_buttons.append(button)
        self.focus_ready()

    def set_related(self, metas: list[Json], open_card: Callable[[PosterCard], None],
                    hydrate: Callable[[ScrollBody, PosterCard], None]) -> None:
        visible = [meta for meta in metas if parental.visible(meta)]
        if self.related_cards or not visible:
            return
        box = self.extra_row("More like this")
        scroll = box.get_parent()
        while scroll is not None and not isinstance(scroll, ScrollBody):
            scroll = scroll.get_parent()
        for meta in visible:
            card = PosterCard(meta, self.images, scroll)
            card.connect("clicked", open_card)
            box.append(card)
            self.related_cards.append(card)
            hydrate(scroll, card)
        self.focus_ready()

    def show_ratings(self, text: str, retry: Callable[[], None] | None = None) -> None:
        focused = self.ratings_retry.has_focus()
        self.extra_ratings.set_label(text)
        self.extra_ratings.set_visible(bool(text))
        if self.ratings_retry_handler is not None:
            self.ratings_retry.disconnect(self.ratings_retry_handler)
            self.ratings_retry_handler = None
        self.ratings_retry.set_visible(retry is not None)
        if retry is not None:
            self.ratings_retry_handler = self.ratings_retry.connect("clicked", lambda _: retry())
        if focused and retry is None:
            self.focus_ready()

    def show_artwork_status(self, text: str, retry: Callable[[], None] | None = None) -> None:
        focused = self.artwork_retry.has_focus()
        self.artwork_status.set_label(text)
        self.artwork_status.set_visible(bool(text))
        if self.artwork_retry_handler is not None:
            self.artwork_retry.disconnect(self.artwork_retry_handler)
            self.artwork_retry_handler = None
        self.artwork_retry.set_visible(retry is not None)
        if retry is not None:
            self.artwork_retry_handler = self.artwork_retry.connect("clicked", lambda _: retry())
        if focused and retry is None:
            self.focus_ready()

    def render_hero(self) -> None:
        parent = self.extra_ratings.get_parent()
        if isinstance(parent, Gtk.Box):
            parent.remove(self.extra_ratings)
        while child := self.hero.get_first_child():
            self.hero.remove(child)
        meta = self.meta
        self.trailer_button.set_visible(self.play_trailer is not None and bool(trailer_id(meta)))
        name = title(meta)
        backdrop = string(meta.get("background")) or string(meta.get("backdrop"))
        top: Gtk.Box = self.hero
        heading = label(name, "section-title")
        if backdrop:
            # Full-width banner; size comes only from the spacer so the image can't grow it.
            frame = Gtk.Overlay(child=Gtk.Box(height_request=420, hexpand=True))
            frame.add_css_class("hero")
            frame.set_overflow(Gtk.Overflow.HIDDEN)
            art = picture(-1, -1)
            frame.add_overlay(art)
            fade = Gtk.Box(hexpand=True, vexpand=True, can_target=False)
            fade.add_css_class("hero-fade")
            frame.add_overlay(fade)
            top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.END,
                          margin_start=32, margin_bottom=24)
            frame.add_overlay(top)
            self.hero.append(frame)
            self.images.show(art, backdrop, 1280, 720)
            heading.add_css_class("hero-title")
        if string(meta.get("logo")):
            logo = picture(240, 84, cover=False)
            logo.set_halign(Gtk.Align.START)
            logo.set_visible(False)
            top.append(logo)

            def logo_ready(*_: object) -> None:
                logo.set_visible(True)
                heading.set_visible(False)

            logo.connect("notify::paintable", logo_ready)
            self.images.show(logo, meta["logo"], 480, 168)
        top.append(heading)
        year = text(meta.get("releaseInfo")) or text(meta.get("year"))
        runtime = meta.get("runtime")
        duration = f"{runtime} min" if isinstance(runtime, (int, float)) else string(runtime)
        rating = text(meta.get("imdbRating")) or text(meta.get("rating"))
        certification = text(meta.get("certification")) or text(meta.get("mpaa"))
        info = "  ·  ".join(filter(None, [
            year, duration, certification, names(meta.get("genres") or meta.get("genre")),
            f"★ {rating}" if rating else "",
            f"TMDB {text(meta.get('tmdbRating'))}" if text(meta.get("tmdbRating")) else "",
        ]))
        if info:
            top.append(label(info))
        top.append(self.extra_ratings)
        if description := string(meta.get("description")):
            self.hero.append(label(description))
        if cast := names(meta.get("cast") or meta.get("actors")):
            self.hero.append(label(f"Cast: {cast}"))
        credits = "  ·  ".join(filter(None, [
            f"Directed by {names(meta.get('director'))}" if names(meta.get("director")) else "",
            names(meta.get("companies")),
            text(meta.get("collection")),
        ]))
        if credits:
            self.hero.append(label(credits, "secondary"))

    def loaded(self, meta: Json, progress: list[Progress], saved: bool) -> None:
        self.meta = {**self.meta, **meta}
        self.render_hero()
        self.set_saved(saved)
        self.library_button.set_sensitive(True)
        self.status.set_visible(False)
        self.placeholder.set_visible(False)
        self.retry_button.set_visible(False)
        self.seasons = episodes_by_season(self.meta)
        self.update_progress(progress)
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
        elif self.meta["type"] == "series":
            self.message("No episodes available.")
        self.focus_ready()

    def update_progress(self, progress: list[Progress]) -> None:
        self.progress = {item.video_id: item for item in progress}
        available = {video["id"] for videos in self.seasons.values() for video in videos}
        is_series = self.meta["type"] == "series"
        watched = not is_series and any(item.watched for item in progress)
        self.watched_label.set_visible(watched)
        self.mark_button.set_visible(self.can_mark and not is_series and not watched)
        self.series_button.set_visible(self.can_mark_series and is_series and bool(self.seasons))
        self.resume = next((item for item in progress if resumable(item)
                            and (not is_series or item.video_id in available)), None)
        self.play_button.set_label("Resume" if self.resume else "Play")
        self.play_button.set_sensitive(not is_series or bool(self.seasons))
        for button, video in zip(self.episode_buttons, self.shown_episodes):
            summary = button.get_child().get_last_child()
            self.update_episode(summary, video)

    def record_progress(self, item: Progress) -> None:
        self.update_progress([item, *(old for old in self.progress.values()
                                      if old.video_id != item.video_id)])

    def message(self, message: str) -> None:
        self.status.set_label(message)
        self.status.set_visible(True)

    def set_saved(self, saved: bool) -> None:
        self.saved = saved
        self.library_button.set_label("Remove from Library" if saved else "Add to Library")

    def loading(self) -> None:
        self.retry_button.set_visible(False)
        self.placeholder.set_visible(True)
        self.message("Loading details…")
        self.focus_ready()

    def offer_retry(self, message: str, retry: Callable[[], None]) -> None:
        self.placeholder.set_visible(False)
        self.message(message)
        self.retry_button.set_visible(True)
        self.retry_button.set_sensitive(True)
        if self.retry_handler is not None:
            self.retry_button.disconnect(self.retry_handler)
        self.retry_handler = self.retry_button.connect("clicked", lambda _: retry())
        self.focus_ready()

    def show_season(self, season: int) -> None:
        self.current_season = season
        for number, button in self.season_buttons.items():
            if number == season:
                button.add_css_class("suggested-action")
            else:
                button.remove_css_class("suggested-action")
        while child := self.episode_box.get_first_child():
            self.episode_box.remove(child)
        self.episode_buttons.clear()
        self.shown_episodes = self.seasons[season]
        for video in self.shown_episodes:
            self.append_episode(video)

    def append_episode(self, video: Json) -> None:
        video_id = video["id"]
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
        summary.append(label(""))
        self.update_episode(summary, video)
        row.append(summary)
        button.set_child(row)
        button.connect("clicked", lambda _: self.play_video(video_id, self.progress.get(video_id)))
        self.episode_box.append(button)
        self.episode_buttons.append(button)
        if string(video.get("thumbnail")):
            self.when_visible(art, lambda: self.images.show(art, video["thumbnail"], 288, 162))

    def update_episode(self, summary: Gtk.Box, video: Json) -> None:
        item = self.progress.get(video["id"])
        number = episode_number(video, "episode")
        name = string(video.get("title")) or string(video.get("name"))
        caption = f"Episode {number}" if number else "Episode"
        if name:
            caption += f" · {name}"
        released = string(video.get("released"))[:10]
        if len(released) == 10 and released[4] == "-":
            caption += f" · {released}"
        if item and item.watched:
            caption += " · ✓ Watched"
        summary.get_first_child().set_label(caption)
        bar = summary.get_last_child()
        if item and item.duration_s > 0:
            if not isinstance(bar, Gtk.ProgressBar):
                bar = Gtk.ProgressBar()
                summary.append(bar)
            bar.set_fraction(1 if item.watched else min(1, max(0, item.position_s / item.duration_s)))
        elif isinstance(bar, Gtk.ProgressBar):
            summary.remove(bar)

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

    def next_episode(self, video_id: str) -> str | None:
        specials = [video["id"] for video in self.seasons.get(0, [])]
        episodes = specials if video_id in specials else [
            video["id"] for season, videos in self.seasons.items() if season for video in videos
        ]
        return next((following for current, following in zip(episodes, episodes[1:])
                     if current == video_id), None)

    def play_video(self, video_id: str, item: Progress | None) -> None:
        position = item.position_s if item and resumable(item) else 0
        self.play(Playback(self.meta["type"], self.meta["id"], video_id, position))
