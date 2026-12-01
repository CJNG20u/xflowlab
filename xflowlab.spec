%global appid io.github.cjng20u.xflowlab
%global pympv_ver 1.0.8

Name:           xflowlab
Version:        1.64.0
Release:        1%{?dist}
Summary:        xFlowLab
License:        Proprietary
URL:            https://github.com/CJNG20u
# Renamed from xCinemaLab in 1.62.0: dnf replaces the old package.
Obsoletes:      xcinemalab < 1.62.0
Provides:       xcinemalab = %{version}-%{release}
BuildArch:      noarch
Source0:        %{name}-%{version}.tar.gz
# python-mpv is not shipped as a matching Fedora package everywhere, so its
# pure-Python wheel is bundled and installed into a private vendor dir.
Source1:        python_mpv-%{pympv_ver}-py3-none-any.whl

BuildRequires:  python3
BuildRequires:  python3-pip
BuildRequires:  desktop-file-utils
BuildRequires:  python3-pytest
BuildRequires:  python3-requests
BuildRequires:  python3-gobject
BuildRequires:  gtk4
BuildRequires:  libadwaita
BuildRequires:  xorg-x11-server-Xvfb
BuildRequires:  xauth
BuildRequires:  dbus-daemon
BuildRequires:  ruff

Requires:       python3
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       mpv-libs
Requires:       python3-requests
Requires:       qrencode
Requires:       libcec
Requires:       hicolor-icon-theme
Recommends:     yt-dlp

%description
xFlowLab is a remote-first movies and series application for Linux HTPCs.

%prep
%autosetup -n %{name}-%{version}

%build
# Pure Python, nothing to build.

%install
install -d %{buildroot}%{_datadir}/%{name}
cp -a src %{buildroot}%{_datadir}/%{name}/
find %{buildroot}%{_datadir}/%{name} -name '__pycache__' -prune -exec rm -rf {} +

python3 -m pip install --no-deps --no-index --no-compile --disable-pip-version-check \
    --target %{buildroot}%{_datadir}/%{name}/vendor %{SOURCE1}
rm -rf %{buildroot}%{_datadir}/%{name}/vendor/bin

install -Dm0755 packaging/xflowlab %{buildroot}%{_bindir}/xflowlab
install -Dm0644 packaging/%{appid}.desktop %{buildroot}%{_datadir}/applications/%{appid}.desktop
install -Dm0644 packaging/%{appid}.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/%{appid}.svg

%check
ruff check src tests
GDK_BACKEND=x11 GSK_RENDERER=cairo GTK_A11Y=none xvfb-run -a dbus-run-session -- python3 -m pytest -q
desktop-file-validate %{buildroot}%{_datadir}/applications/%{appid}.desktop
PYTHONPATH=%{buildroot}%{_datadir}/%{name}/vendor python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" \
    %{buildroot}%{_datadir}/%{name}/vendor/mpv.py

%files
%{_bindir}/xflowlab
%{_datadir}/%{name}/
%{_datadir}/applications/%{appid}.desktop
%{_datadir}/icons/hicolor/scalable/apps/%{appid}.svg

%changelog
* Mon Nov 30 2026 xlab <packager@xlabserver.com> - 1.64.0-1
- Keep repeated Fedora TV title opens responsive and verify gio open in the RPM smoke test.
- Dismiss the shared on-demand Search keyboard on submission.
- Center text dialogs and support Plasma Wayland and fallback QWERTY keyboards.

* Mon Nov 30 2026 xlab <packager@xlabserver.com> - 1.63.0-1
- Register xflowlab title links for IMDb and TMDB movies and series.

