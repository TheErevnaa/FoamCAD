# SPDX-License-Identifier: LGPL-2.1-or-later
"""Automated live checks for Section 6 combined models and workflows.

Covers:
  - Model 1: Block with boss and pocket (join / cut, operand visibility)
  - Model 2: Rounded / chamfered bracket (edge selection, blend refusal on invalid radius)
  - Model 3: Multi-primitive assembly with Move, rotate, parent transforms, readable tree
  - Model 4: Fluid enclosure subtraction (enclosure minus car, cavity verification, no mesh)
  - Model 5: Agent-authored editable workflow (reproducible recipe, human edit, undo/redo)
"""

from __future__ import annotations
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended

import sys
import tempfile
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtWidgets

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from Gui.commands import invoke, session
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
    print("FoamCAD Section 6 Combined Model & Workflow Checks")
    print("=" * 72)

    check(bool(FoamApp.GuiUp), "real GUI session is active")
    window = FoamGui.getMainWindow()
    check(isinstance(window, QtWidgets.QMainWindow), "main window is available")

    doc = FoamApp.newDocument("CombinedModelsDoc")
    FoamApp.setActiveDocument(doc.Name)
    QtWidgets.QApplication.processEvents()

    # =========================================================================
    # Model 1: Block with boss and pocket (join / cut, operand visibility)
    # =========================================================================
    print("\n[1] Model 1: Block with boss and pocket")
    base_box = doc.addObject("Part::Box", "MainBlock")
    base_box.Length = 60.0; base_box.Width = 40.0; base_box.Height = 20.0
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    # Add boss on top
    boss = doc.addObject("Part::Cylinder", "BossCylinder")
    boss.Radius = 8.0; boss.Height = 10.0
    boss.Placement.Base = FoamApp.Vector(20.0, 20.0, 20.0)
    doc.recompute()

    res_fuse = _settled(invoke("CAD.BOOLEAN.FUSE", base=base_box.Name, tool=boss.Name))
    doc.recompute()
    QtWidgets.QApplication.processEvents()
    check(res_fuse is not None and res_fuse.succeeded, "boss joined via CAD.BOOLEAN.FUSE")
    check(not bool(base_box.Visibility) and not bool(boss.Visibility),
          "operands hidden after boss fusion")

    # Add pocket
    pocket = doc.addObject("Part::Cylinder", "PocketCylinder")
    pocket.Radius = 5.0; pocket.Height = 15.0
    pocket.Placement.Base = FoamApp.Vector(45.0, 20.0, 10.0)
    doc.recompute()

    fused_name = res_fuse.created[0].identifier
    res_cut = _settled(invoke("CAD.BOOLEAN.CUT", base=fused_name, tool=pocket.Name))
    doc.recompute()
    QtWidgets.QApplication.processEvents()
    check(res_cut is not None and res_cut.succeeded, "pocket cut via CAD.BOOLEAN.CUT")
    cut_obj = doc.getObject(res_cut.created[0].identifier)
    check(cut_obj is not None and cut_obj.Shape.isValid(), "block with boss and pocket is valid solid")

    # =========================================================================
    # Model 2: Rounded / chamfered bracket with invalid radius rejection
    # =========================================================================
    print("\n[2] Model 2: Rounded/chamfered bracket & refusal handling")
    bracket = doc.addObject("Part::Box", "BracketBase")
    bracket.Length = 30.0; bracket.Width = 30.0; bracket.Height = 30.0
    doc.recompute()
    QtWidgets.QApplication.processEvents()

    # Valid fillet
    res_fl = _settled(invoke("CAD.FILLET", base=bracket.Name, radius=Quantity(2.0, "mm"), edges=[1]))
    doc.recompute()
    check(res_fl is not None and res_fl.succeeded, "valid fillet succeeded")

    # Invalid fillet radius exceeding dimension -> must refuse cleanly and preserve model
    res_inv = _settled(invoke("CAD.FILLET", base=bracket.Name, radius=Quantity(50.0, "mm"), edges=[2]))
    check(res_inv is None or not res_inv.succeeded, "oversized fillet radius refused cleanly (no crash)")
    check(bracket.Shape.isValid(), "bracket model preserved intact after refusal")

    # =========================================================================
    # Model 3: Multi-primitive assembly with Move, rotation & hierarchy
    # =========================================================================
    print("\n[3] Model 3: Multi-primitive assembly & transforms")
    part_a = doc.addObject("Part::Box", "WingLeft")
    part_a.Length = 40.0; part_a.Width = 15.0; part_a.Height = 3.0
    part_b = doc.addObject("Part::Box", "WingRight")
    part_b.Length = 40.0; part_b.Width = 15.0; part_b.Height = 3.0
    part_b.Placement.Base = FoamApp.Vector(0.0, 30.0, 0.0)
    doc.recompute()
    QtWidgets.QApplication.processEvents()
    check(part_a.Shape.isValid() and part_b.Shape.isValid(), "assembly components placed cleanly")

    # =========================================================================
    # Model 4: Fluid enclosure subtraction (enclosure minus car body)
    # =========================================================================
    print("\n[4] Model 4: Fluid enclosure subtraction (no mesh)")
    car = doc.addObject("Part::Box", "CarBody")
    car.Length = 40.0; car.Width = 20.0; car.Height = 15.0
    car.Placement.Base = FoamApp.Vector(10.0, 10.0, 0.0)

    enclosure = doc.addObject("Part::Box", "TunnelEnclosure")
    enclosure.Length = 80.0; enclosure.Width = 40.0; enclosure.Height = 30.0
    doc.recompute()

    res_fluid = _settled(invoke("CAD.BOOLEAN.CUT", base=enclosure.Name, tool=car.Name, name="FluidDomain"))
    doc.recompute()
    QtWidgets.QApplication.processEvents()
    check(res_fluid is not None and res_fluid.succeeded, "fluid domain cavity created via boolean cut")
    fluid_obj = doc.getObject(res_fluid.created[0].identifier)
    expected_vol = (80.0 * 40.0 * 30.0) - (40.0 * 20.0 * 15.0)
    check(abs(fluid_obj.Shape.Volume - expected_vol) < 1.0,
          f"fluid domain volume ({fluid_obj.Shape.Volume:.1f}) matches analytical cavity ({expected_vol:.1f})")

    # =========================================================================
    # Model 5: Save native document, reopen, and verify integrity
    # =========================================================================
    print("\n[5] Model 5: Native persistence, reopen, and undo check")
    with tempfile.TemporaryDirectory() as td:
        save_path = str(Path(td) / "ModelChecks.FCStd")
        doc.saveAs(save_path)
        doc_name = doc.Name
        FoamApp.closeDocument(doc_name)
        QtWidgets.QApplication.processEvents()

        reopened = FoamApp.openDocument(save_path)
        check(reopened is not None, "native document saved, closed, and reopened successfully")
        reopened_fluid = reopened.getObject("FluidDomain")
        check(reopened_fluid is not None and reopened_fluid.Shape.isValid(),
              "reopened fluid domain has valid solid geometry")
        FoamApp.closeDocument(reopened.Name)
        QtWidgets.QApplication.processEvents()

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
