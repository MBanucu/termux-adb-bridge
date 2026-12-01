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
HOST_TEST_PACKAGE = HOST_PACKAGE + ".test"
HOST_TEST_RUNNER = HOST_TEST_PACKAGE + "/androidx.test.runner.AndroidJUnitRunner"
HOST_TEST_CLASS = "io.github.mbanucu.termux.devicetest.RefusalProofTest"
TERMUX_PACKAGE = "com.termux"
TERMUX_PERMISSION = "com.termux.permission.RUN_COMMAND"
TERMUX_ACTIVITY = TERMUX_PACKAGE + "/.app.TermuxActivity"
TERMUX_SETTINGS_ACTIVITY = TERMUX_PACKAGE + "/.app.activities.SettingsActivity"
TERMUX_PROPERTIES = "$HOME/.termux/termux.properties"
TERMUX_WATCHDOG = "$HOME/.termux/device-test-watchdog.sh"
TERMUX_RESTORE = "$HOME/.termux/device-test-restore.sh"
ALLOW_EXTERNAL_KEY = "allow-external-apps"

# The shared marker directory has to be readable and writable by both the
# shell (host side) and Termux (device side). Termux needs storage access for
# this; without it the watchdog still restores on its timeout.
WATCHDOG_ROOT = "/sdcard/Download/termux-adb-bridge-device-test"

DEFAULT_RESULT_TIMEOUT = 30.0
DEFAULT_WATCHDOG_TIMEOUT = 180

# Termux 0.118.3's RunCommandService calls
# PluginUtils.checkIfAllowExternalAppsPolicyIsViolated(this, "RunCommandService")
# and then records Errno.ERRNO_FAILED (Activity.RESULT_FIRST_USER + 1).
ALLOW_OFF_ERR_CODE = 2
ALLOW_OFF_ERRMSG = (
    "Error Code: `2`\n"
    "Error Message:\n"
    "```\n"
    "RunCommandService requires `allow-external-apps` property to be set to "
    "`true` in `~/.termux/termux.properties` file.\n"
    "```\n"
)
ALLOW_OFF_SUMMARY = "no RESULT line: Error Code: `2`"

FAKE_OLD_VERSION = "0.108.0"
RESULT_FLOOR_VERSION = "0.109.0"
VERSION_GATE_SENTENCE = (
    "Termux 0.108.0 is below 0.109; RUN_COMMAND cannot return a result bundle"
)

GRANT_COMMAND = "pm grant %s %s" % (HOST_PACKAGE, TERMUX_PERMISSION)
PERMISSION_PROBLEM = (
    "missing %s; run: adb shell %s" % (TERMUX_PERMISSION, GRANT_COMMAND)
)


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


def _tail(text: str, limit: int = 3000) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else "..." + text[-limit:]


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

    def install(self, apk: Path, *, package: str = HOST_PACKAGE, test: bool = False) -> None:
        args = ["install", "-r"]
        if test:
            # The Android test APK is marked testOnly; `adb install -t` is the
            # documented way to install it.
            args.append("-t")
        args.append(str(apk))
        done = self.run(*args, timeout=300, check=False)
        text = (done.stdout or "") + (done.stderr or "")
        if done.returncode == 0 and "Success" in text:
            return
        if (
            "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in text
            or "signatures do not match" in text
        ):
            # A CI debug APK has a different debug key from the previous run.
            # The proof package is dedicated to this suite, so replacing it is
            # the supported path; its previous install state is in state.json.
            self.run("uninstall", package, timeout=120, check=False)
            done = self.run(*args, timeout=300, check=False)
            text = (done.stdout or "") + (done.stderr or "")
            if done.returncode == 0 and "Success" in text:
                return
        raise DeviceError(
            "adb install %s failed: %s" % (apk, _first_text(text) or "no output")
        )


