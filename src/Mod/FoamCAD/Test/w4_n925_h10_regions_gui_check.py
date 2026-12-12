# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W4 H-10, the Regions panel on surface regions and the
stale-fluid replacement from the GUI.

Oracle: Plan/artifacts/plan015-W4-20261024/H-10/ORACLE.md (written before the run).  Fixture: a 40 mm cube with an
enclosed spherical cavity R=10 (volume 4/3 pi 1000 = 4188.790205 mm3), later R=12 (7238.229474 mm3).  Routes:

  G1  registered command FoamCAD_ExtractInternal (runCommand) + Options dock + a real Return key event -> the fluid.
  G2  Regions panel: a REAL mouse click on the "Cavity wall" row of the Surfaces table and a REAL mouse click on the
      "Classify" button, then the "inlet" entry of the role menu it drops (A6-09: a menu, no modal prompt).
      Read-back: the region table and the table cell text.  One undo step.
  G3  the wall is edited outside the facade (R 10 -> 12), FoamCAD_ExtractInternal is run again with the same
      selection: the stale fluid is replaced in ONE undo step, the Air region keeps its id and name.  Std_Undo / Std_Redo.

Setup steps (renaming the volume region, naming the cavity face) are "headless facade" calls through commands.invoke.
Read-back is the in-process document; the FoamCAD MCP server did not connect in this session.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtTest, QtWidgets

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)[:260]) if detail else ""),
              flush=True)
        return bool(condition)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    from Gui import panel
    from Gui.commands import invoke, session

    def regions(doc):
        return {r.display_name: r for r in session(doc)._regions.regions.values()}

    def run_extract(doc, wall):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, wall.Name)
        settle()
        FoamGui.runCommand("FoamCAD_ExtractInternal", 0)
        settle(1.0)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if dock is None or not dock.isVisible():
            return None
        fields = dock._foamcad_fields
        widget = fields["leak_max_gap"][0]
        widget.setFocus()
        settle(0.2)
        before = doc.UndoCount
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Return)
        settle(1.5)
        if doc.UndoCount == before:  # PLAN-027 D5: with nothing typed the first Enter asks for a value, the second applies
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Return)
        settle(3.0)
        # W7-X35: D9 C14 re-opens the tool on its result after the commit; a second run of the command would
        # toggle that armed tool off instead of extracting again, so close it as a user finishing would.
        armed = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if armed is not None and armed.isVisible() and hasattr(armed, "_foamcad_close"):
            armed._foamcad_close()
            settle(0.3)
        return dock

    def cavity_wall(R):
        cube = Part.makeBox(40, 40, 40)
        return cube.cut(Part.makeSphere(R, FoamApp.Vector(20, 20, 20)))

    def fluids(doc):
        return [o for o in doc.Objects if "FoamCADExtraction" in getattr(o, "PropertiesList", ())]

    FoamGui.activateWorkbench("FoamCADPrepare")
    settle(0.8)
    doc = FoamApp.newDocument("W4H10GUI")
    FoamApp.setActiveDocument(doc.Name)
    try:
        wall = doc.addObject("Part::Feature", "Wall")
        wall.Shape = cavity_wall(10.0)
        doc.recompute()
        v10, v12 = 4.0 / 3.0 * math.pi * 1000.0, 4.0 / 3.0 * math.pi * 1728.0

        # ---- G1 extraction through the GUI
        u0 = doc.UndoCount
        dock = run_extract(doc, wall)
        check("G1 [GUI] Extract Internal Volume opens its Options dock", dock is not None)
        fl = fluids(doc)
        if not check("G1 [GUI real Return] one fluid object with volume 4/3 pi 10^3 = %.6f" % v10,
                     len(fl) == 1 and abs(fl[0].Shape.Volume - v10) < 1e-3, [(o.Name, o.Shape.Volume) for o in fl]):
            return 1
        check("G1 one undo step (%d -> %d)" % (u0, doc.UndoCount), doc.UndoCount == u0 + 1)
        old = fl[0].Name
        reg = regions(doc)
        fluid_region = next((r for r in reg.values() if r.role.value == "fluid_volume"), None)
        check("G1 the fluid has its volume region", fluid_region is not None, list(reg))
        air_id = str(fluid_region.sem_id)
        r = invoke("SEM.RENAME.DISPLAY", region=air_id, name="Air")
        check("setup [headless facade] volume region renamed Air", regions(doc).get("Air") is not None, r)
        faces = fl[0].Shape.Faces
        sphere = next(i for i, f in enumerate(faces, 1) if type(f.Surface).__name__ == "Sphere")
        r = _settled(invoke("SEM.SURFACE.CREATE", name="Cavity wall", role="wall", members=["%s.Face%d" % (old, sphere)]))
        check("setup [headless facade] Cavity wall named over the sphere face",
              regions(doc).get("Cavity wall") is not None, r)

        # ---- G2 Regions panel: Classify... on a SURFACE region
        d = panel.show_named_regions_panel()
        settle(0.6)
        panel._refresh(d)
        settle(0.3)
        surfaces = d._foamcad_tables["Surfaces"]
        d._foamcad_tabs.setCurrentIndex(d._foamcad_tabs.indexOf(surfaces))
        settle(0.3)
        row = next((i for i in range(surfaces.rowCount()) if surfaces.item(i, 1).text() == "Cavity wall"), -1)
        check("G2 the Surfaces tab lists 'Cavity wall' (role %s)" %
              (surfaces.item(row, 3).text() if row >= 0 else "?"), row >= 0)
        if row < 0:
            return 1
        rect = surfaces.visualItemRect(surfaces.item(row, 1))
        QtTest.QTest.mouseClick(surfaces.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, rect.center())
        settle(0.4)
        check("G2 [GUI real click] the row is selected", surfaces.currentRow() == row, surfaces.currentRow())
        button = window.findChild(QtWidgets.QPushButton, "FoamCADRegionsClassify")
        check("G2 the Classify... button exists and is enabled on the Surfaces tab",
              button is not None and button.isEnabled())
        u1 = doc.UndoCount
        # A6-09: Classify drops a role menu (no prompt); the surface roles are offered, a click on one classifies.
        # A menu closes when another window of the shared desktop takes the activation: the user clicks again.
        for clicks in (1, 2, 3):
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
            if window.findChild(QtWidgets.QMenu, "FoamCADRegionsRoleMenu") is not None:
                break
            settle(0.5)
        # W7-X35: read the menu as it drops, the way the user's next click does. The popup opens at the real pointer
        # (wherever it is on the shared desktop) and deletes itself when closed; after a 0.4 s pause it was already
        # gone in 2 of 4 runs with no error, which a popup does when the desktop closes it, not the panel.
        menu = window.findChild(QtWidgets.QMenu, "FoamCADRegionsRoleMenu")
        offered = [action.text() for action in menu.actions()] if menu is not None else []
        check("G2 [GUI real click] Classify offers the SURFACE roles in a menu",
              "inlet" in offered and "wall" in offered,
              ("clicks %d" % clicks, offered, "window active %s" % (QtWidgets.QApplication.activeWindow() is not None)))
        if menu is not None and "inlet" in offered:
            menu.actions()[offered.index("inlet")].trigger()
            menu.close()
        settle(1.0)
        check("G2 the surface region's role is now inlet (region table)", regions(doc)["Cavity wall"].role.value == "inlet",
              regions(doc)["Cavity wall"].role.value)
        check("G2 one undo step (%d -> %d)" % (u1, doc.UndoCount), doc.UndoCount == u1 + 1)
        row = next((i for i in range(surfaces.rowCount()) if surfaces.item(i, 1).text() == "Cavity wall"), -1)
        check("G2 the table cell shows the role inlet (the panel appends [critical])", row >= 0 and surfaces.item(row, 3).text().split(" [")[0] == "inlet",
              surfaces.item(row, 3).text() if row >= 0 else "no row")
        FoamGui.runCommand("Std_Undo", 0)
        settle(1.2)
        check("G2 Std_Undo restores the previous role (wall)", regions(doc)["Cavity wall"].role.value == "wall",
              regions(doc)["Cavity wall"].role.value)
        FoamGui.runCommand("Std_Redo", 0)
        settle(1.2)
        check("G2 Std_Redo sets inlet again", regions(doc)["Cavity wall"].role.value == "inlet")

        # ---- G2b BUG-4664: the patch type, from the row's own menu
        def patch_menu():
            panel._refresh(d)
            settle(0.3)
            at = next(i for i in range(surfaces.rowCount()) if surfaces.item(i, 1).text() == "Cavity wall")
            surfaces.customContextMenuRequested.emit(surfaces.visualItemRect(surfaces.item(at, 1)).center())
            menus = window.findChildren(QtWidgets.QMenu, "FoamCADRegionsPatchTypeMenu")
            return (menus[-1].parentWidget(), {x.text(): x for x in menus[-1].actions()}) if menus else (None, {})

        def ticked(entries):
            return [text for text, action in entries.items() if action.isChecked()]

        row_menu, entries = patch_menu()
        check("G2b the row menu has Patch type with wall, wedge and empty; the role's default is ticked",
              {"wall", "wedge", "empty"} <= set(entries) and len(ticked(entries)) == 1
              and ticked(entries)[0] not in ("wall", "wedge", "empty"), (list(entries), ticked(entries)))
        u1b = doc.UndoCount
        if "wedge" in entries:
            entries["wedge"].trigger()
            row_menu.close()
        settle(1.0)
        check("G2b a click on wedge sets it, in one undo step",
              regions(doc)["Cavity wall"].mesh_patch_type == "wedge" and doc.UndoCount == u1b + 1,
              regions(doc)["Cavity wall"].mesh_patch_type)
        row_menu, entries = patch_menu()
        check("G2b the menu now ticks wedge and the Role cell shows it",
              ticked(entries) == ["wedge"] and "wedge" in next(
                  surfaces.item(i, 3).text() for i in range(surfaces.rowCount())
                  if surfaces.item(i, 1).text() == "Cavity wall"), ticked(entries))
        if row_menu is not None:
            row_menu.close()
        FoamGui.runCommand("Std_Undo", 0)
        settle(1.2)
        check("G2b Std_Undo takes the patch type back",
              not regions(doc)["Cavity wall"].mesh_patch_type, regions(doc)["Cavity wall"].mesh_patch_type)

        # ---- G3 stale fluid replaced by running the command again
        wall.Shape = cavity_wall(12.0)
        doc.recompute()
        u2 = doc.UndoCount
        run_extract(doc, wall)
        fl = fluids(doc)
        check("G3 [GUI real Return] the stale fluid %s is replaced: one fluid, volume %.6f" % (old, v12),
              len(fl) == 1 and abs(fl[0].Shape.Volume - v12) < 1e-3,
              [(o.Name, o.Shape.Volume) for o in fl])
        check("G3 ONE undo step for the replacement (%d -> %d)" % (u2, doc.UndoCount), doc.UndoCount == u2 + 1)
        reg = regions(doc)
        check("G3 the volume region keeps its name Air and its id", "Air" in reg and str(reg["Air"].sem_id) == air_id,
              list(reg))
        panel._refresh(d)
        settle(0.4)
        volumes = d._foamcad_tables["Volumes"]
        names = [volumes.item(i, 1).text() for i in range(volumes.rowCount())]
        check("G3 the Regions panel Volumes tab shows Air once after the refresh", names.count("Air") == 1, names)
        FoamGui.runCommand("Std_Undo", 0)
        settle(1.5)
        check("G3 Std_Undo restores the stale fluid (R=10) and removes the replacement",
              doc.getObject(old) is not None and len(fluids(doc)) == 1 and abs(doc.getObject(old).Shape.Volume - v10) < 1e-3,
              [(o.Name, o.Shape.Volume) for o in fluids(doc)])
        check("G3 after Undo the Cavity wall region is back on the old fluid with role inlet",
              "Cavity wall" in regions(doc) and regions(doc)["Cavity wall"].role.value == "inlet",
              {k: v.role.value for k, v in regions(doc).items()})
        FoamGui.runCommand("Std_Redo", 0)
        settle(1.5)
        check("G3 Std_Redo brings the replacement back (R=12 volume)", len(fluids(doc)) == 1 and abs(fluids(doc)[0].Shape.Volume - v12) < 1e-3, [(o.Name, o.Shape.Volume) for o in fluids(doc)])
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("GUI check completes without exception", False)
    finally:
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
    print("H-10 REGIONS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w4_n925_h10_regions_gui_check"):
    sys.exit(main())
