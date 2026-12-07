# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-219 refine fallback from the ribbon.

A loft whose lateral face is a closed, non-periodic B-spline (seam at +X) and
a box over x > 0. A person selects the loft then the box and clicks the
ribbon Combine > Intersect entry (the Fuse group left the ribbon in fix round 6,
STALE-TOOLS row 36) with Refine ticked; Apply runs DIRECT.COMBINE.INTERSECT.
Part's refine would merge the two faces either side of the seam into one face
off the surface (volume 1.1e-4 low); the result must instead keep the
unrefined shape (the raw OCCT volume), and the warning must reach the user:
in the receipt and in the prompt-zone notice. The module's ``invoke`` is
wrapped only to read the result back.

Row 36 proof: the Combine > Intersect volume must equal what the retired
Fuse > Intersect ran, CAD.BOOLEAN.COMMON, on the same operands.
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    direct = sys.modules.get("Gui.commands_direct")
    if direct is None:
        import Gui.commands_direct as direct
    statusbar = sys.modules.get("Gui.statusbar")
    if statusbar is None:
        import Gui.statusbar as statusbar
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    results = []
    real_invoke = commands.invoke

    def recording_invoke(*args, **kwargs):
        result = real_invoke(*args, **kwargs)
        results.append(result)
        return result

    V = FoamApp.Vector
    doc = FoamApp.newDocument("RefineVolumeGUI")
    commands.invoke = recording_invoke
    direct.invoke = recording_invoke  # Combine lives in commands_direct, which bound its own invoke
    try:
        wires = [Part.Wire(Part.Ellipse(V(0, 0, 0), 40, 20).toShape()),
                 Part.Wire(Part.Ellipse(V(0, 0, 100), 50, 25).toShape()),
                 Part.Wire(Part.Ellipse(V(10, 0, 200), 30, 15).toShape())]
        loft = doc.addObject("Part::Feature", "Loft")
        loft.Shape = Part.makeLoft(wires, True, False)
        half = doc.addObject("Part::Feature", "HalfX")
        half.Shape = Part.makeBox(200, 200, 400, V(0, -100, -100))
        doc.recompute()
        raw = loft.Shape.common(half.Shape)
        raw_volume = float(raw.copy().preciseVolume(1e-9)[0])
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(loft)
        FoamGui.Selection.addSelection(half)
        settle()

        check("the Fuse group is gone from the ribbon",
              window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Fuse") is None
              and window.findChild(QtGui.QAction, "FoamCADRibbonMenu_FoamCAD_Common") is None)
        # Intersect is an entry in the Combine button's drop-down, not a button
        # of its own: the menu action is what a person clicks.
        action = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_FoamCAD_DirectCombineIntersect")
        check("ribbon menu entry Combine > Intersect exists and is enabled",
              action is not None and action.isEnabled())
        action.trigger()
        settle(0.8)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check("Intersect opens the Options dock", dock is not None and dock.isVisible())
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        check("the Combine panel opens preset to Intersect (%s)"
              % (fields["operation"][0].currentText() if "operation" in fields else None),
              "operation" in fields and fields["operation"][0].currentText() == "Intersect")
        check("the dock shows Refine, Merge gap, Swap and PartDesign merge (%s)" % sorted(fields),
              {"refine", "merge_gap", "swap", "body_merge"} <= set(fields))
        widget = fields["refine"][0]
        if hasattr(widget, "setChecked"):
            widget.setChecked(True)
        dock._foamcad_apply_button.click()
        settle(1.0)

        from job_wait import resolve  # A-D5: a scheduled command returns a pending Receipt; settle it before reading
        result = next((r for r in map(resolve, reversed(results))
                       if r is not None and r.command_id == "DIRECT.COMBINE.INTERSECT"), None)
        check("Apply ran DIRECT.COMBINE.INTERSECT and it committed",
              result is not None and result.succeeded)
        out = doc.getObject(result.created[0].identifier) if result and result.created else None
        volume = float(out.Shape.copy().preciseVolume(1e-9)[0]) if out is not None else 0.0
        rel = abs(volume - raw_volume) / raw_volume
        check("result volume equals the raw OCCT common (rel %.3e <= 1e-9)" % rel, rel <= 1e-9)
        check("Refine was dropped on the result", out is not None and not out.Refine)
        warning = [w for w in (result.warnings if result else ()) if "merged freeform faces" in w]
        check("the receipt carries the refine warning (%s)" % warning, bool(warning))
        notice = statusbar._LAST_NOTICE[0] or ""
        print("  last notice:", notice, flush=True)
        check("the prompt-zone notice shows the warning", "merged freeform faces" in notice)

        # Row 36: the retired Fuse > Intersect ran CAD.BOOLEAN.COMMON.
        # BUG-3037: a scheduled command returns a pending Receipt; settle it before reading
        old = resolve(real_invoke("CAD.BOOLEAN.COMMON", base=loft.Name, tool=half.Name, refine=True))
        old_out = doc.getObject(old.created[0].identifier) if old and old.created else None
        old_volume = float(old_out.Shape.copy().preciseVolume(1e-9)[0]) if old_out is not None else 0.0
        check("Combine > Intersect volume %.9g equals the old Fuse > Intersect %.9g"
              % (volume, old_volume),
              old_out is not None and abs(volume - old_volume) <= 1e-9 * max(raw_volume, 1.0))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        commands.invoke = real_invoke
        direct.invoke = real_invoke
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("BOOLEAN REFINE VOLUME GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "boolean_refine_volume_gui_check"):
    sys.exit(main())
