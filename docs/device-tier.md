# The on-device refusal proof

`tests/device.sh` is the phone tier for issue #9. It installs a small proof
host and its instrumentation APK. Both consume the released
`io.github.mbanucu:termux-run-command:0.1.0` artifact, so the proof goes
through the same API an adopter gets from Maven Central, not through a project
dependency. The run is recorded with screenstream's released `Run` helper
(`record=True`, `ui_record=True`).

The host JVM suites stay the fast tier. This tier needs a real phone and is a
documented skip, exit 3, when adb cannot see one.

## What it proves

| scenario | exact assertion |
|---|---|
| `allow_external_off` | Termux 0.118.3 refuses before the shell starts. `TermuxResult.errCode` is `2`, `exitCode` is `null`, stdout and stderr are empty, `line` is `null`, `ok()` is false, `values` is empty, `summary()` is ``no RESULT line: Error Code: `2` ``, and `errmsg` is exactly the compiled 0.118.3 text below. |
| `permission_revoked` | With `com.termux.permission.RUN_COMMAND` revoked, `TermuxChecks.hasRunCommandPermission` is false, `problem()` is exactly `missing com.termux.permission.RUN_COMMAND; run: adb shell pm grant io.github.mbanucu.termux.devicetest com.termux.permission.RUN_COMMAND`, `TermuxCommand.trySend()` returns false, `send()` throws `java.lang.SecurityException` naming the permission, and no result arrives. |
| `version_below_supported` | A test-only `Context`/`PackageManager` reports `com.termux` at `0.108.0`. `TermuxChecks.termuxVersion` is exactly `0.108.0`, `TermuxContract.minorOf` is 108, `TermuxChecks.supportsResult` is false, the `0.109.0` boundary is true, and the host's exact gate sentence is `Termux 0.108.0 is below 0.109; RUN_COMMAND cannot return a result bundle`. The real Termux package is neither replaced nor modified. |
| `success` | The control: property on and permission granted. `errCode` is `-1`, `exitCode` is `0`, `ok()` is true, `line` is `device_test=ok`, `values` is exactly `{device_test=ok}`, stdout is exactly `RESULT device_test=ok\n`, and stderr/errmsg are empty. |

The allow-off `errmsg` is exactly:

````text
Error Code: `2`
Error Message:
```
RunCommandService requires `allow-external-apps` property to be set to `true` in `~/.termux/termux.properties` file.
```
````

Termux's `RunCommandService` passes its own log tag as the API name and
`Errno.ERRNO_FAILED` (`Activity.RESULT_FIRST_USER + 1`, i.e. 2) as the code;
`TermuxFileUtils.getUnExpandedTermuxPath` shortens the home path to `~`.

## Why there is no "Allow external apps" tap

Termux 0.118.3 has no such preference. `allow-external-apps` is a key in
`~/.termux/termux.properties`; the only in-app controls are the terminal and
`termux-reload-settings`. The issue's selector (`tap-text "Allow external
apps"`) is based on third-party instructions, not on Termux's settings screen.

The suite therefore:

1. records the real Termux Settings screen and uses a selector-based
   `expect-gone "text=Allow external apps"` to document that the row is absent;
2. records the Android app-permission screen for the host with
   `tap-text "Permissions"` (and, when the ROM exposes it, the
   `Run commands in Termux environment` detail);
3. changes `allow-external-apps` through the actual property file, which is the
   mechanism Termux documents.

No coordinate tap and no fake selector is used. If a future Termux adds the
preference, the `expect-gone` note tells us to revisit this.

## Before the run

- The phone is unlocked and Termux 0.118.3 is running. The result-bundle floor
  is 0.109, but the exact allow-off text below is the 0.118.3 string, so
  another version fails loudly instead of matching it. Run
  `phone-prepare --json --stay-on` first, as `AGENTS.md` says.
- `allow-external-apps=true` is set once. The suite cannot call `RUN_COMMAND`
  to snapshot the file before that, so it refuses to start otherwise and
  prints the exact one-line setup command:
  `echo 'allow-external-apps=true' >> ~/.termux/termux.properties && termux-reload-settings`.
- Termux has storage access (`termux-setup-storage`) if the host-signal
  watchdog should use `/sdcard`. Without it the watchdog still restores on its
  timeout, but the run records a note.
- `screenstream-client==0.6.0` is installed:
  `python3 -m pip install screenstream-client==0.6.0`.
- CI uploads both proof APKs as the `device-host-debug` artifact:
  `gh run download --name device-host-debug --dir tests/out`
  or build them on a host with
  `./gradlew :device-host:assembleDebug :device-host:assembleDebugAndroidTest`.

## Run on the XPLORE 2

The phone used for the recorded run is the XPLORE 2 on USB, serial
`XPLO2EEA0001541`:

```sh
gh run download --name device-host-debug --dir tests/out

PHONE_SERIAL=XPLO2EEA0001541 \
DEVICE_HOST_APK=tests/out/device-host-debug.apk \
DEVICE_HOST_TEST_APK=tests/out/device-host-debug-androidTest.apk \
tests/device.sh
```

Without `PHONE_SERIAL` the script uses the only device, or prefers the USB
transport when USB and Wi-Fi are both attached. It downloads the pinned
screenstream 0.6.0 APK and checks
`ef501f8cad16abb2da2dd3e37c88be68dd34eb5045fa6845d1ec93fd6344ed76`
before installing it.

