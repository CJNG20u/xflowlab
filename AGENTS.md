# xFlowLab (repo `xflowlab`) — agent guide

A remote-first, Nuvio/Stremio-style movies & series app for a Linux HTPC (Fedora KDE / Plasma
Bigscreen), shipped as a native **noarch RPM**. It browses catalogs and finds streams through
**Stremio addons**, plays them in an **embedded libmpv** player, and syncs history / progress /
watchlist with **Trakt**. No account server: all data is local; Trakt and Simkl are the sync options.

It is the sibling of **xStreamLab** (`CJNG20u/xlab-tv`, IPTV player) and must feel and be built
the same way. The modules copied from xStreamLab into this repo (see "Seeded from xStreamLab")
are proven on the real HTPC and remote — reuse and adapt them, do not rewrite them.

Read this whole file before every task. Keep it up to date when you change architecture.

## Stack (do not change without being asked)

| Layer | Choice |
|---|---|
| Language | Python ≥ 3.10, standard library first |
| UI | GTK 4 + libadwaita via PyGObject (`python3-gobject`) |
| Playback | libmpv embedded in a `Gtk.GLArea` through `python-mpv` (vendored wheel, as in xStreamLab) |
| Remote input | `src/remote_input.py` (keyboard, USB/BT IR/RF remotes, HDMI-CEC via libcec) |
| HTTP | `requests` with a shared `Session`, run off the UI thread |
| Storage | SQLite (`sqlite3`), one DB in `$XDG_DATA_HOME/xflowlab/` |
| Packaging | `xflowlab.spec` + `packaging/build-rpm.sh` in `fedora:latest`; GitHub Actions release |

Never block the GTK main loop: network and disk work go to a worker thread
(`concurrent.futures.ThreadPoolExecutor`) and results come back with `GLib.idle_add`.
Target hardware is weak (i3 8th gen mini PC): lazy-load and cache poster images
(`$XDG_CACHE_HOME/xflowlab/images`, size-limited), keep rows lazy, no heavy animation.
Profile startup loads related settings in one worker query. Settings panes populate on
entry. Artwork shares in-flight bytes by URL before decoding to each size. Keep obsolete
Hero requests cancellable and check the current profile/view before publishing results.

## Seeded from xStreamLab

These files arrive in the first commit, copied from `CJNG20u/xlab-tv`:

- `src/remote_input.py` — unified `Action` input (arrows, OK short/long, BACK, digits, CEC).
- `src/player.py` — libmpv in `Gtk.GLArea` via the render API.
- `src/display.py`, `src/theme.py` — fullscreen/display helpers and the 10-foot theme.
- `packaging/` (launcher script, `.desktop`, icon, `build-rpm.sh`), `*.spec`, `.github/workflows/`.

Rename everything from `xstreamlab` / xStreamLab to `xflowlab` / xFlowLab
(app id `io.github.cjng20u.xflowlab`).

**Rebrand (1.62.0, M64):** the app was called **xCinemaLab** (`xcinemalab`) until 1.61.0. The spec
`Obsoletes`/`Provides` `xcinemalab`, releases also carry an `xcinemalab.noarch.rpm` copy for old
installs, and `src/rebrand.py` moves `~/.local/share|~/.cache|~/.local/state/xcinemalab` to
`xflowlab` on first start. Keep these, the `io.github.cjng20u.xcinemalab.local` addon id and
`xcllocal:` ids: stored data depends on them. The repo was renamed from `CJNG20u/xlab-cinema` to
`CJNG20u/xflowlab`; GitHub redirects the old URLs, which older installs' update checks still use,
so never create a new repo called `xlab-cinema`.

Strip IPTV-only parts (EPG, channels, recorder, multiview, Stalker/Xtream/M3U, timeshift)
instead of carrying them along.

## Folder layout

