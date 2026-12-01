"""Record the RUN_COMMAND refusal proof on one phone.

``tests/device.sh`` owns serial selection, the pinned APK download and the
exit codes. This module owns the run: it installs the proof host and its
instrumentation APK, records with screenstream's released ``Run`` helper,
drives the three refusal paths plus the success control, and writes
``device-evidence.json`` next to ``run.json``.

Two honest limits are recorded, not hidden:

* Termux 0.118.3 has no in-app "Allow external apps" preference. The setting
  lives only in ``~/.termux/termux.properties``, so the suite records the real
  Settings screen and then edits the property file. It deliberately does not
  call ``tap-text "Allow external apps"``, because no such node exists.
* The installed Termux is newer than 0.109, so the below-supported version
  branch is exercised at the PackageManager boundary with a test-only context
  that reports 0.108.0. The real Termux package is not replaced.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path

from device_restore import restore_state
from device_support import (
    DEFAULT_RESULT_TIMEOUT,
    DEFAULT_WATCHDOG_TIMEOUT,
    HOST_PACKAGE,
    HOST_TEST_PACKAGE,
    TERMUX_ACTIVITY,
    TERMUX_PACKAGE,
    TERMUX_SETTINGS_ACTIVITY,
    Adb,
    DeviceError,
    allow_external_apps,
    check_allow_external_off,
    check_permission_refused,
    check_scenario,
    check_success,
    check_version_gate,
    cleanup_watchdog,
    clear_proof_log,
    disable_property,
    host_permission_state,
    host_scenario,
    package_installed,
    read_host_report,
    read_proof_log,
    read_property,
    restore_permission,
    run_instrumentation,
    set_permission,
    sha256_hex,
    signal_watchdog,
    start_watchdog,
    wait_for_property,
    wait_for_watchdog,
    write_json,
)

SCREENSTREAM_VERSION = "0.6.1"
SCREENSTREAM_CLIENT_VERSION = "0.6.1"
SCREENSTREAM_SHA256 = (
    "2ca2d8f44524eac1ce7bf28cef43727cea139a72ee0a8968e3d423db39413efc"
)

PROOF_PREFIXES = (
    "PASS allow-external-apps off:",
    "PASS success:",
    "PASS missing RUN_COMMAND permission:",
    "PASS version gate:",
)


def _say(message: str) -> None:
    print("[device] %s" % message, flush=True)


def _iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _save_report(run_dir: Path, report: dict, evidence: dict) -> None:
    name = "device-%s.json" % report["scenario"]
    write_json(run_dir / name, report)
    evidence["scenarios"][report["scenario"]] = {
        "report": name,
        "status": report.get("status"),
        "reason": report.get("reason"),
        "assertions": report.get("assertions") or [],
    }


def _hold_on_screen(seconds: float = 1.5) -> None:
    """Leave the proof host's verdict visible long enough for the MP4."""
    time.sleep(seconds)


def _record_termux_settings(run, adb: Adb, notes: list[str]) -> None:
    """Record the real Termux Settings screen and the absent toggle.

    The title is "Termux Settings"; none of its preferences is the property.
    ``expect-gone`` is the honest selector action. If a future Termux adds the
    row, the note names it so the suite is updated instead of silently passing.
    """
    try:
        adb.shell("am", "start", "-n", TERMUX_SETTINGS_ACTIVITY, check=True)
        identified = False
        try:
            run.sequence("wait-change 3000")
        except Exception as failed:  # noqa: BLE001 - optional evidence
            notes.append("Termux Settings wait-change: %s" % failed)
        try:
            # The root screen has the Termux and About entries; waiting for the
            # Termux entry makes the expect-gone below evidence about a loaded
            # screen, not about a screen that never appeared.
            run.sequence('wait "text=Termux" 5000')
            identified = True
        except Exception as failed:  # noqa: BLE001
            notes.append("Termux Settings root was not identified: %s" % failed)
        run.mark("termux-settings")
        run.snapshot("json")
        if identified:
            try:
                run.sequence('expect-gone "text=Allow external apps"')
            except Exception as failed:  # noqa: BLE001
                notes.append(
                    "the Termux Settings screen has an 'Allow external apps' node; "
                    "the property-file path needs revisiting: %s" % failed
                )
        else:
            notes.append(
                "the 'Allow external apps' absence check was skipped because the "
                "Termux Settings root screen was not identified"
            )
    except Exception as failed:  # noqa: BLE001
        notes.append("Termux Settings screen not recorded: %s" % failed)
    finally:
        adb.shell("input", "keyevent", "4", check=False)


