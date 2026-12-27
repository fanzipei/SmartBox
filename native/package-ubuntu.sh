#!/bin/bash
# Build on Ubuntu 24.04 amd64 with native/ubuntu/requirements.txt installed.
set -euo pipefail
cd "$(dirname "$0")/.."
test "$(dpkg --print-architecture)" = amd64
mkdir -p build dist
python - <<'PY'
from PIL import Image
from pathlib import Path
im=Image.open("web/smartbox.png").convert("RGBA")
Path("desktop/menubar.rgba").write_bytes(im.resize((36,36),Image.Resampling.LANCZOS).tobytes())
im.resize((256,256),Image.Resampling.LANCZOS).save('build/smartbox.png')
PY
cargo build --locked --release --manifest-path native/Cargo.toml
cargo build --locked --release --manifest-path native/service/Cargo.toml
cargo build --locked --release --manifest-path native/parser/Cargo.toml
python -B tools/stage_worker.py

stage=$(mktemp -d "$PWD/build/debian.XXXXXXXX")
app="$stage/opt/smartbox"
mkdir -p "$stage/DEBIAN" "$stage/usr/bin" "$app"
install -m 755 native/target/release/smartbox-native "$app/smartbox"
cp -a build/native-package/worker "$app/"
ln -s /opt/smartbox/smartbox "$stage/usr/bin/smartbox"
desktop-file-validate native/ubuntu/smartbox.desktop
install -Dm644 native/ubuntu/smartbox.desktop "$stage/usr/share/applications/smartbox.desktop"
install -Dm644 build/smartbox.png "$stage/usr/share/icons/hicolor/256x256/apps/smartbox.png"
chmod 755 "$stage"
cat > "$stage/DEBIAN/control" <<EOF
Package: smartbox
Version: 1.1.0-1
Section: utils
Priority: optional
Architecture: amd64
Maintainer: SmartBox <fanzipei@users.noreply.github.com>
Homepage: https://github.com/fanzipei/SmartBox
Installed-Size: $(du -sk "$stage" | cut -f1)
Depends: libc6 (>= 2.39), libstdc++6, libssl3t64, libwebkit2gtk-4.1-0, libgtk-3-0t64, libayatana-appindicator3-1, libxdo3, xdg-utils, xdg-user-dirs, xdg-desktop-portal-gtk, gnome-keyring, ffmpeg, tesseract-ocr, tesseract-ocr-eng, tesseract-ocr-chi-sim
Recommends: fonts-noto-cjk
Description: SmartBox local document organizer
 Search, tag, index and extract information from local documents.
 Includes an isolated parser and supports local OCR.
EOF
file=smartbox_1.1.0-1_amd64.deb
dpkg-deb --root-owner-group --build "$stage" "dist/$file"
dpkg-deb --info "dist/$file"
(cd dist && sha256sum "$file" > "$file.sha256")
