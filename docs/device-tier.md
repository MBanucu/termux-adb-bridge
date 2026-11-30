# The on-device refusal proof

`tests/device.sh` is the phone tier for issue #9. It installs a small host APK
that consumes the released `io.github.mbanucu:termux-run-command:0.1.0`
artifact, drives the `RUN_COMMAND` refusal paths, and records the whole run
through screenstream's released `Run` helper.

The host JVM suites stay the fast tier. This tier needs a real phone and is a
documented skip, exit 3, when adb cannot see one.

## What it proves

| scenario | what is asserted |
|---|---|
| `allow_external_off` | With `allow-external-apps=false`, Termux refuses before the shell starts. The result names the property and the required value, has no exit code, and the command's marker is not in stdout. |
| `permission_revoked` | With `com.termux.permission.RUN_COMMAND` revoked, `startService` raises `java.lang.SecurityException`; Termux never sees the intent and sends no result. |
| `success` | With the property on and the permission granted, Termux executes the command and returns `errCode=-1`, `exitCode=0` and `RESULT device_test=ok`. |
| `version_below_supported` | An explicit `skipped` report with the installed version and a reason. On Termux 0.118.3 producing the below-0.109 no-result branch would mean replacing the phone's Termux, which this run does not do. |

`version_below_supported` is never a pass. It is a skip so the evidence says
what was not shown. Do not tick the version-gate box in #8 on this run.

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

- The phone is unlocked and Termux 0.118.3 (or another 0.109+ build) is
  running. `phone-prepare --json --stay-on` is the repository's device
  preparation step.
- `allow-external-apps=true` is set once. The suite cannot snapshot the file
  before it can call `RUN_COMMAND`; it refuses to start otherwise, and prints
  the exact one-line setup command.
- `screenstream-client==0.6.0` is installed:
  `python3 -m pip install screenstream-client==0.6.0`
- The proof-host APK is available. CI uploads it as the `device-host-debug`
  artifact:
  `gh run download --name device-host-debug --dir tests/out`
  or build it on a host with `./gradlew :device-host:assembleDebug`.

## Run

```sh
PHONE_SERIAL=<serial> \
DEVICE_HOST_APK=tests/out/device-host-debug.apk \
tests/device.sh
```

Without `PHONE_SERIAL` the script uses the only device, or prefers the USB
transport when USB and Wi-Fi are both attached. It downloads the pinned
screenstream 0.4.0 APK and checks
`525f6f39759dc0bc3048f1056410a897f02876a3cd7ff3c115e41cc1d6d92a8c`
before installing it.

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
- whether the host holds `com.termux.permission.RUN_COMMAND`.

The property is restored by an in-Termux watchdog started **before**
`allow-external-apps` is turned off. The host cannot call `RUN_COMMAND` while
the property is off, so a host-side trap alone cannot recover. The watchdog
waits a fixed delay (35 seconds by default, `DEVICE_WATCHDOG_DELAY`) and writes
the recorded bytes back, then runs `termux-reload-settings`. The recorder waits
for that write and verifies the SHA-256 before continuing; on the normal path
the run is restored in about the watchdog delay. The delay must be at least 10
seconds so it cannot fire before the refusal scenario has run.

The shell `EXIT`/`INT`/`TERM` trap also calls `tests/device_restore.py` with the
state file. That process is the second chance when the recorder itself dies: it
temporarily grants the host permission if needed, lets the watchdog finish or
writes the bytes directly, verifies the SHA-256, stops an open screenstream run
(restoring its projection app-op and accessibility settings), and puts the
RUN_COMMAND permission back to its original state.

Do not force-stop Termux during the run: that kills the watchdog. If the host
machine dies, the watchdog still restores the properties after its delay. The
screenstream app-op and accessibility settings are restored by `Run.stop`, so a
host killed before that leaves its `run.json` open; reconnecting and running
`python3 tests/device_restore.py --state <state.json>` stops that run as well.
The restore state lives under `tests/out/.restore/<run>/`, outside the
attachable run folder. It holds the original property bytes so a retry can
write them back; a successful restore removes it, and only a failed one keeps
it on the host.

## Artifacts

`tests/out/<run>/` contains:

- `run.json`, `screen.mp4`, `screen.frames.csv` from screenstream;
- `index.csv`, `events.ndjson`, `ui-*.json`, `actions.jsonl` and the one-shot
  `snapshot-*.json` files from the UI recording;
- `device-<scenario>.json` for the proof host's reports;
- `device-evidence.json` with the scenario results, Termux version, property
  hashes before/after, permission before/after, restore status and notes.

The original properties bytes are not copied into the run folder. The evidence
contains only their SHA-256.

## Limits

- The below-0.109 no-result branch is a skip, not a pass.
- The Android permission UI is ROM-dependent. The deterministic grant/revoke
  uses `pm`; the screen recording is evidence, not the switch that changes it.
- The screen recording captures the phone screen for the duration of the run.
  Notifications visible then are in the MP4.
- The helper installs the pinned screenstream 0.4.0 APK and the proof host; it
  restores their settings, not their installation state.
