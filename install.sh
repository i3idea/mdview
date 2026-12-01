#!/bin/sh
# Link mdview into ~/.local; run again after moving the checkout.
set -eu
src=$(cd "$(dirname "$0")" && pwd)
bin="$HOME/.local/bin"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

/usr/bin/python3 - <<'PY' || { echo "Missing dependencies, see README.md" >&2; exit 1; }
import gi, markdown_it, pygments, Xlib
gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
gi.require_version("GtkSource", "4")
PY

mkdir -p "$bin" "$apps"
ln -sfn "$src/bin/mdview" "$bin/mdview"
sed "s|@MDVIEW@|\"$bin/mdview\"|" "$src/data/mdview.desktop" > "$apps/mdview.desktop"
echo "installed: $bin/mdview"
