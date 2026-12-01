# xFlowLab testing

## Physical HTPC release checklist

Run on the intended Intel i3 with Fedora KDE and the HDMI display and remote that will be used.
Record the RPM version, Fedora/Plasma versions, Wayland or X11, TV/receiver models, audio device,
display modes, and pass/fail results. Use a disposable profile for restore and sign-out checks.
The GitHub Actions Tests workflow runs pytest, Ruff, builds the RPM and tests it in a clean
Fedora container. That workflow provides automated coverage. Record the physical results here
after installing the candidate RPM published by the owner.

### Install, startup and navigation

- [ ] From Fedora TV Top Picks, open at least 50 titles in one xFlowLab session. Alternate
  movies and series, repeat the same selection, and rapidly switch while metadata is loading.
  Confirm the final selection wins and Back returns to the original browsing page. Repeat
  with xFlowLab in the background. Check that KDE brings it forward from a real Top Picks click.
- [ ] Interrupt an addon lookup, then open a different title. Confirm the new selection opens
  after the in-flight request exits. Restore connectivity and verify Retry works in the same
  session. Check the Trakt, addon and profile settings after upgrading the RPM.
- [ ] On Search, check that the keyboard is hidden on entry, OK opens the configured Plasma
  Keyboard or the QWERTY fallback, and Search closes the keyboard and leaves focus on the
  Search button. Test typing, paste, filters, result rows and the two-stage Back sequence.
- [ ] From Fedora TV or Plasma, open an IMDb movie link with xFlowLab closed. With the
  app still open from Search or Library, open a TMDB series link and use Back to restore the
  prior page and remote focus. Confirm the usual PIN prompt on cold launch, restricted-title
  handling, and Retry on a missing title. Verify IMDb links with Cinemeta and no TMDB key.
- [ ] Rebrand (1.62.0): with xCinemaLab 1.61.0 installed and used, install the new RPM with the
  old `xcinemalab.noarch.rpm` link. Confirm `xcinemalab` is replaced, Plasma lists **xFlowLab**
  with the new icon (also on the fedoratv Home), and profiles, addons, progress and Trakt
  sign-in survive. `~/.local/share/xflowlab` exists and `~/.local/share/xcinemalab` is gone.
- [ ] Check a fresh install and an upgrade from the previous RPM. Launch from Plasma's app list.
  Confirm the About version and existing profiles, addons, settings and progress.
- [ ] Try a USB or Bluetooth remote and HDMI-CEC if available. Verify short and held OK,
  D-pad repeat, Back from every page and popup, Home's top/exit behavior, and focus returning
  after dismissing a menu or stream picker. Try 1080p and the TV's native scaling.
- [ ] Switch Nuvio/Cinema themes, OLED black, reduce motion and the focus gradient. Check
  Settings panes, cards, details and overlays at TV viewing distance. Wake Ambient with a
  single button and check that focus returns to the same item.
- [ ] Open Settings on a fresh profile, retry a failed Home rows load, reorder a row, leave
  and return. Restart and verify the saved order and switch values. Exercise a second
  profile with a different theme, avatar, PIN, restrictions, settings and play history.
- [ ] Cancel PIN verification and phone setup, including during a profile switch. Repeat
  phone setup on the same trusted Wi-Fi and confirm a single accepted submission on the TV.
  Verify diagnostics redact values and backup/restore works with a disposable database.

### Catalogs, profiles and integrations

- [ ] With Cinemeta alone, browse rows, Details, seasons and episodes. Verify the empty
  stream state. Install a known-working Stremio stream addon, disable and reorder it, and
  check navigation, catalog pagination, stream matching and load/retry with the network down.
- [ ] Exercise Search history and clearing, all local filters, Discover provider genre/sort,
  Load more and exit/re-entry focus. Confirm saved filters and the distinction between
  provider filters and filters applied to fetched results.
- [ ] Save a title, mark it watched, add it to Favorites and a named collection, change sort,
  then reopen Library and verify the same title is focused when the order changes. Rename
  and delete a collection and verify the underlying Library entries and progress.
- [ ] In a restricted profile, verify unrated and blocked titles stay unavailable through
  rows, search, Details and playback. Try all avatar options and confirm custom art
  persists after restart and remains associated with the correct profile.
- [ ] When credentials are available, check MDBList ratings against the source, artwork
  provider ordering and language, and fallback with the keys removed. Check Trakt custom
  rows including a large list, Trakt and Simkl sign-in, watchlist/history/resume, an offline
  change followed by retry, duplicate suppression and sign-out.
- [ ] Play local files with Kodi-style metadata from a mounted SMB or NFS directory.
  Disconnect and reconnect the mount and exercise recovery. Verify local subtitles and seek.

### Playback, HDMI and endurance

- [ ] Verify manual and automatic stream selection, a broken-stream fallback, seeking,
  resume after Back, in-player switching, intro and credits skipping, episode autoplay,
  timeout prompts and final focus when leaving the player.
- [ ] Check embedded, downloaded and local subtitles, secondary audio, language priority
  and subtitle style. Check hardware Auto and Off on H.264/HEVC content, recovery with
  software decoding, and dropped-frame counters after extended playback.
- [ ] Test 23.976, 24, 25 and 30 fps sources with refresh matching on Wayland and X11 where
  available. Observe the TV mode while playing and check restoration after stop, error,
  stream changes and application exit. Check that the display stays awake during video.
- [ ] Confirm TV-speaker stereo downmix, multichannel PCM, audio-device switching, and
  passthrough for Dolby Digital, Dolby Digital Plus, TrueHD, DTS and DTS-HD where equipment
  supports them. Record the receiver's own format readout. Check HDR-to-SDR playback and
  skin tones on an SDR display. Player diagnostics report source and renderer information.
- [ ] Time a cold launch, scroll artwork rapidly, switch profiles repeatedly, and run a
  long playback session. Note CPU, RSS, GPU video-decode activity, cache size and frame drops.
  Check exit leaves the previous display mode and no lingering process.

### Personal music and media transitions

- [ ] On a clean profile with no optional keys or server, verify Stremio search and play.
  Enable Music in Appearance, then connect and test Navidrome. Check a standard Subsonic
  server and an OpenSubsonic key when available. For Cloudflare Tunnel, verify that the
  configured proxy subpath offers the native REST API over HTTPS.
- [ ] Browse recent, frequently played and random albums, artist and album details,
  genres, favorites and playlists. Search, page through results, use held OK, and return
  from nested pages to the original card.
- [ ] Play MP3, AAC, FLAC, ALAC, Vorbis and Opus where available. Check the original format
  and an optional bitrate cap. Seek a stream that supports Range, interrupt and recover,
  and check real gapless behavior on consecutive tracks. Record codec, device and server.
- [ ] Play music while browsing other sections. Use media keys and the remote to open
  Now Playing, seek, change volume, use lyrics and test OLED ambient. Back returns to
  browsing while audio continues. Stop explicitly, then try video and trailer transitions.
- [ ] Edit queue order and ownership permissions, create and delete a playlist, star and
  unstar a song, album and artist, and verify a completed listen is recorded once. Switch
  profiles during playback and inspect permissions, cover caching and preserved queue.