def _record_permission_screen(run, adb: Adb, notes: list[str]) -> None:
    """Record the Android permission screen, using selectors only."""
    try:
        adb.shell(
            "am",
            "start",
            "-a",
            "android.settings.APPLICATION_DETAILS_SETTINGS",
            "-d",
            "package:" + HOST_PACKAGE,
            check=True,
        )
        run.sequence(
            'wait "text=Permissions" 5000',
            'tap-text "Permissions"',
            "wait-change 5000",
        )
        run.mark("permission-screen")
        run.snapshot("json")
        try:
            run.sequence(
                'tap-text "Run commands in Termux environment" 3000',
                "wait-change 5000",
            )
            run.mark("permission-dialog")
            run.snapshot("json")
        except Exception as failed:  # noqa: BLE001 - OEM labels differ
            notes.append(
                "the RUN_COMMAND detail screen was not reachable by label: %s"
                % failed
            )
    except Exception as failed:  # noqa: BLE001 - optional evidence
        notes.append("the app permission screen was not recorded: %s" % failed)
    finally:
        adb.shell("input", "keyevent", "3", check=False)


def _ensure_termux_running(adb: Adb) -> None:
    pid = adb.shell("pidof", TERMUX_PACKAGE, check=False)
    if pid.returncode == 0 and pid.stdout.strip():
        return
    adb.shell("am", "start", "-n", TERMUX_ACTIVITY, check=False)
    time.sleep(2.0)


