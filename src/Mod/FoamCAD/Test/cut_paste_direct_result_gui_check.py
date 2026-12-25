# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-2-7: Cut and Paste of a pulled body leave one body on the screen, and undo gives the old one back.

    python Distribution/gui_evidence.py --script Test/cut_paste_direct_result_gui_check.py
"""
import sys
from pathlib import Path

import FoamGui as Gui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _edge_surface_live as live  # noqa: E402
from _edge_surface_live import check, invoke, keys, new_document, panel, settle, until  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

doc = new_document("CutPaste")
box = doc.addObject("Part::Box", "Block")
box.Length, box.Width, box.Height = 40, 30, 20
doc.recompute()
top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.99)
invoke("DIRECT.PULL.PLANAR", base="Block", seed=top, distance=Quantity(5.0, "mm"))
until(lambda: any("EditKind" in o.PropertiesList for o in doc.Objects), 20.0)
name = next(o.Name for o in doc.Objects if "EditKind" in o.PropertiesList)
settle(800)


def shown():
    return sorted(round(o.Shape.Volume, 1) for o in doc.Objects if o.Visibility and hasattr(o, "Shape") and o.Shape.Solids)


check(shown() == [30000.0], "control: one body on the screen", shown())
undo = doc.UndoCount
Gui.Selection.clearSelection()
Gui.Selection.addSelection(doc.Name, name)
Gui.runCommand("FoamCAD_CutToClipboard")
until(lambda: doc.getObject(name) is None, 15.0)
settle(800)
check(shown() == [], "Cut: nothing is left on the screen", (shown(), [o.Name for o in doc.Objects]))
Gui.runCommand("FoamCAD_Paste")
until(lambda: any("EditKind" in o.PropertiesList for o in doc.Objects), 20.0)
settle(1500)
while panel() is not None:
    keys("Escape")
check(shown() == [30000.0], "Paste: the pulled body, once", (shown(), [(o.Name, o.Visibility) for o in doc.Objects]))
while doc.UndoCount > undo:
    doc.undo()
settle(500)
check(shown() == [30000.0] and doc.getObject(name) is not None, "undone: the body as it was", [(o.Name, o.Visibility) for o in doc.Objects])
live.finish("cut_paste_direct_result")
