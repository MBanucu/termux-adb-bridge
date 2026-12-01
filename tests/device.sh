#!/usr/bin/env bash
# Record the RUN_COMMAND refusal proof on one phone.
#
#   DEVICE_HOST_APK=tests/out/device-host-debug.apk \
#   DEVICE_HOST_TEST_APK=tests/out/device-host-debug-androidTest.apk \
#   tests/device.sh
#
# The fast tier is the host JVM suite (`./gradlew :termux-result:test
# :termux-run-command:test`). This tier needs a real phone, a running Termux
# and the screenstream helper; without one it exits 3, never 0.
#
# Before touching the phone run `phone-prepare --json --stay-on` (AGENTS.md)
# and leave the device unlocked. Termux must have allow-external-apps=true
# once so the suite can snapshot the exact file it will restore; the run
# turns it off, proves the refusal, and puts it back. A Termux-side watchdog
# restores on a host-created /sdcard signal (with a timeout fallback).
set -euo pipefail
# The restore state holds the exact bytes of Termux's private properties file.
umask 077

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ADB="${ADB:-adb}"
SCREENSTREAM_VERSION="0.6.0"
SCREENSTREAM_CLIENT_VERSION="0.6.0"
SCREENSTREAM_SHA256="ef501f8cad16abb2da2dd3e37c88be68dd34eb5045fa6845d1ec93fd6344ed76"
SCREENSTREAM_URL="https://github.com/MBanucu/screenstream/releases/download/v${SCREENSTREAM_VERSION}/screenstream-${SCREENSTREAM_VERSION}.apk"

usage() {
  cat <<'EOF'
usage: tests/device.sh

Environment:
  PHONE_SERIAL / ANDROID_SERIAL  pick one adb transport
  DEVICE_HOST_APK                debug proof-host APK
                                 (default: device-host/build/outputs/apk/debug/device-host-debug.apk)
  DEVICE_HOST_TEST_APK           debug instrumentation APK
                                 (default: device-host/build/outputs/apk/androidTest/debug/device-host-debug-androidTest.apk)
  SCREENSTREAM_APK               local pinned 0.6.0 APK
  ADB                            adb executable (default: adb)
  RUN_ID                         run folder name (default: UTC timestamp-pid)
  DEVICE_TIMEOUT                 host result timeout in seconds (default: 30)
  DEVICE_WATCHDOG_TIMEOUT        in-Termux restore fallback in seconds (default: 180)

Exit codes: 0 passed, 1 test or restore failed, 2 setup error,
            3 no authorized adb device (a documented skip, never a pass).
EOF
}

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  "") ;;
  *) echo "error: unknown argument: $1" >&2; usage >&2; exit 2 ;;
esac

pick_serial() {
  local requested="${PHONE_SERIAL:-${ANDROID_SERIAL:-}}"
  local devices count usb
  if ! command -v "$ADB" >/dev/null 2>&1; then
    return 1
  fi
  devices="$("$ADB" devices 2>/dev/null | awk 'NR > 1 && $2 == "device" { print $1 }')" || return 1
  if [ -n "$requested" ]; then
    if printf '%s\n' "$devices" | grep -Fxq "$requested"; then
      printf '%s\n' "$requested"
      return 0
    fi
    return 1
  fi
  count=$(printf '%s\n' "$devices" | grep -c . || true)
  case "$count" in
    0) return 1 ;;
    1) printf '%s\n' "$devices"; return 0 ;;
  esac
  # Two transports to the same phone are normal (USB and Wi-Fi). Prefer USB,
  # as phone-cmd does; PHONE_SERIAL overrides the choice.
  usb=$(printf '%s\n' "$devices" | grep -v ':' | head -n 1 || true)
  if [ -n "$usb" ]; then
    echo "note: more than one adb transport; using $usb (set PHONE_SERIAL to choose)" >&2
    printf '%s\n' "$usb"
  else
    echo "note: more than one adb transport; using $(printf '%s\n' "$devices" | head -n 1) (set PHONE_SERIAL to choose)" >&2
    printf '%s\n' "$devices" | head -n 1
  fi
}

if ! SERIAL="$(pick_serial)"; then
  echo "SKIP: no authorized adb device; the on-device tier needs a phone." >&2
  echo "      Connect one (or set PHONE_SERIAL). Exit 3 is a skip, not a pass." >&2
  exit 3
fi

RUN_ID="${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)-$$}"
OUT="$ROOT/tests/out/$RUN_ID"
RESTORE_DIR="$ROOT/tests/out/.restore/$RUN_ID"
RESTORE_STATE="$RESTORE_DIR/state.json"
mkdir -p "$OUT" "$RESTORE_DIR"

