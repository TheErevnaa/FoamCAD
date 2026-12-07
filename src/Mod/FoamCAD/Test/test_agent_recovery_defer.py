# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-246: which recovery folders make an agent launch defer FoamCAD's modal
Document Recovery, and the launcher's dialog hint. Plain CPython."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui.agent_session import stale_native_recovery  # noqa: E402
from foamcad.agent.mcp import _dialog_titles  # noqa: E402


class StaleNativeRecoveryTests(unittest.TestCase):
    def folder(self, root, name, recovery=True):
        path = Path(root) / name
        path.mkdir()
        if recovery:
            (path / "fc_recovery_file.xml").write_text("<AutoRecovery/>", "utf-8")
        return str(path)

    def test_only_other_processes_folders_with_a_recovery_file_count(self):
        with tempfile.TemporaryDirectory() as cache:
            stale = self.folder(cache, "FoamCAD_Doc_aaaa_da39a3_424242")
            self.folder(cache, "FoamCAD_Doc_bbbb_da39a3_%d" % os.getpid())  # this process
            self.folder(cache, "FoamCAD_Doc_cccc_da39a3_515151", recovery=False)  # nothing to offer
            self.folder(cache, "OtherApp_Doc_dddd_da39a3_616161")  # another executable
            (Path(cache) / "FoamCAD_424242.lock").write_bytes(b"")
            self.assertEqual(stale_native_recovery(cache, "FoamCAD", os.getpid()), [stale])

    def test_missing_cache_is_no_recovery(self):
        self.assertEqual(stale_native_recovery(os.path.join(tempfile.gettempdir(), "no-such-cache-246"),
                                               "FoamCAD", os.getpid()), [])


class DialogHintTests(unittest.TestCase):
    def test_no_pid_has_no_dialogs(self):
        self.assertEqual(_dialog_titles(None), [])

    @unittest.skipUnless(sys.platform == "win32", "Win32 window enumeration")
    def test_a_windowless_process_has_no_dialogs(self):
        self.assertEqual(_dialog_titles(os.getpid()), [])


if __name__ == "__main__":
    unittest.main()
