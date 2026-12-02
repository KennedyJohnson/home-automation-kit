#!/usr/bin/env bash
# Builds build/framekiosk.apk without Gradle (Linux, macOS, or Git Bash on Windows). Needs JDK 17 + Android build-tools 34 + platform 34.
# Install on the frame: adb install -r build/framekiosk.apk
set -euo pipefail
VERSION_CODE=7     # bump for every release: the frame updates itself only to a higher code
VERSION_NAME=1.6
cd "$(dirname "$0")"

# Point TOOLS (or ANDROID_HOME and JAVA_HOME) at your SDK and JDK.
if [ "$(uname -s)" = Linux ] || [ "$(uname -s)" = Darwin ]; then
  TOOLS=${TOOLS:-~/Tools}; EXE=""; BAT=""
else
  TOOLS=${TOOLS:-$HOME/Tools}; EXE=".exe"; BAT=".bat"
fi
KS_DEFAULT=$HOME/.android/framekiosk.keystore  # keep this file: updates must be signed with the same key
ANDROID_HOME="${ANDROID_HOME:-$TOOLS/android-sdk}"
JAVA_HOME="${JAVA_HOME:-$TOOLS/jdk17}"
export PATH="$JAVA_HOME/bin:$PATH"
BT="$ANDROID_HOME/build-tools/34.0.0"
JAR="$ANDROID_HOME/platforms/android-34/android.jar"
KS="${KIOSK_KEYSTORE:-$KS_DEFAULT}"   # outside the repo: never commit keys

rm -rf build && mkdir -p build/gen build/classes

"$BT/aapt2$EXE" compile --dir res -o build/res.zip
"$BT/aapt2$EXE" link -o build/base.apk -I "$JAR" --manifest AndroidManifest.xml build/res.zip \
  --java build/gen --min-sdk-version 21 --target-sdk-version 23 --version-code "$VERSION_CODE" --version-name "$VERSION_NAME"

javac -nowarn -source 8 -target 8 -classpath "$JAR" -d build/classes \
  src/com/example/framekiosk/*.java build/gen/com/example/framekiosk/R.java 2>&1 \
  | grep -v "^warning\|^Note\|bootstrap\|^1 warning" || true

"$BT/d8$BAT" --min-api 21 --lib "$JAR" --output build $(find build/classes -name '*.class')
(cd build && jar uf base.apk classes.dex)
"$BT/zipalign$EXE" -f 4 build/base.apk build/aligned.apk

if [ ! -f "$KS" ]; then
  mkdir -p "$(dirname "$KS")"
  keytool -genkeypair -keystore "$KS" -storepass framekiosk -keypass framekiosk -alias kiosk \
    -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Frame Kiosk" >/dev/null 2>&1
fi
"$BT/apksigner$BAT" sign --ks "$KS" --ks-pass pass:framekiosk --key-pass pass:framekiosk --out build/framekiosk.apk build/aligned.apk
# What the Pi offers the frame for over-Wi-Fi updates (deploy.sh copies both to the Pi).
printf '{"version_code": %s, "version_name": "%s", "sha256": "%s"}\n' "$VERSION_CODE" "$VERSION_NAME" \
  "$(sha256sum build/framekiosk.apk | cut -d' ' -f1)" > build/kiosk.json
echo "Built build/framekiosk.apk ($VERSION_NAME, code $VERSION_CODE)"