- [ ] Compare cold startup, memory and idle CPU before and after a long music-to-video
  session. For repeated profile switches, inspect network requests and cache size, and
  confirm diagnostics omit credentials and salts even in debug mode.

## Historical regression checks

# xFlowLab 1.10.0 Settings, Addons and motion

- [ ] Settings: categories on the left in rounded items with icons and ›, grouped by lines.
  Moving Up/Down changes the right pane; Right/OK enters it; Left/Back returns. Toggle OLED
  black, Reduce motion, Next-episode autoplay and Hardware decoding in place; the switch flips
  and focus stays on the row.
- [ ] Theme cycles with OK; Custom accent, languages open an on-screen keyboard; Manage profiles,
  Home rows, Style and preview, Manage addons and Trakt open their pages and Back returns to the
  same row.
- [ ] Addons: count, Refresh, Delete all, Add Addon; each addon has a dot, name and link with
  Edit / Disable / Delete / Up / Down. Up/Down keep focus on the button you pressed.
- [ ] Motion: rows glide when moving between posters and rows, pages fade in, the hero text fades
  with the backdrop, the menu slides open. With Reduce motion everything is instant.
- [ ] The whole app uses the same near-black look (if it looks blue, Appearance → Theme is on
  Cobalt; press OK until it says Cinema).

# xFlowLab 1.8.0 Nuvio-style redesign

- [ ] Home on the TV: backdrop fills the top-right and fades to black on the left and bottom with
  no visible edge; logo/title, "Movie · Genre · 2h 22m · Year", IMDb badge and synopsis sit in the
  upper-left; rows start around the middle of the screen with the next row peeking in.
- [ ] Moving along a row changes the backdrop (crossfade), logo and text without flicker; fast
  scrolling never shows an old backdrop after a newer one.
- [ ] Rail: 4 centred icons (Home, Search, Library, Settings). Left from the first card opens it
  with labels over a fade without moving the rows; Right goes back to the same card.
- [ ] Up/Down between rows: the focused row moves to the top with its heading visible, and each
  row returns to the card you last had in it. The coral ring and zoom are never cut off.
- [ ] Continue Watching shows wide cards with a thin progress line and the title underneath.
  The "See All" card at the end of a catalog row opens that catalog in Discover.
- [ ] Appearance → OLED black makes the page pure black. Check Settings, Details, Streams and the
  player still look right, and that playback is edge to edge.
- [ ] If the TV runs at 4K with 100 % scaling, or 720p, sizes still match the 1080p look.

# xFlowLab 1.6.0 UI pass (do this once, end to end, with the remote only)

- [ ] Fresh profile with only Cinemeta: Home, Discover, Search, Library, Settings all load
  without errors; Streams says "No streams found." Add your stream addon and repeat.
- [ ] Every page: focus is visible on arrival, Back returns focus to where you came from,
  focus never disappears. The menu rail never shows on Details, Streams or the player.
- [ ] A build without Trakt keys: Settings → Trakt says it isn't configured; nothing else breaks.
- [ ] At the end of an episode with the HUD open, the next-episode prompt takes focus.
- [ ] Long rows and the Discover grid scroll smoothly on the i3 mini PC.

# xFlowLab 1.5.0 settings hub and subtitles

- [ ] Settings shows categories on the left and a description panel on the right that changes
  (crossfade) as you move. With Reduce motion on, it switches without the fade.
- [ ] Settings → Subtitles: step through size, position, bold, colors, background opacity and
  outline; the preview line updates immediately. Play a video and confirm the subtitles match.
  Turn "Styled subtitles (ASS)" off on an anime release and confirm your style replaces the
  release's fonts/colors.
- [ ] Settings → Player → Hardware decoding Off, play a 4K HEVC file, and compare CPU use and
  smoothness with Auto.

# xFlowLab 1.4.0 player HUD

- [ ] Start a stream. Press OK: playback pauses and the HUD appears (title, episode, seek bar,
  times, actions). OK on the seek bar resumes; the HUD hides after 4 s of no keys.
- [ ] With the HUD hidden, Left/Right seek 10 s; hold one to speed up to 30 s and 60 s steps.
  Up/Down jump 60 s.
- [ ] HUD → Audio / Subtitles switch tracks; Aspect cycles Auto, 16:9, 4:3, 2.35:1 and Fill.
- [ ] Series: HUD → Episodes lists every episode with the current one marked; choosing another
  opens its streams with the same addon preselected. HUD → Streams returns to the stream list;
  picking another stream resumes at the same position.
- [ ] A file with chapter markers (anime with OP/ED, Blu-ray rips with "Intro"/"Credits") shows
  Skip intro / Skip credits during that chapter; OK on it jumps past.
- [ ] Back closes an open menu, then the HUD, then stops playback.

# xFlowLab 1.3.0 details and stream picker

- [ ] Open a movie: the backdrop banner fills the width with the logo/title over a dark fade.
  Play, Add to Library and Mark watched are reachable with the D-pad; Mark watched shows
  "Watched" and the item leaves Continue Watching (and appears in Trakt history if signed in).
- [ ] Open a series: episodes show air dates, watched marks and progress bars.
- [ ] Streams: the left panel shows artwork and info; the right shows chips "All (n)" plus one per
  addon. Up from the first card reaches the chips; Left/Right moves between chips. Pick an addon
  chip, leave, open another title: the same chip is selected once that addon answers.
- [ ] Stream cards show badges (4K / 1080p, HDR / Dolby Vision, Atmos / 5.1, HEVC, size, Cached)
  and are ordered by addon then resolution. Torrent-only entries are greyed out.

# xFlowLab 1.2.0 hero, Discover and Home rows

- [ ] On the TV (1080p), Home shows a hero above the rows. Move along a row: the hero follows the
  focused poster after a short pause (logo or title, year · runtime · genres · rating, synopsis).
  Moving quickly must stay smooth. OK opens Details; holding OK opens the quick-action menu.
- [ ] With Appearance → Dynamic background on, the page background takes on a dark tint of the
  focused poster's artwork; turning it off restores the theme background. Text stays readable.
- [ ] Discover: pick All / Movies / Series, switch catalogs and genres with the D-pad, open a title,
  press Back to return to the same poster. "Load more" appends the next page. Turn off
  Appearance → Show Discover in menu and confirm the rail item disappears.
- [ ] Settings → Home rows: hide a row, move another up and down, go back to Home and confirm the
  new order. Switch profiles and confirm each profile keeps its own layout.

# xFlowLab 1.1.0 design system and side rail

- [ ] Confirm Cobalt on a fresh profile. In Settings → Appearance, select Emerald, Sunset, and
  Mono. Check text readability on the TV and the ring, tinted fill, and subtle scale on focused
  buttons and posters. Enable Reduce motion and verify the ring and tint remain without scaling.
- [ ] Enter a custom six-digit accent with the D-pad keyboard. Check invalid input, confirm the
  rail and selected controls use the accent, and reset it to the theme color. Restart and switch
  profiles to verify independent theme, accent, and motion settings.
- [ ] Check the 72 px icon rail on Home, Discover, Search, Library, Addons, and Settings. From the
  first content column, press Left to reveal the 260 px icon-and-label rail. Navigate all six
  destinations, verify the active item uses the accent, and press Right to restore content focus
  and collapse the rail.
