#!/bin/sh
set -eu
umask 022

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PACKAGE_NAME=rar-incremental-updater
VERSION=1.0.2
ARCH=$(dpkg --print-architecture)

if ! command -v pyinstaller >/dev/null 2>&1; then
    echo "Error: PyInstaller is required. Install it with: python3 -m pip install PyInstaller" >&2
    exit 1
fi
if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "Error: dpkg-deb is required. Install it with: sudo apt install dpkg-dev" >&2
    exit 1
fi
if [ ! -f "$SCRIPT_DIR/app_icon.png" ]; then
    echo "Error: Required app icon not found: $SCRIPT_DIR/app_icon.png" >&2
    exit 1
fi
BUILD_ROOT=$(mktemp -d "${TMPDIR:-/tmp}/${PACKAGE_NAME}.XXXXXX")
trap 'rm -rf -- "$BUILD_ROOT"' EXIT HUP INT TERM
PACKAGE_ROOT="$BUILD_ROOT/package"

pyinstaller --clean --noconfirm --onefile --windowed \
    --name RAR_Incremental_Updater \
    --add-data "$SCRIPT_DIR/app_icon.png:." \
    --distpath "$BUILD_ROOT/dist" \
    --workpath "$BUILD_ROOT/work" \
    --specpath "$BUILD_ROOT" \
    "$SCRIPT_DIR/RAR_Incremental_Updater_GUI.py"

EXECUTABLE="$BUILD_ROOT/dist/RAR_Incremental_Updater"
if [ ! -x "$EXECUTABLE" ]; then
    echo "Error: PyInstaller did not produce the expected executable." >&2
    exit 1
fi

mkdir -p \
    "$PACKAGE_ROOT/DEBIAN" \
    "$PACKAGE_ROOT/opt/$PACKAGE_NAME" \
    "$PACKAGE_ROOT/usr/bin" \
    "$PACKAGE_ROOT/usr/share/pixmaps" \
    "$PACKAGE_ROOT/usr/share/applications"
install -m 0755 "$EXECUTABLE" \
    "$PACKAGE_ROOT/opt/$PACKAGE_NAME/RAR_Incremental_Updater"
install -m 0644 "$SCRIPT_DIR/app_icon.png" \
    "$PACKAGE_ROOT/usr/share/pixmaps/rar-incremental-updater.png"

cat > "$PACKAGE_ROOT/usr/share/applications/rar-incremental-updater.desktop" <<'DESKTOP'
[Desktop Entry]
Version=1.0
Type=Application
Name=RAR Incremental Updater
Comment=Create and browse incremental RAR backups
Exec=rar-incremental-updater
Icon=rar-incremental-updater
Terminal=false
Categories=Utility;Archiving;
StartupNotify=true
DESKTOP
chmod 0644 "$PACKAGE_ROOT/usr/share/applications/rar-incremental-updater.desktop"

cat > "$PACKAGE_ROOT/usr/bin/rar-incremental-updater" <<'LAUNCHER'
#!/bin/sh
exec /opt/rar-incremental-updater/RAR_Incremental_Updater "$@"
LAUNCHER
chmod 0755 "$PACKAGE_ROOT/usr/bin/rar-incremental-updater"

cat > "$PACKAGE_ROOT/DEBIAN/control" <<CONTROL
Package: $PACKAGE_NAME
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Depends: libc6, zlib1g, rar
Maintainer: Local Package Builder <builder@localhost>
Description: GUI for managing incremental RAR backups
 A PySide6 desktop application for updating and browsing RAR archives.
CONTROL

OUTPUT_DIR="$SCRIPT_DIR/dist"
mkdir -p "$OUTPUT_DIR"
OUTPUT="$OUTPUT_DIR/${PACKAGE_NAME}_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "$PACKAGE_ROOT" "$OUTPUT"
printf 'Created %s\n' "$OUTPUT"
