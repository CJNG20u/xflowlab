#!/bin/bash
# Runs inside fedora:latest with the project mounted at /src.
set -euo pipefail
NAME=xcinemalab
VER=$(sed -n 's/^Version:[[:space:]]*//p' /src/$NAME.spec)
PYMPV=$(sed -n 's/^%global pympv_ver[[:space:]]*//p' /src/$NAME.spec)

dnf install -y git rpm-build rpmdevtools python3-pip desktop-file-utils python3-pytest python3-requests python3-gobject gtk4 libadwaita xorg-x11-server-Xvfb xauth dbus-daemon ruff
python3 - "$VER" <<'PYTHON'
import sys
import tomllib
from pathlib import Path

version = tomllib.loads(Path("/src/pyproject.toml").read_text())["project"]["version"]
if version != sys.argv[1]:
    raise SystemExit(f"RPM version {sys.argv[1]} differs from project version {version}")
PYTHON
rpmdev-setuptree
TOP=$(rpm --eval %_topdir)

# Source tarball (no caches or local DBs)
stage=$(mktemp -d)/$NAME-$VER
mkdir -p "$stage"
cp -a /src/src /src/packaging /src/pyproject.toml /src/tests "$stage/"
commit=${GITHUB_SHA:-$(git -c safe.directory=/src -C /src rev-parse HEAD 2>/dev/null || true)}
python3 - "$stage/src/build_config.py" "$VER" "$commit" <<'PY'
import os
import sys
from pathlib import Path
Path(sys.argv[1]).write_text("\n".join(
    f"{key} = {os.environ.get(key, '')!r}" for key in ("TRAKT_CLIENT_ID", "TRAKT_CLIENT_SECRET")
) + f"\nVERSION = {sys.argv[2]!r}\nBUILD_COMMIT = {sys.argv[3] or 'Unavailable'!r}\n")
PY
find "$stage" \( -name '__pycache__' -o -name '*.pyc' -o -name '*.db*' \) -prune -exec rm -rf {} +
tar -C "$(dirname "$stage")" -czf "$TOP/SOURCES/$NAME-$VER.tar.gz" "$NAME-$VER"

# Bundled python-mpv wheel
python3 -m pip download --no-deps --only-binary=:all: -d "$TOP/SOURCES" "python-mpv==$PYMPV"

rpmbuild -ba /src/$NAME.spec
mkdir -p /src/dist
cp -v "$TOP"/RPMS/noarch/$NAME-*.rpm "$TOP"/SRPMS/$NAME-*.src.rpm /src/dist/
chown -R "${HOST_UID:-0}:${HOST_GID:-0}" /src/dist