- [ ] Open Details, Streams, playback, and nested Settings pages and verify the rail is hidden.
  Press Back from a dialog, playback, and Details to check focus restoration. Back on any other
  root page returns Home.
- [ ] Scroll Home down and press Back to return to the top without the exit prompt. Repeat by
  selecting Home on the rail. At the top, check that Back prompts and a second press within two
  seconds exits. Verify About and the RPM both report 1.1.0.

# xFlowLab 1.0.0 verification

Record the RPM version and build commit, Fedora and Plasma versions, session type, TV resolution and scaling, remote models, and stream fixtures with each run. Mark each check pass, fail, or skipped with a reason. Use a disposable profile and a Trakt test account for watch history and restore checks.

## Clean Fedora container

From the repo root, build and test in separate containers. Use a checkout with an empty `dist/` so the glob selects one versioned binary RPM.

```bash
docker run --rm -v "$PWD:/src" -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
  fedora:latest bash /src/packaging/build-rpm.sh

rpm=(dist/xflowlab-1.0.0-*.noarch.rpm)
docker run --rm -v "$PWD:/src:ro" fedora:latest \
  bash /src/packaging/test-rpm.sh "/src/${rpm[0]}"
```

- [ ] RPM build runs the pytest suite under Xvfb. The spec and Python version both report 1.0.0.
- [ ] DNF installs the noarch RPM into a fresh Fedora container. RPM verification passes before and after launch.
- [ ] GIO discovers the desktop entry and GTK resolves its installed icon. Launching from the desktop entry maps an xFlowLab window, creates the Default profile and log, and exits on double Back.
- [ ] DNF removes xFlowLab and all RPM paths, including the whole application directory. The user database and log remain.

## Fedora KDE and Plasma Bigscreen

### Package and remote

- [ ] Install with DNF alongside xStreamLab. Check each app has its own launcher, icon, and data directory. Launch xFlowLab from Plasma Bigscreen and from the terminal. A second launch activates the existing window.
- [ ] Verify fullscreen, readable type from the couch, visible focus, 2:3 posters, and the 5% safe area at 720p, 1080p, and the target TV's resolution and scaling. Check the URL keyboard and playback controls fit.
- [ ] On Fedora Plasma Bigscreen Wayland, select Plasma Keyboard in KDE's Virtual Keyboard
  settings. In Install addon, press OK on the entry with the TV remote. Check native keyboard
  navigation, committed text including punctuation, dismissal with Back, and a second Back
  restoring focus to the opening button. Repeat with Search, an API key, a profile name, and
  Subsonic username and password. Check Ctrl+V, Paste and physical keyboard entry.
- [ ] Repeat with the system keyboard disabled. At 720p, 1080p and 4K (including display
  scaling), check the centered dialog, full QWERTY layout and visible Install/Cancel buttons.
  Exercise Shift, Symbols, Space, Backspace, Clear, Paste and Done. Check masked credentials
  and that typing stays in the field without activating playback or exit shortcuts.
- [ ] Open a Fedora TV title link while a text dialog is open. Check Details opens after
  dismissal, under the same profile and with parental rules applied.
- [ ] With keyboard, USB/Bluetooth remote, and HDMI-CEC where available, reach every sidebar section, row, action, and dialog using arrows, OK, and Back. Check short and held OK, key repeat, and XF86Back. Confirm Backspace edits text in an entry.
- [ ] Hold OK on a poster, press Back, and check focus returns to the poster. Open Details and return to the same row and poster. On Home, press Back, wait past two seconds, and check that the next Back prompts again. Press twice within two seconds to exit.
- [ ] In Settings → About, check 1.0.0, the RPM build commit and log path. Start with `--debug` and check key and CEC diagnostics in the log.

### Profiles and storage

- [ ] Start with fresh XDG directories and check the Default profile opens Home. Add and rename profiles with the D-pad keyboard. Cancel an edit with Back.
- [ ] Restart with at least five profiles. Move between avatar rows, choose a profile, and verify the correct profile opens. Switch profiles in Settings and check the Active label. Delete the active profile and check a remaining profile becomes active. Verify the final profile has no Delete action.
- [ ] Verify addon order, library, progress, player settings, and Trakt account are isolated per profile. Change profiles while a request is pending and confirm its result stays with the initiating profile.
- [ ] Back up in Settings, edit profiles and library, restore after confirmation, and check the original records reappear. Retry with a missing or invalid backup and confirm the live data still opens.
- [ ] Upgrade from an older RPM with profiles, addons, library, and progress. Check those records persist. Remove the 1.0.0 RPM, verify its menu entry and icon disappear, and reinstall to confirm the same user data opens.

### Addons, catalogs, Search, and Library

- [ ] Verify Cinemeta is enabled by default and exposes its version and types when loaded. Install an HTTP(S) or Stremio manifest URL with the D-pad keyboard, then try Paste and a physical keyboard. Try an invalid URL and an unavailable server and use Retry.
- [ ] Reorder, disable, enable, and remove addons. Restart and check the order and states persist. Press Back during an addon request and verify browsing remains responsive.
- [ ] Browse multiple addons. Catalog rows follow addon and catalog order. Catalogs with required extras stay out of Home. Scroll down to reveal lazy rows and across a long row to verify focus keeps each poster in view.
- [ ] Use a slow addon and a fast addon together. Check loading placeholders, empty messages, and focusable Retry in Home, Search, Details, Streams, Addons, and configured Trakt Settings. Make content available and retry an empty catalog to check that the cached result is bypassed.
- [ ] Confirm cached artwork survives restart and missing images show a title. Clear the image cache in Settings and confirm new artwork is cached again. On the target i3, try holding Left and Right with a cold cache and a slow addon. Focus scrolling and Back should remain responsive.
- [ ] On Search, enter letters, digits and a space with the D-pad. Verify Delete and Clear. Type with a physical keyboard and change queries quickly. Check Movies and Series results follow the latest query and Back from Details restores its poster.
- [ ] Add a movie and a series to Library from Details and a poster menu. Verify All, Movies, Series and both sort modes. Remove a saved item and check the page reflects the change.
- [ ] Check movie metadata and series artwork, season switching, episode order, thumbnails, watched indicators, and Resume selecting the in-progress episode. Mark a movie and an in-progress episode watched from a poster menu.

A development-machine run exercised 998 remote moves across 500 mocked cards with a browse
worker pending. The 99th-percentile focus handler time was 0.055 ms and the longest gap in a
1 ms GLib timer was 2.299 ms. Measure rendered scrolling and input on the target HTPC using
the checks above.

### Stream picker and embedded playback

