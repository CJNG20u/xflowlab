<h1 align="center">xCinemaLab</h1>
<p align="center"><img src="packaging/io.github.cjng20u.xcinemalab.svg" width="128" alt="xCinemaLab logo"></p>
<p align="center"><b>Movies and series from your couch.</b></p>

xCinemaLab 1.1.0 is a fullscreen GTK 4 and libadwaita app for Fedora KDE and Plasma Bigscreen HTPCs.

## Install and launch

Install the latest published noarch RPM with DNF.

```bash
sudo dnf install -y 'https://github.com/CJNG20u/xlab-cinema/releases/latest/download/xcinemalab.noarch.rpm'
```

Open **xCinemaLab** from the application launcher or run `xcinemalab`. For an upgrade, close the app and run the same command. Use `xcinemalab --debug` for verbose logs.

## Browse and watch

- **Home** shows Continue Watching, your Trakt watchlist when configured, and catalogs from your enabled Stremio addons. Cinemeta is enabled by default and provides catalogs and title details. Add a stream provider under **Settings → Addons** with its `/manifest.json` URL.
- **Search** accepts on-screen and physical keyboard input. Save titles from Details or a poster's menu and find them in **Library**, where you can filter by Movies or Series and sort by title or date added.
- **Play** opens the stream picker. The embedded libmpv player supports HTTP(S) streams and YouTube entries when `yt-dlp` is installed. Torrent entries require an addon that resolves them to a playable URL.
- **Settings** manages profiles, addons, player preferences, database backup and restore, and the artwork cache. In a build configured for Trakt, sign in with the device code or QR code to sync progress, watched history, and watchlist.

## Remote controls

| Control | Browsing | Playing |
|---|---|---|
| Arrows | Move focus | Left/Right seek 10 seconds, Up/Down seek 60 seconds |
| OK | Open or select | Pause or resume and show the playback overlay |
| Hold OK | Library and watched actions on a poster | Audio and subtitle tracks |
| Back | Close a menu or return to the previous page. On Home, press twice within two seconds to exit. | Close the track menu or stop playback |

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

See the [Fedora package verification and full HTPC checklist](docs/TESTING.md).
