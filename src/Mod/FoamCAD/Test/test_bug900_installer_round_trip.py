# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-900: the per-user NSIS installer was never compiled or round-tripped, and audit_nsis accepted any MultiUser
level. Both audits now hold a MultiUser script to the per-user rules the shipped installer follows (Standard level,
HKCU only, current-user shell folders), and Distribution/installer_round_trip.py installs, launches and uninstalls
it on the test machine. These tests cover the audits and the round trip's pure parts; nothing here runs an
installer (the registry is only read). Plain CPython."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
DIST = MODULE / "Distribution"
SCRIPT = DIST / "FoamCAD-installer.nsi"
for _path in (str(MODULE), str(DIST)):
    if _path not in sys.path:
        sys.path.insert(0, _path)
from foamcad.release.installer import audit_nsis  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PerUserAuditTests(unittest.TestCase):
    def setUp(self):
        self.structural = _load("bug900_installer_audit", DIST / "installer_audit.py")
        self.text = SCRIPT.read_text("utf-8")

    def _both(self, text):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "installer.nsi"
            path.write_text(text, "utf-8")
            return audit_nsis(path), self.structural.audit_script(path)

    def test_the_shipped_installer_passes_both_audits(self):
        nsis, structural = self._both(self.text)
        self.assertEqual(nsis["findings"], [])
        self.assertEqual(structural["failures"], [])

    def test_an_elevating_multiuser_level_fails_both(self):
        for level in ("Highest", "Admin", "Power"):
            text = self.text.replace("!define MULTIUSER_EXECUTIONLEVEL Standard", "!define MULTIUSER_EXECUTIONLEVEL " + level)
            nsis, structural = self._both(text)
            self.assertIn("NSIS-PER-USER", [f["code"] for f in nsis["findings"]], level)
            self.assertIn("per-user:elevating-multiuser-level", structural["failures"], level)

    def test_a_machine_hive_or_all_users_folders_fail_both(self):
        for line, name in (('WriteRegStr HKLM "Software\\FoamCAD" "X" "1"', "per-user:machine-hive"),
                           ("SetShellVarContext all", "per-user:all-users-shell-folders")):
            text = self.text.replace("  SetOverwrite on\n", "  SetOverwrite on\n  %s\n" % line)
            nsis, structural = self._both(text)
            self.assertIn("NSIS-PER-USER", [f["code"] for f in nsis["findings"]], line)
            self.assertIn(name, structural["failures"], line)

    def test_an_admin_installer_without_multiuser_still_passes(self):
        text = "\n".join(("RequestExecutionLevel admin", "InstallDir $PROGRAMFILES64\\FoamCAD", "SetRegView 64",
                          "!insertmacro MUI_PAGE_LICENSE license.txt", "!insertmacro MUI_PAGE_DIRECTORY",
                          'WriteRegStr HKLM "Software\\FoamCAD" "InstallDir" "$INSTDIR"',
                          "SetOutPath $INSTDIR", "WriteUninstaller $INSTDIR\\uninstall.exe", 'Section "Uninstall"',
                          "SectionEnd"))
        self.assertEqual(self._both(text)[0]["decision"], "pass")


class RoundTripTests(unittest.TestCase):
    def setUp(self):
        self.trip = _load("bug900_round_trip", DIST / "installer_round_trip.py")

    def test_silent_install_puts_an_unquoted_folder_last(self):
        self.assertEqual(self.trip.install_command(r"C:\x\setup.exe", r"C:\scratch dir\install"),
                         [r"C:\x\setup.exe", "/S", r"/D=C:\scratch dir\install"])

    def test_the_manifest_level_is_read(self):
        blob = b'MZ...<requestedPrivileges><requestedExecutionLevel level="asInvoker" uiAccess="false"/>'
        self.assertEqual(self.trip.execution_level(blob), "asInvoker")
        self.assertIsNone(self.trip.execution_level(b"MZ no manifest"))

    def test_leftovers_are_named(self):
        before = {"HKCU": {"a": None, "b": {"values": {"x": 1}, "subkeys": []}}, "shortcuts": {"desktop": False},
                  "appdata_foamcad": True}
        after = {"HKCU": {"a": {"values": {}, "subkeys": []}, "b": {"values": {"x": 1}, "subkeys": []}},
                 "shortcuts": {"desktop": True}, "appdata_foamcad": True}
        changed = self.trip.differences(before, after)
        self.assertEqual(changed, ["HKCU.a", "shortcuts.desktop"])
        self.assertEqual(self.trip.state_at(after, "HKCU.a"), {"values": {}, "subkeys": []})
        self.assertEqual(self.trip.differences(before, before), [])

    def test_an_existing_install_or_a_used_scratch_refuses(self):
        clean = {"HKCU": {self.trip.UNINSTALL: None, "Software\\FoamCAD": {"values": {}, "subkeys": ["FoamCAD"]}},
                 "shortcuts": {"desktop": False, "start_menu": False}}
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(self.trip.refusals(clean, Path(temporary) / "new"), [])
            (Path(temporary) / "left.txt").write_text("x")
            self.assertTrue(self.trip.refusals(clean, temporary))
        installed = {"HKCU": {self.trip.UNINSTALL: {"values": {}, "subkeys": []},
                              "Software\\FoamCAD": {"values": {"InstallDir": "C:\\x"}, "subkeys": []}},
                     "shortcuts": {"desktop": True, "start_menu": False}}
        self.assertEqual(len(self.trip.refusals(installed, "Z:\\never")), 3)

    def test_the_launch_sees_only_windows_and_scratch_user_data(self):
        env = self.trip.clean_environment(r"C:\scratch\userdata")
        self.assertNotIn("PYTHONHOME", env)
        self.assertEqual(env["FOAMCAD_USER_DATA"], r"C:\scratch\userdata")
        self.assertTrue(all("system32" in p.lower() or p.lower().endswith("windows") for p in env["PATH"].split(os.pathsep)))

    def test_every_key_the_installer_writes_is_watched(self):
        text = SCRIPT.read_text("utf-8").replace("${UNINSTALL_KEY}", self.trip.UNINSTALL)
        import re
        written = set(re.findall(r'(?m)^\s*WriteReg\w+\s+SHCTX\s+"([^"]+)"', text))
        self.assertTrue(written)
        for key in written:  # a watched key, or below one (a left subkey shows in its parent's subkey list)
            self.assertTrue(any(key == k or key.startswith(k + "\\") for k in self.trip.KEYS), key)

    @unittest.skipUnless(sys.platform == "win32", "Windows registry and shell folders")
    def test_the_snapshot_reads_without_writing(self):
        state = self.trip.snapshot()
        self.assertEqual(set(state["HKCU"]), set(self.trip.KEYS))
        self.assertEqual(set(state["shortcuts"]), {"start_menu", "desktop"})

    def test_listed(self):
        cmake = (MODULE / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("Distribution/installer_round_trip.py", cmake)
        self.assertIn("Test/test_bug900_installer_round_trip.py", cmake)


if __name__ == "__main__":
    unittest.main()