The successful run prints these exact PASS lines (they are also written to
`files/proof.log` inside the host APK and copied into `device-evidence.json`):

```text
PASS allow-external-apps off: errCode=2, exitCode=null, errmsg=<exact 0.118.3 text>, summary=no RESULT line: Error Code: `2`
PASS success: errCode=-1, exitCode=0, line=device_test=ok
PASS missing RUN_COMMAND permission: problem=<exact>, trySend=false, send=SecurityException(com.termux.permission.RUN_COMMAND)
PASS version gate: fake=0.108.0 supportsResult=false; 0.109.0 supportsResult=true
```

The run also writes `run.json` with `contract: 1` and an MP4 per screenstream's
[`docs/e2e.md`](https://github.com/MBanucu/screenstream/blob/main/docs/e2e.md).

Exit codes:

- `0`: the recorded run passed and the phone was restored;
- `1`: a scenario, recording or restore failed. A restore that fails after an
  otherwise passing run also exits `1`, so a green result cannot leave the
  phone changed;
- `2`: setup is incomplete (missing APK, client or Python);
- `3`: no authorized adb device. This is the CI path and a skip, never a pass.

## What is restored, and how

The recorder snapshots these before changing anything:

- the exact bytes of `~/.termux/termux.properties`, with SHA-256;
- whether the host holds `com.termux.permission.RUN_COMMAND`;
- whether the proof host and its test APK were already installed.

It restores:

- the exact `termux.properties` bytes, verified by SHA-256, and
  `allow-external-apps=true` in the parsed file;
- the RUN_COMMAND permission to its original granted/revoked state;
- the proof host and test APK are uninstalled when this run installed them;
- the in-Termux watchdog/restore scripts and the `/sdcard` marker directory;
- an open screenstream run is stopped, which restores its projection app-op
  and accessibility settings.

The shell trap removes `state.json` after a successful restore. If any restore
step still has an error, the proof APKs are deliberately left installed and the
state file is kept: the host is the only app that can read and verify Termux's
private file, so the retry needs it. The trap runs the restore again
immediately; a person can rerun it later with
`python3 tests/device_restore.py --state <state.json>`.

It does not restore the Termux installation, the screenstream APK installation,
or a proof-host APK that was already installed before the run (the debug APK
replaces it).

### The watchdog

The host cannot call `RUN_COMMAND` while `allow-external-apps` is off, so a
host-side trap alone cannot recover. Before turning the property off, the suite
writes two scripts into Termux's home through `RUN_COMMAND`:

- `~/.termux/device-test-watchdog.sh` waits for
  `/sdcard/Download/termux-adb-bridge-device-test/<run>/restore`. The host
  creates that file with `adb shell touch` after the refusal scenario. The
  watchdog writes the exact recorded bytes back itself, runs
  `termux-reload-settings`, and writes the resulting SHA-256 to the `restored`
  marker;
- `~/.termux/device-test-restore.sh` holds the same bytes as a manual recovery
  path if Termux was force-stopped; the watchdog does not depend on it.

If the host dies or Termux cannot write `/sdcard`, the watchdog restores after
`DEVICE_WATCHDOG_TIMEOUT` seconds (default 180) instead. The recorder waits for
the marker and verifies the SHA-256 before continuing; it never treats the
property as restored because a signal was sent.

The shell `EXIT`/`INT`/`TERM` trap also calls `tests/device_restore.py` with the
state file. That process is the second chance when the recorder itself dies: it
signals the watchdog, temporarily grants the host permission if needed, waits
for the exact bytes, stops an open screenstream run, and puts the RUN_COMMAND
permission back. If the property cannot be read through `RUN_COMMAND` (because
allow is still off), it waits for the watchdog.

Do not force-stop Termux during the run: that kills the watchdog. If the host
machine dies, the watchdog still restores after its timeout. If Termux was
force-stopped and the property is still off, open Termux and run:

```sh
sh ~/.termux/device-test-restore.sh
```

If the script is gone, restore the file by hand from the host's saved state;
the state file is under `tests/out/.restore/<run>/state.json` and holds the
original bytes as base64. Only a failed restore keeps that file.

## Artifacts

`tests/out/<run>/` contains:

- `run.json` (`contract: 1`), `screen.mp4`, `screen.frames.csv` from
  screenstream;
- `index.csv`, `events.ndjson`, `actions.jsonl` and the one-shot
  `snapshot-*.json` files from the UI recording;
- `device-<scenario>.json` for the proof host's reports;
- `device-evidence.json` with the scenario results, the exact PASS lines,
  Termux version, property hashes before/after, permission before/after, host
  install state, restore status and notes.

The original properties bytes are not copied into the run folder. The evidence
contains only their SHA-256.

## Limits

- The version gate is proven at the PackageManager boundary with a test-only
  context; this run does not install or replace an old Termux. That is the
  honest way to exercise the `supportsResult` branch without changing the
  phone's Termux.
- The Android permission UI is ROM-dependent. The deterministic grant/revoke
  uses `pm`; the screen recording is evidence, not the switch that changes it.
- The screen recording captures the phone screen for the duration of the run.
  Notifications visible then are in the MP4.
- The helper installs the pinned screenstream 0.6.0 APK and the proof host; it
  restores their settings, not the screenstream installation state.

## CI

`CI` runs the device-free tests, the release-script tests, the contract guard,
the publication-metadata tasks, and compiles both proof APKs. It also runs
`tests/device.sh` without a phone and requires exit 3, so the device tier is a
documented skip rather than a silent pass.
