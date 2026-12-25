# SPDX-License-Identifier: LGPL-2.1-or-later
# gui_evidence long session: 2700 s -- each crash costs a new FoamCAD window
"""BUG-5047: FoamCAD's own commands whose document goes or changes while their dialog is open.

    python Distribution/gui_evidence.py --script Test/bug5047_closed_under_dialog_gui_check.py

closed_under_dialog.py says what a try is and what is expected.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from closed_under_dialog import SHEET, main, ribbon, run  # noqa: E402

main([
    ("ribbon: Import CSV", "file", "r.csv", ribbon("Spreadsheet_Import"), ("document", "other")),
    ("ribbon: Set Alias", "input", "width", SHEET + "\n" + ribbon("Spreadsheet_SetAlias"), ("document", "other")),
    ("ribbon: Open a model file", "file", "r.brep", ribbon("Std_Open"), ("document", "other")),
    ("FoamCAD_SaveNamedView", "input", "Two", run("FoamCAD_SaveNamedView"), ("document", "other")),
    ("FoamCAD_DeleteCamera", "input", None, run("FoamCAD_DeleteCamera"), ("document", "other")),
    ("FoamCAD_RenameObject", "dialog", "Renamed", "select('Box')\n" + run("FoamCAD_RenameObject"),
     ("document", "other")),
    ("FoamCAD_RevisionCreate", "input", "Mark", run("FoamCAD_RevisionCreate"), ("document", "other")),
    ("FoamCAD_Export", "file", "w.step", run("FoamCAD_Export"), ("document", "other", "swap")),
    ("Std_SaveAs", "file", "w.foamcad", run("Std_SaveAs"), ("swap",)),
    ("Record Operations, kept", "file", "w.foamcadmacro.json", """
from foamcad.agent import macro
macro.recorder().start()
save_view("Three")
for _ in range(100):
    if "Three" in view_names(doc):
        break
    QtTest.QTest.qWait(50)
""" + run("FoamCAD_MacroRecord"), ("document",)),
])
