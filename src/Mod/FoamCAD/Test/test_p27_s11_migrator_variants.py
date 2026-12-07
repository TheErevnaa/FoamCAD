# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 13 lane D: BUG-4463, the migrator's reset and share variants and "no restart while a document is
open" (C++ sources; the build is the lead's).

R29 could not open the dialog's drop-down from outside, so these paths were never run. Read against the sources they
had three faults, all on the path where a document is open:
  - the "Restarting" notice was shown first and the restart then did not happen;
  - the note said "The configuration was copied" after a reset too, and the reset left the dialog open;
  - the Copy button's click was connected twice (SplitButton already turns it into ``defaultClicked``), so with a
    document open the whole migration ran twice.
`tests/src/Gui/Dialogs/DlgVersionMigrator.cpp` (``DlgVersionMigrator_Tests_run``, offscreen) drives the three paths by
triggering the menu actions and clicking Copy in a private FOAMCAD_USER_HOME; these checks keep the sources honest.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
MIGRATOR = ROOT / "src" / "Gui" / "Dialogs" / "DlgVersionMigrator.cpp"
QTEST = ROOT / "tests" / "src" / "Gui" / "Dialogs" / "DlgVersionMigrator.cpp"


def body(source, signature):
    start = source.index(signature)
    brace = source.index("{", start)
    depth, i = 0, brace
    while True:
        depth += {"{": 1, "}": -1}.get(source[i], 0)
        if depth == 0:
            return re.sub(r"//[^\n]*", "", source[brace:i + 1])
        i += 1


class MigratorVariants(unittest.TestCase):
    def setUp(self):
        if not (MIGRATOR.exists() and QTEST.exists()):
            self.skipTest("FoamCAD Gui sources are not in this tree")
        self.source = MIGRATOR.read_text(encoding="utf-8")
        self.qtest = QTEST.read_text(encoding="utf-8")

    def test_copy_runs_the_migration_once(self):
        ctor = body(self.source, "DlgVersionMigrator::DlgVersionMigrator(MainWindow* mw)")
        self.assertEqual(ctor.count("&DlgVersionMigrator::migrate"), 1)
        self.assertNotIn("mainButton(), &QPushButton::clicked", ctor)

    def test_no_restart_notice_while_a_document_is_open(self):
        restart = body(self.source, "void DlgVersionMigrator::restart(const QString& message)")
        guard = restart.index("getDocuments().empty()")
        self.assertLess(guard, restart.index("Restarting"))
        kept = restart[guard:restart.index("Restarting")]
        self.assertIn("message", kept)          # names what was done: copy or new default configuration
        self.assertNotIn("copied", kept)
        self.assertIn("accept();", kept)        # the dialog closes, the start-up goes on
        self.assertIn("return;", kept)

    def test_the_qt_test_drives_every_variant(self):
        for name in ("reset_with_a_document_open_creates_the_directory_and_does_not_restart",
                     "share_marks_the_version_and_closes_without_a_restart",
                     "copy_with_a_document_open_copies_and_does_not_restart"):
            self.assertIn("void %s()" % name, self.qtest)
        self.assertIn("FOAMCAD_USER_HOME", self.qtest)  # never the real profile
        self.assertIn('"Use a new default configuration"', self.qtest)
        self.assertIn('"Share configuration with previous version"', self.qtest)
        self.assertIn('menu->addAction(tr("Use a new default configuration"))', self.source)
        self.assertIn('menu->addAction(tr("Share configuration with previous version"))', self.source)


if __name__ == "__main__":
    unittest.main()
