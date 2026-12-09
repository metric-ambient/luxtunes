#!/usr/bin/env bash
# Remove what packaging/install.sh added: the app's own folder, the luxtunes
# command, the menu entry and the icons. Your library
# (~/.local/share/luxtunes/library.db), settings (~/.config/LuxTunes) and
# music are left exactly where they are.
set -euo pipefail

DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP="$DATA/luxtunes/app"
# The optional iPod details helper's files (core/ipod/ipod_info.py). The
# tests point these elsewhere, so they never touch the real ones.
IPOD_RULE="${LUXTUNES_IPOD_RULE:-/etc/udev/rules.d/90-luxtunes-ipod.rules}"
IPOD_HELPER_DIR="${LUXTUNES_IPOD_HELPER_DIR:-/usr/local/libexec/luxtunes}"

if [ -L "$HOME/.local/bin/luxtunes" ] && [ "$(readlink "$HOME/.local/bin/luxtunes")" = "$APP/bin/luxtunes" ]; then
    rm "$HOME/.local/bin/luxtunes"
fi
rm -f "$DATA/applications/luxtunes.desktop"
for icon in "$DATA"/icons/hicolor/*/apps/luxtunes.png "$DATA/icons/hicolor/scalable/apps/luxtunes.svg"; do
    [ -e "$icon" ] && rm "$icon"
done
if [ -x "$APP/bin/python" ]; then          # only ever the folder install.sh made
    rm -rf "$APP"
fi
command -v update-desktop-database >/dev/null && update-desktop-database "$DATA/applications" || true
# The optional iPod details helper (set up from LuxTunes, with the administrator's password).
if [ -e "$IPOD_RULE" ] || [ -e "$IPOD_HELPER_DIR" ]; then
    echo "Removing the iPod details helper (asks for your password)..."
    sudo rm -f "$IPOD_RULE" "$IPOD_HELPER_DIR/luxtunes-ipod-info"
    sudo rmdir "$IPOD_HELPER_DIR" 2>/dev/null || true
    sudo rm -rf /run/luxtunes-ipods
    sudo udevadm control --reload || true
fi
echo "LuxTunes is uninstalled. Your library and settings were kept."
