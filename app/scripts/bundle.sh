#!/bin/sh
# Build Skyhand.app and FixtureApp.app into app/build/.
#
#   scripts/bundle.sh                  release build, ad-hoc signature
#   SKYHAND_CONFIG=debug scripts/bundle.sh debug build (faster, smaller disk use)
#   SKYHAND_SIGN_ID="Developer ID Application: Name (TEAMID)" scripts/bundle.sh
#                                      Developer ID signature with hardened runtime
#                                      and a secure timestamp (ready to notarize)
#   SKYHAND_BRAIN=0 scripts/bundle.sh  skip the bundled brain (development: the app
#                                      then uses the repo's .venv, as before)
#   SKYHAND_NOTARY_PROFILE=name scripts/bundle.sh
#                                      also notarize and staple the .dmg, with a
#                                      profile saved by `xcrun notarytool store-credentials`
#
# Release output: build/Skyhand.app (with the brain inside, so users need no
# Python) and build/Skyhand-<version>.dmg. Nothing is uploaded unless
# SKYHAND_NOTARY_PROFILE is set.
set -eu
cd "$(dirname "$0")/.."

CONFIG="${SKYHAND_CONFIG:-release}"
SIGN_ID="${SKYHAND_SIGN_ID:-}"
OUT="build"

echo "==> swift build -c $CONFIG (SkyhandApp, FixtureApp, skyhand-client)"
swift build -c "$CONFIG" --product SkyhandApp
swift build -c "$CONFIG" --product FixtureApp
swift build -c "$CONFIG" --product skyhand-client
BIN="$(swift build -c "$CONFIG" --show-bin-path)"

sign() {  # sign one file or bundle: Developer ID + timestamp, or ad hoc
  ents="$1"; shift
  if [ -n "$SIGN_ID" ]; then
    codesign --force --options runtime --timestamp ${ents:+--entitlements "$ents"} --sign "$SIGN_ID" "$@"
  else
    codesign --force --options runtime ${ents:+--entitlements "$ents"} --sign - "$@"
  fi
}

BRAIN_SRC="../build/macos/dist/brain"
if [ "${SKYHAND_BRAIN:-1}" = "1" ]; then
  echo "==> brain (Python, PyInstaller)"
  ../packaging/macos/build-brain.sh
fi

make_app() {
  name="$1"; exe="$2"; plist="$3"; ents="$4"; icon="${5:-}"
  app="$OUT/$name.app"
  rm -rf "$app"
  mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
  cp "$BIN/$exe" "$app/Contents/MacOS/$name"
  cp "$plist" "$app/Contents/Info.plist"
  if [ -n "$icon" ]; then
    cp "$icon" "$app/Contents/Resources/$(basename "$icon")"
  fi
  printf 'APPL????' > "$app/Contents/PkgInfo"
  if [ "$name" = "Skyhand" ]; then
    cp ../LICENSE "$app/Contents/Resources/LICENSE.txt"
    cp ../THIRD_PARTY_NOTICES.md "$app/Contents/Resources/THIRD_PARTY_NOTICES.md"
  fi
  if [ "$name" = "Skyhand" ] && [ "${SKYHAND_BRAIN:-1}" = "1" ]; then
    # The brain inside the app: every Mach-O signed first, inside out, then the app.
    cp -R "$BRAIN_SRC" "$app/Contents/Resources/brain"
    find "$app/Contents/Resources/brain" -type f \( -name '*.so' -o -name '*.dylib' -o -perm -u+x \) | while read -r f; do
      if file "$f" | grep -q 'Mach-O'; then sign Resources/Brain.entitlements "$f"; fi
    done
  fi
  if [ -n "$SIGN_ID" ]; then
    codesign --force --options runtime --timestamp --entitlements "$ents" --sign "$SIGN_ID" "$app"
  else
    codesign --force --options runtime --entitlements "$ents" --sign - "$app"
  fi
  codesign --verify --strict "$app"
  echo "    built $app ($(codesign -dv "$app" 2>&1 | grep -E '^(Identifier|Signature)' | tr '\n' ' '))"
}

mkdir -p "$OUT"
ICON=""; [ -f Resources/AppIcon.icns ] && ICON=Resources/AppIcon.icns  # optional: added once the Skyhand icon is ready
make_app "Skyhand" SkyhandApp Resources/Skyhand-Info.plist Resources/Skyhand.entitlements "$ICON"
make_app "FixtureApp" FixtureApp Resources/FixtureApp-Info.plist Resources/FixtureApp.entitlements
# Headless client next to the apps, same signature.
cp "$BIN/skyhand-client" "$OUT/skyhand-client"
if [ -n "$SIGN_ID" ]; then
  codesign --force --options runtime --timestamp --sign "$SIGN_ID" "$OUT/skyhand-client"
else
  codesign --force --options runtime --sign - "$OUT/skyhand-client"
fi

plutil -lint "$OUT/Skyhand.app/Contents/Info.plist" "$OUT/FixtureApp.app/Contents/Info.plist" >/dev/null

# The disk image people download: Skyhand.app and a link to Applications.
VERSION="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' Resources/Skyhand-Info.plist)"
DMG="$OUT/Skyhand-$VERSION.dmg"
STAGE="$(mktemp -d)"
cp -R "$OUT/Skyhand.app" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
hdiutil create -quiet -volname "Skyhand" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
rm -rf "$STAGE"
if [ -n "$SIGN_ID" ]; then codesign --force --timestamp --sign "$SIGN_ID" "$DMG"; fi
if [ -n "${SKYHAND_NOTARY_PROFILE:-}" ]; then
  echo "==> notarizing $DMG"
  xcrun notarytool submit "$DMG" --keychain-profile "$SKYHAND_NOTARY_PROFILE" --wait
  xcrun stapler staple "$DMG"
fi
echo "==> disk image: $DMG"
echo "==> done: $OUT/Skyhand.app $OUT/FixtureApp.app $OUT/skyhand-client"
if [ -z "$SIGN_ID" ]; then
  echo "    ad-hoc signed; set SKYHAND_SIGN_ID to sign with a Developer ID (then notarize with xcrun notarytool)"
fi
