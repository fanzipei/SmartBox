#!/bin/bash
# Run on a native Apple Silicon or Intel Mac with Python deps installed.
set -euo pipefail
set -x
cd "$(dirname "$0")/.."
export MACOSX_DEPLOYMENT_TARGET=14.0
export PYO3_PYTHON="$(command -v python)"
mkdir -p build/engine dist
python - <<'PY'
from PIL import Image
from pathlib import Path
icon=Image.open("web/smartbox.png").convert("RGBA")
Path("desktop/menubar.rgba").write_bytes(icon.resize((36,36),Image.Resampling.LANCZOS).tobytes())
icon.save("build/SmartBox.icns",format="ICNS")
PY
cargo build --locked --release --manifest-path native/Cargo.toml
RUSTFLAGS="-C link-arg=-undefined -C link-arg=dynamic_lookup" cargo build --locked --release --manifest-path native/engine/Cargo.toml
cp native/engine/target/release/libsmartbox_engine.dylib build/engine/smartbox_engine.so
codesign --force --sign - build/engine/smartbox_engine.so
python -m PyInstaller --noconfirm --distpath build/rust-package --workpath build/native-py native/worker.spec
swiftc -O native/macos/ocr.swift -o build/rust-package/worker/smartbox-ocr
codesign --force --sign - build/rust-package/worker/smartbox-ocr
stage=$(mktemp -d "$PWD/build/dmg.XXXXXXXX")
app="$stage/SmartBox.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp native/target/release/smartbox-native "$app/Contents/MacOS/SmartBox"
cp build/SmartBox.icns "$app/Contents/Resources/"
cp native/macos/Info.plist "$app/Contents/"
ditto build/rust-package/worker "$app/Contents/Resources/worker"
ln -s /Applications "$stage/Applications"
plutil -lint "$app/Contents/Info.plist"
codesign --force --sign - "$app"
codesign --verify --deep --strict --verbose=2 "$app"
export PYTHONPATH="$PWD/build/engine"
python -B tools/bench_release.py
python -B tools/check_release.py "$app/Contents/Resources/worker"
python -B tools/test_mac_launch.py "$app"
file="SmartBox-1.0.1-macOS-$(uname -m).dmg"
hdiutil create -ov -format UDZO -volname SmartBox -srcfolder "$stage" "dist/$file"
hdiutil verify "dist/$file"
(cd dist && shasum -a 256 "$file" > "$file.sha256")
