# Build prompts for xCinemaLab

Paste these into ChatGPT (Codex, connected to `CJNG20u/xlab-cinema`) **one at a time, in order**.
Let each one finish and push before the next. Every prompt relies on `AGENTS.md`.

After each milestone: tag a release (`git tag vX.Y.Z && git push origin vX.Y.Z`), install on the
HTPC with the `latest/download` command from the README, and run `docs/TESTING.md`.
If ChatGPT hits its limit mid-milestone, note the milestone number and hand it to Claude.

---

## M1 — Strip the seed down to a running shell

> Read AGENTS.md. The repo was seeded with modules copied from xStreamLab. Rename everything to
> xCinemaLab / `xcinemalab` / `io.github.cjng20u.xcinemalab` (spec, launcher, desktop file, icon,
> workflows, paths, data dirs). Remove all IPTV-only code. Create `src/main.py` and `src/window.py`:
> a fullscreen Adw.ApplicationWindow with a left sidebar (Home, Search, Library, Settings) and an
> Adw.NavigationView page stack, driven entirely by `remote_input.py` Actions. Implement the full
> Back order from AGENTS.md including "Press Back again to exit". Home shows a placeholder row of
> focusable cards. Make `packaging/build-rpm.sh`, the spec and both workflows build and test this.
> Add `tests/test_navigation.py` for focus and back order. README in the xStreamLab style
> (logo, tagline, "Why xCinemaLab?", Features, Install, Upgrade, Uninstall). Version 0.1.0.

## M2 — Database and profiles

> Implement `src/db.py` per AGENTS.md "Data model" with versioned migrations, a default profile on
> first run, and backup/restore. Add the profile picker page (shown at start when there is more than
> one profile, D-pad grid of colored avatars) and Settings → Profiles (add, rename, delete, switch).
> Every later query is scoped to the active profile. Tests for db helpers. Version 0.2.0.

## M3 — Addons

> Implement `src/addons.py` per AGENTS.md "Stremio addon protocol": manifest fetch/validation,
> catalog (with extras), meta, streams, parallel queries with 10 s timeouts and the in-memory cache.
> Settings → Addons: install by URL (entry usable with the on-screen keyboard from M6 later; for now
> a normal entry plus paste), list with name/version/types, move up/down, enable/disable, remove,
> Cinemeta installed by default. Tests with mocked HTTP. Version 0.3.0.

## M4 — Home and Details

> `src/images.py`: threaded poster loader with disk cache. Home: Continue Watching row (from
> `progress`), then one row per enabled addon catalog that needs no required extras; lazy-loaded
> rows. Details page: backdrop, logo or title, year, runtime, genres, rating, description, cast;
> buttons Play/Resume and Add to Library; for series a season selector and episode list with
> thumbnails, watched marks and progress bars. OK long-press context menu on posters. Back returns
> to the exact poster you came from. Version 0.4.0.

## M5 — Streams and player

> Streams page: query all stream addons in parallel, show results as they arrive grouped by addon
> (name, title lines with quality/size/source), disable infoHash-only streams as AGENTS.md says.
> Wire the seeded `player.py`: start at saved position, alang/slang, http headers, progress saving
> every 5 s, watched at 90 %, remote controls from AGENTS.md "Player", audio/subtitle menu on OK
> long, Next-episode countdown for series. Clear error message when playback fails. Version 0.5.0.

## M6 — Search and Library

> Search page with a D-pad on-screen keyboard (A–Z, 0–9, space, delete, clear) plus physical
> keyboard typing; 400 ms debounce; query every catalog that supports the `search` extra; results in
> Movies and Series rows. Library page: grid of saved items, filter All/Movies/Series, sort by recently
> added or title. Version 0.6.0.

## M7 — Trakt

> Implement `src/trakt.py` per AGENTS.md "Trakt": device-code sign-in with QR code, token refresh,
> scrobble start/pause/stop, pulling playback/watched/watchlist on start and every 15 min, pushing
> watched marks. `build-rpm.sh` writes `src/build_config.py` from TRAKT_CLIENT_ID/TRAKT_CLIENT_SECRET
> (pass the GitHub secrets into the release workflow); git-ignore that file. Settings → Trakt shows
> sign-in / signed-in user / sign out, or "not configured in this build". Merge Trakt progress into
> Continue Watching, watched marks into Details, add a "Trakt Watchlist" row on Home. Mocked-HTTP
> tests. Version 0.7.0.

## M8 — Settings and polish

> Settings → Player (audio language, subtitle language, subtitle size, next-episode autoplay),
> Settings → About (version, build commit, logs location), clear image cache. Loading skeletons,
> empty states and focusable Retry on every network page. Profile the UI on a weak CPU: no main-loop
> blocking, smooth focus movement in long rows. Version 0.8.0.

## M9 — Release check

> Go through AGENTS.md rule by rule and fix every gap. Verify on a clean Fedora container that the RPM
> installs with dnf, the desktop entry and icon appear, the app starts, and `dnf remove` leaves no
> files except user data. Finish README and `docs/TESTING.md` with the full HTPC checklist.
> Version 1.0.0.
