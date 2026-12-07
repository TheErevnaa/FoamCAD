"""BUG-3748 / BUG-3753: Save of a read-only or legacy .FCStd file goes to FoamCAD's Save As with the reason named
(it failed with no file name, or opened a native dialog with no word why), and the open says so (plain CPython)."""

import os
import stat
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from _module_stubs import patch_modules  # noqa: E402
from Gui import open_session, save_driver  # noqa: E402


class SaveRedirect(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.plain = os.path.join(self.folder, "part.foamcad")
        self.locked = os.path.join(self.folder, "ro.foamcad")
        self.legacy = os.path.join(self.folder, "House.FCStd")
        for path in (self.plain, self.locked, self.legacy):
            with open(path, "wb") as handle:
                handle.write(b"x")
        os.chmod(self.locked, stat.S_IREAD)

    def tearDown(self):
        os.chmod(self.locked, stat.S_IREAD | stat.S_IWRITE)
        for name in os.listdir(self.folder):
            os.remove(os.path.join(self.folder, name))
        os.rmdir(self.folder)

    def test_reasons(self):
        self.assertEqual(save_driver.save_redirect_reason(self.plain), "")
        self.assertEqual(save_driver.save_redirect_reason(""), "")
        self.assertTrue(save_driver.file_read_only(self.locked))
        self.assertFalse(save_driver.file_read_only(self.plain))
        locked = save_driver.save_redirect_reason(self.locked)
        self.assertIn(self.locked, locked)
        self.assertIn("read-only", locked)
        legacy = save_driver.save_redirect_reason(self.legacy)
        self.assertIn(self.legacy, legacy)
        self.assertIn("keeps it unchanged", legacy)

    def test_save_and_save_as_go_to_the_redirect(self):
        driver = save_driver.SaveDriver()
        calls = []
        for path, save_as, ask in ((self.locked, False, True), (self.legacy, False, True), (self.legacy, True, False)):
            doc = types.SimpleNamespace(Name="Doc", FileName=path)
            with mock.patch.object(save_driver, "redirect_to_save_as",
                                   lambda d, reason, ask=True: calls.append((d.FileName, ask)) or True):
                self.assertTrue(driver._on_save(doc, save_as))
            self.assertEqual(calls[-1], (path, ask))

    def test_a_writable_foamcad_file_is_not_redirected(self):
        driver = save_driver.SaveDriver()
        doc = types.SimpleNamespace(Name="Doc", FileName=self.plain, Restoring=False, isSavingCopy=lambda: False,
                                    getDependentDocuments=lambda: [])
        with mock.patch.object(save_driver, "redirect_to_save_as", side_effect=AssertionError("redirected")), \
                mock.patch.object(save_driver, "enabled", return_value=False):
            self.assertFalse(driver._on_save(doc, False))   # not eligible: the stock save runs

    def test_open_notes_the_read_only_file(self):
        said = []
        stub = types.ModuleType("Gui.statusbar")
        stub.user_message = said.append
        with patch_modules({"Gui.statusbar": stub}):
            open_session.note_save_target(None, self.locked)
            open_session.note_save_target(None, self.plain)
        self.assertEqual(len(said), 1)
        self.assertIn(self.locked, said[0])
        self.assertIn("Save will ask", said[0])


class TransientLock(unittest.TestCase):
    """BUG-3910: "file is marked as read-only" on a writable file (another program's handle) is tried again."""

    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".foamcad")
        os.close(handle)

    def tearDown(self):
        os.chmod(self.path, stat.S_IREAD | stat.S_IWRITE)
        os.remove(self.path)

    def test_writable_file_is_retried(self):
        tries, pauses = [], []

        def save():
            tries.append(1)
            if len(tries) < 3:
                raise OSError("Unable to save document because file is marked as read-only")
            return "saved"
        self.assertEqual(save_driver.save_retrying(save, self.path, sleep=pauses.append), "saved")
        self.assertEqual((len(tries), len(pauses)), (3, 2))

    def test_a_read_only_file_or_another_error_fails_at_once(self):
        def locked():
            raise OSError("Unable to save document because file is marked as read-only")

        def broken():
            raise RuntimeError("disk full")
        pauses = []
        with self.assertRaisesRegex(RuntimeError, "disk full"):
            save_driver.save_retrying(broken, self.path, sleep=pauses.append)
        os.chmod(self.path, stat.S_IREAD)
        with self.assertRaisesRegex(OSError, "read-only"):
            save_driver.save_retrying(locked, self.path, sleep=pauses.append)
        self.assertEqual(pauses, [])

    def test_mcp_failure_names_the_file(self):
        from foamcad.agent.app_endpoint import save_failure_text

        error = OSError("Unable to save document because file is marked as read-only")
        writable = save_failure_text("Doc", self.path, error)
        self.assertIn(self.path, writable)
        self.assertIn("another program held it open", writable)
        os.chmod(self.path, stat.S_IREAD)
        locked = save_failure_text("Doc", self.path, error)
        self.assertIn("save under a new name", locked)


if __name__ == "__main__":
    unittest.main()
