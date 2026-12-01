"""Shared adb and host-APK helpers for the on-device refusal proof.

The device tier has three processes:

* ``tests/device.sh`` picks one adb serial and owns the exit codes;
* ``tests/device_run.py`` records the run and asserts the reports;
* ``tests/device_restore.py`` puts the phone back if the recorder dies.

They share this module. Everything here is plain Python 3 and adb; the
screenstream client is only imported by ``device_run.py``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import shlex
import subprocess
import time
from pathlib import Path

HOST_PACKAGE = "io.github.mbanucu.termux.devicetest"
HOST_ACTIVITY = HOST_PACKAGE + "/.DeviceTestActivity"
HOST_ACTION = HOST_PACKAGE + ".RUN"
TERMUX_PACKAGE = "com.termux"
TERMUX_PERMISSION = "com.termux.permission.RUN_COMMAND"
TERMUX_ACTIVITY = TERMUX_PACKAGE + "/.app.TermuxActivity"
TERMUX_SETTINGS_ACTIVITY = TERMUX_PACKAGE + "/.app.activities.SettingsActivity"
TERMUX_PROPERTIES = "$HOME/.termux/termux.properties"
TERMUX_WATCHDOG = "$HOME/.termux/device-test-watchdog.sh"
ALLOW_EXTERNAL_KEY = "allow-external-apps"

DEFAULT_RESULT_TIMEOUT = 30.0
DEFAULT_WATCHDOG_DELAY = 35


class DeviceError(RuntimeError):
    """A device, report or restore step that did not do what was asked."""


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def allow_external_apps(properties: bytes | str) -> bool:
    """Mirror TermuxContract.allowExternalApps for a properties file.

    Comments and blank lines are ignored and the last ``key=value`` wins, as
    the Java properties parser Termux uses does.
    """
    if isinstance(properties, bytes):
        text = properties.decode("utf-8", "replace")
    else:
        text = str(properties)
    allowed = False
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == ALLOW_EXTERNAL_KEY:
            allowed = value.strip().lower() == "true"
    return allowed


def _command(argv, timeout: float, check: bool) -> subprocess.CompletedProcess:
    try:
        done = subprocess.run(
            argv, capture_output=True, text=True, timeout=max(10.0, timeout)
        )
    except FileNotFoundError as failed:
        raise DeviceError("cannot run %s: %s" % (argv[0], failed)) from None
    except subprocess.TimeoutExpired:
        raise DeviceError("%s timed out" % shlex.join(argv)) from None
    if check and done.returncode != 0:
        raise DeviceError(
            "%s failed (%d): %s"
            % (
                shlex.join(argv),
                done.returncode,
                _first_text(done.stderr) or _first_text(done.stdout) or "no output",
            )
        )
    return done


def _first_text(text: str) -> str:
    for line in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip()
        if line:
            return line[:500]
    return ""


class Adb:
    """One adb transport, selected by the caller, never by this class."""

    def __init__(self, serial: str | None, executable: str = "adb", timeout: float = 120.0):
        self.serial = serial
        self.executable = executable
        self.timeout = float(timeout)

    def argv(self, *args: str) -> list[str]:
        prefix = [self.executable]
        if self.serial:
            prefix += ["-s", self.serial]
        return prefix + list(args)

    def run(self, *args: str, timeout: float | None = None, check: bool = True):
        return _command(
            self.argv(*args),
            self.timeout if timeout is None else timeout,
            check,
        )

    def shell(self, *args: str, timeout: float | None = None, check: bool = True):
        # adb shell joins its arguments and the device shell parses them again.
        # Every value this suite passes is space-free; scripts travel base64
        # encoded in an intent extra, never through this boundary.
        return self.run("shell", *args, timeout=timeout, check=check)

    def exec_out(self, *args: str, timeout: float | None = None, check: bool = True):
        return self.run("exec-out", *args, timeout=timeout, check=check)

    def install(self, apk: Path) -> None:
        done = self.run("install", "-r", str(apk), timeout=300, check=False)
        text = (done.stdout or "") + (done.stderr or "")
        if done.returncode == 0 and "Success" in text:
            return
        if (
            "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in text
            or "signatures do not match" in text
        ):
            # A CI debug APK has a different debug key from the previous run.
            # The host package is dedicated to this suite, so replacing it is
            # the supported path; its permission is snapshotted afterwards.
            self.run("uninstall", HOST_PACKAGE, timeout=120, check=False)
            done = self.run("install", str(apk), timeout=300, check=False)
            text = (done.stdout or "") + (done.stderr or "")
            if done.returncode == 0 and "Success" in text:
                return
        raise DeviceError(
            "adb install %s failed: %s" % (apk, _first_text(text) or "no output")
        )


def _clear_host_report(adb: Adb, package: str = HOST_PACKAGE) -> None:
    # If this cannot run, a stale report could be mistaken for this scenario's
    # answer, so the failure must be loud rather than ignored.
    adb.shell(
        "run-as",
        package,
        "rm",
        "-f",
        "files/device-result.json",
        check=True,
    )


def host_scenario(
    adb: Adb,
    scenario: str,
    *,
    script: str | None = None,
    package: str = HOST_PACKAGE,
    timeout: float = DEFAULT_RESULT_TIMEOUT,
) -> dict:
    """Launch the proof host for one scenario and return its JSON report."""
    _clear_host_report(adb, package)
    args = [
        "am",
        "start",
        "-W",
        "-a",
        HOST_ACTION,
        "-n",
        package + "/.DeviceTestActivity",
        "--es",
        "scenario",
        scenario,
    ]
    if script is not None:
        encoded = base64.b64encode(script.encode("utf-8")).decode("ascii")
        args += ["--es", "script_b64", encoded]
    adb.shell(*args, timeout=timeout + 15, check=True)

    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        done = adb.exec_out(
            "run-as",
            package,
            "cat",
            "files/device-result.json",
            timeout=30,
            check=False,
        )
        text = done.stdout or ""
        if done.returncode == 0 and text.strip():
            try:
                report = json.loads(text)
            except ValueError as failed:
                last = "unreadable report: %s" % failed
            else:
                if report.get("scenario") == scenario and report.get("finishedAt"):
                    return report
                last = "stale report for %r" % report.get("scenario")
        else:
            last = _first_text(done.stderr) or _first_text(done.stdout) or "no report"
        time.sleep(0.25)
    raise DeviceError(
        "the proof host did not write %s within %.1f s: %s"
        % (scenario, timeout, last)
    )


def host_exec(
    adb: Adb,
    script: str,
    *,
    package: str = HOST_PACKAGE,
    timeout: float = DEFAULT_RESULT_TIMEOUT,
) -> dict:
    """Run a Termux script through the proof host and require success."""
    report = host_scenario(adb, "exec", script=script, package=package, timeout=timeout)
    check_scenario(report, "exec")
    return report


def host_exec_stdout(report: dict) -> str:
    return (report.get("observed") or {}).get("stdout") or ""


def host_permission_state(adb: Adb, package: str = HOST_PACKAGE) -> bool:
    report = host_scenario(adb, "permission_state", package=package)
    check_scenario(report, "permission_state")
    return bool(report.get("permissionGranted"))


def check_scenario(report: dict, scenario: str) -> None:
    """Require a passed report with every assertion true."""
    if report.get("scenario") != scenario:
        raise DeviceError(
            "expected scenario %r, got %r" % (scenario, report.get("scenario"))
        )
    status = report.get("status")
    if status != "passed":
        raise DeviceError(
            "%s did not pass: status=%r reason=%r"
            % (scenario, status, report.get("reason"))
        )
    assertions = report.get("assertions") or []
    if not assertions:
        raise DeviceError("%s wrote no assertions" % scenario)
    failed = [
        "%s: %s" % (item.get("name"), item.get("detail"))
        for item in assertions
        if not item.get("ok")
    ]
    if failed:
        raise DeviceError("%s assertions failed: %s" % (scenario, "; ".join(failed)))


def check_version_skip(report: dict) -> None:
    if report.get("status") != "skipped":
        raise DeviceError(
            "version_below_supported must be an explicit skip, got %r"
            % report.get("status")
        )
    if not (report.get("reason") or "").strip():
        raise DeviceError("version_below_supported skipped without a reason")
    observed = report.get("observed") or {}
    if not observed.get("termuxVersion"):
        raise DeviceError("version_below_supported did not record the installed version")
    minor = observed.get("minor")
    if not isinstance(minor, int):
        raise DeviceError("version_below_supported did not record the parsed minor")
    # Unreadable versions are treated as supported by the contract; a parsed
    # minor below 109 is not. This is an observation check, not a pass: the
    # scenario's status must still be the explicit skip required above.
    expected_support = minor < 0 or minor >= 109
    if bool(observed.get("supportsResult")) != expected_support:
        raise DeviceError(
            "version_below_supported recorded minor=%r supportsResult=%r"
            % (minor, observed.get("supportsResult"))
        )


def check_allow_external_off(report: dict) -> None:
    check_scenario(report, "allow_external_off")
    observed = report.get("observed") or {}
    errmsg = observed.get("errmsg") or ""
    if ALLOW_EXTERNAL_KEY not in errmsg:
        raise DeviceError(
            "the Termux refusal does not name %s: %r" % (ALLOW_EXTERNAL_KEY, errmsg)
        )
    if "true" not in errmsg:
        raise DeviceError("the Termux refusal does not name the required value: %r" % errmsg)
    if observed.get("exitCode") is not None:
        raise DeviceError("Termux returned an exit code for the refused command")
    if "DEVICE_TEST_COMMAND_RAN" in (observed.get("stdout") or ""):
        raise DeviceError("the command ran although allow-external-apps was off")


def check_permission_refused(report: dict) -> None:
    check_scenario(report, "permission_revoked")
    observed = report.get("observed") or {}
    if observed.get("resultReceived"):
        raise DeviceError("Termux returned a result without the RUN_COMMAND permission")
    if report.get("permissionGranted"):
        raise DeviceError("the report says the RUN_COMMAND permission was still granted")
    exception = observed.get("securityException") or ""
    if "SecurityException" not in exception and "Permission Denial" not in exception:
        raise DeviceError(
            "the missing permission did not raise a SecurityException: %r" % exception
        )


def check_success(report: dict) -> None:
    check_scenario(report, "success")
    observed = report.get("observed") or {}
    if observed.get("errCode") != -1:
        raise DeviceError("successful command errCode=%r" % observed.get("errCode"))
    if observed.get("exitCode") != 0:
        raise DeviceError("successful command exitCode=%r" % observed.get("exitCode"))
    values = observed.get("values") or {}
    if values.get("device_test") != "ok":
        raise DeviceError("successful command did not report device_test=ok: %r" % values)


def read_property(adb: Adb, package: str = HOST_PACKAGE) -> bytes:
    report = host_exec(
        adb,
        'set -e\nbase64 < "%s"' % TERMUX_PROPERTIES,
        package=package,
    )
    encoded = "".join(host_exec_stdout(report).split())
    try:
        return base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as failed:
        raise DeviceError("the Termux properties output is not base64: %s" % failed) from None


def write_property(adb: Adb, data: bytes, package: str = HOST_PACKAGE) -> str:
    encoded = base64.b64encode(data).decode("ascii")
    script = (
        "set -e\n"
        "printf %%s '%s' | base64 -d > \"%s\"\n"
        "termux-reload-settings >/dev/null 2>&1 || true\n"
        "sha256sum \"%s\"\n"
    ) % (encoded, TERMUX_PROPERTIES, TERMUX_PROPERTIES)
    report = host_exec(adb, script, package=package)
    stdout = host_exec_stdout(report)
    expected = sha256_hex(data)
    if expected not in stdout:
        raise DeviceError(
            "restoring the properties did not produce sha256 %s: %s"
            % (expected, _first_text(stdout))
        )
    return expected


def disable_property(adb: Adb, package: str = HOST_PACKAGE) -> None:
    script = (
        "set -e\n"
        "printf '\\n%s=false\\n' >> \"%s\"\n"
        "termux-reload-settings >/dev/null 2>&1 || true\n"
        "tail -n 3 \"%s\"\n"
    ) % (ALLOW_EXTERNAL_KEY, TERMUX_PROPERTIES, TERMUX_PROPERTIES)
    report = host_exec(adb, script, package=package)
    if "%s=false" % ALLOW_EXTERNAL_KEY not in host_exec_stdout(report):
        raise DeviceError("the allow-external-apps=false line was not written")


def _watchdog_script(original: bytes, delay_seconds: int) -> str:
    encoded = base64.b64encode(original).decode("ascii")
    return """#!/data/data/com.termux/files/usr/bin/sh