```
src/
  main.py               Adw.Application entry, logging, single instance
  deep_links.py         Validates title URIs and resolves them via TMDB and enabled addons
  window.py             Main window: side rail + Adw.NavigationView page stack, back handling
  controllers/settings.py  SettingsController mixin: Settings panes, Home rows/Subtitles pages,
                        profile lock, metadata/local media/phone setup, updates dialogs
  controllers/addons.py    AddonsController mixin: the Addons page and addon jobs
  controllers/playback.py  PlaybackController mixin: stream picking, playback options, recovery,
                           tracking reports, refresh-rate requests and teardown
  controllers/navigation.py  NavigationController mixin: page stack, focus and remote dispatch
  controllers/library.py   LibraryController mixin: saved titles, poster menus and resume rows
  remote_input.py       (seeded)
  player.py             (seeded) + progress/scrobble hooks
  display.py            (seeded)
  theme.py              Color roles, appearance settings, generated GTK CSS
  db.py                 Schema, migrations, typed helpers
  home_rows.py          Per-profile Home row order and visibility (pure logic)
  stream_badges.py      Resolution/HDR/audio/codec/size/cached/release-group badges from stream text
  stream_selector.py    Smart Playback ranking, filters, preferences and source memory (pure logic)
  playback_logic.py     Chapter skips, time labels and scrub acceleration (pure logic)
  playback_prefs.py     Player behaviour, per-series speed/sync, reconnect logic (pure logic)
  skip_segments.py      IntroDB/AniSkip/chapter skip segments, cache and preferences
  subtitles.py          Subtitle style settings, mpv options and preview CSS (pure logic)
  external_subtitles.py Addon/local subtitles, ranking, download cache, subtitle preferences
  diagnostics.py        Playback info rows, system facts, sanitize() for logs/exports
  av_settings.py        Home-theater audio/video settings → mpv options (pure logic)
  updates.py            GitHub Releases check (read-only; never installs)
  library_logic.py      Watch states, Library filters/sorts/completion, bulk watched marks
  sync_queue.py         Offline Trakt history queue and sync status
  ambient_prefs.py      Ambient mode settings, idle rule and clock walk (pure logic)
  parental.py           Profile PIN (scrypt), age limits, unrated policy; `parental.visible`
  phone_setup.py        Temporary LAN setup page (one-time token, CSRF, rate limit)
  metadata.py           Optional TMDB enrichment (key per profile, masked, 7-day cache)
  local_source.py       Local folders as a built-in addon on 127.0.0.1 (secret link)
  addons.py             Stremio addon client
  trakt.py              Trakt device auth, sync, scrobble
  simkl.py              Simkl (user-supplied client ID): device sign-in, history pull/push
  controllers/simkl.py  SimklController mixin: Tracking → Simkl rows, sign-in dialog, timer
  images.py             Async poster/backdrop loader + disk cache
  views/
    home.py             Hero + rows (Continue Watching, Trakt Watchlist, addon catalogs)
    hero.py             Display-only banner that follows the focused Home poster
    discover.py         Catalog browser with type/catalog/genre pills and a paged grid
    details.py          Movie / series details, seasons, episodes
    streams.py          Split stream picker: info panel, addon chips, badge cards
    playback.py         Playback overlay, remote controls, and progress snapshots
    search.py           Shared on-demand text input and paged poster rows
    library.py          My Library grid
    settings.py         Addons, profiles, player, about
    trakt.py            Trakt Settings, device QR code and background sync
    profiles.py         Profile picker
    rail.py             Focus-driven navigation for root pages
    settings_hub.py     Floating Settings panel: categories, groups and rows
    tv.py               Centered text modal, TV popovers and dialog/menu pill buttons
    text_input.py       Shared GTK text field, KWin Wayland activation and QWERTY fallback
    auto_pick.py        Smart Playback on the picker: wait, pick, fall back, cancel
    ambient.py          Ambient screen (slideshow / black + clock) over the whole window
    person.py           Actor page (Trakt credits as Movies/Series poster rows)
    common.py           PosterCard, Row, focus helpers, toasts, error/empty states
packaging/              launcher, desktop file, icon, build-rpm.sh
xflowlab.spec
tests/                  pytest: backend (addons, db, trakt with mocked HTTP) + navigation
```

## 10-foot UI and remote rules (core requirement)

