#!/bin/bash
# Build from the repository root with native tools and a stable Rust toolchain.
set -euo pipefail
set -x
cd "$(dirname "$0")/.."
export MACOSX_DEPLOYMENT_TARGET=14.0
mkdir -p build dist
cargo build --locked --release --manifest-path native/service/Cargo.toml
cargo build --locked --release --manifest-path native/parser/Cargo.toml
bash native/build-video-macos.sh
cargo run --locked --release --manifest-path native/service/Cargo.toml --example stage
cargo build --locked --release --manifest-path native/Cargo.toml
codesign --force --sign - build/native-package/worker/smartbox-video
codesign --force --sign - build/native-package/worker/smartbox-service
codesign --force --sign - build/native-package/worker/smartbox-parser
codesign --force --sign - build/native-package/worker/libpdfium.dylib
swiftc -O native/macos/ocr.swift -o build/native-package/worker/smartbox-ocr
codesign --force --sign - build/native-package/worker/smartbox-ocr
stage=$(mktemp -d "$PWD/build/dmg.XXXXXXXX")
app="$stage/SmartBox.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp native/target/release/smartbox-native "$app/Contents/MacOS/SmartBox"
cp build/SmartBox.icns "$app/Contents/Resources/"
cp native/macos/Info.plist "$app/Contents/"
ditto build/native-package/worker "$app/Contents/Resources/worker"
ln -s /Applications "$stage/Applications"
plutil -lint "$app/Contents/Info.plist"
codesign --force --sign - "$app"
codesign --verify --deep --strict --verbose=2 "$app"
SMARTBOX_TEST_WORKER="$app/Contents/Resources/worker" SMARTBOX_TEST_APP="$app/Contents/MacOS/SmartBox" \
  cargo test --release --locked --manifest-path native/service/Cargo.toml --test desktop packaged:: -- --ignored --test-threads=1 --nocapture
file="SmartBox-1.1.0-macOS-$(uname -m).dmg"
hdiutil create -ov -format UDZO -volname SmartBox -srcfolder "$stage" "dist/$file"
hdiutil verify "dist/$file"
(cd dist && shasum -a 256 "$file" > "$file.sha256")
