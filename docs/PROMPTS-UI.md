# UI overhaul prompts for xCinemaLab (M10–M15)

Paste these into ChatGPT / Codex **one at a time, in order**, after M9. Each one relies on
`AGENTS.md`. Codex CLI can't push from its sandbox: when it finishes, run in a terminal
`git add -A && git commit -m "M<n>: …" && git push origin main` (or let it commit and just push).

Design references describe *layout and behaviour only*. Do not copy names, logos, icons, text or
artwork from any other app; xCinemaLab keeps its own name and look.

---

## M10 — Design system, themes and the collapsible side rail

> Read AGENTS.md. Add a "Visual design" section to AGENTS.md with these rules, then implement them.
>
> **Color tokens.** Every theme defines exactly these roles, applied through one generated GTK CSS
> provider (no hard-coded colors anywhere else): `background` (near-black canvas), `card`
> (slightly lighter surface), `accent` (switches, selected chips, badges), `focus_ring`
> (high-contrast 2–3 px ring), `focus_bg` (tinted fill behind the focused item), `text_primary`
> (white), `text_secondary` (muted gray). Ship 4 built-in themes — Cobalt (default), Emerald,
> Sunset, Mono — plus a custom accent hex. The focused poster/button gets the ring + tinted fill and
> a subtle 1.02× scale (CSS transform, ≤120 ms transition, disabled by a "Reduce motion" setting).
>
> **Side rail.** Replace the current sidebar with a left navigation rail shown only on root pages
> (Home, Discover, Search, Library, Addons, Settings). Collapsed: 72 px icon strip (symbolic icons,
> active item marked with the accent). It expands to 260 px with icon + label when focus enters it
> (D-pad Left from the first column of content) and collapses again when focus leaves (D-pad Right).
> Hidden completely on Details, Streams and the player. Back on a root page other than Home goes to
> Home; Back on Home first scrolls Home to the top if it isn't, then follows the existing
> "Press Back again to exit" rule. Selecting Home while on Home also scrolls to top.
>
> Keep everything D-pad only, update `tests/test_navigation.py` for rail expand/collapse and the new
> Back order, bump to 1.1.0, update docs/TESTING.md. Commit as "M10: design system and side rail".

## M11 — Home hero, Discover and row management

> Read AGENTS.md "Visual design".
>
> **Home hero.** Top of Home is a full-width hero for the focused/featured item: backdrop with a dark
> left-to-bottom gradient, title logo (fallback to large title text), year · runtime · genres ·
> rating line, short synopsis (3 lines max) and quick actions Play/Resume, Details, Add to Library.
> When focus moves along the first row, the hero follows the focused poster after a 400 ms pause
> (cancel pending updates; load images through `images.py`).
> Below: Continue Watching, Trakt Watchlist (if signed in), then addon catalog rows.
> Poster long-press menu: View Details, Add/Remove Library, Mark watched/unwatched.
>
> **Dynamic background (setting, default on).** Tint the page background with a darkened color taken
> from the focused item's backdrop (average color computed off the UI thread on a small thumbnail,
> cached per image URL), crossfaded in ≤200 ms; falls back to `background`.
>
> **Discover page** (rail item, can be hidden in Settings): pick any addon catalog, filter pills for
> type and genre (from the catalog's `genre` extra options) and sort where the catalog supports it,
> results in a lazily paged poster grid (`skip` extra), D-pad friendly.
>
> **Home row settings:** Settings → Home lets you reorder (move up/down) and show/hide every row,
> stored per profile. Bump to 1.2.0. Commit as "M11: hero, discover, row settings".

## M12 — Details page and split stream picker

> **Details.** Full-bleed backdrop with dark gradient overlay, logo or title, synopsis, ratings
> (from the meta: imdbRating etc.), certification/age rating if present, genres, cast row, and for
> series a season selector + episode list (thumbnail, title, air date, watched mark, progress bar).
> Buttons: Play/Resume, Add to Library, Mark watched, Trailer (if `trailers`/`ytId` present).
>
> **Stream picker, split screen.** Left panel 40 % width: logo, backdrop and episode/movie info over
> a dark fade. Right panel 60 %: a horizontal row of filter chips — "All" plus one chip per addon
> that returned streams, each with a count — above a vertical list of stream cards. Each card shows
> parsed badges: resolution (4K/1080p/720p/SD), HDR / Dolby Vision, audio (Atmos, 5.1, 7.1), codec
> (HEVC/AV1), file size, cached/debrid marker if the addon says so, and the source addon. Parse
> these from `name`/`title`/`description` with a tested `src/stream_badges.py`. Sort within the list:
> addon order, then resolution descending. Results keep streaming in as addons answer; one slow addon
> never blocks. Remember the last chip per profile. Unit tests for badge parsing.
> Bump to 1.3.0. Commit as "M12: details and split stream picker".

## M13 — Player HUD

> Replace the player OSD with a minimal HUD (auto-hides after 4 s, any key shows it):
> title + episode line, an interactive seek bar (Left/Right ±10 s, hold for faster scrubbing,
> Up/Down ±60 s when the bar is focused), elapsed/remaining time, and a bottom action row:
> Audio, Subtitles, Aspect ratio (Auto / 16:9 / 4:3 / Fill / Zoom via mpv `video-aspect-override`
> and `panscan`), Episodes (series: season/episode switcher overlay), Streams (switch to another
> stream of the same item, keeping position). OK on the video toggles pause and shows the HUD.
> **Skip intro/outro:** if the file has chapters titled like Intro/Opening/OP or Credits/Ending/ED,
> show a focusable "Skip intro" / "Skip credits" button during that chapter.
> Back closes the topmost overlay first, then stops playback (existing Back order).
> Bump to 1.4.0. Commit as "M13: player HUD".

## M14 — Two-column Settings with live subtitle styling

> Rebuild Settings as two columns: left a vertical category list (24 px symbolic icons + labels),
> right a content pane that crossfades (≤150 ms) between categories. Standard TV controls only:
> switches, D-pad Left/Right sliders, color circles, and modal selection lists.
> Categories:
> - **Appearance:** theme grid (3 columns of theme cards with preview), custom accent, dynamic
>   background toggle, reduce motion, show Discover in rail.
> - **Home:** the row order/visibility editor from M11.
> - **Playback:** preferred audio/subtitle language, autoplay next episode, hardware decoding
>   (mpv `hwdec` auto/off), resume behaviour.
> - **Subtitles:** size 50–200 %, vertical position 0–50 %, bold, text color, background box
>   color + opacity, outline color, and "styled subtitles (ASS)" on/off (mpv `sub-ass-override`);
>   show a live preview line that updates as you change each control. Map all of them to mpv
>   `sub-*` options and apply them to the next playback.
> - **Addons:** move the addon manager here as well as keeping its rail item.
> - **Trakt**, **Profiles**, **Backup & restore**, **About** (version, commit, log path).
> Bump to 1.5.0. Commit as "M14: settings hub and subtitle styling".

## M15 — Polish pass

> Go through every page with the D-pad only and fix: initial focus, focus restore on Back, focus
> never lost to an invisible widget, rail never visible on Details/Streams/player, no main-loop
> blocking (move any remaining network/image/color work to workers), smooth scrolling of long rows on
> a weak CPU. Make sure every new feature works with Trakt not configured and with zero addons.
> Update README screenshots section, AGENTS.md and docs/TESTING.md. Bump to 1.6.0.
> Commit as "M15: UI polish".

---

Out of scope for now: voice search (no microphone path on the HTPC), Simkl, external metadata APIs
(TMDB) and a second player engine — mpv stays the only player.
