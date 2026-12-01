#!/bin/bash
# Run in a fresh Fedora container with the built binary RPM mounted read-only.
set -euo pipefail
rpm_path=${1:?Pass the path to the binary RPM}
appid=io.github.cjng20u.xflowlab
desktop=/usr/share/applications/$appid.desktop
icon=/usr/share/icons/hicolor/scalable/apps/$appid.svg

. /etc/os-release
[[ $ID == fedora ]]
if rpm -q xflowlab; then
    echo "Expected xFlowLab to be absent" >&2
    exit 1
fi
test ! -e "$desktop"
test ! -e "$icon"
test ! -e /usr/share/xflowlab
test ! -e /usr/bin/xflowlab

dnf install -y desktop-file-utils xorg-x11-server-Xvfb xauth xdotool dbus-daemon
dnf install -y "$rpm_path"
rpm -V xflowlab
desktop-file-validate "$desktop"
# Verify the installed audio engine runs without opening a playback window or audio device.
PYTHONPATH=/usr/share/xflowlab:/usr/share/xflowlab/vendor timeout 15s python3 -B - <<'AUDIO'
import tempfile
import time
import wave
from pathlib import Path

from gi.repository import GLib

import mpv

from src import build_config
from src.music_player import MusicPlayer

assert {name for name in vars(build_config) if not name.startswith("_")} == {
    "VERSION", "BUILD_COMMIT",
}


class NullAudio(mpv.MPV):
    def __init__(self, **options):
        super().__init__(ao="null", **options)


mpv.MPV = NullAudio
with tempfile.TemporaryDirectory() as directory:
    fixture = Path(directory) / "silence.wav"
    with wave.open(str(fixture), "wb") as output:
        output.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        output.writeframes(bytes(16_000))
    events = []
    player = MusicPlayer(lambda epoch, key, _value: events.append((epoch, key)))
    try:
        player.load(1, str(fixture), 0, 100, False)
        context = GLib.MainContext.default()
        deadline = time.monotonic() + 7
        while time.monotonic() < deadline and (1, "ended") not in events:
            while context.pending():
                context.iteration(False)
            time.sleep(.01)
        assert (1, "loaded") in events and (1, "ended") in events, events
        print("Installed libmpv audio-only load and EOF passed.")
    finally:
        player.close()
AUDIO

scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
export XDG_DATA_HOME="$scratch/data" XDG_CACHE_HOME="$scratch/cache"
export XDG_STATE_HOME="$scratch/state" XDG_CONFIG_HOME="$scratch/config"
export GDK_BACKEND=x11 GTK_A11Y=none
export GSK_RENDERER=cairo

xvfb-run -a dbus-run-session -- bash -euo pipefail -s -- "$appid" <<'SESSION'
appid=$1
python3 - "$appid" <<'PY'
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GioUnix", "2.0")
from gi.repository import Gdk, GioUnix, Gtk

app_id = sys.argv[1]
Gtk.init()
entry = GioUnix.DesktopAppInfo.new(app_id + ".desktop")
assert entry is not None and entry.should_show() and entry.get_name() == "xFlowLab"
assert entry.get_icon().to_string() == app_id
theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
assert theme.has_icon(app_id)
icon = theme.lookup_icon(app_id, None, 64, 1, Gtk.TextDirection.NONE, 0)
assert Path(icon.get_file().get_path()) == Path("/usr/share/icons/hicolor/scalable/apps", app_id + ".svg")
assert entry.supports_uris()
assert "x-scheme-handler/xflowlab" in entry.get_supported_types()
PY
# Fedora TV calls gio open, including when xFlowLab is closed.
gio mime x-scheme-handler/xflowlab "$appid.desktop"
timeout 15 gio open "xflowlab://invalid"

window=$(timeout 30 xdotool search --sync --limit 1 --onlyvisible --name '^xFlowLab$')
db="$XDG_DATA_HOME/xflowlab/xflowlab.sqlite3"
ready() {
    python3 - "$db" <<'PY'
import sqlite3
import sys
from pathlib import Path

with sqlite3.connect(Path(sys.argv[1]).as_uri() + "?mode=ro", uri=True) as db:
    assert db.execute("SELECT name FROM profiles").fetchall() == [("Default",)]
PY
}
for ((attempt = 0; attempt < 100; attempt++)); do
    if ready 2>/dev/null; then break; fi
    sleep 0.1
done
ready
test -f "$XDG_STATE_HOME/xflowlab/xflowlab.log"
timeout 10 xflowlab "xflowlab://invalid"
timeout 10 gio open "xflowlab://invalid"
test "$(xdotool search --onlyvisible --name '^xFlowLab$')" = "$window"
xdotool windowfocus --sync "$window" key --delay 150 Escape Escape
for ((attempt = 0; attempt < 100; attempt++)); do
    if ! xdotool getwindowname "$window" >/dev/null 2>&1; then exit 0; fi
    sleep 0.1
done
echo "xFlowLab window remained open after double Back" >&2
exit 1
SESSION

rpm -V xflowlab
rpm -ql xflowlab > "$scratch/rpm-files"
dnf remove -y xflowlab
if rpm -q xflowlab; then
    echo "Expected xFlowLab to be absent" >&2
    exit 1
fi
while IFS= read -r path; do
    if [[ -e "$path" || -L "$path" ]]; then
        echo "RPM path survived removal: $path" >&2
        exit 1
    fi
done < "$scratch/rpm-files"
test ! -e /usr/share/xflowlab
test -s "$XDG_DATA_HOME/xflowlab/xflowlab.sqlite3"
test -f "$XDG_STATE_HOME/xflowlab/xflowlab.log"
echo "Fedora $VERSION_ID RPM install, launcher, icon, startup and removal passed."