- Everything is reachable with **arrows + OK + Back**. Mouse works but is never required.
- One clearly visible focused widget at all times. Every page sets initial focus when shown and
  restores the last focused widget when you return to it.
- **Back** comes from `remote_input.Action.BACK` (keyboard Escape/BackSpace when no entry is
  focused, XF86Back, CEC Back). Never handle raw keys for Back in views.
- Back order: close the open popover/dialog → if the player is showing, stop it and return to the
  page you came from → pop the navigation stack or return from another root page to Home →
  scroll Home to the top if needed → toast "Press Back again to exit", then quit on a second
  Back within 2 s.
- OK long-press (`OK_LONG`) opens a context menu on posters (Add/Remove Library, Mark watched).
- Window starts fullscreen; minimum text size per `theme.py`; posters 2:3; 5 % safe-area padding.

## Visual design

Reference: the Nuvio Android TV interface. It must feel like a TV app, not a desktop GTK window.

- **Sizes:** every size comes from `src/layout.py` (designed at 1920×1080, scaled by
  `layout.scale_for(width, height)`, 0.6–2.0, set from the monitor before widgets are built).
  CSS sizes come from `themed_css(appearance, scale)`. Don't hard-code pixel sizes elsewhere.
- **Colors:** themes in `src/theme.py` define page roles (`background`, `card`, `accent`,
  `focus_ring`, `focus_bg`, `text_primary`, `text_secondary`) and panel roles (`panel`,
  `group`, `control`, `selected`, `divider`, `switch_on`). Default "Nuvio": page #000000,
  panel #1D2226, group #232D30, control #050505, selected #263136, text #F2F2F2 / #A0A5A8,
  divider #343B40, switch #24636B. Cinema, Cobalt, Emerald, Sunset and Mono remain (existing
  profiles keep their stored theme). **OLED black** forces a black page and darker panels.
  No background tint, no scrollbars.
- **Focus:** the Nuvio gradient outline (#56E52C → #38D9DC → #5487FF → #913CFF, ~3 px at
  1080p). Every button/entry keeps a transparent border of that width; focus paints the fill
  clipped to the padding box and the gradient clipped to the border box, so the ring follows
  the rounded shape and nothing moves. Posters carry the ring in `.card-art`'s border and scale
  1.04 (transform only). Never use GTK outlines. Appearance → Gradient focus outline off = solid
  accent ring. Reduce motion turns off scaling and fades.
- **Rail:** floats over the content (expanding never moves the rows): Home, Search, Library,
  (Discover if enabled in Appearance), Settings. Monochrome ~30 px icons, vertically centred,
  ~100 px wide; on focus it widens to ~280 px with labels over a fade. Selected page = bright
  icon; focused item = ring. Shown on Home, Discover, Search and Library only; hidden on the
  panel pages (`PANEL_PAGES` in `controllers/navigation.py`: Settings, Addons, Profiles, Home rows, Subtitles,
  Trakt), which draw a floating rounded panel (`.panel-shell`) on a black page.
- **Home:** the window "stage" draws the focused title's backdrop full-bleed (top-right, 86 % ×
  78 % of the screen) with left-to-right and bottom-to-top fades into the background; two
  pictures crossfade and late images for an old title are dropped. The hero region is the upper
  50 % of the screen; its text sits upper-left (13 % down): logo kept to its aspect ratio within
  ~430×130 (title text fallback), "Movie · Drama · 2h 22m · 1994" + yellow IMDb badge and score,
  3-line synopsis. It follows focus (350 ms debounce) and is display-only. Hidden under 700 px.
- **Rows:** vertically scrolling list of horizontal carousels below the hero. The focused row
  scrolls to the top of the rows area (heading stays visible, next row peeks in at the bottom);
  inside a row the viewport keeps the focused card visible, and cards run off the right edge.
  Every row remembers its last focused card (Up/Down return to it). Left from the first card
  enters the rail; Right from the rail restores content focus.
- **Cards:** Continue Watching = 16:9 (~340×191) with a thin progress line, title and S:E
  underneath; hidden when empty. Catalog rows = 2:3 posters (~190×285), titled
  "Popular - Movie" (addon name added if not Cinemeta), ending with a "See All ›" card that opens
  the catalog in Discover.