# Written by termux-adb-bridge tests/device.sh. The host cannot call
# RUN_COMMAND while allow-external-apps is off, so this in-Termux process is
# the restore path: it writes the exact bytes recorded before the toggle.
set -e
sleep %d
printf %%s '%s' | base64 -d > "%s"
termux-reload-settings >/dev/null 2>&1 || true
rm -f "%s" "$HOME/.termux/device-test-watchdog.pid"
""" % (delay_seconds, encoded, TERMUX_PROPERTIES, TERMUX_WATCHDOG)


def start_watchdog(
    adb: Adb,
    original: bytes,
    *,
    delay_seconds: int = DEFAULT_WATCHDOG_DELAY,
    package: str = HOST_PACKAGE,
) -> None:
    script_b64 = base64.b64encode(
        _watchdog_script(original, delay_seconds).encode("utf-8")
    ).decode("ascii")
    script = (
        "set -e\n"
        "mkdir -p \"$HOME/.termux\"\n"
        "printf %%s '%s' | base64 -d > \"%s\"\n"
        "chmod 700 \"%s\"\n"
        "if command -v setsid >/dev/null 2>&1; then\n"
        "  setsid nohup \"%s\" >/dev/null 2>&1 &\n"
        "else\n"
        "  nohup \"%s\" >/dev/null 2>&1 &\n"
        "fi\n"
        "echo \"WATCHDOG_STARTED pid=$!\"\n"
    ) % (script_b64, TERMUX_WATCHDOG, TERMUX_WATCHDOG, TERMUX_WATCHDOG, TERMUX_WATCHDOG)
    report = host_exec(adb, script, package=package)
    if "WATCHDOG_STARTED" not in host_exec_stdout(report):
        raise DeviceError("the in-Termux restore watchdog did not start")


def wait_for_property(adb: Adb, expected: bytes, timeout: float) -> None:
    """Wait until the watchdog has put the recorded bytes back."""
    expected_hash = sha256_hex(expected)
    deadline = time.monotonic() + max(5.0, timeout)
    last = ""
    while time.monotonic() < deadline:
        try:
            current = read_property(adb)
        except DeviceError as failed:
            last = str(failed)
        else:
            found = sha256_hex(current)
            if found == expected_hash:
                return
            last = "properties sha256 is %s, expected %s" % (found, expected_hash)
        time.sleep(2.0)
    raise DeviceError("the Termux properties did not come back: %s" % last)


def set_permission(adb: Adb, granted: bool, package: str = HOST_PACKAGE) -> None:
    action = "grant" if granted else "revoke"
    adb.shell("pm", action, package, TERMUX_PERMISSION, check=False)
    observed = host_permission_state(adb, package)
    if observed != granted:
        raise DeviceError(
            "pm %s left permissionGranted=%s, expected %s"
            % (action, observed, granted)
        )


def restore_permission(adb: Adb, granted: bool, package: str = HOST_PACKAGE) -> None:
    if host_permission_state(adb, package) == granted:
        return
    set_permission(adb, granted, package)


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise DeviceError("missing %s" % path) from None
    except ValueError as failed:
        raise DeviceError("%s is not JSON: %s" % (path, failed)) from None
