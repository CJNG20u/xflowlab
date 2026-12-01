# xFlowLab roadmap

Status of the native Fedora app through the M49 production-readiness pass. The feature tables
track implementation and physical verification separately.

Status: **Done** = implemented and tested · **Partial** = some of it exists · **Missing** ·
**HW** = implemented, needs a check on the real HTPC/TV/receiver · **Blocked** = needs a
decision, account or information first.

Ground rules (from AGENTS.md and the brief): Python + GTK4/libadwaita + libmpv, RPM, remote-only
use, no IPTV, no torrent engine, no placeholder settings, no main-loop blocking, i3-class
hardware. One milestone at a time; each ends with tests, docs, changelog and a version bump.
Release tags are created by the owner only.

## Resume Here

- M66–M67 (1.64.0) share on-demand text input between Search and dialogs, with
  fixed dialog actions and a QWERTY fallback for sessions where the system keyboard is
  unavailable. Repeated Fedora TV links go to the existing window through Gio Open.
  The newest pending title wins and failed metadata lookups can be retried.
  See the physical checklist for Bigscreen activation, text commit and remote checks.

- M65 (1.63.0) registers `xflowlab://` for Fedora TV. IMDb and TMDB title links open Details
  under the active profile. Verify desktop dispatch and remote Back on the installed HTPC.
- M64 (1.62.0) rebrands xCinemaLab as **xFlowLab**: name, icon, app id, package (replaces
  `xcinemalab`), release assets (plus an `xcinemalab.noarch.rpm` copy) and a one-time data
  folder move in `src/rebrand.py`. The repo is now `CJNG20u/xflowlab` (renamed from `xlab-cinema`).
- M63 (1.61.0) completes the Phase 2 software pass. Music cover cache identities stay
  stable across profile switches while audio grants expire. Libmpv callbacks match the
  active playlist entry. Popped music pages release their focus references and hot audio
  updates avoid redundant widget layout. A synthetic two-profile workload reduced distinct
  cover cache keys from 800 to 40. This measures key reuse on the development system.
- Key files: `src/music_proxy.py`, `src/music_player.py`, `src/controllers/music_playback.py`,
  `tests/test_music_library.py`, `tests/test_navigation.py`, `packaging/test-rpm.sh`.
