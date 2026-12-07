#!/bin/zsh
set -eu
root=${0:a:h}
app="$root/WakeMove.app"
mkdir -p "$app/Contents/MacOS"
cp "$root/mac/Info.plist" "$app/Contents/Info.plist"
arch=$(uname -m)
xcrun swiftc -swift-version 5 -O -target "$arch-apple-macosx14.0" "$root"/mac/*.swift \
  -o "$app/Contents/MacOS/WakeMove"
xattr -cr "$app"
codesign --force --sign - "$app"
printf 'Built %s\n' "$app"
