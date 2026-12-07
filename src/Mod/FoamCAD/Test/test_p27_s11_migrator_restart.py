# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11 lane A run 13: BUG-3584, BUG-4462, BUG-4463, BUG-4464, the old-profile migrator (C++ sources).

On ERE-3 (OWNER-ITEMS-20261203) the "Welcome to FoamCAD 1.0" migrator opened after the main window and every
workbench were up: an MCP client created documents while it was open (4464), the restart lost them (3584), Cancel on
the restart's "Unsaved Document" prompt still exited (4463: `restart` ran `QCoreApplication::exit(0); _Exit(0)`
whatever `close()` answered), and `_Exit` (ExitProcess on Windows) aborted in shiboken's BindingManager teardown
with the old process alive 7.5 s beside the new one (4462). The migrator now runs before the GUI init script, and
its restart never discards a document and ends the old process at once. Source checks; the build is the lead's.
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
STARTUP = SRC / "Gui" / "StartupProcess.cpp"
MIGRATOR = SRC / "Gui" / "Dialogs" / "DlgVersionMigrator.cpp"


def body(source, signature):
    start = source.index(signature)
    brace = source.index("{", start)
    depth, i = 0, brace
    while True:
        depth += {"{": 1, "}": -1}.get(source[i], 0)
        if depth == 0:
            return source[brace:i + 1]
        i += 1


def calls(text):
    """Statements of a function body without comments."""
    return re.sub(r"//[^\n]*", "", text)


class MigratorSources(unittest.TestCase):
    def setUp(self):
        if not (STARTUP.exists() and MIGRATOR.exists()):
            self.skipTest("FoamCAD Gui sources are not in this tree")
        self.startup = STARTUP.read_text(encoding="utf-8")
        self.migrator = MIGRATOR.read_text(encoding="utf-8")

    def test_the_migration_runs_before_the_gui_init_script(self):
        """3584/4464: before `showMainWindow` (runInitGuiScript: agent endpoint, workers, documents)."""
        execute = calls(body(self.startup, "void StartupPostProcess::execute()"))
        order = [name for name in re.findall(r"(\w+)\(\);", execute)]
        self.assertIn("checkVersionMigration", order)
        self.assertLess(order.index("checkVersionMigration"), order.index("showMainWindow"))
        self.assertLess(order.index("checkVersionMigration"), order.index("activateWorkbench"))

    def test_the_restart_keeps_any_document_and_never_exits_on_a_refused_close(self):
        """4463: no exit while a document exists; the old aboutToQuit/close() route (Cancel ignored) is gone."""
        restart = calls(body(self.migrator, "void DlgVersionMigrator::restart(const QString& message)"))
        guard = restart.index("getDocuments().empty()")
        self.assertLess(guard, restart.index("startDetached"))
        self.assertLess(guard, restart.index("_Exit(0)"))
        self.assertIn("return;", restart[guard:restart.index("startDetached")])
        self.assertNotIn("aboutToQuit", restart)
        self.assertNotIn("QCoreApplication::exit", restart)

    def test_the_old_process_ends_without_dll_teardown_on_windows(self):
        """4462: TerminateProcess before `_Exit`, after the new process was started."""
        restart = calls(body(self.migrator, "void DlgVersionMigrator::restart(const QString& message)"))
        self.assertLess(restart.index("startDetached"), restart.index("TerminateProcess(GetCurrentProcess(), 0)"))
        self.assertLess(restart.index("TerminateProcess"), restart.index("_Exit(0)"))
        self.assertIn("# include <windows.h>", self.migrator)

    def test_the_dialog_has_its_own_window(self):
        """It opens before the main window is shown, so it is not owned by that hidden window."""
        self.assertRegex(self.migrator, r"DlgVersionMigrator::DlgVersionMigrator\(MainWindow\* mw\)\s*(//[^\n]*\s*)?"
                                        r":\s*QDialog\(nullptr\)")


if __name__ == "__main__":
    unittest.main()