- Next: review the final Fedora CI and verify the tag is available. After the owner tags
  the release, run the [physical HTPC checklist](TESTING.md#physical-htpc-release-checklist)
  on the installed package. Record actual outcomes for live providers and the Intel HDMI
  setup. Project licensing, trustworthy zero-configuration LAN HTTPS, MPRIS and native
  HDR output remain open.
- M62 (1.60.0) adds server playlists and favorites mutations with permission checks.
  Music listening history is opt-in and goes to the music server. A completed listen
  is reported once across reconnects. Restricted profiles have no music navigation.
  See `src/music_actions.py`, `src/controllers/music_actions.py` and
  `tests/test_music_actions.py`. Live server role and scrobble checks remain open.
- M61 (1.59.0) adds fullscreen artwork, seek controls, transport, favorites, audio properties,
  server lyrics and an opt-in music ambient screen with a moving readout. Media keys route to
  music while browsing. MPRIS is deferred. See `src/views/now_playing.py`,
  `src/music_lyrics.py`, and `tests/test_music_lyrics.py`.
- M60 (1.58.0) adds background audio in libmpv, queue editing, Repeat and Shuffle, a
  Now Playing dock and remote controls. Audio stops before video opens. Queue state is
  saved per profile, and authenticated stream URLs stay in the loopback relay. Native
  audio format, seeks, transcodes and seamless transitions need live testing. See
  `src/music_player.py`, `src/controllers/music_playback.py`, and `tests/test_music_queue.py`.
- M59 (1.57.0) adds opt-in Music navigation, server setup entry from the rail, artwork
  carousels and browsing of albums, artists, songs, genres, favorites and playlists.
  Covers use a profile-bound loopback URL. See `src/views/music.py`, `src/music_library.py`,
  `src/music_proxy.py`, and `tests/test_music_library.py`.
- M58 (1.56.0) implements optional Subsonic and OpenSubsonic connection setup and ping.
  It supports salted authentication or a server-issued key, custom ports, proxy paths,
  private credentials and optional phone entry. Music browsing and playback follow in
  M59 and M60. See `src/subsonic.py`, `src/controllers/music.py` and
  `tests/test_subsonic.py`.
- M57 (1.55.0) confines local media and NFO opens to regular files in configured roots,
  creates private logs and loopback identity atomically where needed, and bounds and
  sanitizes diagnostic export. Phone setup still uses trusted-LAN HTTP. A browser-trusted
  certificate requires an owner-managed DNS identity or trust configuration on each phone.
  See `tests/test_diagnostics.py`, `tests/test_local_source.py`, and the
  [local certificate guidance](https://letsencrypt.org/docs/certificates-for-localhost/).
- M56 (1.54.0) waits for an actual video frame rate, leaves ambiguous displays alone,
  and samples decoder/video-output drop counters at a low rate. The player still targets SDR
  and tone maps HDR sources. True HDR through GTK and HDMI audio formats require hardware
  and compositor verification. See `src/display.py`, `src/views/playback.py`, and
  `tests/test_display_modes.py`. [GTK GLArea](https://docs.gtk.org/gtk4/class.GLArea.html) ·
  [mpv properties](https://mpv.io/manual/stable/#properties)
- M55 (1.53.0) checks rating rules before showing Home progress and imported watchlist cards,
  filters upcoming and next episodes, restores focus on refreshed Continue Watching cards,
  and orders Search/Discover preference writes. See `src/views/home.py` and
  `tests/test_home_ui.py`. Ratings depend on the addon and the profile's unrated setting.
- M54 (1.52.0) prevents duplicate history on confirmed Trakt scrobbles and Simkl sends,
  reconciles queued Simkl updates against newer remote progress, and adds Trakt watchlist
  editing from Details. Simkl Plan to Watch is imported. Both providers still need live
  OAuth, rate-limit and account verification. See `tests/test_sync_reliability.py`.
- M53 (1.51.0) fixes Smart Playback cancellation before settings load, reconnect retry
  budgets during stalls, apparent EOF far from a known end, and track choices during
  reconnect. Late subtitle downloads respect the viewer's newest selection.
  See `src/views/playback.py`, `src/playback_prefs.py`, `tests/test_playback_prefs.py`
  and `tests/test_streams_view.py`. Live interruption and playback remain checklist items.
- M52 (1.50.0) removes shared credential injection and adds per-profile Trakt application
  credentials, optional Fanart.tv personal keys, provider connection checks and phone entry.
  See `src/views/trakt.py`, `src/phone_setup.py`, `tests/test_trakt.py`, and
  `tests/test_phone_setup.py`. Live accounts still need testing.
- TVDB requires a project key and potentially a subscriber PIN, so it is deferred under
  the user-owned credential policy. IntroDB and AniSkip are already implemented.
  AniSkip uses explicit MAL IDs. Addon IDs without a verified mapping fall back to chapters.
  [TVDB licensing](https://support.thetvdb.com/kb/faq.php?id=62) ·
  [IntroDB API](https://api.introdb.app/)
- M51 (1.49.0) fixes reproducible Settings retry, HTTP seek error recovery and phone setup
  shutdown regressions. It keeps subtitle and skip clients open until their workers finish.
  Regression tests use `tests/test_navigation.py` and `tests/test_local_source.py`.
- M50 (1.48.0) removes Jellyfin authentication, network clients, settings, phone fields and
  playback reporting. Migration scrubs the retired account from live databases and restored
  backups. Local media, mounted shares, artwork, subtitles and historical progress remain.
- M50 files and regressions: `src/local_source.py`, `src/db.py`, `tests/test_db.py`,
  `tests/test_local_source.py`, and `tests/test_phone_setup.py`. Physical playback and upgrade
  checks remain in [Testing](TESTING.md#physical-htpc-release-checklist).
- Earlier music milestones covered optional Subsonic/OpenSubsonic networking, browsing, playback, Now Playing and server
  changes. M63 is the final performance and production audit.
- Still open: physical Intel HTPC and HDMI checks, live provider accounts, secure LAN phone
  transport, and the owner's license selection. TVDB remains deferred.

## Milestone order and dependencies

| # | Milestone | Status | Depends on |
|---|---|---|---|
| 1 | Intelligent stream selection | **Done (1.12.0)** — HW check pending | — |
| 2 | Advanced playback experience | **Done (1.13.0)** — HW check pending | 1 |
| 3 | Intro/recap/outro skipping | **Done (1.14.0)** — HW check pending | 2 |
| 4 | External subtitles | **Done (1.15.0)** — HW check pending | 2 |
| 5 | Rich metadata and artwork | **Done (M39, 1.37.0)** — TVDB deferred | Optional provider keys |
| 6 | Home, Discover, Library expansion | **Done (M41, 1.39.0)** | Optional Trakt for extra rows |
| 7 | Tracking and sync | **Done (M44, 1.42.0)** — provider limits and live checks | — |
| 8 | Set up from phone | **Done (1.24.0)** — HW check pending | — |
| 9 | Profiles and parental controls | **Done (M42, 1.40.0)** | Optional metadata improves certification coverage |
| 10 | Linux home-theater features | **Done (1.18.0)** — HW verification required | 2 |
| 11 | Playback diagnostics | **Done (1.17.0)** — HW check pending | 2 |
| 12 | Local media | **Done (M50, 1.48.0)** — HW check pending | — |
| 13 | Advanced addon management | **Done (1.16.0)** — HW check pending | — |
| 14 | Settings organization | **Done** | all |
| 15 | Ambient mode / OLED protection | **Done (1.22.0)** — HW check pending | — |
| 16 | Updates, security, reliability | **Done (1.19.0)** — license Blocked | — |
| 17 | Architecture refactoring | **Done (M45, 1.43.0)** | — |

## 1 — Intelligent stream selection — Done (1.12.0)

Code: `src/stream_selector.py` (pure ranking), `src/views/auto_pick.py` (picker controller),
`src/stream_badges.py` (H.264, HDR10, release group), Settings → Playback → Smart playback /
Stream filters. Tests: `tests/test_stream_selector.py`, `tests/test_stream_badges.py`,
`tests/test_streams_view.py::test_smart_playback_picks_falls_back_and_cancels`.

| Feature | Status | Notes |
|---|---|---|
| Automatic best-stream selection | Done | Stream selection = Automatic; waits for all addons or "Wait for addons" |
| Manual selection | Done | Default; picker labels the "Best match" |
| Reuse last successful source / remember per title | Done | `stream_memory` per `type:meta_id` (addon + release group), capped at 300 |
| Consistent release group for next episodes | Done | Series memory is per series, so the next episode prefers the same addon + group |
| Addon priority | Done | Installed order (Addons → Up/Down) + "Addon order first" switch |
| Resolution / codec / HDR / audio preferences | Done | Unknown values rank as unknown, never assumed |
| Min / max size | Done | Only applied when the size is known |
| Preferred / excluded release groups and keywords | Done | Case-insensitive; on-screen keyboard dialog |
| Prefer cached | Done | Only when the addon marks it (`[RD+]`, ⚡, "cached", "instant") |
| Addon response timeout | Done | "Wait for addons" (3–15 s) for the automatic choice; the HTTP timeout stays 10 s |
| Automatic fallback on failure, no loops | Done | Next best untried stream, up to "Automatic attempts" |
| Resume position when switching source | Done | Playback reads saved progress for every start |
| Cancel automatic selection | Done | Any remote button on the picker, Retry, or choosing a card |
| Preferred audio language | Done (existing) | Playback → Audio languages (`alang`) |

HW: check on the HTPC with real addons (Torrentio + debrid, Comet, MediaFusion) that badges,
groups and the automatic choice match what you'd pick yourself.

## 2 — Advanced playback experience — Done (1.13.0)

Code: `src/playback_prefs.py` (prefs, per-series speed/sync memory, `Recovery`),
`src/player.py` (`buffering` signal from `paused-for-cache`/`cache-buffering-state`,
`set_speed`, `set_delays`), `src/views/playback.py` (Options menu, reconnect, still-watching,
keep-awake), Settings → Playback → Player behaviour. Tests: `tests/test_playback_prefs.py`.

| Feature | Status | Notes |
|---|---|---|
| Buffering overlay distinct from errors | Done | "Buffering… N %" only; errors go to the picker |
| Network recovery + retry limit | Done | Reopens at the last position; budget refills after 2 min stable |
| Speed, audio sync, subtitle sync | Done | HUD → Options; remembered per series |
| Seek interval | Done | 5/10/15/30 s, holding = 3× then 6× |
| Resume behaviour | Done | Resume / Start over |
| Watched threshold | Done | 80–95 % |
| Next-episode countdown length | Done | 5–30 s |
| Autoplay next + compatible source | Done | Countdown + Smart Playback memory (Milestone 1) |
| Are you still watching | Done | After N auto-played episodes in a row; any manual pick resets |
| Sleep / screen-lock inhibit | Done | `Gtk.Application.inhibit(IDLE|SUSPEND)` while playing, released on stop — HW check on Plasma Bigscreen |
| Episode / source switching | Done (existing) | HUD → Episodes / Streams |

## 3 — Intro/recap/outro skipping — Done (1.14.0)

Code: `src/skip_segments.py` (providers, parsers, cache, prefs), `views/playback.py`
(`segments()`, `update_skip`, per-series mode in Options), Settings → Playback → Intro, recap
and credits. Tests: `tests/test_skip_segments.py` (mocked HTTP).

| Feature | Status | Notes |
|---|---|---|
| Provider architecture | Done | `SkipProvider.lookup(MediaId)`; parsers per provider |
| IntroDB | Done | Documented key-free `GET api.introdb.app/segments` (imdb_id, season, episode / is_movie); intro, recap, outro |
| AniSkip | Done | `v1/skip-times/{mal}/{ep}?types=op&types=ed` as used by public clients; only `mal:` ids — Kitsu ids need a mapping service (not added) |
| TheIntroDB (theintrodb.org) | Not added | Public API docs could not be read to confirm endpoints; add when verified |
| Chapter fallback | Done | Chapters not covered by online data |
| Intro / Recap / Opening / Ending / Credits buttons | Done | |
| Automatic skipping | Done | Once per segment per playback |
| Per-series preference | Done | `series_skip` |
| Cache | Done | `~/.cache/xflowlab/skip-segments.json`, 7 days; failures not cached |
| Duration matching / bad data | Done | Segments past the file's duration are dropped |

## 4 — External subtitles — Done (1.15.0)

Code: `src/external_subtitles.py` (parse, rank, local files, cache, prefs), `addons.py`
(`subtitles` resource), `player.py` (`add_subtitle`, `set_secondary`, `track_info`, forced),
`views/playback.py` (menu sections, auto pick). Tests: `tests/test_external_subtitles.py`,
`tests/test_addons.py::test_subtitles_resource`.

| Feature | Status | Notes |
|---|---|---|
| Stremio subtitles resource / OpenSubtitles-compatible addons | Done | Every enabled addon declaring `subtitles` for the id |
| Retrieval + search during playback | Done | Fetched when playback starts; listed in HUD → Subtitles |
| Primary + secondary languages | Done | Primary = Subtitle languages; second line via `secondary-sid` |
| Forced handling | Done | `subs-with-matching-audio=forced` (older mpv: ignored, logged) |
| Hearing-impaired preference | Done | Only when the addon's id/name marks SDH/HI |
| Automatic selection | Done | Only when the file has no track in a preferred language |
| Local SRT/ASS/VTT | Done | ~/Subtitles and Downloads (top level) |
| Delay | Done | HUD → Options (Milestone 2) |
| Per-series memory | Done | `series_subtitles` (language or off) |
| Labels | Done | Language · source · SDH/Forced |
| Download cache | Done | ~/.cache/xflowlab/subtitles, 200 MB, 5 MB per file |
| Failure handling | Done | Note on screen; playback continues |

## 5 — Rich metadata and artwork — Done (M39, 1.37.0)

Code: `src/metadata.py` (`TmdbClient.enrich`, `extract`, `merge`), `window.enrich_details`,
Settings → Content & Discovery → Metadata, phone setup field. Tests: `tests/test_metadata.py`.

| Feature | Status | Notes |
|---|---|---|
| Cinemeta default + fallback | Done | TMDB only fills gaps (or artwork with "TMDB first") |
| TMDB (optional key / read token) | Done | `/find` by IMDb id + details with images, videos, credits, ratings; 7-day cache |
| Backdrops, logos, posters | Done | |
| IMDb + TMDB ratings | Done | |
| Content classification | Done | US certification / content rating; feeds parental controls |
| Runtime, release, cast, directors, companies, collection | Done | |
| Artwork priority | Done | Addon, TMDB or Fanart.tv first, plus artwork language |
| Trailers | Done (1.28.0) | Details "Trailer" button: addon `trailerStreams`/`trailers`, else TMDB; plays via yt-dlp, saves no progress |
| Actor pages, related/similar | Done (1.33.0) | Details → Cast row (Trakt people) opens an actor page of films/series; "More like this" (Trakt related) |
| Upcoming episodes | see Milestone 6 calendar | |
| MDBList, Fanart.tv | Done | Optional user keys; cached ratings and language-aware artwork |
| TVDB | Deferred | Basic metadata and artwork are available from existing providers |
| No paid subscription needed | Done | Everything works without keys |

## 6 — Home, Discover, Library — Done (M41, 1.39.0)

Code: `src/library_logic.py`, `views/library.py`, `views/home.py` (`update_recent`),
`home_rows.OPT_IN`, Details "Watched…", Discover `discover_view`. Tests:
`tests/test_library_logic.py`.

| Feature | Status | Notes |
|---|---|---|
| Continue Watching, Trakt Watchlist, addon catalog rows | Done (existing) | |
| Recently Watched row | Done | Opt-in in Home rows (new rows never appear by surprise) |
| Popular movies/series | Done (existing) | Cinemeta "Popular" catalog rows |
| Up Next | Done (1.29.0) | Opt-in Home row: next released, unwatched episode after the last finished one (series meta via addons, off the main thread) |
| Trending / recommendations | Done (1.31.0) | Opt-in Trakt rows: Trending Movies/Series (public), Recommended (signed in) |
| New releases | Done (1.34.0) | Opt-in "Box Office · Trakt" and "New on Disc & Digital · Trakt" (last 30 days, most voted) |
| Trakt lists | Done (M37, 1.35.0) | Opt-in personal lists, show/hide/reorder, paged movies and series, artwork and per-profile cache. Fedora CI passed. HTPC checks pending. |
| Custom collections, favorites | Done (M40, 1.38.0) | Independent profile lists, membership, sorting and optional Home rows. |
| Library filters (type, unwatched, watched, in progress) | Done | |
| Sorts (title, added, last watched, year, rating) | Done | Unknown year/rating last |
| Completion %, watched indicators | Done | "N of M episodes" when the episode list is known |
| Remove from Continue Watching | Done | Poster long-press |
| Mark season / series watched or unwatched | Done | Details → Watched…; unwatched is local only |
| Upcoming episode calendar | Done (1.34.0) | Opt-in "Upcoming Episodes" row: next 14 days for series you watch, labelled Today/Tomorrow/Wed 3 Dec |
| Discover genre, catalog, type, paging, remembered filters, focus | Done | Remembered local year, IMDb and genre filters and addon-declared sort |

## 7 — Tracking and sync — Done (M44, 1.42.0)

Code: `src/sync_queue.py`, `TraktClient.flush` / `push_watched(remove=)`,
`TraktSettings.record`/`mark`, Settings → Tracking. Tests: `tests/test_sync_queue.py`.

| Feature | Status | Notes |
|---|---|---|
| History, playback progress, watchlist, timestamps | Done | Newest history/progress wins where supplied; provider watchlists are imported |
| Watched season/episode sync | Done | Bulk marks push per episode; unwatched removes from history |
| Offline queue + retry | Done | `trakt_queue`, newest change per item, 10 attempts |
| Sync now + last status + clear errors | Done | `trakt_status`; refresh failures say to sign in again |
| Trakt recommendations rows | Done (1.31.0) | Opt-in Home rows from `/recommendations/movies|shows` (sign-in), 6 h cache |
| Trakt custom lists | Done (M37, 1.35.0) | Authenticated custom lists and items, optional Home rows |
| Simkl | Done (1.32.0) | Bring your own free client ID (per profile, phone page); device sign-in, history pull gated by `/sync/activities`, watched marks pushed |
| Duplicate history prevention | Done | Provider-specific delivery queues; imported changes stay out of outgoing queues |

## 8 — Set up from phone — Done (1.24.0)

Code: `src/phone_setup.py` (stdlib `http.server`), `window.start_phone_setup` /
`phone_changes`. Tests: `tests/test_phone_setup.py` (real HTTP on loopback).

| Requirement | Status | Notes |
|---|---|---|
| Disabled by default, explicit start on the TV | Done | Settings → Content & Discovery |
| LAN only | Done | Binds the LAN address; non-private clients refused |
| Short-lived one-time token, session expiry | Done | Token → HttpOnly SameSite=Strict cookie; 10 min |
| CSRF + validation + rate limit | Done | Per-session CSRF, field/size checks, 40 req/min, lockout after 8 bad tokens |
| Confirm on the TV | Done | Summary with hosts only; Cancel focused first |
| Never expose stored credentials | Done | Page shows addon names only |
| No secrets in logs | Done | Request logging disabled |
| Stops when done | Done | On dialog close, after a submission, after 10 min, on exit |
| Transport limitation communicated | Done | "Plain HTTP… network you trust" |
| Configurable from phone | Done (1.26.0) | Addons, languages, resolution, TMDB key, media folders |

## 9 — Profiles and parental controls — Done (M42, 1.40.0)

Code: `src/parental.py`, `views/tv.pin_pad`, `window.switch_profile/ask_pin/activate_profile`,
filters in `views/home.py`, `search.py`, `discover.py`; gates in Details and
`request_playback`. Tests: `tests/test_parental.py`, navigation (PIN flow).

| Feature | Status | Notes |
|---|---|---|
| Optional PIN (salted scrypt) | Done | Checked off the main loop; never stored or logged |
| Kids profiles / content-rating limits | Done | Ratings only from addon `certification`/`mpaa` |
| Unrated content handling | Done | Allow / Block per profile |
| Enforcement in rows, search, discovery, details, playback | Done | Trakt Watchlist / Library / Continue Watching rely on the Details/playback gate |
| Administrator-protected settings | Done | "Protect Settings" asks the PIN for Settings and Addons |
| Startup: ask or open last profile | Done | `startup.json` next to the database |
| Per-profile addons, playback, subtitles, Home, history, tracking | Done (existing) | Everything is stored per profile |
| Profile avatars and colors | Done | Per-profile colors, four illustrated avatars and local picture import |

## 10 — Linux home-theater — Done (1.18.0), needs hardware verification

Code: `src/av_settings.py` (prefs → mpv options), `src/display.py` (`FrameRateMatcher` now
wired: `window.match_refresh` on start, `afr.restore` on stop, `describe()` for diagnostics),
Settings → Playback → Display / Video / Audio. Tests: `tests/test_av_settings.py`.

| Feature | Status | Notes |
|---|---|---|
| Refresh-rate matching + restore + safe fallback | HW | kscreen-doctor (Wayland/KDE) or xrandr (X11); no matching mode → unchanged |
| Capability detection | HW | Rates for the current resolution; HDR keys KDE reports; VA-API profiles (vainfo) |
| Passthrough AC3/E-AC3/TrueHD/DTS/DTS-HD | HW | `audio-spdif`; only the ticked formats; never auto-enabled |
| Output device, channels/downmix, normalization, boost, sync | HW | `audio-device`, `audio-channels`, `dynaudnorm`, `volume(-max)`, `audio-delay` |
| HW decoding detection / VA-API / software fallback | HW | Auto = `auto-copy-safe` (falls back itself); VA-API = `vaapi-copy`; Off = `no` |
| Scaling, deinterlacing, tone mapping, zoom | HW | `scale`/`cscale`/`dscale`, `deinterlace`, `tone-mapping`, `video-zoom` |
| Dropped-frame monitoring | Done | One on-screen hint when > 60 frames drop in 10 s |
| HDR output | Not claimed | GTK renders SDR; HDR sources are tone-mapped |

## 11 — Playback diagnostics — Done (1.17.0)

Code: `src/diagnostics.py` (overlay rows, system facts, `sanitize`, `report`),
`player.get_stream_info()`, HUD → Options → Show playback info, Settings → Advanced →
Diagnostics + Export. Tests: `tests/test_diagnostics.py`.

| Feature | Status | Notes |
|---|---|---|
| Overlay: resolution, codec, fps, display Hz, bitrates, audio codec/channels/device, hwdec, HDR, dropped frames, buffer, speed, provider, position | Done | Straight from mpv properties; HDR from `video-params/gamma` (source only) |
| Settings: OS, app, GTK, libmpv, renderer, display server, HW accel, DB and cache sizes, addon count | Done | VA-API via `vainfo` when installed |
| Sanitized export | Done | URLs → host, secrets and long tokens masked |

## 12 — Local media

The built-in Stremio addon on 127.0.0.1 supports video folders and mounted SMB/NFS shares.
Episode filenames, Kodi-style NFO and artwork, HTTP Range seeking and same-name text
subtitles work through the established Home, Details and player paths. The private addon
link stays enabled or disabled per profile as previously configured. M50 retires Jellyfin
and migrates its account data while preserving historical progress.

## 13 — Advanced addon management — Done (1.16.0)

| Feature | Status | Notes |
|---|---|---|
| Catalog / meta / stream / subtitles resources | Done | |
| Manifest validation | Done (existing) | `validate_manifest` |
| Install, configure links, refresh, reorder, enable/disable | Done | Configure = QR of `{base}/configure` when `behaviorHints.configurable` |
| Health checks + response times | Done | Addons → Check (`AddonClient.check`) |
| Duplicate detection | Done | Same manifest id, different link → refused |
| Configurable timeout | Done | `addon_timeout` 5–30 s per profile |
| Concurrent, independent, incremental requests | Done (existing) | `AddonClient.query` |
| Persistent metadata cache + invalidation | Done | `~/.cache/xflowlab/meta`, 6 h, newest 2000, Advanced → Clear metadata cache; Retry refreshes |
| Secure handling of authentication URLs | Done | `display_url` on screen, host-only logs |

## 14 — Settings organization — Done

Current categories: Profiles | Content & Discovery, Appearance | Playback, Tracking | Advanced,
About. Provider configuration is in Content & Discovery and Tracking. Every new setting goes in through
`SettingGroup`/`SettingRow` (no empty pages).

## 15 — Ambient mode — Done (1.22.0)

Code: `src/ambient_prefs.py`, `src/views/ambient.py`, `window.check_idle` (30 s) and the
first lines of `handle_action`. Tests: `tests/test_ambient.py`, navigation test.

| Feature | Status | Notes |
|---|---|---|
| Inactivity timeout | Done | 2–30 min from the last remote action |
| Artwork slideshow + dimming | Done | Backdrops from Home rows; 20 s crossfade |
| OLED black screen + optional clock | Done | Clock walks a 4×3 grid every minute |
| Dismiss on remote input, restore page and focus | Done | The waking press is consumed; nothing underneath changes |
| Off during playback | Done | Also never over an open dialog |
| Low CPU/GPU | Done | Two slow timers, no animation besides the crossfade |

## 16 — Updates, security, reliability — Done (M48, 1.46.0), license Blocked

| Feature | Status | Notes |
|---|---|---|
| GitHub Releases check, version compare, notes, notifications | Done | `src/updates.py`; daily (switchable) + manual |
| Safe upgrade instructions, no silent privilege escalation | Done | Shows the `sudo dnf install` command; the app never installs |
| Migration safety | Done (existing) | `user_version`, transactional |
| Backup/restore validation | Done | integrity, schema, profile checks (existing) + safety copy before restore |
| Credential storage | Done | DB and backups chmod 600 (Trakt tokens); keys never in logs |
| Optional provider credentials | Done (M52) | Each profile enters its own API credentials |
| Addon URL / log sanitization | Done | `display_url` on screen; `SanitizingFilter` on the log file |
| TLS verification | Done | requests defaults everywhere; no `verify=False` |
| Image cache limits, worker cleanup, shutdown | Done (existing) | |
| Crash recovery | Done | `sys.excepthook`/`threading.excepthook` log sanitized tracebacks |
| Licensing review | **Blocked** | Components listed in About; project license is the owner's decision |

## 17 — Architecture — Done (M45, 1.43.0)

The window owns profile/service lifetimes and shared widgets. `src/controllers/` includes
Settings, Addons, playback, navigation and Library controllers. Domain policy stays in small
modules such as `stream_selector.py`, `home_rows.py`, `subtitles.py` and `playback_logic.py`.
