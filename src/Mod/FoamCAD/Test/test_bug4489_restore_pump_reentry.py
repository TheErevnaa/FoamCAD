# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4489: App::Document::restore -> SequencerBar::setValue -> processEvents ran a Python timer slot that called
Command.isActive / Command::invoke on the half-restored document (ERE-3 hang stack, r29 part2). Reachable by a user
through every synchronous open (recovery, insert/open part, onboarding samples, open_router fallback, documents
with links, MCP open). The progress bar now pumps through GUIApplication::pumpEvents: inside a restore it excludes
user input and socket notifiers and marks the pump; commands then defer invoke and do not run their isActive test.

The C++ needs a build and a GUI replay; this checks the source keeps the rules. Plain CPython; skipped where the
C++ sources are not next to the module (build tree)."""
import pathlib
import re
import unittest

GUI = pathlib.Path(__file__).resolve().parents[3] / "Gui"


def text(name):
    path = GUI / name
    if not path.is_file():
        raise unittest.SkipTest("C++ source not found at %s (build tree)" % path)
    return path.read_text(encoding="utf-8")


def body(source, signature):
    start = source.index(signature)
    end = re.compile(r"\n}\n").search(source, start)
    return source[start:end.end()]


class RestorePump(unittest.TestCase):
    def test_progress_bar_pumps_only_through_the_guarded_pump(self):
        bar = text("ProgressBar.cpp")
        self.assertNotIn("qApp->processEvents()", bar)
        self.assertEqual(bar.count("GUIApplication::pumpEvents();"), 4)

    def test_pump_inside_a_restore_excludes_input_and_is_marked(self):
        pump = body(text("GuiApplication.cpp"), "void GUIApplication::pumpEvents()")
        self.assertIn("App::GetApplication().isRestoring()", pump)
        self.assertIn("QEventLoop::ExcludeUserInputEvents | QEventLoop::ExcludeSocketNotifiers", pump)
        self.assertIn("++restorePumpDepth", pump)
        self.assertIn("--restorePumpDepth", pump)  # in a destructor: an exception from an event still unwinds it

    def test_commands_do_not_run_against_the_half_restored_document(self):
        cmd = text("Command.cpp")
        invoke = body(cmd, "void Command::invoke(int i, TriggerSource trigger)")
        guard = invoke.index("GUIApplication::isRestorePumping()")
        self.assertLess(guard, invoke.index("_invoke("))
        self.assertIn("QTimer::singleShot(", invoke[guard:])
        self.assertIn("getCommandByName(name.c_str())", invoke[guard:])
        test_active = body(cmd, "void Command::testActive()")
        self.assertLess(test_active.index("isRestorePumping()"), test_active.index("bool bActive = isActive()"))
        is_active = body(text("CommandPyImp.cpp"), "PyObject* CommandPy::isActive(PyObject* args) const")
        self.assertLess(is_active.index("isRestorePumping()"), is_active.index("cmd->isActive()"))
        self.assertIn("action->isEnabled()", is_active)
        update = body(text("MainWindow.cpp"), "void MainWindow::_updateActions()")
        self.assertLess(update.index("isRestorePumping()"), update.index("testActive()"))


if __name__ == "__main__":
    unittest.main()
