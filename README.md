<h1 align="center">xFlowLab</h1>
<p align="center"><img src="packaging/io.github.cjng20u.xflowlab.svg" width="128" alt="xFlowLab logo"></p>
<p align="center"><b>Movies and series from your couch.</b></p>

xFlowLab is a fullscreen GTK 4 and libadwaita app for Fedora KDE and Plasma Bigscreen HTPCs.

## Install and launch

Install the latest published noarch RPM with DNF.

```bash
sudo dnf install -y 'https://github.com/CJNG20u/xflowlab/releases/latest/download/xflowlab.noarch.rpm'
```

Open **xFlowLab** from the application launcher or run `xflowlab`. For an upgrade, close the app and run the same command. Use `xflowlab --debug` for verbose logs.

> **Formerly xCinemaLab.** Version 1.62.0 renames the app to xFlowLab. Installing it replaces the old `xcinemalab` package, and your profiles, addons, settings, progress and caches move over automatically on first start.

## Browse and watch

- **Home** opens with a banner for the poster you're on (artwork, logo, year, runtime, genres, rating and synopsis), then Continue Watching, your combined watchlist when signed in to Trakt or Simkl, and catalogs from your enabled Stremio addons. The focused title's backdrop fills the screen behind it. Optional rows **Up Next** (the next episode of series you are watching), **Recently Watched** and, with Trakt configured, **Trending** and **Recommended** (signed in) can be switched on there too. After configuring Trakt, sign in to show your custom Trakt lists. Choose, reorder or hide rows per profile in **Settings → Content & Discovery → Home rows**.
- **Your own media**: add video folders, including mounted SMB/NFS shares, under **Settings → Content & Discovery → Media folders**. The private loopback addon provides Home rows, playback, Kodi-style NFO metadata, artwork, and sidecar subtitles. Version 1.48.0 removes Jellyfin accounts from the app database and keeps local folders and watch history.
- **Discover** browses addon catalogs with provider genre and sorting where declared. **Filters…** adds local year bounds, minimum IMDb rating and genre filtering to fetched results. Use **Load more** on catalogs that support paging.
- **Search** accepts on-screen and physical keyboard input, with content type and local filters. Confirm a search or open a result to save it in the profile's history. Search suggestions use that history, which you can clear on the Search screen. Catalogs that support paging offer **Load more**. Save titles from Details or a poster's menu and find them in **Library**, where you can filter by Movies or Series and sort by title or date added. Open **Lists…** in Library to browse Favorites or create a collection. Hold OK on a poster to add or remove it. Show individual lists on Home from **Settings → Content & Discovery → Home rows**.
- **Details** can add or remove a title from your Trakt watchlist when connected. It shows a full-width backdrop, ratings, cast, and for series the seasons and episodes with air dates and progress. Movies can be marked watched. Add an optional MDBList key in **Settings → Content & Discovery → Metadata** to show available Rotten Tomatoes, Metacritic and Letterboxd ratings in the Home hero or Details. **Trailer** plays the title's YouTube trailer when the addon or TMDB lists one (needs `yt-dlp`).
- **Artwork** can use an optional Fanart.tv project key or TMDB key. Choose the provider priority and artwork language under **Settings → Content & Discovery → Metadata** or **Set up from phone**. Addon artwork still works without a key.
- **Play** opens a split stream picker: title info on the left, and on the right one filter chip per addon above stream cards with quality badges (4K, HDR, Dolby Vision, Atmos, HEVC, size, cached). Cinemeta is enabled by default for catalogs and details; add a stream provider under **Settings → Content & Discovery → Install addon** with its `/manifest.json` URL. HTTP(S) streams and YouTube entries (with `yt-dlp`) play in the embedded libmpv player. Torrent entries need an addon that resolves them to a playable URL.
- **Smart Playback** (**Settings → Playback**): set a preferred resolution, codec, HDR format, audio format, size limits, and preferred or excluded release groups and keywords. In Manual mode the picker marks the "Best match"; in Automatic mode it plays the best match once the addons answer, tries the next one if a stream fails, and remembers the source that worked for each movie or series. Press any button on the picker to choose yourself.
- **Player** controls: a seek bar, audio and subtitle tracks, aspect ratio, episode and stream switching, and Skip intro / Skip credits when the file has chapter markers.
- **Profiles** keep their own settings and history. In **Settings → Profiles → Manage profiles**, choose **Avatar…** and pick an illustration, import a local photo, or keep your colored initial. Pictures are resized and stored with the profile database.
- **Set up from phone** uses a short-lived link over HTTP on your trusted home network. Each
  setup accepts one submission and asks for confirmation on the TV. Use the TV keyboard for
  credentials when you want to avoid sending them over the local network.
- **Settings** is a floating panel with categories on the left (Profiles, Content & Discovery, Appearance, Playback, Tracking, Advanced, About) and their settings on the right: addons and Home rows; themes (Nuvio by default), custom accent, gradient focus outline, OLED black and reduce motion; languages, autoplay, hardware decoding, subtitle size and style with a live preview, Smart Playback; Trakt; backup, restore and the artwork cache. After entering your Trakt application credentials, sign in with the device code or QR code to sync progress, watched history and watchlist. **Simkl** works with your own free Simkl app: create one at simkl.com (Settings → Developer, type "TV, devices & command line"), enter its client ID in Settings → Tracking or from your phone, then sign in with the QR code. The Tracking pane shows sync status and pending history changes. Simkl can also import Plan to Watch titles and pause positions when runtime is known.