- Library: **Lists…** opens the Library, Favorites and custom collections with their own filter
  and sort. Create, rename and confirm deletion here. Long OK on a poster edits membership.
  The collection tables are profile-scoped and independent of the Library and progress.
  Home rows (`favorites` and `collection:<id>`) are opt-in and link to the full list with See All.
- Library filters All/Movies/Series/Unwatched/In progress/Watched, sorts, "N of M episodes";
  remembered per profile (`library_view`). Home rows in `home_rows.OPT_IN` (Recently Watched)
  stay hidden until shown. Details (series) → Watched… marks a season or the series.
- Discover (rail item, can be hidden in Appearance; remembers type, catalog and genre in
  `discover_view`) browses any catalog that needs no typed
  extra: type pills, catalog pills, genre pills from the catalog's `genre` options, and a grid
  paged with `skip` through a focusable "Load more" button. Optional addon sort is sent
  only when declared with choices. Year, minimum IMDb and local genre filter fetched titles.
  Local filters must leave paging available when an unfiltered page has more unique titles.
- Search saves confirmed or opened queries per profile (`search_history`, bounded), offers
  prefix suggestions, and remembers local filters (`search_filters`). Page-capable catalogs
  keep independent skip cursors and ignore cancelled responses. Fetching stays on workers.
- Settings → Home rows reorders and shows/hides every Home row; stored per profile as
  `home_rows` = `{"order": [...], "hidden": [...]}` with keys `continue`, `watchlist` and
  `<addon url>|<type>|<catalog id>`. New catalogs appear after the saved ones.
  Personal Trakt lists are opt-in (`trakt-list:<numeric id>` in `shown`). Fetch the signed-in
  viewer's lists and item pages off the GTK thread. The 15-minute cache is bounded and scoped
  to the profile and Trakt account. Load more and Retry stay in the row's focus order.
- With a TMDB key (`metadata` setting; shown only as "•••• last4"), Details is enriched after
  the addon meta loads (`window.enrich_details`): TMDB fills empty fields, adds TMDB rating,
  certification, directors, studios, collection; artwork priority per profile.
  Optional MDBList ratings (`src/mdblist.py`, `mdblist` profile setting) load off-thread
  for the focused Home hero title and on Details. The surfaces have independent toggles.
  Persist only the scores and timestamps in the bounded profile cache. Mask the key.
  For artwork, use `metadata.merge_providers` in Home's focused title and Details.
  Fanart.tv uses a project key, optional personal key, and IMDb IDs, with localized artwork and a bounded profile cache.
  TMDB respects the same language choice. Addon art is available while optional providers load.
  Apply phone artwork settings only after TV confirmation and mask submitted keys.
- Local media folders (`local_media` setting) are served by `local_source.LocalSource` as a
  loopback addon. `sync_local_addon` refreshes its link and manifest per profile. Keep
  `xcllocal:` IDs stable. Open media and NFO sidecars through the confined regular-file
  opener. Keep artwork within configured media roots.
- Details opens with a full-width backdrop banner (gradient, logo or title, year · runtime ·
  certification · genres · rating), then synopsis, cast, actions (Play/Resume, Library,
  Mark watched for movies) and the season/episode list with air dates and progress bars.
- Details ends with "Cast" (Trakt `/{movies|shows}/{imdb}/people`) and "More like this"
  (`…/related`) when Trakt credentials are configured; a cast chip opens `PersonView` (`/people/{slug}/movies|shows`).
  Trakt public answers are cached in memory 6 h (`TraktClient.public`). Bare-id cards get artwork
  through `window.hydrate_card`. `window.push_page` drops an older Details/Person page (tags
  are unique in Adw.NavigationView), so Back returns to where that chain started.
- Streams is a split screen: 40 % info panel (backdrop, logo, episode, synopsis) and 60 % with
  addon filter chips ("All (n)", one per answering addon) above stream cards. Cards show badges
  from `src/stream_badges.py`; order is addon order, then resolution, then the addon's order.
  The last chosen chip is remembered per profile (`stream_chip`).
