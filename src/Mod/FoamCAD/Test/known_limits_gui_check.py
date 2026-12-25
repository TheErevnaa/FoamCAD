# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: ISSUE-29, ISSUE-35 and ISSUE-40 from the GUI.

- ISSUE-29: the ribbon Delete button on a fluid domain's last obstacle deletes
  the obstacle and the domain, shows the enclosure, and moves the fluid region
  and the named inlet face to it; Std_Undo brings all of it back.
- ISSUE-35: Thickness on a whole solid opens with Openings = "None (closed
  skin)"; Apply makes a closed skin with ShellThickness in the property
  editor; with faces picked, the same choice still makes a closed skin.
- ISSUE-40: Subtract's Options dock has Merge gap (0 = off). Apply at 0 leaves
  an attached 0.0005 mm sliver and warns; Merge gap 0.001 mm closes it.

Every press is a real ribbon button and the Options dock's Apply; the
commands module's ``invoke`` is wrapped only to read results back.

    python Distribution/gui_evidence.py --script Test/known_limits_gui_check.py
"""
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from job_wait import resolve  # A-D5: a scheduled command returns a pending Receipt; settle it before reading
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    from foamcad.facade import Quantity

    shots = Path(os.environ.get(
        "FOAMCAD_KNOWN_LIMITS_SHOTS",
        os.path.join(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir(), "foamcad-known-limits"))).resolve()
    shots.mkdir(parents=True, exist_ok=True)
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.8):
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

    def run(operation, **params):
        result = resolve(real_invoke(operation, **params))  # BUG-3037: settle the scheduled Receipt first
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def box(name, size, at=(0, 0, 0)):
        run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size[0]),
            width=mm(size[1]), height=mm(size[2]), position=tuple(mm(v) for v in at))
        return doc.getObject(name)

    def select(obj, sub=None, *more):
        # D9 C14: a tool stays open after Apply, and a new pick in an open tool is its next pick (it may
        # commit again). Every selection here starts a new tool, so the previous form is closed first.
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if dock is not None and getattr(dock, "_foamcad_close", None):
            dock._foamcad_close()
            settle()
        FoamGui.Selection.clearSelection()
        if sub:
            FoamGui.Selection.addSelection(doc.Name, obj.Name, sub)
        else:
            FoamGui.Selection.addSelection(obj)
        for other in more:
            FoamGui.Selection.addSelection(other)
        settle()

    def click(name):
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + name)
        if button is None:  # a drop-down entry (Fuse > Cut)
            button = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + name)
        ok = button is not None and button.isEnabled()
        check("ribbon control %s is there and enabled on the selection" % name, ok)
        if ok:
            button.trigger() if isinstance(button, QtGui.QAction) else button.click()
        settle()

    def options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock, (getattr(dock, "_foamcad_fields", {}) if dock is not None else {})

    def artifact(result, kind):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)

    def regions():
        facade = commands.session(doc)
        table, head = facade._regions, facade.head
        found = {}
        for region in table.regions_for_revision(head):
            members = table.memberships[(region.sem_id, head)].members
            if members:
                found[region.display_name] = sorted((m.object_name, m.subelement) for m in members)
        return found

    doc = FoamApp.newDocument("KnownLimitsGUI")
    commands.invoke = recording_invoke
    import Gui.commands_direct as direct  # Combine binds its own invoke
    direct.invoke = recording_invoke
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        doc.UndoMode = 1

        # -- ISSUE-29: ribbon Delete of the last obstacle ------------------------
        box("Tunnel", (20, 20, 20))
        box("Crate", (4, 4, 4), (8, 8, 8))
        run("CFD.SUBTRACT_OBSTACLE", enclosure="Tunnel", obstacle="Crate", name="Domain",
            region_name="Fluid")
        inlet = next(i for i, f in enumerate(doc.Domain.Shape.Faces, 1)
                     if abs(f.CenterOfMass.x) < 1e-6)
        run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=["Domain.Face%d" % inlet])
        before = regions()
        print("  regions before:", before, flush=True)
        select(doc.Crate)
        click("FoamCAD_Delete")
        last = resolve(results[-1]) if results else None
        print("  delete:", getattr(last, "message", None), getattr(last, "warnings", None),
              flush=True)
        check("Delete on the last obstacle committed",
              last is not None and last.succeeded)
        check("the obstacle and the fluid domain are gone",
              doc.getObject("Crate") is None and doc.getObject("Domain") is None)
        check("the enclosure is shown again", doc.Tunnel.Visibility)
        after = regions()
        print("  regions after:", after, flush=True)
        check("the fluid region is the enclosure now", after.get("Fluid") == [("Tunnel", "")])
        moved = after.get("Inlet", [])
        check("the inlet face moved to the identical enclosure face (%s)" % moved,
              len(moved) == 1 and moved[0][0] == "Tunnel"
              and abs(doc.Tunnel.Shape.getElement(moved[0][1]).CenterOfMass.x) < 1e-6)
        check("the Delete warning says why the domain went",
              last is not None and any("last obstacle" in w for w in last.warnings))
        FoamGui.runCommand("Std_Undo", 0)
        settle(1.5)
        check("Std_Undo brings back the domain and the obstacle",
              doc.getObject("Domain") is not None and doc.getObject("Crate") is not None)
        restored = regions()
        print("  regions after undo:", restored, flush=True)
        check("Std_Undo puts the fluid region and the inlet back on the domain",
              restored == before)

        # -- ISSUE-35: closed Shell from the ribbon --------------------------
        block = box("Block", (40, 30, 20), (0, 60, 0))
        select(block)
        click("FoamCAD_Shell")
        dock, fields = options()
        openings = fields.get("openings", (None, None))[0]
        check("Shell on a whole solid shows Openings = None (closed skin) (%s)"
              % (openings.currentText() if openings is not None else None),
              openings is not None and openings.currentText() == "None (closed skin)")
        fields["thickness"][0].setValue(2.0)
        if fields["thickness"][1] is not None:
            fields["thickness"][1].setCurrentIndex(fields["thickness"][1].findText("mm"))
        dock._foamcad_apply_button.click()
        settle(1.5)
        result = resolve(results[-1])
        evidence = artifact(result, "closed_shell") or {}
        print("  shell:", result.message, evidence.get("method"), flush=True)
        skin = doc.getObject(evidence.get("object", "")) if evidence else None
        check("Apply made a closed skin (%s)" % evidence.get("method"),
              result.succeeded and skin is not None
              and len(skin.Shape.Solids[0].Shells) == 2)
        check("the skin shows ShellThickness = 2 mm in its properties",
              skin is not None and "ShellThickness" in skin.PropertiesList
              and abs(skin.ShellThickness.Value - 2.0) < 1e-9
              and skin.getGroupOfProperty("ShellThickness") == "Shell")
        if skin is not None:
            edit = run("CAD.FEATURE.SET", object=skin.Name, property="ShellThickness",
                       value=mm(3))
            check("CAD.FEATURE.SET ShellThickness=3 rebuilds the skin (%.1f mm3)"
                  % skin.Shape.Volume,
                  edit.succeeded and abs(skin.Shape.Volume - (24000 - 34 * 24 * 14)) < 1e-3)
        window.grab().save(str(shots / "gui-closed-thickness.png"))

        box("Block2", (20, 20, 20), (0, 120, 0))
        top = next(i for i, f in enumerate(doc.Block2.Shape.Faces, 1)
                   if abs(f.CenterOfMass.z - 20) < 1e-6)
        select(doc.Block2, "Face%d" % top)
        click("FoamCAD_Shell")
        dock, fields = options()
        combo = fields["openings"][0]
        check("with a face picked both openings are offered (%s)"
              % [combo.itemText(i) for i in range(combo.count())],
              combo.count() == 2 and combo.currentText() == "Selected faces")
        combo.setCurrentIndex(combo.findText("None (closed skin)"))
        fields["thickness"][0].setValue(1.0)
        dock._foamcad_apply_button.click()
        settle(1.5)
        evidence = artifact(resolve(results[-1]), "closed_shell") or {}
        closed = doc.getObject(evidence.get("object", "")) if evidence else None
        check("choosing None (closed skin) makes a closed skin despite the picked face",
              results[-1].succeeded and closed is not None
              and len(closed.Shape.Solids[0].Shells) == 2)

        # -- ISSUE-40: Subtract with Merge gap ------------------------------------
        def notch(suffix, x):
            plate = box("Plate" + suffix, (10, 10, 10), (x, -60, 0))
            cutter = box("Cutter" + suffix, (20, 5, 12), (x + 0.0005, -61, -1))
            select(plate, None, cutter)
            click("FoamCAD_DirectCombineSubtract")
            return options()

        dock, fields = notch("A", 0)
        gap = fields.get("merge_gap")
        check("Subtract's Options dock shows Merge gap, default 0 mm (%s)"
              % ((None if gap is None else (gap[0].value(), gap[1].currentText())),),
              gap is not None and gap[0].value() == 0.0 and gap[1].currentText() == "mm")
        dock._foamcad_apply_button.click()
        settle(1.5)
        plain = resolve(results[-1])
        cleanup = artifact(plain, "boolean_cleanup") or {}
        print("  merge gap 0:", plain.message, plain.warnings, cleanup, flush=True)
        check("at 0 the attached sliver is reported and the warning names the merge gap",
              plain.succeeded and cleanup.get("attached_sliver_faces")
              and any("merge gap" in w for w in plain.warnings))

        dock, fields = notch("B", 30)
        fields["merge_gap"][0].setValue(0.001)
        dock._foamcad_apply_button.click()
        settle(1.5)
        gapped = resolve(results[-1])
        cleanup = artifact(gapped, "boolean_cleanup") or {}
        print("  merge gap 0.001:", gapped.message, gapped.warnings, cleanup, flush=True)
        result_obj = doc.getObject(gapped.created[0].identifier) if gapped.created else None
        check("Merge gap 0.001 mm leaves no sliver: 6 faces, %s"
              % (None if result_obj is None else len(result_obj.Shape.Faces)),
              gapped.succeeded and cleanup.get("attached_sliver_faces") == []
              and result_obj is not None and len(result_obj.Shape.Faces) == 6)
        check("the result keeps MergeGap as an editable property",
              result_obj is not None and abs(result_obj.MergeGap.Value - 0.001) < 1e-12)
        window.grab().save(str(shots / "gui-merge-gap.png"))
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
    print("KNOWN LIMITS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "known_limits_gui_check"):
    sys.exit(main())