def package_installed(adb: Adb, package: str) -> bool:
    done = adb.shell("pm", "path", package, check=False)
    output = (done.stdout or "") + (done.stderr or "")
    return done.returncode == 0 and "package:" in output


def uninstall(adb: Adb, package: str) -> None:
    if not package_installed(adb, package):
        return
    done = adb.shell("pm", "uninstall", package, timeout=120, check=False)
    text = (done.stdout or "") + (done.stderr or "")
    if "Success" not in text or package_installed(adb, package):
        raise DeviceError(
            "could not uninstall %s: %s"
            % (package, _first_text(text) or "the package is still installed")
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


def read_host_report(
    adb: Adb,
    scenario: str,
    *,
    package: str = HOST_PACKAGE,
    timeout: float = DEFAULT_RESULT_TIMEOUT,
) -> dict:
    """Read the proof host's report for one scenario without launching it."""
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
    return read_host_report(adb, scenario, package=package, timeout=timeout)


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


def clear_proof_log(adb: Adb, package: str = HOST_PACKAGE) -> None:
    # A stale PASS line from an earlier run must not be accepted as evidence
    # for this one, so a failure to clear the log aborts the run.
    adb.shell(
        "run-as",
        package,
        "rm",
        "-f",
        "files/proof.log",
        check=True,
    )


def read_proof_log(adb: Adb, package: str = HOST_PACKAGE) -> str:
    done = adb.exec_out(
        "run-as",
        package,
        "cat",
        "files/proof.log",
        timeout=30,
        check=False,
    )
    return done.stdout or ""


def instrumentation_output_ok(output: str) -> bool:
    """True only for one passing instrumentation test."""
    text = output or ""
    return (
        "OK (1 test)" in text
        and "FAILURES!!!" not in text
        and "INSTRUMENTATION_FAILED" not in text
        and "INSTRUMENTATION_STATUS: stack=" not in text
    )


def run_instrumentation(
    adb: Adb,
    method: str,
    *,
    timeout: float = DEFAULT_RESULT_TIMEOUT,
) -> str:
    """Run one androidTest method; require exactly one passing test."""
    done = adb.shell(
        "am",
        "instrument",
        "-w",
        "-r",
        "-e",
        "class",
        "%s#%s" % (HOST_TEST_CLASS, method),
        HOST_TEST_RUNNER,
        timeout=timeout + 120,
        check=False,
    )
    output = (done.stdout or "") + (done.stderr or "")
    if done.returncode != 0 or not instrumentation_output_ok(output):
        raise DeviceError(
            "instrumentation %s failed (exit %d):\n%s"
            % (method, done.returncode, _tail(output))
        )
    return output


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


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise DeviceError(message)


def check_allow_external_off(report: dict) -> None:
    check_scenario(report, "allow_external_off")
    observed = report.get("observed") or {}
    _require(
        observed.get("errCode") == ALLOW_OFF_ERR_CODE,
        "allow-external-apps refusal errCode=%r, expected %d"
        % (observed.get("errCode"), ALLOW_OFF_ERR_CODE),
    )
    _require(
        observed.get("exitCode") is None,
        "Termux returned an exit code for the refused command: %r"
        % (observed.get("exitCode"),),
    )
    _require(
        observed.get("stdout") == "",
        "the refused command wrote stdout: %r" % (observed.get("stdout"),),
    )
    _require(
        observed.get("stderr") == "",
        "the refused command wrote stderr: %r" % (observed.get("stderr"),),
    )
    _require(
        observed.get("line") is None,
        "the refused command returned a RESULT line: %r" % (observed.get("line"),),
    )
    _require(observed.get("ok") is False, "TermuxResult.ok() was not false")
    _require(
        observed.get("errmsg") == ALLOW_OFF_ERRMSG,
        "allow-external-apps errmsg is %r, expected %r"
        % (observed.get("errmsg"), ALLOW_OFF_ERRMSG),
    )
    _require(
        observed.get("summary") == ALLOW_OFF_SUMMARY,
        "allow-external-apps summary is %r, expected %r"
        % (observed.get("summary"), ALLOW_OFF_SUMMARY),
    )
    _require(
        observed.get("values") == {},
        "the refused command returned values: %r" % (observed.get("values"),),
    )
    _require(
        "DEVICE_TEST_COMMAND_RAN" not in (observed.get("stdout") or ""),
        "the command ran although allow-external-apps was off",
    )


def check_permission_refused(report: dict) -> None:
    check_scenario(report, "permission_revoked")
    observed = report.get("observed") or {}
    _require(
        report.get("permissionGranted") is False,
        "the report says the RUN_COMMAND permission was still granted",
    )
    _require(
        observed.get("permissionGranted") is False,
        "the scenario observed the RUN_COMMAND permission as granted",
    )
    _require(
        observed.get("problem") == PERMISSION_PROBLEM,
        "permission problem is %r, expected %r"
        % (observed.get("problem"), PERMISSION_PROBLEM),
    )
    _require(
        observed.get("grantCommand") == GRANT_COMMAND,
        "grant command is %r, expected %r"
        % (observed.get("grantCommand"), GRANT_COMMAND),
    )
    _require(
        observed.get("trySendReturned") is False,
        "TermuxCommand.trySend() returned %r without the permission"
        % (observed.get("trySendReturned"),),
    )
    _require(observed.get("sendThrew") is True, "TermuxCommand.send() did not throw")
    _require(
        observed.get("resultReceived") is False,
        "Termux returned a result without the RUN_COMMAND permission",
    )
    exception = observed.get("securityException") or ""
    _require(
        exception.startswith("java.lang.SecurityException:"),
        "missing permission raised %r, not a java.lang.SecurityException"
        % (exception,),
    )
    _require(
        TERMUX_PERMISSION in exception,
        "the SecurityException does not name %s: %r"
        % (TERMUX_PERMISSION, exception),
    )


def check_success(report: dict) -> None:
    check_scenario(report, "success")
    observed = report.get("observed") or {}
    _require(
        observed.get("errCode") == -1,
        "successful command errCode=%r" % (observed.get("errCode"),),
    )
    _require(
        observed.get("exitCode") == 0,
        "successful command exitCode=%r" % (observed.get("exitCode"),),
    )
    _require(observed.get("ok") is True, "TermuxResult.ok() was not true")
    _require(
        observed.get("line") == "device_test=ok",
        "successful RESULT line is %r" % (observed.get("line"),),
    )
    _require(
        observed.get("values") == {"device_test": "ok"},
        "successful values are %r" % (observed.get("values"),),
    )
    _require(
        observed.get("stdout") == "RESULT device_test=ok\n",
        "successful stdout is %r" % (observed.get("stdout"),),
    )
    _require(
        observed.get("stderr") == "",
        "successful stderr is %r" % (observed.get("stderr"),),
    )
    _require(
        observed.get("errmsg") == "",
        "successful errmsg is %r" % (observed.get("errmsg"),),
    )


def check_version_gate(report: dict) -> None:
    check_scenario(report, "version_below_supported")
    observed = report.get("observed") or {}
    _require(observed.get("installed") is True, "real Termux is not installed")
    _require(
        observed.get("realSupportsResult") is True,
        "real Termux %r does not support result bundles"
        % (observed.get("realVersion"),),
    )
    _require(
        observed.get("fakeInstalled") is True,
        "the fake PackageManager did not report Termux as installed",
    )
    _require(
        observed.get("fakeVersion") == FAKE_OLD_VERSION,
        "fake termuxVersion is %r, expected %r"
        % (observed.get("fakeVersion"), FAKE_OLD_VERSION),
    )
    _require(
        observed.get("fakeMinor") == 108,
        "fake minor version is %r, expected 108" % (observed.get("fakeMinor"),),
    )
    _require(
        observed.get("fakeSupportsResult") is False,
        "0.108.0 must not support result bundles",
    )
    _require(
        observed.get("boundaryVersion") == RESULT_FLOOR_VERSION,
        "boundary version is %r" % (observed.get("boundaryVersion"),),
    )
    _require(
        observed.get("boundarySupportsResult") is True,
        "0.109.0 must support result bundles",
    )
    _require(
        observed.get("gateSentence") == VERSION_GATE_SENTENCE,
        "version gate sentence is %r, expected %r"
        % (observed.get("gateSentence"), VERSION_GATE_SENTENCE),
    )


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


def _watchdog_restore_script(original: bytes) -> str:
    encoded = base64.b64encode(original).decode("ascii")
    return f"""#!/data/data/com.termux/files/usr/bin/sh
# Written by termux-adb-bridge tests/device.sh.
# Puts back the exact termux.properties bytes recorded before the toggle.
set -u
printf %s '{encoded}' | base64 -d > "$HOME/.termux/termux.properties"
termux-reload-settings >/dev/null 2>&1 || true
sha256sum "$HOME/.termux/termux.properties"
"""


def _watchdog_script(original: bytes, timeout_seconds: int, marker_dir: str) -> str:
    encoded = base64.b64encode(original).decode("ascii")
    return f"""#!/data/data/com.termux/files/usr/bin/sh
# Written by termux-adb-bridge tests/device.sh. The host cannot call
# RUN_COMMAND while allow-external-apps is off, so this in-Termux process is
# the restore path: it waits for the host's /sdcard signal and writes the exact
# bytes recorded before the toggle. The timeout is the fallback if the host
# dies or the marker directory is not writable.
set -u
MARKER='{marker_dir}'
PROPERTIES="$HOME/.termux/termux.properties"
RESTORE="$HOME/.termux/device-test-restore.sh"
WATCHDOG="$HOME/.termux/device-test-watchdog.sh"

restore() {{
  if printf %s '{encoded}' | base64 -d > "$PROPERTIES"; then
    termux-reload-settings >/dev/null 2>&1 || true
    sha256sum "$PROPERTIES" | awk '{{ print $1 }}' > "$MARKER/restored" 2>/dev/null || true
  fi
  rm -f "$WATCHDOG" "$HOME/.termux/device-test-watchdog.pid"
  exit 0
}}

trap 'restore' INT TERM HUP
mkdir -p "$MARKER" 2>/dev/null || true
# The host writes the restore signal from the shell UID, which is not the
# owner of a directory Termux created. 0777 is the portable way to let both
# sides of the /sdcard handshake write; a timeout still restores if the FUSE
# mount refuses the chmod. The parent needs it too: without the execute bit
# the shell cannot traverse into the run directory at all.
chmod 0777 "${{MARKER%/*}}" "$MARKER" 2>/dev/null || true
# RUN_ID is caller-overridable: never consume a signal or hash left by an
# earlier run that happened to use the same folder name.
rm -f "$MARKER/restore" "$MARKER/restored" 2>/dev/null || true
echo "$$" > "$MARKER/ready" 2>/dev/null || true
i=0
while [ "$i" -lt {timeout_seconds} ]; do
  if [ -f "$MARKER/restore" ]; then
    restore
  fi
  sleep 1
  i=$((i + 1))
done
restore
"""


def start_watchdog(
    adb: Adb,
    original: bytes,
    *,
    run_id: str,
    timeout_seconds: int = DEFAULT_WATCHDOG_TIMEOUT,
    package: str = HOST_PACKAGE,
) -> dict:
    """Write and start the in-Termux watchdog; return its state dict."""
    marker_dir = WATCHDOG_ROOT + "/" + run_id
    restore_b64 = base64.b64encode(
        _watchdog_restore_script(original).encode("utf-8")
    ).decode("ascii")
    watchdog_b64 = base64.b64encode(
        _watchdog_script(original, timeout_seconds, marker_dir).encode("utf-8")
    ).decode("ascii")
    script = (
        "set -e\n"
        "mkdir -p \"$HOME/.termux\"\n"
        "printf %%s '%s' | base64 -d > \"%s\"\n"
        "printf %%s '%s' | base64 -d > \"%s\"\n"
        "chmod 700 \"%s\" \"%s\"\n"
        "rm -f \"%s/ready\" \"%s/restored\" \"%s/restore\" 2>/dev/null || true\n"
        "if command -v setsid >/dev/null 2>&1; then\n"
        "  setsid nohup \"%s\" >/dev/null 2>&1 &\n"
        "else\n"
        "  nohup \"%s\" >/dev/null 2>&1 &\n"
        "fi\n"
        "echo \"WATCHDOG_STARTED pid=$!\"\n"
    ) % (
        restore_b64,
        TERMUX_RESTORE,
        watchdog_b64,
        TERMUX_WATCHDOG,
        TERMUX_RESTORE,
        TERMUX_WATCHDOG,
        marker_dir,
        marker_dir,
        marker_dir,
        TERMUX_WATCHDOG,
        TERMUX_WATCHDOG,
    )
    report = host_exec(adb, script, package=package)
    if "WATCHDOG_STARTED" not in host_exec_stdout(report):
        raise DeviceError("the in-Termux restore watchdog did not start")
    return {
        "runId": run_id,
        "markerDir": marker_dir,
        "timeoutSeconds": int(timeout_seconds),
        "armedAt": time.time(),
        "ready": wait_for_watchdog_ready(adb, marker_dir, timeout=5.0),
    }


def wait_for_watchdog_ready(adb: Adb, marker_dir: str, *, timeout: float) -> bool:
    deadline = time.monotonic() + max(1.0, timeout)
    while time.monotonic() < deadline:
        done = adb.shell("cat", marker_dir + "/ready", check=False)
        if done.returncode == 0 and (done.stdout or "").strip():
            return True
        time.sleep(0.25)
    return False


def signal_watchdog(adb: Adb, marker_dir: str) -> bool:
    """Create the host's restore signal. Returns false if adb could not."""
    adb.shell("mkdir", "-p", marker_dir, check=False)
    done = adb.shell("touch", marker_dir + "/restore", check=False)
    return done.returncode == 0


def wait_for_watchdog(
    adb: Adb,
    original: bytes,
    marker_dir: str,
    *,
    timeout: float,
) -> bool:
    """Wait for the watchdog's restored marker, then verify the bytes.

    Returns true when the marker was seen. The timeout fallback inside the
    watchdog may restore without a marker when Termux has no storage access,
    so a false return is not a failure by itself; the property check decides.
    """
    expected = sha256_hex(original)
    deadline = time.monotonic() + max(5.0, timeout)
    marker_seen = False
    while time.monotonic() < deadline:
        done = adb.shell("cat", marker_dir + "/restored", check=False)
        text = (done.stdout or "").strip()
        if text:
            marker_seen = True
            found = text.split()[0]
            if found != expected:
                raise DeviceError(
                    "the watchdog restored sha256 %s, expected %s"
                    % (found, expected)
                )
            break
        time.sleep(0.5)
    wait_for_property(adb, original, timeout=max(30.0, deadline - time.monotonic() + 30.0))
    return marker_seen


def cleanup_watchdog(
    adb: Adb,
    marker_dir: str | None,
    *,
    package: str = HOST_PACKAGE,
) -> None:
    if marker_dir:
        adb.shell("rm", "-rf", marker_dir, check=False)
    try:
        host_exec(
            adb,
            'rm -f "%s" "%s" "$HOME/.termux/device-test-watchdog.pid"'
            % (TERMUX_WATCHDOG, TERMUX_RESTORE),
            package=package,
        )
    except DeviceError:
        # The caller reports the property problem; a leftover script is not a
        # second failure and is removed by the next run.
        pass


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