- **Smart Playback** (`stream_selector.py`, `views/auto_pick.py`; setting `smart_playback`,
  memory `stream_memory`): Manual (default) only labels the "Best match"; Automatic waits for
  all addons or `wait_s`, plays the best untried stream and falls back on failure up to
  `attempts` (never the same stream twice). Ranking: remembered source (addon + release group
  for this movie/series) → preferred keywords/groups → resolution (exact, then closest below,
  then above) → HDR → codec → audio → cached → addon order (or addon order first when set).
  Excluded groups/keywords and known sizes outside the limits are filtered. Unknown values are
  unknown, never assumed. Any button on the picker cancels automatic selection.
- Roadmap and per-feature status for the 17-milestone plan: `docs/ROADMAP.md`.
- **Settings** (`views/settings_hub.py`): floating panel (~92 % × 90 %, 44 px corners). Left
  column (~440 px, scrolls, up/down hints) of pill categories with icon and ›: Profiles |
  Content & Discovery, Appearance | Playback, Tracking | Advanced, About. The open category is
  `.selected` (charcoal + dimmer gradient). Right: title, subtitle, then `SettingGroup`s
  (rounded #232D30 boxes with an optional heading) of black pill `SettingRow`s (optional icon,
  title, description, and a value, a switch, or ›). Right/OK enters a pane at its remembered
  row (`hub.memory`), Left/Back return to the category, Back from a category goes Home. Only
  working features are listed; Content & Discovery shows installed addons (OK opens Addons with
  that addon selected) and "Install addon" (opens the URL dialog).
- **Dialogs** (`views/tv.py`): menu and confirmation popovers use `TVDialog` hung
  from a full-window host and centred, over `window.scrim`. Heading, message, then pill
  `dialog_button`s side by side (`action_row`) or a vertical `menu_list`. Confirmations focus
  Cancel first; destructive actions are red and always confirmed. Back closes the dialog and
  focus returns to the control that opened it. Text forms use `TextDialog`, a modal overlay
  centered in the GTK allocation with a scrollable body and fixed action row. Shared GTK entries
  use Wayland text-input for composition and commit. OK requests KWin's session keyboard over
  D-Bus when supported and otherwise opens the app's QWERTY (or numeric) fallback. Back first
  dismisses the active keyboard. Sensitive fields are masked and raw keystrokes stay out of logs.
- **Addons** page: header with count and Refresh / Check / Delete all / Add Addon, then a group
  of black pill rows (status dot, name, masked link from `display_url` — never show full addon
  links, they hold keys — health line after Check, Edit / Disable / Delete / Up / Down and
  Configure for configurable addons, which shows a QR code of `{base}/configure`); D-pad grid.
  Installing a second copy of an addon (same manifest id) is refused. Meta answers are also
  cached on disk (`~/.cache/xflowlab/meta`, 6 h). Per-profile `addon_timeout` (5–30 s).
- **Motion:** focus scrolling glides (`common.animate`/`scroll_to`/`reveal_focus`, ease-out
  240 ms; viewports never jump), pages fade/rise in (240 ms), hero text fades when the title
  changes, the backdrop crossfades and the rail slides open. Reduce motion turns all of it off.
- Settings → Subtitles: size (50–200 %, shared with Player → Subtitle size), position, bold,
  text/background/outline colors, background opacity and styled (ASS) subtitles, with a live
  preview. Stored as `subtitle_style` (`src/subtitles.py`) and passed to mpv `sub-*` options at
  the start of each video. Player → Hardware decoding (`hwdec` auto/off) maps to mpv `hwdec`.
- Set up from phone (`src/phone_setup.py`): only while its dialog is open (≤ 10 min), LAN
  address, one-time QR token → cookie, CSRF, browser authority checks and bounded rate limits.
  A submission consumes its session, stays bound to the initiating profile and requires TV
  confirmation. Never put stored links/keys on that page. The QR page uses trusted-LAN HTTP.
