# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X9: dialogs and controls the GUI input tools could not reach (plain CPython, stubs).

- BUG-3403: the ribbon's Import / Export CSV run FoamCAD's file dialog and CAD.SPREADSHEET.IMPORT/EXPORT, not the stock
  commands' platform dialog;
- BUG-3413: What's This and Start Agent Session say what happened on the status line;
- BUG-3415: the minibar is placed at the input tools' last pointer point while the real cursor has not moved;
- BUG-3414: the ribbon's More tools button, the Named views and Appearance dialog controls have objectNames.

The file dialog choice itself (BUG-3348/3370/3385/3403) is in test_options_host_wrappers.
"""
import os
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "Gui"))
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import input_context  # noqa: E402
import native_tasks as nt  # noqa: E402
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import commands_param as cp  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def source(name):
    with open(os.path.join(ROOT, "Gui", name), encoding="utf-8") as handle:
        return handle.read()


class BrokerRoutes(unittest.TestCase):
    def setUp(self):
        self.ran, self.messages, self.called = [], [], []
        saved = (nt.FoamApp, nt.FoamGui, nt._schedule, nt._user_message)
        self.addCleanup(lambda: setattr(nt, "FoamApp", saved[0]) or setattr(nt, "FoamGui", saved[1])
                        or setattr(nt, "_schedule", saved[2]) or setattr(nt, "_user_message", saved[3]))
        nt.FoamApp = types.SimpleNamespace(ActiveDocument=None)
        nt.FoamGui = types.SimpleNamespace(runCommand=lambda name, *a: self.ran.append(name) or "ran")
        nt._schedule = lambda ms, fn: None
        nt._user_message = self.messages.append
        stub = types.ModuleType("commands_param")
        stub.spreadsheet_import = lambda: self.called.append("import") or "imported"
        stub.spreadsheet_export = lambda: self.called.append("export") or "exported"
        patcher = patch_modules({"commands_param": stub})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_csv_buttons_run_foamcad_s_dialog_and_op(self):
        self.assertEqual(nt.run_command("Spreadsheet_Import"), "imported")
        self.assertEqual(nt.run_command("Spreadsheet_Export"), "exported")
        self.assertEqual((self.called, self.ran), (["import", "export"], []))

    def test_other_spreadsheet_commands_stay_stock(self):
        nt.run_command("Spreadsheet_MergeCells")  # M7 D-B061-4: New Sheet and Set Alias have facade ops now
        self.assertEqual((self.called, self.ran), ([], ["Spreadsheet_MergeCells"]))

    def test_whats_this_runs_the_stock_mode_and_says_how_to_use_it(self):
        later = []
        nt._schedule = lambda ms, fn: later.append((ms, fn))
        self.assertIsNone(nt.run_command("Std_WhatsThis"))
        # entered after the triggering key press is handled (Enter in Find Command left the mode at once)
        # M7 D-B090-2: the second call starts the watch that shows a tooltip as the What's This text
        self.assertEqual((self.ran, [ms for ms, _fn in later]), ([], [0, 0]))
        later[0][1]()
        self.assertEqual(self.ran, ["Std_WhatsThis"])
        self.assertEqual(len(self.messages), 1)
        self.assertIn("click any control", self.messages[0])
        self.assertIn("Esc", self.messages[0])


class SpreadsheetChars(unittest.TestCase):
    def test_the_stock_preferences_become_the_op_params(self):
        class Group:
            def __init__(self, values):
                self.values = values

            def GetString(self, key, default=""):
                return self.values.get(key, default)

        self.assertEqual(cp.spreadsheet_chars(Group({})), {"delimiter": "tab", "quote": '"', "escape": "\\"})
        self.assertEqual(cp.spreadsheet_chars(Group({"ImportExportDelimiter": ";", "ImportExportQuoteCharacter": "'"})),
                         {"delimiter": ";", "quote": "'", "escape": "\\"})
        self.assertEqual(cp.CSV_FILTER, "CSV (*.csv *.CSV);;All (*)")

    def test_the_file_separator_wins_over_a_missing_preference(self):  # D-B061-3
        self.assertEqual(cp.file_delimiter("name,width,depth\n", "tab"), "comma")
        self.assertEqual(cp.file_delimiter("name;width;depth\n", "tab"), "semicolon")
        self.assertEqual(cp.file_delimiter("name\twidth,x\n", "tab"), "tab")
        self.assertEqual(cp.file_delimiter("a;b,c;d\n", ";"), ";")
        self.assertEqual(cp.file_delimiter("single\n", "tab"), "tab")


class SimulatedPointer(unittest.TestCase):
    def setUp(self):
        saved = dict(input_context._POINTER)
        self.addCleanup(lambda: input_context._POINTER.update(saved))
        input_context._POINTER.update(at=None, cursor=None)

    def test_the_real_cursor_without_simulated_input(self):
        self.assertIsNone(input_context.simulated_pointer((5, 5)))

    def test_the_simulated_point_while_the_mouse_has_not_moved(self):
        input_context.note_pointer((400, 300), (5, 5))
        self.assertEqual(input_context.simulated_pointer((5, 5)), (400, 300))

    def test_a_real_mouse_move_takes_over(self):
        input_context.note_pointer((400, 300), (5, 5))
        self.assertIsNone(input_context.simulated_pointer((6, 5)))

    def test_the_minibar_places_itself_at_the_pointer_not_the_cursor(self):
        text = source("minibar.py")
        self.assertNotIn("QCursor", text)
        self.assertEqual(text.count("pointer_at()"), 2)  # the show and the hide-outside check

    def test_the_input_tools_note_every_mouse_event(self):
        self.assertIn("note_pointer(point.toPoint(), QtGui.QCursor.pos())", source("input_tools.py"))


class ObjectNames(unittest.TestCase):
    def test_more_tools(self):
        import layout_context  # noqa: PLC0415
        self.assertEqual(layout_context.MORE_TOOLS_NAME, "FoamCADMoreTools")
        self.assertIn("button.setObjectName(MORE_TOOLS_NAME)", source("layout_context.py"))

    def test_named_views_and_appearance(self):
        views = source("commands_views.py")
        self.assertIn('button.setObjectName("FoamCADNamedViews" + label)', views)
        self.assertIn('note.setObjectName("FoamCADNamedViewsNote")', views)
        self.assertIn('buttons.setObjectName("FoamCADAppearanceButtons")', source("commands_display.py"))


class AgentSessionText(unittest.TestCase):
    def test_it_names_the_document_and_session(self):
        self.assertIn('user_message(agent_session_text(live.service.document_id, live.session_id))',
                      source("commands.py"))


if __name__ == "__main__":
    unittest.main()