HOST_APK="${DEVICE_HOST_APK:-${HOST_APK:-$ROOT/device-host/build/outputs/apk/debug/device-host-debug.apk}}"
HOST_TEST_APK="${DEVICE_HOST_TEST_APK:-${HOST_TEST_APK:-$ROOT/device-host/build/outputs/apk/androidTest/debug/device-host-debug-androidTest.apk}}"
if [ ! -f "$HOST_APK" ] || [ ! -f "$HOST_TEST_APK" ]; then
  cat >&2 <<EOF
error: the proof APK is missing:
  host: $HOST_APK
  test: $HOST_TEST_APK
  Download the CI artifacts:
    gh run download --name device-host-debug --dir tests/out
    DEVICE_HOST_APK=tests/out/device-host-debug.apk \\
    DEVICE_HOST_TEST_APK=tests/out/device-host-debug-androidTest.apk \\
    tests/device.sh
  Or build them on a host with an Android SDK:
    ./gradlew :device-host:assembleDebug :device-host:assembleDebugAndroidTest
EOF
  exit 2
fi

CACHE="$ROOT/tests/out/.cache"
SS_APK="${SCREENSTREAM_APK:-$CACHE/screenstream-${SCREENSTREAM_VERSION}.apk}"
download() {
  local url="$1" target="$2" temporary="$2.tmp"
  rm -f "$temporary"
  if command -v curl >/dev/null 2>&1; then
    curl -fL --retry 3 --connect-timeout 20 -o "$temporary" "$url" || {
      rm -f "$temporary"
      return 1
    }
  elif command -v wget >/dev/null 2>&1; then
    wget -O "$temporary" "$url" || {
      rm -f "$temporary"
      return 1
    }
  else
    echo "error: neither curl nor wget is available to fetch $url" >&2
    return 1
  fi
  mv "$temporary" "$target"
}
sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{ print $1 }'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{ print $1 }'
  else
    echo "error: no sha256 tool (sha256sum or shasum)" >&2
    return 1
  fi
}

if [ ! -f "$SS_APK" ]; then
  mkdir -p "$(dirname "$SS_APK")"
  echo "downloading screenstream ${SCREENSTREAM_VERSION} from GitHub releases" >&2
  if ! download "$SCREENSTREAM_URL" "$SS_APK"; then
    echo "error: could not download $SCREENSTREAM_URL" >&2
    exit 2
  fi
fi
if ! actual="$(sha256_file "$SS_APK")"; then
  exit 2
fi
if [ "$actual" != "$SCREENSTREAM_SHA256" ]; then
  cat >&2 <<EOF
error: screenstream APK sha256 is $actual
       the released ${SCREENSTREAM_VERSION} pin is $SCREENSTREAM_SHA256
EOF
  exit 2
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "error: python3 is required for the screenstream run helper" >&2
  exit 2
fi
if ! python3 - "$SCREENSTREAM_CLIENT_VERSION" <<'PY'
import importlib.metadata
import sys

wanted = sys.argv[1]
try:
    found = importlib.metadata.version("screenstream-client")
except importlib.metadata.PackageNotFoundError:
    raise SystemExit("screenstream-client is not installed")
if found != wanted:
    raise SystemExit("screenstream-client %s is not the released %s" % (found, wanted))
from screenstream_client.run import Run  # noqa: F401
PY
then
  cat >&2 <<EOF
error: install the released screenstream run helper:
  python3 -m pip install screenstream-client==${SCREENSTREAM_CLIENT_VERSION}
EOF
  exit 2
fi

on_exit() {
  local rc=$?
  trap - EXIT INT TERM
  if [ -f "$RESTORE_STATE" ]; then
    if ! python3 "$ROOT/tests/device_restore.py" --state "$RESTORE_STATE"; then
      echo "warning: the automatic restore did not finish" >&2
      echo "         state: $RESTORE_STATE" >&2
      # A pass whose restore failed is not a pass: the phone is still changed.
      if [ "$rc" -eq 0 ]; then rc=1; fi
    fi
  fi
  exit "$rc"
}
trap on_exit EXIT
# A signal is not a pass either; exit() lets the EXIT trap restore the phone.
trap 'exit 130' INT
trap 'exit 143' TERM

echo "device tier: serial=$SERIAL"
echo "             run=$OUT"
echo "             host=$HOST_APK"
echo "             test=$HOST_TEST_APK"
echo "note: the phone must be unlocked and Termux running; phone-prepare --json --stay-on first." >&2

set +e
python3 "$ROOT/tests/device_run.py" \
  --serial "$SERIAL" \
  --out "$OUT" \
  --host-apk "$HOST_APK" \
  --host-test-apk "$HOST_TEST_APK" \
  --screenstream-apk "$SS_APK" \
  --restore-state "$RESTORE_STATE" \
  --adb "$ADB" \
  --timeout "${DEVICE_TIMEOUT:-30}" \
  --watchdog-timeout "${DEVICE_WATCHDOG_TIMEOUT:-180}"
rc=$?
set -e
exit "$rc"