- Resource downloads use `ResourceSession` for addon responses, artwork and external
  subtitles. Verified HTTPS redirects and explicitly configured LAN HTTP are supported.
  Diagnostic exports and cached subtitles use private permissions and atomic replacement.
- Ambient mode (Appearance, setting `ambient`, off by default): after the idle time and never
  during playback, `AmbientScreen` covers the window; the first remote action only dismisses it.
- Selecting Home while on Home scrolls to the top. Back from another root page returns to Home,
  where Back scrolls to the top before arming the exit prompt.

## Stremio addon protocol (what to implement in `src/addons.py`)

An addon is a URL ending in `/manifest.json`; base = URL without `/manifest.json`
(`stremio://` URLs become `https://`).

- `GET {base}/manifest.json` → `{ id, name, version, resources, types, catalogs, idPrefixes? }`.
  `resources` items are strings or `{ name, types, idPrefixes }`.
- `GET {base}/catalog/{type}/{catalogId}.json`; with extras
  `GET {base}/catalog/{type}/{catalogId}/{extra}.json`, extra = `search=…&skip=…&genre=…`
  (values URL-encoded) → `{ metas: [...] }`.
- `GET {base}/meta/{type}/{id}.json` → `{ meta }`; series have `videos[]` with `season`,
  `episode`, `id` like `tt123:1:2`.
- `GET {base}/subtitles/{type}/{id}.json` → `{ subtitles: [{id, url, lang}] }` (cached 30 min).
- `GET {base}/stream/{type}/{id}.json` → `{ streams: [...] }`; a stream has one of `url`, `ytId`,
  `infoHash` (+`fileIdx`), `externalUrl`, plus `name`, `title`/`description`, `behaviorHints`
  (`proxyHeaders.request` → pass as mpv `http-header-fields`).
- Ask every enabled addon that declares the resource for the type and matching `idPrefixes`,
  in parallel; show results as they arrive in addon order, labelled with the addon name.
