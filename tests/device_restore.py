"""Restore the phone state recorded by tests/device_run.py.

The recorder writes ``state.json`` before it changes anything. This module is
both its ``finally`` handler and the shell trap's second chance: it can run in
a new process after the recorder was killed.

The two pieces of phone state are restored in this order:

1. the host app's ``RUN_COMMAND`` permission is temporarily granted, because
   reading and writing Termux's private properties file goes through the host;
2. the exact ``~/.termux/termux.properties`` bytes are written back by the
   in-Termux watchdog. It is woken with the same ``/sdcard`` signal the normal
   path uses; if that is unavailable, its timeout restores anyway;
3. the permission is put back to the state read before the run;
4. the proof host and its test APK are uninstalled if this run installed them.

The screenstream run is stopped here too when its ``run.json`` still says it
is open, so the projection app-op and accessibility settings are restored even
when the recorder died.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from pathlib import Path

from device_support import (
    DEFAULT_WATCHDOG_TIMEOUT,
    Adb,
    DeviceError,
    cleanup_watchdog,
    host_permission_state,
    read_json,
    read_property,
    restore_permission,
    set_permission,
    sha256_hex,
    signal_watchdog,
    uninstall,
    wait_for_property,
    wait_for_watchdog,
    write_json,
    write_property,
)


def _screenstream_is_open(run_dir: Path) -> bool:
    try:
        document = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return (run_dir / "run.json").is_file()
    state = document.get("state")
    restored = (document.get("restore") or {}).get("restored_at")
    return state not in ("stopped", "failed") or not restored


def _stop_screenstream(state: dict) -> str | None:
    run_dir = Path(state["runDir"])
    if not _screenstream_is_open(run_dir):
        return None
    try:
        from screenstream_client.run import Run
    except ImportError as failed:
        return "screenstream-client is not installed: %s" % failed
    try:
        Run.attach(
            run_dir,
            serial=state.get("serial"),
            adb=state.get("adb") or "adb",
        ).stop(raise_errors=False)
    except Exception as failed:  # noqa: BLE001 - restore must keep going
        return "screenstream stop: %s" % failed
    return None


def restore_state(
    adb: Adb,
    state: dict,
    state_path: Path,
    *,
    stop_screenstream: bool = True,
) -> list[str]:
    """Put the recorded state back. Returns the errors that remain."""
    errors: list[str] = []
    restore = state.setdefault("restore", {})
    if restore.get("done") and not stop_screenstream:
        return errors

    if not restore.get("done"):
        property_state = state.get("property") or {}
        permission_state = state.get("permission") or {}
        original = None
        if property_state.get("originalB64"):
            try:
                original = base64.b64decode(property_state["originalB64"], validate=True)
            except (ValueError, TypeError) as failed:
                errors.append("the recorded properties are not base64: %s" % failed)

        original_permission = permission_state.get("originalGranted")

        if property_state.get("changed") and original is None:
            errors.append(
                "termux.properties was changed but the recorded bytes are missing"
            )
        if permission_state.get("changed") and original_permission is None:
            errors.append(
                "the RUN_COMMAND permission was changed but its original state "
                "is missing"
            )

        # Reading and writing Termux's private file goes through the host app,
        # so it must hold the permission while the file is restored. Restore
        # the permission itself at the end.
        if property_state.get("changed") and original is not None:
            try:
                if not host_permission_state(adb):
                    set_permission(adb, True)
            except DeviceError as failed:
                errors.append("temporary RUN_COMMAND permission: %s" % failed)

            try:
                current = read_property(adb)
                if sha256_hex(current) != sha256_hex(original):
                    write_property(adb, original)
            except DeviceError:
                # The normal reason is allow-external-apps=false: the in-Termux
                # watchdog is the only process that can still write the file.
                watchdog = property_state.get("watchdog") or {}
                delay = int(
                    watchdog.get("timeoutSeconds") or DEFAULT_WATCHDOG_TIMEOUT
                )
                armed = watchdog.get("armedAt")
                remaining = delay
                if isinstance(armed, (int, float)):
                    remaining = max(0.0, delay - (time.time() - armed))
                marker_dir = watchdog.get("markerDir")
                try:
                    if marker_dir:
                        signal_watchdog(adb, marker_dir)
                        wait_for_watchdog(
                            adb,
                            original,
                            marker_dir,
                            timeout=max(30.0, remaining + 30.0),
                        )
                    else:
                        wait_for_property(
                            adb, original, timeout=max(30.0, remaining + 20.0)
                        )
                except DeviceError as failed:
                    errors.append("termux.properties restore: %s" % failed)

            try:
                current = read_property(adb)
                if sha256_hex(current) != sha256_hex(original):
                    errors.append(
                        "termux.properties sha256 is %s, expected %s"
                        % (sha256_hex(current), sha256_hex(original))
                    )
                else:
                    restore["propertySha256"] = sha256_hex(original)
                    property_state["changed"] = False
            except DeviceError as failed:
                errors.append("termux.properties verification: %s" % failed)

            cleanup_watchdog(
                adb,
                (property_state.get("watchdog") or {}).get("markerDir"),
            )

        if original_permission is not None:
            try:
                restore_permission(adb, bool(original_permission))
                restore["permissionGranted"] = host_permission_state(adb)
            except DeviceError as failed:
                errors.append("RUN_COMMAND permission restore: %s" % failed)

        host_state = state.get("host") or {}
        uninstalled = []
        # The host is the only way to read and verify Termux's file, so keep
        # the proof APKs while an earlier step is still unresolved. A retry
        # (the shell trap, then a person) uses them and uninstalls on the pass
        # that finally restores everything.
        if not errors:
            for package, installed_before in (
                (host_state.get("package"), host_state.get("installedBefore")),
                (host_state.get("testPackage"), host_state.get("testInstalledBefore")),
            ):
                if not package or installed_before is not False:
                    continue
                try:
                    uninstall(adb, package)
                except DeviceError as failed:
                    errors.append("%s uninstall: %s" % (package, failed))
                else:
                    uninstalled.append(package)
        if uninstalled:
            restore["uninstalled"] = uninstalled

    if stop_screenstream:
        problem = _stop_screenstream(state)
        if problem:
            errors.append(problem)

    restore["done"] = not errors
    restore["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    restore["errors"] = list(errors)
    write_json(state_path, state)
    return errors


def _delete_state(state_path: Path) -> None:
    """Remove the recorded properties bytes once the phone is back.

    A failed restore keeps the file so the trap or a person can retry; a
    successful one has no reason to leave a copy of Termux's private file on
    the host.
    """
    try:
        state_path.unlink()
    except FileNotFoundError:
        pass
    except OSError as failed:
        print("warning: could not remove %s: %s" % (state_path, failed),
              file=sys.stderr)
        return
    try:
        state_path.parent.rmdir()
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, help="restore state.json")
    parser.add_argument(
        "--no-screenstream",
        action="store_true",
        help="only restore Termux state; leave the screenstream run open",
    )
    args = parser.parse_args(argv)

    state_path = Path(args.state)
    try:
        state = read_json(state_path)
    except DeviceError as failed:
        print("error: %s" % failed, file=sys.stderr)
        return 2

    if state.get("restore", {}).get("done"):
        if args.no_screenstream:
            print("restore already recorded in %s" % state_path)
            return 0
        print("restore recorded; checking that the screenstream run is closed")

    adb = Adb(state.get("serial"), executable=state.get("adb") or "adb")
    errors = restore_state(
        adb,
        state,
        state_path,
        stop_screenstream=not args.no_screenstream,
    )
    if errors:
        print("restore incomplete; the phone still needs attention:", file=sys.stderr)
        for error in errors:
            print("  - %s" % error, file=sys.stderr)
        return 1
    print("restored: termux.properties and the RUN_COMMAND permission")
    if not args.no_screenstream:
        _delete_state(state_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
