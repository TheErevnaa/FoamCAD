# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: fix round 6 STALE-TOOLS 11.C from the GUI.

Row 35: Free Edges on a closed solid says what was checked; on an open shell it
reports the edges.  Rows 36/44: the Combine panel opened from the Subtract entry
is preset to Subtract and carries Swap operands; Subtract and the swapped
Subtract give the closed-form volumes; Merge as PartDesign Body routes to
CAD.BODY.MERGE.  Rows 37, 45, 52: the relabelled buttons carry their new text.
"""
import sys
import time
import traceback
from job_wait import wait_idle  # noqa: E402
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
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        wait_idle()  # BUG-3039: the analyses and commits are scheduled; wait for their jobs as well

    results = []
    real_invoke = direct.invoke

    def recording_invoke(*args, **kwargs):
        result = real_invoke(*args, **kwargs)
        results.append(result)
        return result

    V = FoamApp.Vector
    doc = FoamApp.newDocument("RelabelGUI")
    direct.invoke = recording_invoke
    try:
        def box(name, size, at):
            obj = doc.addObject("Part::Feature", name)
            obj.Shape = Part.makeBox(*size, V(*at))
            return obj

        def select(*objs):
            FoamGui.Selection.clearSelection()
            for obj in objs:
                FoamGui.Selection.addSelection(doc.Name, obj.Name)
            settle()

        def tool_button(action):
            return window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action.replace(":", "_"))

        def menu_action(action):
            return window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + action.replace(":", "_"))

        def options():
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            return dock, getattr(dock, "_foamcad_fields", {}) if dock is not None else {}

        # -- labels ------------------------------------------------------------
        for action, text in (("FoamCAD_SurfaceFill", "Surface Fill"), ("FoamCAD_SurfaceExtend", "Extend Surface"),
                             ("FoamCAD_SurfaceTrim", "Trim Surface"), ("FoamCAD_SurfaceOffset", "Offset Surface"),
                             ("FoamCAD_CurveIntersect", "Curve Intersect"), ("FoamCAD_Shell", "Shell"),
                             ("FoamCAD_OffsetFace", "Offset Face"),  # BUG-3039: Shell Faces left the ribbon
                             ("FoamCAD_AssemblyCreate", "New Assembly"), ("FoamCAD_SketchConstrain", "Sized Rectangle"),
                             ("FoamCAD_QueryJobStatus", "Job Status"), ("FoamCAD_ChtSplit", "CHT Contact"),
                             ("FoamCAD_AutoGroup", "Suggest Groups"), ("FoamCAD_DirectCombineMerge", "Combine")):
            # A command repeated on another tab (Surface Fill is Prepare's Missing Faces) shares
            # one object name; the Surface-tab button is the one that must read the new label.
            texts = [b.text().replace("&", "").strip() for b in window.findChildren(
                QtWidgets.QToolButton, "FoamCADRibbon_" + action.replace(":", "_"))]
            check("ribbon button %s reads %r (%r)" % (action, text, texts), text in texts)
        entry = menu_action("FoamCAD_DeleteWithHistory")
        check("Delete menu entry reads 'Delete with Operands' (%r)" % (entry.text() if entry else None),
              entry is not None and entry.text().replace("&", "") == "Delete with Operands")
        check("the Fuse button and its menu are gone",
              tool_button("FoamCAD_Fuse") is None and menu_action("FoamCAD_Common") is None
              and menu_action("FoamCAD_Cut") is None)

        # -- row 35: Free Edges -----------------------------------------------
        closed = box("Closed", (10, 10, 10), (0, 0, 0))
        doc.recompute()
        select(closed)
        free = tool_button("ui:analysis-free-edges")
        # PLAN-034 D16 a: the hover tip is the purpose line and points to F1; the F1 box keeps the fuller text
        check("Free Edges button exists; its tooltip says what it shows and points to F1 (%r)" % (
            free.toolTip() if free else None),
              free is not None and "free edges" in free.toolTip() and "F1" in free.toolTip())
        from Gui import command_help
        help_box = command_help.show_help("ui:analysis-free-edges", window)
        help_text = help_box.text() if help_box is not None else ""
        if help_box is not None:
            help_box.close()
        check("Free Edges F1 text explains them (%r)" % help_text[:160], "edges used by one face" in help_text)
        free.click()
        settle(1.0)
        inspect = window.findChild(QtWidgets.QDockWidget, "FoamCADInspect") or next(
            (d for d in window.findChildren(QtWidgets.QDockWidget) if hasattr(d, "_foamcad_header")), None)
        header = inspect._foamcad_header.text() if inspect is not None else ""
        check("closed solid: empty state names what was checked (%s)" % header.replace("\n", " | "),
              "No free edges: 1 body checked, shells closed" in header)

        faces = Part.makeBox(10, 10, 10, V(30, 0, 0)).Faces[:5]
        opened = doc.addObject("Part::Feature", "OpenShell")
        opened.Shape = Part.Shell(faces)
        doc.recompute()
        select(opened)
        free.click()
        settle(1.0)
        header = inspect._foamcad_header.text() if inspect is not None else ""
        check("open shell: free edges are reported (%s)" % header.replace("\n", " | "),
              "finding(s) on 1 checked body" in header and "No free edges" not in header)

        # -- rows 36 / 44: Combine panel ----------------------------------------
        base = box("Base", (20, 20, 20), (100, 0, 0))
        tool = box("Tool", (10, 20, 20), (115, 0, 0))
        doc.recompute()

        def volume_of(command_id):
            result = next((r for r in reversed(results) if r is not None and r.command_id == command_id), None)
            out = doc.getObject(result.created[0].identifier) if result and result.created else None
            return result, (abs(out.Shape.Volume) if out is not None else 0.0)

        select(base, tool)
        menu_action("FoamCAD_DirectCombineSubtract").trigger()
        settle(0.8)
        dock, fields = options()
        check("Subtract opens the Combine panel preset to Subtract (%s)"
              % (fields["operation"][0].currentText() if "operation" in fields else None),
              "operation" in fields and fields["operation"][0].currentText() == "Subtract")
        dock._foamcad_apply_button.click()
        settle(1.0)
        result, volume = volume_of("DIRECT.COMBINE.SUBTRACT")
        check("Subtract committed: V %.3f == 8000 - 2000 = 6000" % volume,
              result is not None and result.succeeded and abs(volume - 6000.0) < 1e-6)

        select(base, tool)
        menu_action("FoamCAD_DirectCombineSubtract").trigger()
        settle(0.8)
        dock, fields = options()
        fields["swap"][0].setChecked(True)
        dock._foamcad_apply_button.click()
        settle(1.0)
        result, volume = volume_of("DIRECT.COMBINE.SUBTRACT")
        check("Swap operands: V %.3f == tool - base = 4000 - 2000 = 2000" % volume,
              result is not None and result.succeeded and abs(volume - 2000.0) < 1e-6)

        select(base, tool)
        menu_action("FoamCAD_DirectCombineIntersect").trigger()
        settle(0.8)
        dock, fields = options()
        check("Intersect entry opens the panel preset to Intersect",
              fields["operation"][0].currentText() == "Intersect")
        dock._foamcad_apply_button.click()
        settle(1.0)
        result, volume = volume_of("DIRECT.COMBINE.INTERSECT")
        check("Intersect committed: V %.3f == 2000" % volume,
              result is not None and result.succeeded and abs(volume - 2000.0) < 1e-6)

        select(base, tool)
        tool_button("FoamCAD_DirectCombineMerge").click()
        settle(0.8)
        dock, fields = options()
        check("Combine opens preset to Merge", fields["operation"][0].currentText() == "Merge")
        fields["body_merge"][0].setChecked(True)
        dock._foamcad_apply_button.click()
        settle(1.5)
        merged = next((r for r in reversed(results) if r is not None and r.command_id == "CAD.BODY.MERGE"), None)
        check("Merge as PartDesign Body routed to CAD.BODY.MERGE and committed (%s)"
              % (merged.message if merged else None), merged is not None and merged.succeeded)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        direct.invoke = real_invoke
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("RELABEL GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "relabel_gui_check"):
    sys.exit(main())
