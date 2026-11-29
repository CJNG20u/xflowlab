<h1 align="center">xCinemaLab</h1>
<p align="center"><img src="packaging/io.github.cjng20u.xcinemalab.svg" width="128" alt="xCinemaLab logo"></p>
<p align="center"><b>Movies and series from your couch.</b></p>
<p align="center"><a href="#why-xcinemalab">Why xCinemaLab?</a> · <a href="#features">Features</a> · <a href="#install">Install</a> · <a href="#upgrade">Upgrade</a> · <a href="#uninstall">Uninstall</a></p>

xCinemaLab is a native GTK4/libadwaita application for Fedora and Linux home theater PCs.

## Why xCinemaLab?

- **Built for the couch.** Navigate with a keyboard, USB/Bluetooth remote or compatible HDMI-CEC hardware.
- **Native Linux.** A lightweight fullscreen interface and native RPM packaging.
- **Your setup.** Local data, with Stremio addons and Trakt planned for future milestones.

## Features

Version 0.1.0 is the foundation: fullscreen Home, Search, Library and Settings, focusable placeholder posters, remote navigation and double-Back exit. The embedded mpv module is retained for future playback integration. Catalogs, playback UI and Trakt are not yet implemented.

## Install

Once a release is published:

```bash
sudo dnf install -y 'https://github.com/CJNG20u/xlab-cinema/releases/latest/download/xcinemalab.noarch.rpm'
```

Launch xCinemaLab from your application menu or run `xcinemalab`.

## Upgrade

Run the same install command to fetch the latest release.

## Uninstall

```bash
sudo dnf remove -y xcinemalab
```

Local data is reserved under `${XDG_DATA_HOME:-$HOME/.local/share}/xcinemalab/` and logs under `${XDG_STATE_HOME:-$HOME/.local/state}/xcinemalab/`.
