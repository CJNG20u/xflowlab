<h1 align="center">xCinemaLab</h1>
<p align="center"><img src="packaging/io.github.cjng20u.xcinemalab.svg" width="128" alt="xCinemaLab logo"></p>
<p align="center"><b>Movies and series from your couch.</b></p>

xCinemaLab is a fullscreen GTK 4 and libadwaita app for Fedora KDE and Plasma Bigscreen HTPCs.

## Install and launch

Install the latest published noarch RPM with DNF.

```bash
sudo dnf install -y 'https://github.com/CJNG20u/xlab-cinema/releases/latest/download/xcinemalab.noarch.rpm'
```

Open **xCinemaLab** from the application launcher or run `xcinemalab`. For an upgrade, close the app and run the same command. Use `xcinemalab --debug` for verbose logs.

## Browse and watch

- **Home** opens with a banner for the poster you're on (artwork, logo, year, runtime, genres, rating and synopsis), then Continue Watching, your combined watchlist when signed in to Trakt or Simkl, and catalogs from your enabled Stremio addons. The focused title's backdrop fills the screen behind it. Optional rows **Up Next** (the next episode of series you are watching), **Recently Watched** and, in builds with Trakt, **Trending** and **Recommended** (signed in) can be switched on there too. In a Trakt-enabled build, sign in to show your custom Trakt lists. Choose, reorder or hide rows per profile in **Settings → Content & Discovery → Home rows**.
- **Your own media**: add video folders (including mounted SMB/NFS shares) or sign in to Jellyfin under **Settings → Content & Discovery → Media folders / Jellyfin**. They appear as Home rows and play like any stream; xCinemaLab serves them through a private built-in addon on 127.0.0.1. Jellyfin chooses among direct play, direct stream and a compatible transcode when the server supports them. Text subtitles and artwork use the local addon. Local folders can supply Kodi-style NFO metadata, posters and backdrops. The app stores the Jellyfin access token for future sessions and discards the password after sign-in.
- **Discover** browses addon catalogs with provider genre and sorting where declared. **Filters…** adds local year bounds, minimum IMDb rating and genre filtering to fetched results. Use **Load more** on catalogs that support paging.
- **Search** accepts on-screen and physical keyboard input, with content type and local filters. Confirm a search or open a result to save it in the profile's history. Search suggestions use that history, which you can clear on the Search screen. Catalogs that support paging offer **Load more**. Save titles from Details or a poster's menu and find them in **Library**, where you can filter by Movies or Series and sort by title or date added. Open **Lists…** in Library to browse Favorites or create a collection. Hold OK on a poster to add or remove it. Show individual lists on Home from **Settings → Content & Discovery → Home rows**.
- **Details** shows a full-width backdrop, ratings, cast, and for series the seasons and episodes with air dates and progress. Movies can be marked watched. Add an optional MDBList key in **Settings → Content & Discovery → Metadata** to show available Rotten Tomatoes, Metacritic and Letterboxd ratings in the Home hero or Details. **Trailer** plays the title's YouTube trailer when the addon or TMDB lists one (needs `yt-dlp`).
- **Artwork** can use an optional Fanart.tv project key or TMDB key. Choose the provider priority and artwork language under **Settings → Content & Discovery → Metadata** or **Set up from phone**. Addon artwork still works without a key.
- **Play** opens a split stream picker: title info on the left, and on the right one filter chip per addon above stream cards with quality badges (4K, HDR, Dolby Vision, Atmos, HEVC, size, cached). Cinemeta is enabled by default for catalogs and details; add a stream provider under **Settings → Content & Discovery → Install addon** with its `/manifest.json` URL. HTTP(S) streams and YouTube entries (with `yt-dlp`) play in the embedded libmpv player. Torrent entries need an addon that resolves them to a playable URL.
- **Smart Playback** (**Settings → Playback**): set a preferred resolution, codec, HDR format, audio format, size limits, and preferred or excluded release groups and keywords. In Manual mode the picker marks the "Best match"; in Automatic mode it plays the best match once the addons answer, tries the next one if a stream fails, and remembers the source that worked for each movie or series. Press any button on the picker to choose yourself.
- **Player** controls: a seek bar, audio and subtitle tracks, aspect ratio, episode and stream switching, and Skip intro / Skip credits when the file has chapter markers.
- **Profiles** keep their own settings and history. In **Settings → Profiles → Manage profiles**, choose **Avatar…** and pick an illustration, import a local photo, or keep your colored initial. Pictures are resized and stored with the profile database.
- **Set up from phone** uses a short-lived link over HTTP on your trusted home network. Each
  setup accepts one submission and asks for confirmation on the TV. Use the TV keyboard for
  credentials when you want to avoid sending them over the local network.
- **Settings** is a floating panel with categories on the left (Profiles, Content & Discovery, Appearance, Playback, Tracking, Advanced, About) and their settings on the right: addons and Home rows; themes (Nuvio by default), custom accent, gradient focus outline, OLED black and reduce motion; languages, autoplay, hardware decoding, subtitle size and style with a live preview, Smart Playback; Trakt; backup, restore and the artwork cache. In a build configured for Trakt, sign in with the device code or QR code to sync progress, watched history and watchlist. **Simkl** works with your own free Simkl app: create one at simkl.com (Settings → Developer, type "TV, devices & command line"), enter its client ID in Settings → Tracking or from your phone, then sign in with the QR code. The Tracking pane shows sync status and pending history changes. Simkl can also import Plan to Watch titles and pause positions when runtime is known.

## Home theater

The embedded player targets SDR and tone-maps HDR sources. **Playback info** shows the
source transfer function, active decoder, audio format sent to the audio API and timing
counters that libmpv reports. These readings cannot verify HDMI HDR or a receiver's format.
Check the TV and receiver during the [physical HTPC tests](docs/TESTING.md#physical-htpc-release-checklist).

## Remote controls

| Control | Browsing | Playing |
|---|---|---|
| Arrows | Move focus. Left from the first column opens the menu. | Left/Right seek (hold to speed up), Up/Down seek 60 seconds |
| OK | Open or select | Pause and show the player controls |
| Hold OK | Library and watched actions on a poster | Audio and subtitle tracks |
| Back | Close a menu or return to the previous page. On Home, press twice within two seconds to exit. | Close a menu, then the controls, then stop playback |

Use a keyboard, USB/Bluetooth remote, or compatible HDMI-CEC hardware. On a keyboard, Enter maps to OK and Escape maps to Back. Backspace maps to Back outside text fields.

## Uninstall and local files

```bash
sudo dnf remove -y xcinemalab
```

DNF removes the launcher, icon, and application files. User files remain in these locations.

| Contents | Default directory |
|---|---|
| Database and Settings backup | `${XDG_DATA_HOME:-$HOME/.local/share}/xcinemalab/` |
| Artwork | `${XDG_CACHE_HOME:-$HOME/.cache}/xcinemalab/images/` |
| Logs | `${XDG_STATE_HOME:-$HOME/.local/state}/xcinemalab/` |

See the [Fedora package verification and full HTPC checklist](docs/TESTING.md#physical-htpc-release-checklist).
GitHub Actions builds, tests and publishes the Fedora RPM when the project owner pushes
a release tag. The install URL above follows the latest published release.