- [ ] Open movie and episode streams with several matching addons and an addon with a mismatched type or ID prefix. Check fast groups appear while the slow addon is pending and groups settle in installed order with addon names. Check torrent-only and external entries are disabled, and test Retry after errors and empty results.
- [ ] Play an HTTP stream that requires addon headers, a YouTube stream with yt-dlp, and a broken stream. Check resume position, embedded video and sound, and return to the picker with an error after the broken stream.
- [ ] Set audio/subtitle language, subtitle size, and next-episode autoplay in Settings. Restart, check persistence for the profile, and play a stream with multiple tracks to verify selection and sizing.
- [ ] Use OK to pause and resume, Left/Right to seek 10 seconds, and Up/Down to seek 60 seconds. Hold OK to select audio/subtitles. Check Back closes that menu first, then stops playback and returns focus to the stream.
- [ ] Check progress is saved during playback every five seconds and on stop. Check the watched threshold at 90%, Continue Watching sorted by recency, and completed or zero-position items absent from that row.
- [ ] Finish an episode. Check the 10-second next-episode countdown, immediate Next episode, Stay here, auto-selection from the same addon, the picker fallback, and the disabled-autoplay setting.

### Trakt

- [ ] With no Trakt credentials, check that Tracking offers application credential entry.
- [ ] In a configured build, start device sign-in with the remote. Verify the shown code and link, scan the QR code, approve on a phone, and check the username. Test canceling with Back, expiry and Retry.
- [ ] Start with a test account containing paused titles, watched titles and episodes, and watchlist items. Verify Continue Watching, Details indicators, and Trakt Watchlist. Change data from a second device and verify it appears on the next 15-minute sync. Test token refresh and a network failure.
- [ ] Play, pause, resume, and stop a movie and episode. Check the account's progress and watch history. Mark a title watched from the poster menu and check the history update.
- [ ] Verify a newer timestamp wins when local and remote progress differ. Switch between profiles with different accounts. Sign out and verify the synced progress and watchlist disappear while local progress remains.

### 1.11.0 — Nuvio Settings panel, gradient focus, dialogs

- [ ] Settings opens as a rounded charcoal panel on black, no sidebar. Categories: Profiles | Content & Discovery, Appearance | Playback, Tracking | Advanced, About. Check up/down arrows appear on a column only when it can scroll.
- [ ] Focus shows the green → cyan → blue → purple outline following the rounded shape on categories, rows, posters, dialog buttons and keyboard keys; nothing moves when focus changes. The open category keeps a dimmer outline while you're in its pane.
- [ ] Right enters a category at the row you used last; Left/Back return to the category; Back from a category goes Home.
- [ ] Content & Discovery lists installed addons; OK on one opens Addons with it selected; "Install addon" opens the URL dialog straight away.
- [ ] Clear image cache, Restore, Delete all addons, deleting a profile: centred dialog over a dimmed screen, Cancel focused first, Left/Right between the buttons, Back cancels.
- [ ] Poster long-press menu, Home row menu, profile menu, audio/subtitle menus in the player: centred dialogs with the item name as the heading.
- [ ] Appearance → Gradient focus outline off uses the theme/accent color instead. Theme cycles Nuvio → Cinema → Cobalt → Emerald → Sunset → Mono.
- [ ] Profiles, Home rows, Subtitle style, Trakt and Addons pages use the same floating panel.
- [ ] Check 720p, 1080p and 4K (100 % and 200 % scaling): panel margins, text and outlines are not clipped.

### 1.12.0 — Smart Playback (Milestone 1)

- [ ] Settings → Playback → Smart playback: every row changes in place and survives a restart; the keyword/group rows open the keyboard dialog.
- [ ] Manual (default): the picker works as before and one card carries a "Best match" badge that follows your preferences.
- [ ] Automatic: open a title with several addons. The picker shows "Smart Playback is choosing…", then plays the best match once all addons answered or after "Wait for addons".
- [ ] Press any button while it's choosing: it stops and you pick yourself. Retry also turns it off.
- [ ] Set Preferred resolution 1080p: a 1080p stream wins over 4K; with no 1080p, 720p wins over 4K.
- [ ] Exclude a release group or keyword you can see in the list: those streams are never chosen. Set Maximum size 8 GB: larger streams are skipped; streams without a size are not.
- [ ] Break a stream (e.g. an expired debrid link): Automatic tries the next one with a toast, up to "Automatic attempts", then says "Choose one below". It never loops.
- [ ] Play episode 1 of a series, then open episode 2: the same addon and release group are preferred ("Remember last source").
- [ ] Switch source mid-episode (HUD → Streams): the new stream resumes at the saved position.

### 1.13.0 — Playback experience (Milestone 2)

- [ ] Slow network (throttle the router or a far debrid server): a "Buffering… N %" note shows and clears by itself; it never shows the stream as failed.
- [ ] Pull the network cable for ~10 s mid-movie and plug it back: "Connection lost. Reconnecting (1/3)…", playback resumes near the same spot. With Reconnect attempts Off, it goes back to the picker.
- [ ] While a video plays the TV never dims, locks or sleeps (leave it longer than the KDE screen-off timeout); after Back, the normal timeout works again.
- [ ] HUD → Options: Speed cycles 0.5×–2×; Audio sync and Subtitle sync move in 100 ms steps; Reset. For a series, the next episode starts with the same speed and sync.
- [ ] Settings → Playback → Player behaviour: Seek step 5/10/15/30 s (hold Left/Right to speed up), Resume = Start over always starts at 0, Watched at 85 % marks watched earlier, countdown length, Are you still watching after N auto-played episodes (OK = Keep watching, Stop), Keep the screen awake off.

### 1.14.0 — Intro / recap / credits skipping (Milestone 3)

- [ ] A popular IMDb series (e.g. Breaking Bad S01E01): a "Skip intro" button appears during the intro even without chapters (IntroDB). OK skips to its end. Same for "Skip credits" near the end.
- [ ] Settings → Playback → Intro, recap and credits: Automatic skips by itself with a "Skipped intro" note (only once per segment, so seeking back into it lets you watch it). Off hides everything.
- [ ] HUD → Options → "Skip intros in this series" overrides the default for that series only, and is remembered for its next episodes.
- [ ] Online timestamps off: only chapter markers (as before). No network: nothing breaks, chapter markers still work.
- [ ] An anime from an addon with `mal:` ids: openings/endings from AniSkip. Kitsu-id anime: chapters only (no id mapping by design).

### 1.15.0 — External subtitles (Milestone 4)

- [ ] Install the OpenSubtitles v3 addon. Play something whose file has no subtitles in your Subtitle languages: the best online subtitle loads by itself ("Subtitles: English · OpenSubtitles v3").
- [ ] HUD → Subtitles: embedded tracks, then "Online and local subtitles" (language · source · SDH/Forced), then "Second subtitle". Pick an online one: it loads; a broken one says "Couldn't load subtitles from …" and playback continues.
- [ ] Copy `Movie.en.srt` into ~/Subtitles or Downloads: it appears in the list as a Local file and plays with your subtitle style.
- [ ] Settings → Playback → Subtitles: Second subtitle language shows two lines when the video has both; Hearing-impaired Prefer/Avoid changes which online file is picked; Forced subtitles only shows just signs when the audio is in your language.
- [ ] Series: pick Spanish (or Off) in episode 1; episode 2 starts with Spanish (or none).
- [ ] Audio/subtitle sync (HUD → Options) works with external subtitles too.

### 1.16.0 — Addon management (Milestone 13)

