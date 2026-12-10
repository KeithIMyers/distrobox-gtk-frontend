#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Distrobox Manager installer. Installs for the current user only; the app
# itself never needs root.
set -eu

APP_ID=io.github.distroboxmanager.App
SRC=$(cd "$(dirname "$0")" && pwd)
DATA=${XDG_DATA_HOME:-$HOME/.local/share}
APP_DIR=$DATA/distrobox-manager
BIN=$HOME/.local/bin
APT_PACKAGES="python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1"

usage() {
	cat <<EOF
Usage: ./install.sh [OPTION]

  (no option)    Install or update Distrobox Manager for the current user
  --deps         First install missing system packages with apt (asks for
                 your sudo password), then install the app
  --uninstall    Remove the app (containers and settings are kept)
  --help         Show this message

Installs to:
  $APP_DIR
  $BIN/distrobox-manager
EOF
}

have_gtk() {
	python3 -c "
import gi
gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1')
from gi.repository import Adw
assert (Adw.get_major_version(), Adw.get_minor_version()) >= (1, 5)" 2>/dev/null
}

have_runtime() {
	command -v podman >/dev/null || command -v docker >/dev/null || command -v lilipod >/dev/null
}

install_deps() {
	if ! command -v apt-get >/dev/null; then
		echo "--deps needs apt (Ubuntu/Debian). Install these yourself instead:"
		echo "  GTK 4, libadwaita >= 1.5, PyGObject, distrobox, and podman or docker"
		exit 1
	fi
	packages=""
	have_gtk || packages="$APT_PACKAGES"
	command -v distrobox >/dev/null || packages="$packages distrobox"
	have_runtime || packages="$packages podman"
	if [ -z "$packages" ]; then
		echo "All dependencies are already installed."
		return
	fi
	echo "Installing:$packages"
	sudo apt-get update
	# shellcheck disable=SC2086
	sudo apt-get install -y $packages
}

uninstall() {
	rm -rf "$APP_DIR"
	rm -f "$BIN/distrobox-manager" "$DATA/applications/$APP_ID.desktop" \
		"$DATA/icons/hicolor/scalable/apps/$APP_ID.svg"
	update-desktop-database "$DATA/applications" 2>/dev/null || true
	echo "Distrobox Manager removed."
	echo "Your containers and ~/.config/distrobox-manager were left alone."
}

case "${1:-}" in
	"") ;;
	--deps) install_deps ;;
	--uninstall)
		uninstall
		exit 0
		;;
	--help | -h)
		usage
		exit 0
		;;
	*)
		usage >&2
		exit 2
		;;
esac

if ! have_gtk; then
	echo "Missing dependencies: Python bindings for GTK 4 and libadwaita >= 1.5."
	echo "Run:  ./install.sh --deps"
	echo "or:   sudo apt install $APT_PACKAGES"
	echo "(libadwaita 1.5 needs Ubuntu 24.04 or newer.)"
	exit 1
fi

mkdir -p "$APP_DIR" "$BIN" "$DATA/applications" "$DATA/icons/hicolor/scalable/apps"
rm -rf "$APP_DIR/distrobox_manager"
cp -r "$SRC/distrobox_manager" "$APP_DIR/"
find "$APP_DIR" -name __pycache__ -type d -exec rm -rf {} +
cp "$SRC/distrobox-manager" "$APP_DIR/distrobox-manager"
chmod +x "$APP_DIR/distrobox-manager"
ln -sf "$APP_DIR/distrobox-manager" "$BIN/distrobox-manager"
cp "$SRC/data/icons/hicolor/scalable/apps/$APP_ID.svg" "$DATA/icons/hicolor/scalable/apps/"
sed "s|^Exec=.*|Exec=$BIN/distrobox-manager|" "$SRC/data/$APP_ID.desktop" \
	>"$DATA/applications/$APP_ID.desktop"
update-desktop-database "$DATA/applications" 2>/dev/null || true
gtk4-update-icon-cache -q -t "$DATA/icons/hicolor" 2>/dev/null || true

echo "Installed Distrobox Manager."
echo "Launch it from the app menu, or run: distrobox-manager"

command -v distrobox >/dev/null ||
	echo "Note: distrobox is not installed.        Run: ./install.sh --deps"
have_runtime ||
	echo "Note: no container manager was found.    Run: ./install.sh --deps"
case ":$PATH:" in
	*":$BIN:"*) ;;
	*) echo "Note: $BIN is not on your PATH; log out and back in, or add it in ~/.profile." ;;
esac
