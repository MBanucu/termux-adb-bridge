"""Device-free tests for the device tier's parsers and assertions.

The phone tier cannot run in CI, but its decision logic can: these tests feed
the same JSON shapes the proof host writes and require the same refusal
sentences Termux sends. They do not touch adb or a phone.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import device_support as ds  # noqa: E402


def report(scenario, *, status="passed", observed=None, permission=True):
    return {
        "scenario": scenario,
        "status": status,
        "reason": "",
        "assertions": [{"name": "recorded", "ok": True, "detail": ""}],
        "observed": observed or {},
        "permissionGranted": permission,
    }


def allow_off_report(**overrides):
    observed = {
        "errCode": ds.ALLOW_OFF_ERR_CODE,
        "exitCode": None,
        "stdout": "",
        "stderr": "",
        "line": None,
        "ok": False,
        "errmsg": ds.ALLOW_OFF_ERRMSG,
        "summary": ds.ALLOW_OFF_SUMMARY,
        "values": {},
    }
    observed.update(overrides)
    return report("allow_external_off", observed=observed)


def permission_report(**overrides):
    observed = {
        "permissionGranted": False,
        "problem": ds.PERMISSION_PROBLEM,
        "grantCommand": ds.GRANT_COMMAND,
        "trySendReturned": False,
        "sendThrew": True,
        "resultReceived": False,
        "securityException": (
            "java.lang.SecurityException: Permission Denial: starting Intent "
            "{ act=com.termux.RUN_COMMAND } requires "
            "com.termux.permission.RUN_COMMAND"
        ),
    }
    observed.update(overrides)
    return report("permission_revoked", observed=observed, permission=False)


def success_report(**overrides):
    observed = {
        "errCode": -1,
        "exitCode": 0,
        "ok": True,
        "line": "device_test=ok",
        "values": {"device_test": "ok"},
        "stdout": "RESULT device_test=ok\n",
        "stderr": "",
        "errmsg": "",
    }
    observed.update(overrides)
    return report("success", observed=observed)


def version_report(**overrides):
    observed = {
        "installed": True,
        "realVersion": "0.118.3",
        "realSupportsResult": True,
        "fakeInstalled": True,
        "fakeVersion": ds.FAKE_OLD_VERSION,
        "fakeMinor": 108,
        "fakeSupportsResult": False,
        "boundaryVersion": ds.RESULT_FLOOR_VERSION,
        "boundarySupportsResult": True,
        "gateSentence": ds.VERSION_GATE_SENTENCE,
    }
    observed.update(overrides)
    return report("version_below_supported", observed=observed)


class AllowExternalParserTest(unittest.TestCase):
    def test_true_and_false(self):
        self.assertTrue(ds.allow_external_apps("allow-external-apps=true\n"))
        self.assertFalse(ds.allow_external_apps("allow-external-apps=false\n"))

    def test_last_assignment_wins(self):
        text = "allow-external-apps=true\nallow-external-apps=false\n"
        self.assertFalse(ds.allow_external_apps(text))

    def test_comments_and_other_keys_are_ignored(self):
        text = (
            "# allow-external-apps=true\n"
            "!allow-external-apps=true\n"
            "back-key=escape\n"
        )
        self.assertFalse(ds.allow_external_apps(text))

    def test_spacing_crlf_and_bytes(self):
        text = b"  allow-external-apps = TRUE  \r\n"
        self.assertTrue(ds.allow_external_apps(text))


class AllowExternalAssertionTest(unittest.TestCase):
    def test_exact_refusal(self):
        ds.check_allow_external_off(allow_off_report())

    def test_wrong_error_code_is_rejected(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_allow_external_off(allow_off_report(errCode=1))

    def test_wrong_errmsg_is_rejected(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_allow_external_off(
                allow_off_report(
                    errmsg=(
                        "RUN_COMMAND requires `allow-external-apps` property to "
                        "be set to `true`"
                    )
                )
            )

    def test_exit_code_must_be_absent(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_allow_external_off(allow_off_report(exitCode=1))

    def test_command_must_not_have_run(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_allow_external_off(
                allow_off_report(stdout="DEVICE_TEST_COMMAND_RAN\n")
            )

    def test_summary_must_match(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_allow_external_off(
                allow_off_report(summary="no RESULT line")
            )


class PermissionAssertionTest(unittest.TestCase):
    def test_exact_refusal(self):
        ds.check_permission_refused(permission_report())

    def test_problem_must_match(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_permission_refused(
                permission_report(problem="missing RUN_COMMAND permission")
            )

    def test_try_send_must_be_false(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_permission_refused(permission_report(trySendReturned=True))

    def test_send_must_throw(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_permission_refused(permission_report(sendThrew=False))

    def test_exception_must_name_the_permission(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_permission_refused(
                permission_report(
                    securityException="java.lang.SecurityException: denied"
                )
            )

    def test_permission_must_still_be_revoked(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_permission_refused(
                permission_report(permissionGranted=True)
            )


class SuccessAssertionTest(unittest.TestCase):
    def test_exact_success(self):
        ds.check_success(success_report())

    def test_result_line_must_match(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_success(success_report(line="device_test=maybe"))

    def test_stdout_must_match(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_success(success_report(stdout="noise\nRESULT device_test=ok\n"))

    def test_ok_must_be_true(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_success(success_report(ok=False))


class VersionGateAssertionTest(unittest.TestCase):
    def test_exact_gate(self):
        ds.check_version_gate(version_report())

    def test_fake_version_must_be_0_108_0(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_version_gate(version_report(fakeVersion="0.118.3"))

    def test_fake_supports_result_must_be_false(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_version_gate(version_report(fakeSupportsResult=True))

    def test_boundary_must_support(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_version_gate(version_report(boundarySupportsResult=False))

    def test_gate_sentence_must_match(self):
        with self.assertRaises(ds.DeviceError):
            ds.check_version_gate(version_report(gateSentence="too old"))


class InstrumentationOutputTest(unittest.TestCase):
    def test_one_passing_test(self):
        self.assertTrue(
            ds.instrumentation_output_ok(
                "INSTRUMENTATION_STATUS_CODE: 1\n"
                "INSTRUMENTATION_STATUS_CODE: 0\n"
                "OK (1 test)\n"
            )
        )

    def test_failure_is_rejected(self):
        self.assertFalse(
            ds.instrumentation_output_ok(
                "FAILURES!!!\nTests run: 1, Failures: 1\n"
            )
        )
        self.assertFalse(ds.instrumentation_output_ok("OK (2 tests)"))

    def test_no_tests_is_rejected(self):
        self.assertFalse(ds.instrumentation_output_ok("OK (0 tests)"))


class WatchdogScriptTest(unittest.TestCase):
    def test_watchdog_waits_for_the_host_signal_and_restores_bytes(self):
        original = b"allow-external-apps=true\n"
        script = ds._watchdog_script(original, 120, "/sdcard/Download/run-1")
        self.assertIn('MARKER=\'/sdcard/Download/run-1\'', script)
        self.assertIn('"$MARKER/restore"', script)
        self.assertIn('"$MARKER/restored"', script)
        self.assertIn("while [ \"$i\" -lt 120 ]", script)
        self.assertIn(ds.base64.b64encode(original).decode("ascii"), script)
        self.assertIn("trap 'restore' INT TERM HUP", script)

    def test_restore_script_is_byte_exact(self):
        original = b"# x\r\nallow-external-apps=true\r\n"
        script = ds._watchdog_restore_script(original)
        self.assertIn(ds.base64.b64encode(original).decode("ascii"), script)
        self.assertIn("base64 -d", script)
        self.assertIn("sha256sum", script)


class PropertyTest(unittest.TestCase):
    def test_sha256(self):
        self.assertEqual(
            ds.sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        )


if __name__ == "__main__":
    unittest.main()