def _run_ok(run_dir: Path) -> tuple[bool, list[str], dict]:
    errors: list[str] = []
    try:
        document = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as failed:
        return False, ["run.json is missing or unreadable: %s" % failed], {}

    if document.get("contract") != 1:
        errors.append(
            "screenstream run contract is %r, not 1" % (document.get("contract"),)
        )
    if document.get("state") != "stopped":
        errors.append("screenstream run state is %r, not stopped" % document.get("state"))
    for error in document.get("errors") or []:
        errors.append("screenstream: %s" % error)
    artifacts = document.get("artifacts") or {}
    mp4 = run_dir / (artifacts.get("mp4") or "screen.mp4")
    if not artifacts.get("mp4") or not mp4.is_file() or mp4.stat().st_size == 0:
        errors.append("the MP4 was not pulled into %s" % mp4)
    ui = artifacts.get("ui") or {}
    events = run_dir / (ui.get("events") or "events.ndjson")
    if not ui.get("events") or not events.is_file() or events.stat().st_size == 0:
        errors.append("the UI events were not pulled into %s" % events)
    return not errors, errors, document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", default=None, help="adb serial")
    parser.add_argument("--out", required=True, help="recorded run directory")
    parser.add_argument("--host-apk", required=True, help="debug proof-host APK")
    parser.add_argument(
        "--host-test-apk", required=True, help="debug androidTest APK"
    )
    parser.add_argument("--screenstream-apk", required=True, help="pinned 0.6.1 APK")
    parser.add_argument("--restore-state", required=True, help="restore state.json")
    parser.add_argument("--adb", default=os.environ.get("ADB", "adb"))
    parser.add_argument("--timeout", type=float, default=DEFAULT_RESULT_TIMEOUT)
    parser.add_argument(
        "--watchdog-timeout",
        type=int,
        default=DEFAULT_WATCHDOG_TIMEOUT,
        help="seconds before the in-Termux watchdog restores without a host signal",
    )
    args = parser.parse_args(argv)
    if args.watchdog_timeout < 30:
        parser.error(
            "--watchdog-timeout must be at least 30 seconds so the watchdog cannot "
            "restore the property before the refusal scenario runs"
        )

    try:
        from screenstream_client.run import Run
    except ImportError as failed:
        print(
            "error: screenstream-client is not installed: %s\n"
            "install the released helper: python3 -m pip install "
            "screenstream-client==%s"
            % (failed, SCREENSTREAM_CLIENT_VERSION),
            file=sys.stderr,
        )
        return 2

    run_dir = Path(args.out).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    restore_path = Path(args.restore_state).resolve()
    restore_path.parent.mkdir(parents=True, exist_ok=True)
    host_apk = Path(args.host_apk).resolve()
    host_test_apk = Path(args.host_test_apk).resolve()
    screenstream_apk = Path(args.screenstream_apk).resolve()
    adb = Adb(args.serial, executable=args.adb, timeout=max(60.0, args.timeout * 2))

    evidence = {
        "schema": 1,
        "source": "screenstream",
        "status": "failed",
        "serial": args.serial,
        "startedAt": _iso_now(),
        "finishedAt": None,
        "hostPackage": HOST_PACKAGE,
        "hostApkSha256": sha256_hex(host_apk.read_bytes()) if host_apk.is_file() else None,
        "hostTestApkSha256": (
            sha256_hex(host_test_apk.read_bytes()) if host_test_apk.is_file() else None
        ),
        "screenstream": {
            "version": SCREENSTREAM_VERSION,
            "apkSha256": SCREENSTREAM_SHA256,
            "clientVersion": _client_version(),
        },
        "termux": {},
        "property": {},
        "permission": {},
        "host": {},
        "scenarios": {},
        "proof": [],
        "artifacts": {},
        "notes": [],
        "errors": [],
    }
    state = {
        "schema": 1,
        "serial": args.serial,
        "adb": args.adb,
        "runDir": str(run_dir),
        "hostApk": str(host_apk),
        "hostTestApk": str(host_test_apk),
        "screenstreamApk": str(screenstream_apk),
        "startedAt": _iso_now(),
        "property": {},
        "permission": {},
        "host": {},
        "restore": {"done": False},
    }
    notes = evidence["notes"]
    errors: list[str] = []
    run = None
    proof_log = ""

    try:
        if not host_apk.is_file():
            raise DeviceError("the proof-host APK is missing: %s" % host_apk)
        if not host_test_apk.is_file():
            raise DeviceError("the androidTest APK is missing: %s" % host_test_apk)
        if not screenstream_apk.is_file():
            raise DeviceError("the screenstream APK is missing: %s" % screenstream_apk)

        installed_before = package_installed(adb, HOST_PACKAGE)
        test_installed_before = package_installed(adb, HOST_TEST_PACKAGE)
        state["host"] = {
            "package": HOST_PACKAGE,
            "installedBefore": installed_before,
            "testPackage": HOST_TEST_PACKAGE,
            "testInstalledBefore": test_installed_before,
        }
        write_json(restore_path, state)
        evidence["host"] = dict(state["host"])

        _say("installing the proof host and its instrumentation APK")
        adb.install(host_apk)
        adb.install(host_test_apk, package=HOST_TEST_PACKAGE, test=True)

        permission_report = host_scenario(
            adb, "permission_state", timeout=args.timeout
        )
        check_scenario(permission_report, "permission_state")
        if not permission_report.get("termuxInstalled"):
            raise DeviceError(
                "Termux is not installed; install it from F-Droid or GitHub first"
            )
        if not permission_report.get("supportsResult"):
            raise DeviceError(
                "Termux %s is below 0.109; this run needs the result bundle"
                % permission_report.get("termuxVersion")
            )
        evidence["termux"] = {
            "installed": permission_report.get("termuxInstalled"),
            "version": permission_report.get("termuxVersion"),
            "supportsResult": permission_report.get("supportsResult"),
        }
        original_permission = bool(permission_report.get("permissionGranted"))
        evidence["permission"]["beforeGranted"] = original_permission
        state["permission"] = {
            "originalGranted": original_permission,
            "changed": True,
        }
        write_json(restore_path, state)

        if not original_permission:
            _say("granting the host the RUN_COMMAND permission for setup")
            set_permission(adb, True)

        _ensure_termux_running(adb)
        _say("snapshotting ~/.termux/termux.properties")
        try:
            property_before = read_property(adb)
        except DeviceError as failed:
            raise DeviceError(
                "cannot read Termux's properties through RUN_COMMAND: %s\n"
                "The phone must have Termux 0.118.3 running and "
                "allow-external-apps=true before the suite starts." % failed
            ) from None
        if not allow_external_apps(property_before):
            raise DeviceError(
                "allow-external-apps is not true, so the suite cannot snapshot "
                "and restore the file. Enable it once in Termux:\n"
                "  echo 'allow-external-apps=true' >> ~/.termux/termux.properties"
                " && termux-reload-settings"
            )
        before_hash = sha256_hex(property_before)
        evidence["property"]["beforeSha256"] = before_hash
        state["property"] = {
            "originalB64": base64.b64encode(property_before).decode("ascii"),
            "originalSha256": before_hash,
            "changed": False,
            "watchdogTimeoutSeconds": args.watchdog_timeout,
        }
        write_json(restore_path, state)
        _say("recorded properties sha256 %s" % before_hash)

        run = Run(
            out=run_dir,
            serial=args.serial,
            apk=screenstream_apk,
            version=SCREENSTREAM_VERSION,
            sha256=SCREENSTREAM_SHA256,
            record=True,
            ui_record=True,
            adb=args.adb,
            timeout=max(60.0, args.timeout),
        )
        _say("starting the screenstream run")
        run.start()
        run.mark("start")

        _record_termux_settings(run, adb, notes)
        clear_proof_log(adb)

        _say(
            "arming the in-Termux restore watchdog (host signal, %ds fallback)"
            % args.watchdog_timeout
        )
        watchdog = start_watchdog(
            adb,
            property_before,
            run_id=run_dir.name,
            timeout_seconds=args.watchdog_timeout,
        )
        state["property"]["changed"] = True
        state["property"]["watchdog"] = watchdog
        write_json(restore_path, state)
        if not watchdog.get("ready"):
            notes.append(
                "the watchdog's /sdcard ready marker was not seen; Termux may "
                "lack storage access. The timeout fallback still restores."
            )

        _say("turning allow-external-apps off")
        disable_property(adb)
        run.mark("allow-external-off")

        _say("running RefusalProofTest#allowExternalAppsOff")
        run_instrumentation(adb, "allowExternalAppsOff", timeout=args.timeout)
        report = read_host_report(
            adb, "allow_external_off", timeout=args.timeout
        )
        check_allow_external_off(report)
        _save_report(run_dir, report, evidence)
        evidence["property"]["allowExternalRefusal"] = (
            (report.get("observed") or {}).get("errmsg") or ""
        )
        _hold_on_screen()

        _say("signalling the watchdog to restore the properties")
        run.mark("waiting-for-watchdog")
        signalled = signal_watchdog(adb, watchdog["markerDir"])
        if not signalled:
            notes.append(
                "the /sdcard restore signal could not be written; waiting for "
                "the watchdog's timeout fallback"
            )
        marker_seen = wait_for_watchdog(
            adb,
            property_before,
            watchdog["markerDir"],
            timeout=args.watchdog_timeout + 30,
        )
        if not marker_seen:
            notes.append(
                "the watchdog restored without its /sdcard restored marker"
            )
        property_after = read_property(adb)
        after_hash = sha256_hex(property_after)
        evidence["property"]["afterSha256"] = after_hash
        if after_hash != before_hash:
            raise DeviceError(
                "termux.properties was not restored: %s != %s"
                % (after_hash, before_hash)
            )
        if not allow_external_apps(property_after):
            raise DeviceError("allow-external-apps was not restored to true")
        state["property"]["changed"] = False
        write_json(restore_path, state)
        cleanup_watchdog(adb, watchdog["markerDir"])
        run.mark("termux-properties-restored")

        _say("running RefusalProofTest#controlSuccess")
        run_instrumentation(adb, "controlSuccess", timeout=args.timeout)
        report = read_host_report(adb, "success", timeout=args.timeout)
        check_success(report)
        _save_report(run_dir, report, evidence)
        run.mark("success")
        _hold_on_screen()

        _say("revoking the permission and recording the permission screen")
        set_permission(adb, False)
        _record_permission_screen(run, adb, notes)
        _say("running RefusalProofTest#missingRunCommandPermission")
        run_instrumentation(
            adb, "missingRunCommandPermission", timeout=args.timeout
        )
        report = read_host_report(adb, "permission_revoked", timeout=args.timeout)
        check_permission_refused(report)
        _save_report(run_dir, report, evidence)
        run.mark("permission-revoked")
        _hold_on_screen()

        _say("running RefusalProofTest#versionBelowSupported")
        run_instrumentation(adb, "versionBelowSupported", timeout=args.timeout)
        report = read_host_report(
            adb, "version_below_supported", timeout=args.timeout
        )
        check_version_gate(report)
        _save_report(run_dir, report, evidence)
        observed = report.get("observed") or {}
        evidence["termux"]["versionGate"] = {
            "fakeVersion": observed.get("fakeVersion"),
            "fakeMinor": observed.get("fakeMinor"),
            "fakeSupportsResult": observed.get("fakeSupportsResult"),
            "boundaryVersion": observed.get("boundaryVersion"),
            "boundarySupportsResult": observed.get("boundarySupportsResult"),
            "gateSentence": observed.get("gateSentence"),
        }
        run.mark("version-gate")
        _hold_on_screen()

        proof_log = read_proof_log(adb)
        for prefix in PROOF_PREFIXES:
            if prefix not in proof_log:
                errors.append(
                    "the instrumentation proof log is missing %r" % prefix
                )
        evidence["proof"] = [
            line for line in proof_log.splitlines() if line.startswith("PASS ")
        ]

        _say("restoring the original RUN_COMMAND permission")
        restore_permission(adb, original_permission)
        evidence["permission"]["afterGranted"] = host_permission_state(adb)
        if evidence["permission"]["afterGranted"] != original_permission:
            raise DeviceError(
                "the RUN_COMMAND permission was not restored: %s != %s"
                % (
                    evidence["permission"]["afterGranted"],
                    original_permission,
                )
            )
        run.mark("restored")

    except BaseException as failed:  # noqa: BLE001 - record and restore below
        errors.append("%s: %s" % (failed.__class__.__name__, failed))
    finally:
        if not proof_log:
            try:
                proof_log = read_proof_log(adb)
            except BaseException as failed:  # noqa: BLE001
                notes.append("the proof log could not be read: %s" % failed)
        evidence["proof"] = [
            line for line in proof_log.splitlines() if line.startswith("PASS ")
        ]

        if run is not None:
            try:
                run.stop(raise_errors=False)
            except BaseException as failed:  # noqa: BLE001
                errors.append("screenstream stop: %s" % failed)

        # Termux restore runs after the recording is closed so a pending
        # watchdog wait cannot be mistaken for the test body. The shell trap
        # calls device_restore.py again if this process dies first.
        try:
            restore_errors = restore_state(
                adb, state, restore_path, stop_screenstream=False
            )
        except BaseException as failed:  # noqa: BLE001
            restore_errors = ["restore_state: %s" % failed]
        errors.extend(restore_errors)

        run_ok, run_errors, run_document = _run_ok(run_dir)
        errors.extend(run_errors)
        evidence["artifacts"] = run_document.get("artifacts") or {}
        evidence["screenstream"]["runState"] = run_document.get("state")
        evidence["restore"] = state.get("restore") or {}
        original_permission = state.get("permission", {}).get("originalGranted")
        evidence["permission"]["restored"] = (
            original_permission is not None
            and state.get("restore", {}).get("permissionGranted")
            == original_permission
        )
        property_changed = bool(state.get("property", {}).get("changed"))
        evidence["property"]["changed"] = property_changed
        evidence["property"]["restored"] = (
            not property_changed
            or (
                evidence["property"].get("afterSha256") is not None
                and evidence["property"].get("afterSha256")
                == evidence["property"].get("beforeSha256")
            )
        )
        evidence["finishedAt"] = _iso_now()
        evidence["status"] = "passed" if run_ok and not errors else "failed"
        evidence["errors"] = errors
        write_json(run_dir / "device-evidence.json", evidence)

    if evidence["status"] == "passed":
        _say("PASS %s" % run_dir)
        for line in evidence["proof"]:
            print(line)
        print("artifacts: %s" % run_dir)
        return 0

    _say("FAIL %s" % run_dir)
    for error in errors:
        print("  - %s" % error, file=sys.stderr)
    print(
        "  run directory: %s\n  restore state: %s" % (run_dir, restore_path),
        file=sys.stderr,
    )
    return 1


def _client_version() -> str:
    try:
        from importlib.metadata import version

        return version("screenstream-client")
    except Exception:  # noqa: BLE001
        return "unknown"


if __name__ == "__main__":
    sys.exit(main())
