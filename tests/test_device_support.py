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


class RefusalAssertionTest(unittest.TestCase):
    def test_allow_external_refusal(self):
        payload = report(
            "allow_external_off",
            observed={
                "errmsg": (
                    "com.termux requires `allow-external-apps` property to be set "
                    "to `true` in `/data/data/com.termux/files/home/.termux/"
                    "termux.properties` file."
                ),
                "exitCode": None,
                "stdout": "",
            },
        )
        ds.check_allow_external_off(payload)

    def test_allow_external_refusal_must_name_the_property(self):
        payload = report(
            "allow_external_off",
            observed={"errmsg": "permission denied", "exitCode": None, "stdout": ""},
        )
        with self.assertRaises(ds.DeviceError):
            ds.check_allow_external_off(payload)

    def test_allow_external_refusal_must_not_run_the_command(self):
        payload = report(
            "allow_external_off",
            observed={
                "errmsg": "allow-external-apps must be true",
                "exitCode": None,
                "stdout": "DEVICE_TEST_COMMAND_RAN\n",
            },
        )
        with self.assertRaises(ds.DeviceError):
            ds.check_allow_external_off(payload)

    def test_permission_refusal(self):
        payload = report(
            "permission_revoked",
            observed={
                "resultReceived": False,
                "securityException": (
                    "java.lang.SecurityException: Permission Denial: starting "
                    "Intent { ... } requires com.termux.permission.RUN_COMMAND"
                ),
            },
            permission=False,
        )
        ds.check_permission_refused(payload)

    def test_permission_refusal_needs_security_exception(self):
        payload = report(
            "permission_revoked",
            observed={"resultReceived": False, "securityException": "timeout"},
            permission=False,
        )
        with self.assertRaises(ds.DeviceError):
            ds.check_permission_refused(payload)

    def test_success(self):
        payload = report(
            "success",
            observed={
                "errCode": -1,
                "exitCode": 0,
                "values": {"device_test": "ok"},
            },
        )
        ds.check_success(payload)

    def test_version_skip_needs_reason(self):
        payload = report(
            "version_below_supported",
            status="skipped",
            observed={"termuxVersion": "0.118.3", "minor": 118, "supportsResult": True},
        )
        payload["reason"] = (
            "installed Termux 0.118.3 is >= 0.109; producing the below-0.109 "
            "no-result branch would replace the phone's Termux"
        )
        ds.check_version_skip(payload)

        payload["reason"] = ""
        with self.assertRaises(ds.DeviceError):
            ds.check_version_skip(payload)

    def test_version_skip_records_a_consistent_gate(self):
        payload = report(
            "version_below_supported",
            status="skipped",
            observed={"termuxVersion": "0.108.0", "minor": 108, "supportsResult": False},
        )
        payload["reason"] = "installed Termux 0.108.0 is below 0.109"
        ds.check_version_skip(payload)

        payload["observed"]["supportsResult"] = True
        with self.assertRaises(ds.DeviceError):
            ds.check_version_skip(payload)

    def test_a_failed_assertion_is_not_a_pass(self):
        payload = report("success")
        payload["assertions"][0]["ok"] = False
        with self.assertRaises(ds.DeviceError):
            ds.check_scenario(payload, "success")


class PropertyTest(unittest.TestCase):
    def test_sha256(self):
        self.assertEqual(
            ds.sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        )


if __name__ == "__main__":
    unittest.main()