* Mon Nov 30 2026 xlab <packager@xlabserver.com> - 1.62.0-1
- Rebrand xCinemaLab as xFlowLab: new name, icon and app id; replaces the xcinemalab package
  and moves existing data on first start

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.61.0-1
- Reuse profile-scoped music covers, discard stale playback events and verify installed audio

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.60.0-1
- Edit music playlists, favorites and opt-in listening history

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.59.0-1
- Add fullscreen Now Playing, lyrics, media keys and music ambient mode

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.58.0-1
- Play music in the background with libmpv and a profile-local queue

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.57.0-1
- Add the optional Music rail entry, square artwork and remote music browsing

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.56.0-1
- Configure and test optional profile-scoped Subsonic music servers

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.55.0-1
- Open media files within configured roots and harden private logs and exports

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.54.0-1
- Delay refresh matching until the frame rate is known and sample frame counters efficiently

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.53.0-1
- Apply parental review before showing progress rows and serialize browse preferences

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.52.0-1
- Reconcile tracking history and add Trakt watchlist editing

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.51.0-1
- Bound reconnects and preserve selected tracks across recovery

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.50.0-1
- Configure optional API credentials per profile and remove shared build credentials

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.49.0-1
- Recover Settings loads, nonblocking phone shutdown and local seek errors

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.48.0-1
- Remove Jellyfin account and playback integration while preserving local media files and history

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.47.0-1
- Recover Home row settings, preserve Library focus and document the release checklist

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.46.0-1
- Harden phone setup, network redirects, subtitle cache and diagnostic exports

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.45.0-1
- Batched profile startup reads, shared artwork downloads and bounded cache bookkeeping

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.44.0-1
- Verified refresh matching, SDR renderer target and playback output diagnostics

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.43.0-1
- Extract playback, navigation and Library responsibilities from the window shell

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.42.0-1
- Safer Trakt and Simkl sync, offline history queues and Simkl resume imports

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.41.0-1
- Jellyfin capability negotiation and resume, plus local artwork and NFO metadata

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.40.0-1
- Illustrated profile avatars and local profile picture imports

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.39.0-1
- Local Discover and Search filters, addon sort, paged search, and private search history

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.38.0-1
- Per-profile Favorites and custom collections with Library views and optional Home rows

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.37.0-1
- Fanart.tv artwork, localized TMDB images, and artwork preferences on TV and phone

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.36.0-1
- Optional MDBList ratings in the Home hero and Details

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.35.0-1
- Opt-in Home rows for personal Trakt lists, with paged movies and series

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.34.0-1
- Upcoming Episodes row, Box Office and New on Disc & Digital rows

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.33.0-1
- Cast row, actor pages and More like this on Details (Trakt)

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.32.0-1
- Simkl sync with a user-supplied client ID: device sign-in, history pull and watched marks

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.31.0-1
- Opt-in Trakt Home rows: trending movies/series and personal recommendations

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.30.0-1
- Profile avatar colours, chosen per profile

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.29.0-1
- Up Next Home row (opt-in): next released, unwatched episode of series you watch

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.28.0-1
- Trailer button on Details (addon trailers, then TMDB), played through yt-dlp

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.27.1-1
- Split Settings and Addons code out of window.py into controller mixins (no behaviour change)

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.27.0-1
- Report Jellyfin playback start, pause and stop so resume points and played state sync

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.26.0-1
- Local media folders and Jellyfin as a built-in local addon (Milestone 12)

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.25.0-1
- Optional TMDB metadata (key or read token): TMDB rating, age rating, logos/backdrops, directors, studios, collection; artwork priority; key via phone.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.24.0-1
- Set up from phone: temporary LAN page with one-time QR token, CSRF, rate limit and TV confirmation for addons, languages and resolution.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.23.0-1
- Profiles: salted-scrypt PIN, age limits with unrated policy enforced in rows, Search, Discover, Details and playback, Settings lock, startup choice.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.22.0-1
- Ambient mode: artwork slideshow or OLED-safe black screen with a moving clock after idle; any button wakes.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.21.0-1
- Trakt: offline queue for history changes, unwatched marks removed from Trakt, Sync now, last sync status.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.20.0-1
- Library filters, sorts and completion, Recently Watched row, Continue Watching removal, season/series watched marks, remembered Discover view.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.19.0-1
- Updates check with release notes, sanitized logs, crash logging, private data files, safety copy before restore, licenses view.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.18.0-1
- Home theater: refresh-rate matching with restore, VA-API choice, scaling, deinterlacing, tone mapping, zoom, audio device, channels, passthrough, normalization, boost, audio sync, dropped-frame warning.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.17.0-1
- Diagnostics: playback info overlay from libmpv, system facts in Settings, sanitized diagnostics export.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.16.0-1
- Addons: health check with response times, duplicate detection, timeout setting, configure QR, hidden secrets in links, metadata disk cache.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.15.0-1
- External subtitles: Stremio subtitles addons, local SRT/ASS/VTT, automatic pick, second line, SDH/forced preferences, per-series language, download cache.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.14.0-1
- Skip intro, recap, opening, ending and credits from IntroDB, AniSkip and chapters; automatic or button; per series.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.13.0-1
- Playback: buffering note, reconnects, keep-awake, speed and sync offsets per series, configurable seek/resume/watched/countdown, still-watching prompt.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.12.0-1
- Smart Playback: automatic best-stream selection with preferences, filters, memory and fallback.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.11.2-1
- Settings category column back to about a quarter of the panel.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.11.1-1
- Settings no longer runs off the screen with long links; switches keep their size.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.11.0-1
- Nuvio-style floating Settings panel, gradient focus outline, centred TV dialogs.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.10.0-1
- Settings redesign (categories + inline rows), smooth scrolling, page and hero fades, sliding rail.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.9.0-1
- Addons page redesign: header actions, one panel, per-addon Edit/Disable/Delete/Up/Down.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.8.2-1
- Addon requests identify as the Stremio desktop app.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.8.1-1
- Addons: client user agent, specific error messages, | and ? on the URL keyboard.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.8.0-1
- Nuvio-style redesign: cinematic Home, 4-icon rail, larger rounded cards, coral focus, OLED black, resolution scaling.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.7.0-1
- Home redesign: full-bleed artwork, icon-only rail, wide Continue Watching cards.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.6.0-1
- UI polish: HUD and skip button give way to the next-episode prompt; README update.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.5.0-1
- Two-column Settings, subtitle styling with live preview, hardware decoding toggle.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.4.0-1
- Player HUD with seek bar, track/aspect/episode/stream menus and chapter skips.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.3.0-1
- Details banner and Mark watched; split stream picker with addon chips and quality badges.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.2.0-1
- Home hero, dynamic background, Discover page and Home row settings.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.1.0-1
- Add theme settings and the focus-driven navigation rail.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 1.0.0-1
- Finalize the HTPC release and verify the installed RPM lifecycle.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 0.8.0-1
- Add player preferences, build information, cache clearing, and browse loading states.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 0.7.0-1
- Add Trakt device sign-in, playback scrobbling and account sync.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 0.6.0-1
- Add remote Search and Library pages.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 0.5.0-1
- Add stream selection and embedded playback.

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 0.4.0-1
- Add lazy Home catalogs, cached artwork, and movie and series details

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 0.3.0-1
- Add the Stremio client and per-profile addon management

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 0.2.0-1
- Add profile-scoped SQLite storage, profile management, and database backups

* Sun Nov 29 2026 xlab <packager@xlabserver.com> - 0.1.0-1
- Initial remote-first application shell
