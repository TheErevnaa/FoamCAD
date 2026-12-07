# SPDX-License-Identifier: LGPL-2.1-or-later
"""Automated live-Qt check for rendering parity and operand visibility (LIVE-005).

Verifies that blend, boolean, variable fillet, and direct pull operations
hide their operands, preventing dual-rendering / Z-fighting artifacts.
"""

from __future__ import annotations
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended

import sys
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtWidgets

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from Gui.commands import invoke
from foamcad.facade import Quantity

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
_failures = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def main() -> int:
    print("=" * 72)
    print("FoamCAD GUI Rendering Parity and Operand Visibility Check (LIVE-005)")
    print("=" * 72)

    check(bool(FoamApp.GuiUp), "real GUI session is active")
    window = FoamGui.getMainWindow()
    check(isinstance(window, QtWidgets.QMainWindow), "main window is available")

    doc = FoamApp.newDocument("RenderingParityDoc")
    FoamApp.setActiveDocument(doc.Name)
    QtWidgets.QApplication.processEvents()

    # --- 1. CAD.FILLET operand visibility ---
    print("\n[1] CAD.FILLET operand hiding (LIVE-005)")
    box1 = doc.addObject("Part::Box", "BoxFilletBase")
    box1.Length = 30.0
    box1.Width = 30.0
    box1.Height = 20.0
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    check(bool(box1.Visibility), "base box is initially visible")

    res_fillet = _settled(invoke("CAD.FILLET", base=box1.Name, radius=Quantity(3.0, "mm"), edges=[1, 2]))
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    check(res_fillet is not None and res_fillet.succeeded, "CAD.FILLET completed successfully")
    fillet_obj = doc.getObject(res_fillet.created[0].identifier) if res_fillet else None
    check(fillet_obj is not None, "fillet object created in document")
    check(not bool(box1.Visibility), "base box.Visibility is False after fillet")
    if getattr(box1, "ViewObject", None) is not None:
        check(not bool(box1.ViewObject.Visibility), "base box ViewObject.Visibility is False")
    if fillet_obj is not None:
        check(bool(fillet_obj.Visibility), "fillet object is visible")

    # --- 2. CAD.BOOLEAN.FUSE operand visibility ---
    print("\n[2] CAD.BOOLEAN.FUSE operand hiding")
    box_a = doc.addObject("Part::Box", "FuseBoxA")
    box_a.Length = 20.0; box_a.Width = 20.0; box_a.Height = 20.0
    box_b = doc.addObject("Part::Box", "FuseBoxB")
    box_b.Length = 20.0; box_b.Width = 20.0; box_b.Height = 20.0
    box_b.Placement.Base = FoamApp.Vector(10.0, 0.0, 0.0)
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    res_fuse = _settled(invoke("CAD.BOOLEAN.FUSE", base=box_a.Name, tool=box_b.Name))
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    check(res_fuse is not None and res_fuse.succeeded, "CAD.BOOLEAN.FUSE completed successfully")
    fuse_obj = doc.getObject(res_fuse.created[0].identifier) if res_fuse else None
    check(fuse_obj is not None, "fuse object created")
    check(not bool(box_a.Visibility), "operand A visibility is False")
    check(not bool(box_b.Visibility), "operand B visibility is False")
    if fuse_obj is not None:
        check(bool(fuse_obj.Visibility), "fuse object is visible")

    # --- 3. CAD.FILLET.VARIABLE operand visibility ---
    print("\n[3] CAD.FILLET.VARIABLE operand hiding")
    box_v = doc.addObject("Part::Box", "VarFilletBase")
    box_v.Length = 40.0; box_v.Width = 40.0; box_v.Height = 60.0
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    res_vfillet = _settled(invoke("CAD.FILLET.VARIABLE", base=box_v.Name, radius_start=Quantity(2.0, "mm"),
                         radius_end=Quantity(5.0, "mm"), edges=[1]))
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    check(res_vfillet is not None and res_vfillet.succeeded, "CAD.FILLET.VARIABLE completed successfully")
    check(not bool(box_v.Visibility), "variable fillet base visibility is False")

    # --- 4. DIRECT.PULL with modify policy ---
    print("\n[4] DIRECT.PULL operand hiding")
    # BUG-3175: the create is routed; wait for its Receipt and take the object it made (not a name guess).
    box_res = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=Quantity(25.0, "mm"),
                              width=Quantity(25.0, "mm"), height=Quantity(25.0, "mm"), name="PullBase"))
    check(box_res is not None and box_res.succeeded and bool(box_res.created), "CAD.PRIMITIVE.CREATE box completed")
    box_pull = doc.getObject(box_res.created[0].identifier) if box_res is not None and box_res.created else None
    if box_pull is None:
        return _report()
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    top_face_idx = next(i + 1 for i, f in enumerate(box_pull.Shape.Faces) if f.CenterOfMass.z > 24.9)
    res_pull = _settled(invoke("DIRECT.PULL.PLANAR", base=box_pull.Name, faces=[top_face_idx],
                      distance=Quantity(5.0, "mm"), result_policy="modify"))
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    check(res_pull is not None and res_pull.succeeded, "DIRECT.PULL.PLANAR completed successfully")
    check(not bool(box_pull.Visibility), "source box visibility is False after pull modify")

    # Close document cleanly
    FoamApp.closeDocument(doc.Name)
    QtWidgets.QApplication.processEvents()
    return _report()


def _report() -> int:
    print("\n" + "=" * 72)
    print(f"Results: {len(_failures)} failure(s)")
    print("=" * 72)
    if _failures:
        for f in _failures:
            print(f"  FAILED: {f}")
        return 1
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
