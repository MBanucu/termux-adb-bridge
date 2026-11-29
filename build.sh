#!/usr/bin/env bash
# Build/sign com.termux.adbbridge on the phone itself, without Gradle.
#
# The aapt2/javac/d8/package/sign pipeline is third_party/termux-apkbuild,
# vendored verbatim and pinned at the version in
# third_party/termux-apkbuild/VERSION (see README "The Gradle-free build is a
# pinned tool"). This file keeps only what is specific to this repository: the
# manifest, the three source roots (the app plus its two library modules) and
# the signing identity. It used to carry its own copy of those steps.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
cd "$here"

apkbuild=$here/third_party/termux-apkbuild/bin/apkbuild
[ -x "$apkbuild" ] || {
    echo "missing $apkbuild; restore the vendored tool from third_party/termux-apkbuild/VERSION" >&2
    exit 1
}
"$apkbuild" version >/dev/null || exit 1
# javac runs at --release 8 with android.jar on the classpath, the tool's
# equivalent of -source 8 -target 8 -bootclasspath. JAVA_RELEASE is what doctor
# reports, so it names the level the build below actually uses.
export JAVA_RELEASE=8
# The resolved SDK, tools and Java level, so a broken toolchain names the path
# that is wrong instead of failing halfway through the build.
"$apkbuild" doctor

# The key lives outside out/ so rebuilds keep the same signature and
# `adb install -r` keeps working. Create it on first use, as before; it is
# git-ignored, so a fresh checkout gets its own.
export KEYSTORE=$here/keystore.jks
export KEY_ALIAS=bridge
export KEYSTORE_PASSWORD="${KEYSTORE_PASSWORD:-bridgepass}"
export KEY_PASSWORD="${KEY_PASSWORD:-$KEYSTORE_PASSWORD}"
if [ ! -f "$KEYSTORE" ]; then
    keytool -genkeypair -keystore "$KEYSTORE" -alias "$KEY_ALIAS" \
        -keyalg RSA -keysize 2048 -validity 10000 \
        -storepass "$KEYSTORE_PASSWORD" -keypass "$KEY_PASSWORD" \
        -dname "CN=Termux ADB Bridge, O=local" >/dev/null
fi

rm -rf out
mkdir -p out
"$apkbuild" apk \
    --manifest "$here/AndroidManifest.xml" \
    --sources "$here/src" \
    --sources "$here/termux-result/src/main/java" \
    --sources "$here/termux-run-command/src/main/java" \
    --out "$here/out/bridge.apk" \
    --min-sdk 21 --release 8

# Verify with the apksigner the build itself used, not one from PATH.
"$("$apkbuild" tool apksigner)" verify "$here/out/bridge.apk" && echo "SIGNED_OK"
ls -l "$here/out/bridge.apk"