- [ ] Addons page: links show only the host (`torrentio.strem.fun/…/manifest.json`) — no API keys or debrid tokens on screen.
- [ ] Addons → Check: each addon shows "Working · 230 ms" or the exact problem (timeout, HTTP 401, unreachable); "N of M addons working" at the top.
- [ ] Install the same addon a second time (e.g. Torrentio with different options): "Torrentio is already installed. Use Edit…" and nothing is added.
- [ ] A configurable addon (Torrentio, Comet, MediaFusion) has a Configure button: a QR code opens its settings page on your phone.
- [ ] Settings → Content & Discovery → Addon timeout 5–30 s: a slow addon gives up after that time and the others still show.
- [ ] Restart the app and open a title you opened before with the network off: details still load (metadata cache). Settings → Advanced → Clear metadata cache empties it.

### 1.17.0 — Diagnostics (Milestone 11)

- [ ] HUD → Options → Show playback info: resolution, codec, fps vs display refresh, bitrate, HDR (source), hardware decoder (e.g. vaapi-copy), dropped frames, audio codec/channels/output, buffer, speed, position and the addon. Values update every second; anything mpv doesn't report says Unknown.
- [ ] Settings → Advanced → Diagnostics: operating system, version + build, GTK/libadwaita, libmpv, Wayland (KDE), VA-API driver and decodable profiles (install `libva-utils` for vainfo), database/artwork/metadata sizes, addon count.
- [ ] Export diagnostics: ~/xflowlab-diagnostics.txt exists; open it and check there are no addon links (only `<host>`), no tokens, keys or passwords.

### 1.18.0 — Home theater (Milestone 10) — needs the real TV/receiver

