"""Smart Playback on the stream picker: wait for addons, pick the best stream, fall back.

One ``AutoPick`` lives as long as one Streams page. Ranking is ``stream_selector`` (pure); this
class only owns the timer, the attempt count and the picker's note.

- Automatic mode: picks when every addon has answered or after ``wait_s`` (whichever is first;
  if nothing has arrived by then it keeps waiting for the rest).
- A failed automatic stream tries the next best one, up to ``attempts``; a stream is never tried
  twice in one session, so a broken list can't loop.
- Any remote button on the picker cancels automatic selection (you choose yourself).
- Manual mode only labels the best match.
"""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import GLib

from ..stream_selector import Candidate, StreamPrefs, pick, rank
from .streams import Entry, StreamsView


def candidate(entry: Entry) -> Candidate:
    stream = entry.stream
    return Candidate(entry.key, entry.addon_url, " ".join(stream.lines), entry.badges,
                     bool(stream.url) and not stream.unavailable)


class AutoPick:
    def __init__(self, view: StreamsView, play: Callable[[Entry], None]) -> None:
        self.view = view
        self.play = play
        self.prefs: StreamPrefs | None = None
        self.memory: dict[str, str] | None = None
        self.active = False
        self.cancelled = False
        self.tried: set[tuple[int, int]] = set()
        self.attempts = 0
        self.answered = False
        self.waited = False
        self.timer = 0

    def configure(self, prefs: StreamPrefs, memory: dict[str, str] | None) -> None:
        """Called once the profile's preferences are loaded (off the main loop)."""
        self.prefs, self.memory = prefs, memory
        self.active = prefs.automatic and not self.cancelled
        if self.active:
            self.view.set_auto_note(
                "Smart Playback is choosing the best stream. Press any button to choose yourself.")
            self.timer = GLib.timeout_add_seconds(prefs.wait_s, self.deadline)
        self.update()

    def candidates(self) -> list[Candidate]:
        return [candidate(entry) for entry in self.view.entries.values()]

    def update(self) -> None:
        """New results arrived (or preferences loaded): relabel, and pick if it's time."""
        if self.prefs is None:
            return
        ranked = rank(self.candidates(), self.prefs, self.memory)
        self.view.mark_best(ranked[0].key if ranked else None)
        if self.active and (self.answered or self.waited) and not self.attempts:
            self.next()

    def finished(self) -> None:
        self.answered = True
        self.update()
        if self.active and not self.attempts and self.prefs is not None:
            self.give_up("No stream matched your Smart Playback preferences. Choose one below.")

    def deadline(self) -> bool:
        self.timer = 0
        self.waited = True
        self.update()
        return GLib.SOURCE_REMOVE

    def next(self) -> bool:
        if self.prefs is None or self.attempts >= self.prefs.attempts:
            return False
        chosen = pick(self.candidates(), self.prefs, self.memory, self.tried)
        if chosen is None:
            return False
        self.tried.add(chosen.key)
        self.attempts += 1
        entry = self.view.entries[chosen.key]
        self.view.set_auto_note(f"Playing the best match from {entry.addon_name}…")
        self.play(entry)
        return True

    def failed(self) -> bool:
        """The automatically chosen stream failed. True if another one is starting."""
        if not self.active:
            return False
        if self.next():
            return True
        self.give_up("Smart Playback couldn't start a stream. Choose one below.")
        return False

    def give_up(self, message: str) -> None:
        self.active = False
        self.clear_timer()
        self.view.set_auto_note(message)

    def cancel(self) -> None:
        self.cancelled = True
        if self.active:
            self.active = False
            self.clear_timer()
            self.view.set_auto_note("")

    def clear_timer(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
