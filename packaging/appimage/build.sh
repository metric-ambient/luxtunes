#!/usr/bin/env bash
# Builds dist/LuxTunes-x86_64.AppImage, the ready-to-run app.
#
# Used by .github/workflows/release.yml, on Ubuntu 22.04: the AppImage runs on
# systems whose C library (glibc) is at least as new as the one it was built
# with, so it is built on the oldest supported system. Built by hand on a newer
# system, it only runs on systems that new or newer. From the project folder:
#     python3 -m venv build/venv && source build/venv/bin/activate
#     pip install . pyinstaller
#     sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libxkbcommon0 libxcb-glx0 \
#         libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render0 \
#         libxcb-render-util0 libxcb-shape0 libxcb-shm0 libxcb-sync1 libxcb-util1 \
#         libxcb-xfixes0 libxcb-xkb1 build-essential nasm pkg-config zlib1g-dev gnupg
#     bash packaging/appimage/build.sh
# Everything it makes goes into build/ and dist/ in the project folder.
# The AppImage carries its own small FFmpeg (build_ffmpeg.sh). Building it takes
# a few minutes, so it's kept in build/ffmpeg/ and only built again when
# build_ffmpeg.sh changes (a new version, or formats added).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HERE="$ROOT/packaging/appimage"
WORK="$ROOT/build/appimage"
APPDIR="$WORK/LuxTunes.AppDir"
OUT="$ROOT/dist/LuxTunes-x86_64.AppImage"
# appimagetool 1.9.1, checked against its SHA-256 (the build stops if it doesn't match).
TOOL_URL="https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage"
TOOL_SHA256="ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"

rm -rf "$WORK"                      # only this script's own build folder
mkdir -p "$WORK" "$ROOT/dist"

echo "1/3  Bundling LuxTunes with PyInstaller"
pyinstaller --noconfirm --clean --name luxtunes \
    --distpath "$WORK/dist" --workpath "$WORK/pyinstaller" --specpath "$WORK" \
    --collect-submodules luxtunes --collect-data luxtunes \
    "$HERE/launcher.py"

BUNDLE="$WORK/dist/luxtunes"
QT_CORE="$(find "$BUNDLE/_internal" -name 'libQt6Core.so.6' -print -quit)"
if [ -z "$QT_CORE" ]; then
    echo "Qt's libraries weren't found in the bundle." >&2
    exit 1
fi
QT_LIB="$(dirname "$QT_CORE")"
# The packages with compiled parts must be in the bundle (pure-Python ones
# are inside the executable, out of sight). Without cryptography, for one,
# Wi-Fi sync couldn't pair, so a missing part stops the build.
for part in "cryptography/hazmat/bindings/_rust*.so" "numpy" "PySide6"; do
    if ! compgen -G "$BUNDLE/_internal/$part" >/dev/null; then
        echo "$part isn't in the bundle: is it installed (pip install .) for this build?" >&2
        exit 1
    fi
done
# Qt's X11 plugin needs the XCB extension libraries (libxcb-cursor, -icccm,
# -keysyms, ...) and libxkbcommon, which many systems, minimal installs among
# them, don't have; without them LuxTunes can't open a window. So they come
# along, next to Qt's own libraries, where the plugin looks first, and in
# _internal for the libraries they need in turn. libxcb itself and libX11 come
# from the system, like the C library. A missing one stops the build, so a
# release never ships without it.
XCB_PLUGINS="$(find "$BUNDLE/_internal" \( -path '*/plugins/platforms/libqxcb.so' \
    -o -path '*/plugins/xcbglintegrations/*.so' \) -print)"
if ! echo "$XCB_PLUGINS" | grep -q 'libqxcb\.so$'; then
    echo "Qt's X11 plugin (libqxcb.so) wasn't found in the bundle." >&2
    exit 1
fi
x11_libs() {        # "name path" for each XCB extension or xkbcommon library needed
    # shellcheck disable=SC2086
    LD_LIBRARY_PATH="$QT_LIB" ldd $XCB_PLUGINS | awk '$1 ~ /^lib(xcb-|xkbcommon)/ {print $1, $3}' | sort -u
}
MISSING="$(x11_libs | awk '$2 == "not" {print $1}')"
if [ -n "$MISSING" ]; then
    echo "Qt's X11 plugin needs libraries that aren't installed:" $MISSING >&2
    echo "install them (see .github/workflows/release.yml) and build again." >&2
    exit 1
fi
x11_libs | while read -r name path; do
    case "$path" in "$BUNDLE"/*) continue ;; esac      # (already in the bundle)
    for dir in "$BUNDLE/_internal" "$QT_LIB"; do
        cp -L "$path" "$dir/$name"
    done
    echo "Bundled $path"
done
OUTSIDE="$(x11_libs | awk -v b="$BUNDLE/" 'index($2, b) != 1 {print $1}')"
if [ -n "$OUTSIDE" ]; then
    echo "These didn't end up in the bundle:" $OUTSIDE >&2
    exit 1
fi

echo "2/3  Making the AppDir"
mkdir -p "$APPDIR/usr/lib"
cp -a "$BUNDLE" "$APPDIR/usr/lib/luxtunes"
install -m 755 "$HERE/AppRun" "$APPDIR/AppRun"
# FFmpeg, in usr/lib/ffmpeg, where LuxTunes looks when none is installed
# (core/paths.py, find_program).
FFMPEG_CACHE="$ROOT/build/ffmpeg/$(sha256sum "$HERE/build_ffmpeg.sh" | cut -c1-16)"
if [ ! -x "$FFMPEG_CACHE/ffmpeg" ] || [ ! -x "$FFMPEG_CACHE/ffprobe" ]; then
    echo "     Building FFmpeg (once; it's kept in build/ffmpeg)"
    rm -rf "$ROOT/build/ffmpeg"             # an older FFmpeg's build
    bash "$HERE/build_ffmpeg.sh" "$FFMPEG_CACHE"
fi
cp -a "$FFMPEG_CACHE" "$APPDIR/usr/lib/ffmpeg"
cp "$HERE/luxtunes.desktop" "$APPDIR/luxtunes.desktop"
cp "$ROOT/src/luxtunes/resources/luxtunes-256.png" "$APPDIR/luxtunes.png"
ln -s luxtunes.png "$APPDIR/.DirIcon"

echo "3/3  Packing the AppImage"
TOOL="$WORK/appimagetool"
curl -fsSL -o "$TOOL" "$TOOL_URL"
echo "$TOOL_SHA256  $TOOL" | sha256sum -c --quiet - || {
    echo "appimagetool's checksum doesn't match: not using it." >&2
    exit 1
}
chmod +x "$TOOL"
ARCH=x86_64 "$TOOL" --appimage-extract-and-run "$APPDIR" "$OUT"
echo "Built $OUT"