- **Cinemeta** (`https://v3-cinemeta.strem.io/manifest.json`) is installed by default.
- V1 plays `url` streams (and `ytId` via mpv's yt-dlp hook if yt-dlp is installed). `infoHash`
  streams are listed but disabled with "Torrent – needs a debrid addon". No torrent engine.
- Addon requests identify as the Stremio desktop app (`STREMIO_USER_AGENT` in `src/addons.py`);
  some hosts reject other clients. Errors name the cause (unreachable, timeout, HTTP status,
  web page instead of a manifest) and are logged by host only, since links can hold API keys.
- 10 s timeout per request; cache responses in memory (catalogs 30 min, meta 6 h, streams 5 min).
  One slow or broken addon must never block a page.

## Player

- Reuse `src/player.py`. Start position from saved progress; audio/sub language from settings
  (`alang`, `slang`); `http-header-fields` from the stream's behaviorHints.
- While playing, every 5 s save `time-pos`/`duration` to `progress`; on stop save again,
  mark watched at ≥ 90 %.
- HUD hidden: OK = pause + show HUD, Left/Right = seek (holding speeds up 10 → 30 → 60 s),
  Up/Down = ±60 s, OK long = audio/subtitle menu, Back = stop.
- HUD (auto-hides after 4 s unless paused or a menu is open): title + episode line, seek bar
  (focused: Left/Right scrub, Up +60 s, Down to actions, OK play/pause), elapsed/remaining, and
  actions Play/Pause, Audio, Subtitles, Aspect (Auto/16:9/4:3/2.35:1/Fill via mpv
  `video-aspect-override` and `panscan`), Episodes (series) and Streams (back to the picker,
  position is kept through saved progress). Back hides the HUD before stopping playback.
- Skip segments (`src/skip_segments.py`, settings `skip_segments`, per series `series_skip`):
  IntroDB (IMDb ids) and AniSkip (`mal:` ids) timestamps, looked up after playback starts on
  the browse pool and cached 7 days, plus chapter markers they don't cover. Button ("Skip
  intro/recap/opening/ending/credits") or Automatic (once per segment) or Off. Never invent
  timestamps; segments longer than the file are dropped.
- External subtitles (`src/external_subtitles.py`, settings `subtitle_prefs`, per series
  `series_subtitles`): addon `subtitles` resource + ~/Subtitles and Downloads files, fetched
  after playback starts; auto-loads the best match only when the file has none in a preferred
  language; downloads cached in ~/.cache/xflowlab/subtitles; second line via `secondary-sid`.
- Home theater (`src/av_settings.py`, setting `av`; hardware decoding keeps key `hwdec`
  auto/vaapi/off): options applied before each file via `Player.play(options=…)`. Refresh-rate
  matching (`display.FrameRateMatcher`) targets the playback monitor and shares one serial
  worker with mode restoration. Verify display tool results before reporting a matched rate.
  Stereo and normalization use decoded audio. The GLArea renderer targets SDR sRGB. Report
  the source and the audio API format separately; HDMI output requires physical verification.
- HUD → Options → Show playback info: live rows from `diagnostics.playback_lines` (mpv values
  only; unknown stays "Unknown"; HDR is the source's transfer function, never a TV claim).
- Series: at the end, offer "Next episode" with a countdown (setting, default on, 5–30 s). After
  `still_watching` episodes started by the countdown in a row it asks "Are you still watching?"
  instead (`window.autoplay_chain`, reset by any manual pick).
- Player behaviour (`src/playback_prefs.py`, setting `playback`): seek step, resume or start
  over, watched threshold, countdown, still-watching, reconnect attempts (`Recovery`: reopen the
  same stream at the last position after a drop, never before the first frame), keep-awake
  (`Gtk.Application.inhibit` while playing). Buffering shows only a note (`Player` signal
  `buffering`). HUD → Options: speed and audio/subtitle sync, remembered per series
  (`series_playback`).

## Data model (SQLite, `src/db.py`)

- `profiles(id, name, color, created_at, avatar)`. Avatar is empty for the colored initial,
  a built-in illustration ID, or a resized local PNG. Use `profile_avatars` on the worker
  for local imports and reuse the avatar widget in the picker and Profile settings.
- `addons(id, profile_id, url, manifest_json, position, enabled)`
- `progress(profile_id, type, meta_id, video_id, position_s, duration_s, watched, updated_at)`
- `library(profile_id, type, meta_id, meta_json, added_at)`
- `settings(profile_id, key, value)`
- `trakt_auth(profile_id, access_token, refresh_token, expires_at, username)`
- Everything is per profile. A default profile is created on first run.
- `profile_lock` (`src/parental.py`): PIN hash, age limit, unrated rule, Settings lock. Every
  place that turns addon metas into cards calls `parental.visible(meta)`; Details and
  `request_playback` check again. `startup.json` (next to the DB) holds Ask/Last and the last
  profile id.
- Capture the active `ProfileData` handle before queuing background work. A profile switch gives
  the UI a new handle. A restore invalidates existing handles and reselects the profile.
- Versioned migrations (`PRAGMA user_version`); backup/restore of the DB from Settings.

## Optional provider credentials

Each profile supplies its own third-party credentials. Stremio addons and local playback
work without optional API providers. Build metadata and GitHub Actions must contain no
provider credentials. Keep tokens in the private profile database, mask values on screen,
redact logs and diagnostics, and use verified TLS. Phone setup accepts new values only
after TV confirmation. Keep account replacement, credential removal, and account
disconnection scoped to the initiating profile.

- Music uses the user's Subsonic/OpenSubsonic server credentials per profile. Keep all
  API calls off GTK. Route media through an opaque loopback link before passing it to libmpv
  or the artwork loader. Cover keys are per installation and profile. Audio grants expire on
  profile switch. Require explicit consent before transmitting over HTTP. Use the audio-only
  libmpv worker and acknowledge stop before video starts. Music history is separate and opt-in.
  Keep installed-package smoke checks on GitHub Actions, including audio with null output.
  [Subsonic API](https://www.subsonic.org/pages/api.jsp) ·
  [OpenSubsonic key authentication](https://opensubsonic.github.io/docs/extensions/apikeyauth/)

## Trakt (`src/trakt.py`)

- **OAuth device flow** (no redirect URI): `POST /oauth/device/code` → show `user_code`,
  `verification_url` and a QR code → poll `POST /oauth/device/token` every `interval` s until
  approved/expired. Refresh tokens automatically before expiry.
- The user registers an application at [Trakt](https://trakt.tv/oauth/applications) and
  enters its Client ID and Client Secret in Settings → Tracking or from the phone setup
  page. The profile must have valid credentials before using Trakt. The device code
  verifies the app ID, and token exchange verifies the secret.
- Headers: `trakt-api-version: 2`, `trakt-api-key: <client id>`.
- Scrobble start / pause / stop with progress %. Push manual watched marks to Trakt history.
- On start and every 15 min: pull `/sync/playback` (Continue Watching), `/sync/watched/movies`,
  `/sync/watched/shows`, `/sync/watchlist`. Newer timestamp wins when merging with local progress.
- History changes that can't reach Trakt wait in `trakt_queue` (`src/sync_queue.py`) and are
  flushed before every sync; unwatched marks use `/sync/history/remove`. `trakt_status`
  records the last success or error for Settings → Tracking (Sync now, Waiting to send).
- Simkl (`src/simkl.py`, setting `simkl`, cache `simkl_snapshot`): each user registers a free
  Simkl app (type TV/devices, no secret) and enters its client ID; nothing is built in.
  `trakt.cached_snapshot` merges the combined Watchlist and timestamped Simkl progress.
  Read history when activity changes; pull resume sessions independently. Writes are serialized
  per service and manual watched changes use the timestamped, bounded `sync_queue`.
  Sign-out clears account-scoped caches and pending sends. A pull never creates a history write.
- Gio open requests queue until a profile is active and dialogs are closed. Resolve title
  links on the dedicated title worker with one active lookup and one latest pending link.
  The window overlay owns loading, cancellation and Retry. Only results for the current
  request and profile can open Details, after parental review. The desktop entry retains
  startup notification. Gtk.Application presents the existing window during Gio Open so it
  can use a Wayland activation token supplied by the launcher.
- Stremio `tt…` ids are IMDb ids; episode ids are `tt…:S:E`. Cache the latest Trakt snapshot
  separately from local progress so sign-out can remove the synced data from the UI.

## Packaging and release

- `xflowlab.spec`, `BuildArch: noarch`. Requires: `python3`, `python3-gobject`, `gtk4`,
  `libadwaita`, `mpv-libs`, `python3-requests`, `libcec`, `hicolor-icon-theme`, `qrencode`;
  Recommends: `yt-dlp`. Vendored `python-mpv` wheel exactly as xStreamLab does.
- `packaging/build-rpm.sh` runs in `fedora:latest` with the repo at `/src` and writes `dist/`.
- `.github/workflows/release.yml`: on tag `v*` build and publish the release with both the versioned
  RPM and a fixed-name copy `xflowlab.noarch.rpm`. Both workflows run
  `packaging/test-rpm.sh` in a second Fedora container to verify the installed package before
  publication. Install on the HTPC with:
  `sudo dnf install -y https://github.com/CJNG20u/xflowlab/releases/latest/download/xflowlab.noarch.rpm`
- `.github/workflows/tests.yml`: pytest on every push to main.

## Coding rules

- Type hints everywhere; `ruff` clean; small modules; no new dependencies without a reason in the
  commit message (prefer what Fedora ships as RPMs).
- Every network call shows loading, empty and error states with a focusable **Retry**.
- Log to `$XDG_STATE_HOME/xflowlab/xflowlab.log`; `--debug` flag for verbose logs. The
  file handler runs `diagnostics.sanitize` (links → host, tokens masked); still never log
  secrets on purpose. Data files are 0600.
- Run `pytest` before committing. Commit and push straight to `main`; messages start with `M<n>:`.
- Bump `Version:` in the spec and `pyproject.toml` together at the end of each milestone and add
  what to test on the HTPC to `docs/TESTING.md`. Keep the physical release checklist and
  `docs/ROADMAP.md` Resume Here section current. The owner pushes release tags.