## Open titles from Fedora TV

The RPM registers `xflowlab://` links. Click a link in a launcher or run one of these commands.

```sh
xdg-open 'xflowlab://movie/tt0133093'
xdg-open 'xflowlab://series/tt0944947'
xdg-open 'xflowlab://movie/tmdb/603'
xdg-open 'xflowlab://series/tmdb/1399'
```

Links open Details in the running app or start it and follow your usual profile selection and
PIN settings. The newest title selection takes priority while metadata loads, and a failed
lookup offers **Retry**. Age restrictions still apply. On Wayland, bringing the window to the
foreground depends on the compositor accepting the launcher’s activation request. IMDb links use enabled Stremio addons such as
Cinemeta. For TMDB links, xFlowLab can use your profile's TMDB key to look up the IMDb ID
and fetch Details from an addon, or use an addon that serves the TMDB ID directly.

## Optional API credentials

Each profile supplies its own keys. Stremio addons and local video work without optional
providers. Open **Settings → Tracking** for Trakt and Simkl, or **Settings → Content &
Discovery → Metadata** for artwork and ratings. **Set up from phone** can enter new values
with TV confirmation.

| Provider | Where to get credentials |
|---|---|
| Trakt | Create an application for its Client ID and Client Secret. Connect with the displayed device code. [Trakt applications](https://trakt.tv/oauth/applications) |
| Simkl | Create an app of type TV, devices & command line for its Client ID. Connect with the displayed PIN. [Simkl developer settings](https://simkl.com/settings/developer/) |
| TMDB | Use a v3 API key or an API Read Access Token. [TMDB API settings](https://www.themoviedb.org/settings/api) |
| Fanart.tv | Use your project key and optionally your personal key. [Fanart.tv API](https://fanart.tv/get-an-api-key/) |
| MDBList | Copy your API key from Preferences. [MDBList API](https://docs.mdblist.com/docs/api) |

Keys are masked and kept in the private profile database. For existing Trakt users,
switching to a personal application requires connecting the account again.

## Personal music setup

**Settings → Content & Discovery → Music server** accepts an optional Subsonic/OpenSubsonic
server. Test or save a server using username and password or a server-issued API key.
HTTPS, non-default ports and reverse-proxy subpaths are supported. A Navidrome reverse
proxy or Cloudflare Tunnel must route the standard `/rest/` API to Navidrome for native
clients. The app uses the server's authentication for those requests. Enable **Appearance → Show Music in the menu** to browse
albums, artists, songs, genres, favorites and playlists, or search your server. Play
music with libmpv while browsing and press Info or open **Now playing** from below the rail
for fullscreen artwork, seeking, audio properties and lyrics when supplied by the server.
Optional music ambient mode follows the idle timer. The profile-local queue supports resume, reorder, Shuffle and Repeat. Video
takes over the audio device when you start a movie, episode or trailer. Edit owned
playlists and favorites where the server allows it. Opt in to music listening history
in Music server settings. Restricted profiles hide Music because media servers may have
incomplete content classification. Native media keys work during music playback.
[Navidrome reverse-proxy authentication](https://www.navidrome.org/docs/usage/integration/authentication/)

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

Search opens with the text field, **Search** and **Filters** above the results. Press **OK**
or **Enter** on the field to request the same keyboard used by the Addon dialog and other forms.
On Plasma Wayland, xFlowLab requests the system keyboard if KWin reports that it is configured
and the focused GTK field supports Wayland text input. Fedora packages
it as [`plasma-keyboard`](https://packages.fedoraproject.org/pkgs/plasma-keyboard/plasma-keyboard/).
Select Plasma Keyboard in KDE's Virtual Keyboard settings. xFlowLab opens its own QWERTY
keyboard if the system keyboard is unavailable. Use **Shift** for uppercase, **Symbols** for
punctuation, and **Done** or **Back** to leave the keyboard. Use **Paste** in a form or Ctrl+V
in the focused field. Selecting **Search** dismisses the keyboard and submits the query.
**Back** dismisses the keyboard first. Press it again to leave the form or Search page.

## Uninstall and local files

```bash
sudo dnf remove -y xflowlab
```

DNF removes the launcher, icon, and application files. User files remain in these locations.

| Contents | Default directory |
|---|---|
| Database and Settings backup | `${XDG_DATA_HOME:-$HOME/.local/share}/xflowlab/` |
| Artwork | `${XDG_CACHE_HOME:-$HOME/.cache}/xflowlab/images/` |
| Logs | `${XDG_STATE_HOME:-$HOME/.local/state}/xflowlab/` |

See the [Fedora package verification and full HTPC checklist](docs/TESTING.md#physical-htpc-release-checklist).
GitHub Actions builds, tests and publishes the Fedora RPM when the project owner pushes
a release tag. The install URL above follows the latest published release.