- [ ] Settings → Playback → Display → Match refresh rate on: a 23.976 fps film switches the TV to 23.976/24 Hz ("Display: 23.98 Hz"), a 25 fps show to 50 Hz; after Back the desktop mode comes back. A rate the TV doesn't offer keeps the current mode with a note. (Row only shows when kscreen-doctor or xrandr is available.)
- [ ] Hardware decoding: Auto / VA-API / Off. Playback info (HUD → Options) shows `vaapi-copy` for VA-API and Software for Off.
- [ ] Video: Scaling Fast/Balanced/Sharp (watch dropped frames on the i3), Deinterlacing, HDR tone mapping on an HDR file (picture brightness changes), Zoom 5–15 %.
- [ ] Audio: Audio output lists your HDMI/receiver devices; Channels Stereo downmixes 5.1; Passthrough Dolby Digital / DTS sends the bitstream (the receiver's display shows DD/DTS) — only tick formats your receiver decodes; Volume normalization; Volume boost 120/150 %; Audio sync ±.
- [ ] On a stream too heavy for the PC: one note suggests VA-API / Fast scaling / a lower resolution.
- [ ] Settings → Advanced → Diagnostics → Refresh rates lists the rates of the current resolution (and HDR state if KDE reports it).

### 1.19.0 — Updates, security, reliability (Milestone 16)

- [ ] Settings → About → Check for updates: "Up to date" or "X available" with "What's new in X" (release notes) and "How to update" (the dnf command). Nothing is downloaded or installed by the app.
- [ ] With Check automatically on, a notice appears once a day after a new release is tagged.
- [ ] `ls -l ~/.local/share/xflowlab/` shows -rw------- for the database and backups; after a Restore, `xflowlab-before-restore.sqlite3` holds the replaced data.
- [ ] Install an addon with a key in its link, play something, then open ~/.local/state/xflowlab/xflowlab.log: only `<host>` appears, never the full link or token.
- [ ] About → Open-source components lists the licenses.

### 1.20.0 — Home, Library, Discover (Milestone 6, part 1)

- [ ] Library: filters All / Movies / Series / Unwatched / In progress / Watched; Sort cycles Recently added / Title / Last watched / Year / Rating; series cards show "3 of 10 episodes". Leave and come back (or restart): the same filter and sort.
- [ ] Details of a series → Watched…: Mark this season watched/unwatched, or the whole series. Episode marks update; watched marks go to Trakt (unwatched only changes it here — says so).
- [ ] Long-press a Continue Watching card → Remove from Continue Watching: it disappears and stays gone after a Trakt sync.
- [ ] Settings → Home rows → Recently Watched → Show row: a row of titles you finished most recently.
- [ ] Discover: pick a catalog and genre, go Home and back (or restart): the same catalog and genre. "See All" from Home still opens the chosen catalog.

### 1.21.0 — Tracking (Milestone 7)

- [ ] Settings → Tracking (signed in): Sync now → toast, then "Last synced 2026-…"; a failure shows "Failed: <reason>" (e.g. sign-in expired).
- [ ] Unplug the network, mark a movie watched and a season unwatched: "…will be sent to Trakt later"; "Waiting to send" shows the count. Plug back in and Sync now: the count drops to 0 and Trakt's history matches (season removed).
- [ ] Mark the same episode watched then unwatched while offline: only the unwatched change is sent.

### 1.22.0 — Ambient mode (Milestone 15)

- [ ] Settings → Appearance → Ambient mode: Artwork. Leave the remote for the chosen time (try 2 min) on Home: backdrops crossfade every 20 s, dimmed, with a clock. Any button wakes it and focus is exactly where it was (that press does nothing else).
- [ ] Black: a black screen whose clock moves every minute. Clock off: fully black.
- [ ] Never starts during playback or while a dialog is open. CPU use stays low (top shows near idle).

### 1.23.0 — Profiles and parental controls (Milestone 9)

- [ ] Settings → Profiles → This profile → PIN: set 4–8 digits on the remote keypad. Switching to that profile asks for it; a wrong PIN changes nothing.
- [ ] Protect Settings: opening Settings (or Addons) asks for the PIN once per profile session.
- [ ] Age limit "Kids (up to 7)": titles the addons rate PG-13/R/TV-14/TV-MA disappear from rows, Search and Discover; a direct Details page says it's above the limit and Play is disabled. "Titles without a rating: Block" also hides unrated titles (most Cinemeta catalog items have no rating — expect fewer titles).
- [ ] Changing the PIN, the limit or the unrated rule asks for the current PIN.
- [ ] At startup → Open last profile: with several profiles the app opens the last one (asking its PIN if set).
- [ ] `sqlite3 ~/.local/share/xflowlab/xflowlab.sqlite3 "select value from settings where key='profile_lock'"` shows only a scrypt hash, never the PIN.

### 1.24.0 — Set up from phone (Milestone 8)

- [ ] Settings → Content & Discovery → Set up from phone: a QR code and the address. Scan with a phone on the same Wi-Fi: a dark form opens (installed addons listed by name only, never links).
- [ ] Paste two addon links, set languages, Send: the TV asks "Apply changes from your phone?" listing hosts only; Cancel changes nothing; Apply installs and sets them.
- [ ] Scanning the QR a second time, or after 10 minutes, or after closing the dialog: "expired or already used". A phone on mobile data (not your network) can't open it.
- [ ] With the PC unplugged from the network: a message says a phone can't reach it.

### 1.46.0 — Security and reliability

- Automated checks cover single-use QR redemption and form submission, browser authority checks,
  subtitle cache provenance and permissions, refusal of HTTPS resource downgrades, and sanitized
  private diagnostic exports.
- [ ] Scan from an actual phone on the same trusted Wi-Fi, send a change, dismiss on the TV and
  check that settings stay the same. Open a fresh session, send and confirm.
- [ ] Close or change profiles with a setup session open. Check that a pending submission cannot
  apply to the new profile. Back out of a PIN prompt during verification.
- [ ] Check an HTTPS addon that redirects to an HTTPS CDN and an explicitly configured LAN
  HTTP addon. Play an addon subtitle and a file from the local subtitle picker.
- [ ] Export diagnostics and verify permissions and credential redaction. Restore a disposable
  profile backup and verify that an invalid SQLite file is rejected.

### 1.45.0 — Startup and artwork performance

- [ ] With several profiles and a warm artwork cache, record launcher-to-first-focus time
  across three restarts. Compare with the previous version on the same HTPC.
- [ ] Move quickly through poster rows, then switch profiles. Check prompt focus, stable
  image quality, and absence of late artwork or ratings from the previous profile.
- [ ] Browse and play for two hours, then return Home. Compare idle CPU and RSS with the
  same profile at startup. Clear artwork cache while image requests are running and retry.
- [ ] Open Settings for the first time after switching profiles. Loading is visible,
  and the pane contains only the active profile's settings.

A local synthetic disk-cache benchmark seeded 1,000 entries and wrote another 100 small
entries. Across three runs the median write time was 300 ms before and 8 ms after.
This benchmark measured local cache bookkeeping, without HTTP, image decode, GTK startup
or HTPC hardware. The test also verifies a single download for concurrent size requests.

### 1.44.0 — Home theater verification

- [ ] On KDE Wayland with an HDMI television and a second monitor, play a 23.976 fps file
  on the TV. Confirm the TV changes and the other monitor stays put. Press Back during
  the mode switch and again after a successful switch. Verify the original mode returns.
  Repeat on a real X11 session if available.
- [ ] Play H.264 and HEVC with VA-API selected and compare with Software. Check diagnostics
  when a source exceeds hardware support. Watch dropped/mistimed frames and A/V offset.
- [ ] Verify AC-3, E-AC-3, TrueHD, DTS and DTS-HD separately on the receiver. Compare
  decoded channels and output format. Stereo and normalization should use decoded PCM.
- [ ] Play an HDR10 and HLG source. Check the source and SDR renderer readings, brightness,
  subtitles, and absence of false display capability claims. Check sleep inhibition
  during playback and its release afterward.

**Renderer limitation.** GTK composites xFlowLab's libmpv OpenGL render target. The app
renders SDR sRGB even when the desktop reports HDR support. A future HDR path would need
color-state-aware buffer presentation through GTK/GDK and verification on KDE and the TV.
An audio API bitstream report also does not establish what the HDMI receiver decoded.
Sources for this audit are the [mpv option and property reference](https://mpv.io/manual/stable/),
[libmpv render API](https://github.com/mpv-player/mpv/blob/master/include/mpv/render.h), and
[GDK texture color-state API](https://docs.gtk.org/gdk4/class.GLTextureBuilder.html).

### 1.43.0 — Playback, navigation and Library controller regression

- [ ] Open a movie and a series from Home, Search, Discover and a Library list. Enter Streams
  and Back to Details, then Back to the original focused poster.
- [ ] Play from manual and automatic stream selection, switch streams with resume, change
  subtitle and audio tracks, skip an intro, and allow the next episode to autoplay.
- [ ] Open and dismiss every player dialog with the remote. Confirm Back exits the dialog,
  then the HUD, then playback, preserving the original navigation flow.
- [ ] Add and remove titles from Library, long-press posters, and mark watched and unwatched.
  Verify progress and tracking reports continue to update.

### 1.42.0 — Tracking synchronization

- [ ] Sign in to Trakt and Simkl. Check the Watchlist includes each service's titles once.
  Pause a known-duration movie on another device and sync. Check that Resume uses the latest
  timestamp without sending the imported event to the other service.
- [ ] While offline, mark a movie and an episode watched, then mark the episode unwatched.
  Verify Waiting to send, reconnect, wait for the retry delay and sync. The most recent state
  should reach both accounts. Repeating an already-watched manual mark should not add a play.
- [ ] Sign out of each service with pending changes, then connect different accounts.
  Verify the previous account's cache and pending changes do not follow the new account.
  Repeat while switching between two profiles and while a refresh is in progress.

### 1.61.0 — Final automated verification

- The installed RPM smoke runs audio-only libmpv with a generated PCM track and null
  audio output, checking load and EOF. The GTK regression checks Now Playing → Back
  keeps audio active and drops references to the popped page.
- A synthetic two-profile run requested 20 stable covers apiece across 40 switches.
  Unique disk cache keys dropped from 800 to 40. No physical device was measured.

### 1.60.0 — Playlists, favorites and listening history

- Mocked tests verify playlist permissions, stale track index detection, no automatic
  retry of mutating requests, and one completion report across reconnects.
- [ ] With a non-admin server account that can create playlists, make one, rename it,
  add a track twice, remove the second copy, and then delete with confirmation. Check
  each change directly on the server. Verify another user's playlists stay read-only.
- [ ] Star and unstar a track, album and artist. Reopen Favorites and verify the latest
  server state. Test a read-only account and verify permissions are handled.
- [ ] Enable music listening history, play a track through, seek over another, and simulate
  a reconnect mid-track. Confirm one now-playing notification and one completed submission
  for an actual completed listen. Switch profiles and ensure the other account is untouched.

### 1.59.0 — Now Playing and music ambient

- Tests cover timestamp ordering, offset, gaps, and fallback to plain lyrics.
- [ ] Open Now Playing from the bar and Info, seek using the remote and verify codec,
  bitrate and sample rate when available. Try Next, Previous, Stop and playback Back.
- [ ] Play a track with synchronized lyrics and seek across several lines. Try plain
  lyrics and a song without lyrics. Toggle OLED and check the backdrop is black.
- [ ] Enable the music ambient screen and the general idle mode. Check the album art,
  clock movement and wake behavior while music advances, then try OLED black.
- [ ] Toggle a track's favorite state using an ordinary music account and confirm it
  on the server. Check a server that denies the operation.

### 1.58.0 — Music playback and queue

- Tests cover queue order, repeat boundaries, resume, profile isolation, Range relay and
  the asynchronous audio stop before video begins.
- [ ] Play an album or playlist, then browse Home, Library, Search, Discover and Settings.
  Use the Now Playing control from the rail or Info key, then use Back and confirm audio
  continues. Start a video or trailer and verify music stops first.
- [ ] Play FLAC, MP3, AAC and Opus, test an optional server bitrate limit, and compare transitions
  between tracks of the same format. The libmpv option requests gapless audio; verify it
  on the actual files and device.
- [ ] Queue, reorder, shuffle, repeat, clear, and seek. Disconnect the server during play,
  confirm bounded recovery, then restart and resume the saved queue. Switch profiles.

### 1.57.0 — Music browsing

- Mocked tests cover Search and album pagination, playlist parsing, and opaque cover URLs
  changing across profiles. GTK navigation exercises opening and backing out of setup.
- [ ] Enable Music in Appearance with a fresh profile, open it using D-pad and confirm the
  connection choices. Connect and browse all home rows, artist, album, genre and playlist
  pages. Search, load another page, open a nested album, and check Back focus.
- [ ] Verify unsupported rows remain empty or report a retryable error. Disable Music in
  Appearance and try another profile. Confirm restricted profiles never expose the library.

### 1.56.0 — Music server connection

- Mocked tests verify fresh salted tokens, OpenSubsonic API keys and capability discovery,
  custom ports and proxy paths, bounded retries, TLS failure, and profile isolation.
- [ ] In Settings → Content & Discovery → Music server, test and connect using a user
  account on Navidrome. Repeat behind a reverse proxy with a subpath and with an API key
  on a server that advertises that extension.
- [ ] Try a wrong password, invalid certificate, API redirects and a temporarily unavailable
  server. Disconnect, restart and confirm the credential-free state. Try phone setup and
  the explicit warning for an HTTP music server.
- [ ] With debug enabled, inspect the log and diagnostic export for authentication parameters.

### 1.55.0 — Local paths and private diagnostics

- Automated tests verify regular files inside media roots, rejection of out-of-root symlinks
  and special files, private log permissions, quoted credential redaction and unsafe log paths.
- [ ] Add an SMB or NFS folder with a legitimate movie and NFO and artwork sidecars. Check
  media, subtitle seeking and artwork. Check that an unavailable share recovers after remount.
- [ ] Open phone setup from the TV, verify the trusted-LAN warning and confirm that closing
  the dialog ends the session. Enter credentials on the remote when local HTTPS is unavailable.
- [ ] Export diagnostics in normal and debug modes and confirm no API values are present.

### 1.54.0 — Display targeting and frame pacing

- Automated checks cover delayed frame-rate properties, a missing connector when multiple
  displays are active, and restoration of the exact original mode.
- [ ] Put the app on a secondary HDMI TV. Play a title whose frame rate appears after opening.
  Record the TV's actual mode during playback and after stopping. Switch title or exit while a
  match is pending and verify the original mode returns.
- [ ] Record separate decoder and video-output dropped frames, the active VA-API decoder,
  and the receiver's own format readout. The renderer target is SDR.

### 1.53.0 — Restricted rows and browse-state ordering

- The Home regression checks that restricted rows wait for ratings, filter unsuitable
  titles and ignore an obsolete review.
- [ ] Import watched progress and a watchlist, then apply an age limit with unrated content
  blocked. Check Continue Watching, Up Next, Upcoming, Recently Watched, Library and
  collections, including the first frame during loading. Change the unrated setting and repeat.
- [ ] Change Discover filters and search history quickly, exit, and restart. Check that the
  newest values persist. Refresh Continue Watching while focused on a remaining title.

### 1.52.0 — Trakt and Simkl history and watchlist

- Mocked tests cover immediate history acknowledgements, an older queued edit versus a
  newer server event, account changes during refresh, and isolated Trakt watchlist edits.
- [ ] Connect both services with personal apps. Complete a film and inspect each service's
  history for one entry. Mark it watched again, then mark an episode unwatched and verify
  the changes on both services after syncing.
- [ ] Go offline, edit an episode and later watch it on another device. Reconnect, sync and
  check the latest edit wins. Sign out during a pending retry and check the new account
  stays isolated.
- [ ] Add and remove a Trakt watchlist entry in Details and check the Home row and Trakt.
  Import a Simkl Plan to Watch entry. For progress, confirm the services provide duration
  or a local playback sample is present.

### 1.51.0 — Video interruption and track recovery

- Automated tests exercise an early remote override of Smart Playback, exhausted reconnect
  budgets while stalled, healthy playback refilling the budget, and premature versus final EOF.
- [ ] Interrupt a seekable stream, reconnect, and check the last position, explicit audio
  track, primary or external subtitle, and secondary subtitle. Make two overlapping subtitle
  selections and confirm the older request cannot change the newer selection.
- [ ] Stall a stream until the retry budget is exhausted. Check picker fallback or the
  playback error. Play through a normal end and verify progress and autoplay once.

### 1.50.0 — Optional provider credentials

- Automated tests exercise per-profile Trakt replacement and removal, application ID headers,
  masked phone submission, and the profile picker after deleting the active profile.
- [ ] Open the installed app with a fresh profile and no credentials. Check Cinemeta Home,
  Search, and playback with a configured Stremio stream addon.
- [ ] Enter separate Trakt apps on two profiles using the remote and phone, test each ID,
  complete device authorization, restart, disconnect, remove, and reconnect. Verify the
  other profile keeps its own account and queues.
- [ ] Test TMDB with both documented credential types, Fanart.tv with project-only and with
  personal credentials, and MDBList. Try invalid keys and provider rate limits; confirm that
  addon artwork and ratings still render. Check Simkl PIN sign-in and removal.
- [ ] Rotate a key ending in the same four characters. Check the Settings test uses the new key
  and credentials never appear in the app log, diagnostic export, or installed build metadata.

### 1.49.0 — Settings and shutdown regressions

- Automated coverage checks an unsuccessful initial Settings read, recovery by remote from
  another category, closing an active phone server off GTK, and an empty HTTP 416 response
  followed by a successful read from the same local media source.
- [ ] Start phone setup, close the app with the setup open, and check that the phone page
  stops responding. Repeat after closing its dialog just before app exit.
- [ ] Seek repeatedly near the end of a local video and try another title on a mounted share.

### 1.48.0 — Local media after upgrade

- [ ] Upgrade from 1.47.0 and confirm local folders, addons, settings, collections and watch
  history remain while Jellyfin controls and rows are gone. Restore a disposable 1.47.0
  backup and repeat. Old backup files still contain the data they originally captured.
- [ ] Mount a media folder containing movie.nfo or tvshow.nfo and poster/fanart sidecars.
  Verify title, poster, backdrop, and episode details. Browse past the first 50 local titles.
  Unmount and remount, then retry. Confirm the usual Library and watch states survive.

### 1.40.0 — Profile avatars

- [ ] For an existing profile, open Settings → Profiles → Manage profiles → Avatar….
  Select an illustration, close settings and restart into the profile chooser. Verify the
  profile art and focus, then switch to Initial to recover the same stored profile color.
- [ ] Import a JPEG, PNG and WebP with the remote from Pictures or Downloads. Try Enter file
  path for a mounted directory. Verify center crop and that the image survives moving the
  original and restoring a Settings backup.
- [ ] Try a missing or corrupt picture, and one over 8 MB. The current picture stays in place.
  Attempt to change another profile's avatar when it has a PIN. Check that the PIN is required
  and that settings, watched progress and the other profile's avatar remain isolated.

### 1.39.0 — Discover and Search filters

- [ ] Set the same earliest and latest year for an exact match, then select a range and
  minimum IMDb rating. Try a catalog with missing ratings. Local filters hide those matches
  when the relevant field is required. Clear all restores the original result set.
- [ ] Check that Discover only offers Addon sort for catalogs that declare choices.
  Provider genre pills still work, separately from local genre and rating thresholds.
- [ ] Filter a whole first page out. Load more should remain available if the provider
  supports paging. Select it, open a new poster and verify Back restores focus.
- [ ] In Search, set Movies and a year filter. Confirm a query and open a result. Restart,
  enter its prefix and select the suggestion. Use Clear history and verify isolation.
- [ ] Disconnect before a paged Search request and retry after reconnecting. Previously
  loaded titles stay in place. Type another query while a slow request runs and verify
  older results do not appear.

### 1.38.0 — Collections and Favorites

- [ ] In Library, choose Lists… → New collection. Name it with the remote keyboard.
  Select Manage collection to rename it, then cancel and confirm deletion in separate attempts.
- [ ] Hold OK on a movie and series in Home, Search, Discover and Library. Add each to
  Favorites and a collection, then remove them. Library membership and watched progress
  remain available, and focus returns to the same control or a surviving poster.
- [ ] Set title sort in one collection and a different sort in Favorites. Restart and check
  both. Enable and reorder these rows in Home rows. Use See All and confirm it opens the
  appropriate Library list with its remembered filters.
- [ ] Upgrade or restore a 1.37.0 database. Check that existing saved titles and watched
  progress remain available. Switch profiles and verify collection names and items stay separate.

### 1.37.0 — Artwork providers

- [ ] With keys unset, browse Home and open Details. Cinemeta and other enabled addons
  supply their usual artwork. Set a Fanart.tv project key on TV and verify it is masked.
- [ ] Switch provider priority between Addon, TMDB and Fanart.tv with both keys set.
  Try a movie and a series. Check transparent logos, the Home backdrop, and fallback for
  a missing asset. Try another artwork language and a title that has no image in it.
- [ ] Use Set up from phone to change the Fanart.tv key, artwork priority and language.
  Cancel once and then apply. The TV confirmation shows only the last four key characters.
- [ ] Move quickly between featured posters. A late image must stay with its own title.
  Try Details with an invalid key or disconnected network, then reconnect and use Retry artwork.
- [ ] Check that optional provider changes in one profile do not affect another.

### 1.36.0 — MDBList ratings

- [ ] Enter a user API key in Settings → Content & Discovery → Metadata. The text editor
  masks entry and the setting shows only the last four characters.
- [ ] Open IMDb-linked movies and shows with ratings. Compare each displayed score to MDBList.
  Move between posters quickly and confirm late scores never appear on the next title.
- [ ] Toggle Hero and Details independently, restart and verify both settings persist.
  Disconnect the network and open a cached title and a previously unseen title. The
  usual addon metadata and Play stay available. Retry an uncached lookup after reconnecting.
- [ ] Remove the key or switch to a profile without one and confirm the extra ratings disappear.

### 1.35.0 — Personal Trakt lists

- [ ] Sign in to Trakt and open Settings → Content & Discovery → Home rows. Existing lists,
  including private lists, appear hidden by default. Show two, move them relative to addon
  rows, go Home and restart. Check that the order and visibility remain.
- [ ] Open a mixed list with more than 24 entries. Use Load more with the remote and confirm
  focus moves to the first new poster. Open Details and press Back to restore that poster.
- [ ] Open an empty list. Disconnect the network before requesting an uncached page, confirm
  Retry receives focus, reconnect and retry. Already loaded posters remain available.
- [ ] With a restricted profile, verify that blocked titles stay out of the row. Switch to
  another profile and sign out while a page is loading. Private rows should disappear and
  stay absent until the appropriate profile is signed in again.

### 1.34.0 — Upcoming episodes and new releases

- [ ] Home rows → show "Upcoming Episodes": episodes of series you watch airing in the next two weeks, labelled "Today", "Tomorrow" or "Wed 3 Dec".
- [ ] Home rows → show "Box Office · Trakt" (this weekend's top 10) and "New on Disc & Digital · Trakt" (well-known films released on disc/digital in the last 30 days).

### 1.33.0 — Cast, actor pages, More like this

- [ ] Open The Matrix and scroll down past the actions: a "Cast" row (Keanu Reeves / Neo …) and a "More like this" row of posters.
- [ ] OK on Keanu Reeves: his page lists Movies and Series rows, newest first, with posters filling in. OK on a title opens its Details; Back returns to the actor page, Back again to the first Details, then to Home.
- [ ] Kids profile: titles above the limit are left out of both rows and the actor page.

### 1.32.0 — Simkl (bring your own client ID)

- [ ] On simkl.com → Settings → Developer, create a free app of type "TV, devices & command line" and copy its client ID.
- [ ] Settings → Set up from phone → paste it in "Simkl client ID" → confirm on the TV. Settings → Tracking → Simkl shows "•••• last4".
- [ ] Simkl account → a QR code and code appear; approve on the phone. The row turns "Signed in" and your Simkl history fills Continue Watching/Up Next/watched marks.
- [ ] Finish a movie or episode (or Mark watched): it appears in your Simkl history within a minute.
- [ ] Sign out: Simkl-only watched marks disappear from the screens; nothing is deleted on Simkl.

### 1.31.0 — Trakt trending and recommendations rows

- [ ] Settings → Content & Discovery → Home rows: switch on "Trending Movies · Trakt" (works without signing in). Home shows a row of currently trending films with posters.
- [ ] Signed in to Trakt: switch on "Recommended Series · Trakt"; it fills with your recommendations. Signed out, the row stays hidden.
- [ ] Kids profile: titles above its age limit are left out of these rows.

### 1.30.0 — Profile colors

- [ ] Existing profiles now show their own avatar colours (blue, purple, green… as stored since the first release) instead of the accent.
- [ ] Settings → Profiles → a profile → Color → Pink: the avatar turns pink in Settings and on the startup profile picker.

### 1.29.0 — Up Next

- [ ] Settings → Content & Discovery → Home rows → show "Up Next". Finish an episode: Home shows the next episode (S1:E3) of that series; a half-watched episode stays in Continue Watching instead.
- [ ] After the last aired episode, the series leaves Up Next until a new one is released.

### 1.28.0 — Trailers

- [ ] Open The Matrix: Details shows "Trailer"; it plays full screen (needs `yt-dlp`), Back returns to Details, and Continue Watching is unchanged.
- [ ] A title without trailer data shows no Trailer button. A kids profile can't play a trailer of a title above its age limit.

### 1.26.0 — Local media

- [ ] Add a folder via Settings → Content & Discovery → Media folders. Check Home rows,
  episode recognition, seeking and playback of a matching sidecar subtitle.

### 1.25.0 — TMDB metadata (Milestone 5, part 1)

- [ ] Without a key nothing changes (Cinemeta only).
- [ ] Settings → Content & Discovery → Metadata → TMDB: enter a TMDB API key (or send the long read access token from Set up from phone). The row shows only "•••• last4".
- [ ] Open a movie: Details adds "TMDB 8.2", the US age rating (e.g. R), "Directed by …", studios and the collection; a logo appears where the addon had none.
- [ ] Artwork: TMDB first swaps in TMDB backdrops/logos.
- [ ] Kids profile limit 7 + a title only TMDB rates (e.g. R): Details disables Play after TMDB answers.
- [ ] Wrong key: Details still works from Cinemeta; the log says "TMDB rejected the key" (never the key).
