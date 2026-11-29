"""The Gradle-free APK build is the shared tool, vendored and pinned.

``build.sh`` used to carry its own aapt2/javac/d8/package/sign pipeline. That
pipeline now lives in termux-apkbuild, so this checks the two things a copy
makes easy to get wrong: that the vendored files are exactly the pinned release,
and that no build step grew back into ``build.sh``.

Run with ``python3 -m unittest discover -s test``.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "third_party" / "termux-apkbuild"


class VendoredToolTests(unittest.TestCase):
    def test_the_copy_reports_the_version_it_records(self):
        version = (VENDOR / "VERSION").read_text(encoding="utf-8").strip()
        self.assertTrue(version.startswith("termux-apkbuild "), version)
        reported = subprocess.run(
            [str(VENDOR / "bin" / "apkbuild"), "version"],
            capture_output=True, text=True, check=True).stdout.strip()
        # VERSION names the project and the tool names itself; the version
        # number is what both must agree on.
        self.assertEqual("apkbuild " + version.split()[-1], reported)

    def test_the_library_carries_the_same_version(self):
        version = (VENDOR / "VERSION").read_text(encoding="utf-8").strip()
        library = (VENDOR / "lib" / "apkbuild.sh").read_text(encoding="utf-8")
        match = re.search(r"(?m)^APKBUILD_VERSION=(\S+)$", library)
        self.assertIsNotNone(match, "APKBUILD_VERSION is gone from the library")
        self.assertEqual("termux-apkbuild " + match.group(1), version)

    def test_the_checksums_match_the_two_files(self):
        sums = (VENDOR / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        self.assertEqual(2, len(sums), sums)
        for line in sums:
            digest, name = line.split()
            path = VENDOR / name
            self.assertTrue(path.is_file(), f"{name} is missing")
            self.assertEqual(digest,
                             hashlib.sha256(path.read_bytes()).hexdigest(),
                             f"{name} does not match its checksum")

    def test_the_copy_is_the_tag_and_not_a_local_edit(self):
        # A consumer must be able to restore the release: the two files are
        # byte-identical to what `apkbuild-vendor` writes from the tag, and the
        # only extra files are the pin records.
        present = sorted(path.relative_to(VENDOR).as_posix()
                         for path in VENDOR.rglob("*") if path.is_file())
        self.assertEqual(["SHA256SUMS", "VERSION", "bin/apkbuild",
                          "lib/apkbuild.sh"], present)


class BuildScriptTests(unittest.TestCase):
    def setUp(self):
        self.script = (ROOT / "build.sh").read_text(encoding="utf-8")

    def test_it_calls_the_vendored_tool(self):
        self.assertIn('third_party/termux-apkbuild/bin/apkbuild', self.script)
        self.assertIn('"$apkbuild" apk', self.script)
        self.assertIn('"$apkbuild" version', self.script)

    def test_it_keeps_the_termux_invocation_contract(self):
        self.assertTrue(self.script.startswith("#!/usr/bin/env bash\n"),
                        "build.sh must run under bash, which the tool needs")
        self.assertIn('--out "$here/out/bridge.apk"', self.script)
        self.assertIn("--min-sdk 21", self.script)
        self.assertIn("--release 8", self.script)

    def test_it_compiles_the_library_modules_too(self):
        # The APK carries the two library modules as well as Bridge.java; the
        # script is the only thing that knows that, so it is worth guarding.
        self.assertIn('--sources "$here/src"', self.script)
        self.assertIn('--sources "$here/termux-result/src/main/java"', self.script)
        self.assertIn('--sources "$here/termux-run-command/src/main/java"', self.script)

    def test_it_verifies_with_the_tool_s_apksigner(self):
        self.assertIn('"$apkbuild" tool apksigner', self.script)
        self.assertIn('echo "SIGNED_OK"', self.script)

    def test_signing_stays_with_the_repository_key(self):
        self.assertIn("KEYSTORE=$here/keystore.jks", self.script)
        self.assertIn("KEY_ALIAS=bridge", self.script)
        # A build must not print the passwords it passes in the environment.
        for line in self.script.splitlines():
            if "PASSWORD" in line and not line.lstrip().startswith("export "):
                self.assertNotIn("echo", line,
                                 f"build.sh prints a password: {line.strip()!r}")

    def test_no_build_step_of_its_own_came_back(self):
        for command in ("aapt2 link", "javac -source", "javac --release",
                        "d8 --", "jar uf", "zipalign", "apksigner sign"):
            self.assertNotIn(command, self.script,
                             f"build.sh runs {command!r} again instead of the tool")


if __name__ == "__main__":
    unittest.main()
