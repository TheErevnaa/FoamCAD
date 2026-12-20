# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: ribbon bugs BUG-348, 351, 353, 354 (round 5).

    python Distribution/gui_evidence.py --script Test/assembly_regions_params_gui_check.py

Every button is the real ribbon control. Modal dialogs are answered by patching
the Qt statics / ``QDialog.exec`` so no event loop blocks; what they were asked
is recorded and checked. Register and Bind are forms in the Parameters panel
(A6-12) and are filled in and clicked there.

  * BUG-348  Assembly > Explode... with the assembly selected: no Quantity
             refusal in the preview, and a refusal never leaves the dock open.
  * BUG-351  Regions > Periodic Pair: a picker titled for a periodic pair, the
             face selection used when it names two regions, kind 'periodic'.
  * BUG-353  Parameters > Bind *: a cancelled Register ends the flow with no
             contradicting "No parameters are registered" box; an accepted
             Register continues straight into the bind form, all in the panel.
  * BUG-354  Assembly > Ground resolves a viewport pick (assembly + sub-path)
             and names what was selected; Assembly > Activate puts the
             assembly in edit mode and says so.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    def tab(label):
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None:
            for index in range(tabs.count()):
                if tabs.tabText(index) == label:
                    tabs.setCurrentIndex(index)
        settle(0.4)

    def press(name):
        control = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + name)
        check("ribbon button %s exists" % name, control is not None)
        if control is not None:
            control.click()
        settle(0.8)

    def tree_action(name):
        """PLAN-035 A1: run the tree "Assembly actions" entry of *name* (Activate left the ribbon for it)."""
        button = window.findChild(QtWidgets.QToolButton, "FoamCADAssemblyTreeActions")
        menu = button.menu() if button is not None else None
        entry = next((a for a in (menu.actions() if menu is not None else ()) if a.data() == name), None)
        check("tree menu entry %s exists" % name, entry is not None)
        if entry is not None:
            menu.aboutToShow.emit()  # the menu's own state refresh, as when it opens
            check("tree menu entry %s is enabled (%s)" % (name, entry.toolTip()), entry.isEnabled())
            entry.trigger()
        settle(0.8)

    def select(doc, *entries):
        FoamGui.Selection.clearSelection()
        for entry in entries:
            FoamGui.Selection.addSelection(doc.Name, *entry)

    # status bar + Report view text, for "visible feedback"
    seen = []
    window.statusBar().messageChanged.connect(lambda m: seen.append(m) if m else None)

    def last_options_dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def close_options():
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass

    doc_names = []
    try:
        # ============================================================ assembly
        doc = FoamApp.newDocument("R5Asm")
        doc_names.append(doc.Name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        p1 = doc.addObject("Part::Box", "PartOne")
        p2 = doc.addObject("Part::Box", "PartTwo")
        p2.Placement.Base = FoamApp.Vector(30, 0, 0)
        doc.recompute()
        asm = doc.getObject(run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier)
        x = run("CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=p1.Name).created[0].identifier
        y = run("CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=p2.Name).created[0].identifier
        link_x, link_y = doc.getObject(x), doc.getObject(y)
        doc.recompute()
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        FoamGui.activateWorkbench("AssemblyWorkbench")
        settle(0.5)
        tab("Assembly")

        # ---- BUG-348 Explode with the assembly selected
        from Gui import commands_assembly_config as cfg
        select(doc, (asm.Name,))
        press("FoamCAD_AssemblyExplode")
        settle(1.5)
        dock = last_options_dock()
        check("BUG-348: Explode... opens its Options dock for the selected assembly",
              dock is not None and dock.isVisible())
        status = dock._foamcad_status.text() if dock is not None else ""
        check("BUG-348: the preview has no Quantity refusal (status %r)" % status,
              "Quantity" not in status and not status.startswith(("refused", "Not applied")))
        close_options()
        settle(0.3)

        warned = []
        real_warn = cfg.assembly_ui.warn
        cfg.assembly_ui.warn = lambda message: warned.append(message)
        real_preview = cfg.assembly_configs.exploded_placements

        def boom(*_a, **_k):
            raise TypeError("float() argument must be a string or a real number, not 'Quantity'")
        cfg.assembly_configs.exploded_placements = boom
        try:
            select(doc, (asm.Name,))
            press("FoamCAD_AssemblyExplode")
            settle(1.0)
            dock = last_options_dock()
            check("BUG-348: a failing preview leaves no Explode dock open",
                  dock is None or not dock.isVisible())
            check("BUG-348: the failure is reported to the user (%r)" % warned[-1:],
                  bool(warned) and "Quantity" in warned[-1])
        finally:
            cfg.assembly_configs.exploded_placements = real_preview
            cfg.assembly_ui.warn = real_warn
            close_options()

        # ---- BUG-354 Ground
        from Gui import commands_assembly as ca
        warned = []
        real_ca_warn = ca.assembly_ui.warn
        ca.assembly_ui.warn = lambda message: warned.append(message)
        try:
            def grounded():
                return [o for o in doc.Objects if getattr(o, "ObjectToGround", None) is not None]

            # OD-10: Insert grounds the first part, so the pick below is the second (free) one;
            # Fix / Float on the first would float it (toggle).
            check("OD-10: Insert grounded the first occurrence only (%r)"
                  % [o.ObjectToGround.Name for o in grounded()],
                  [o.ObjectToGround for o in grounded()] == [link_x])
            before = len(grounded())
            # viewport pick: the assembly with a sub-path to the occurrence
            select(doc, (asm.Name, link_y.Name + "."))
            press("FoamCAD_AssemblyGround")
            check("BUG-354: Ground resolves a viewport pick (assembly + sub-path) "
                  "(warned %r)" % warned[-1:], not warned)
            check("BUG-354: Ground created a grounding for the picked occurrence",
                  len(grounded()) > before and link_y in [o.ObjectToGround for o in grounded()])
            warned.clear()
            select(doc, (link_x.Name,), (link_y.Name,))
            press("FoamCAD_AssemblyGround")
            check("BUG-354: two occurrences: the message counts them (%r)" % warned[-1:],
                  warned and "2" in warned[-1] and "exactly one" in warned[-1].lower())
            warned.clear()
            select(doc, (asm.Name,))
            press("FoamCAD_AssemblyGround")
            check("BUG-354: only the assembly: the message says to pick an occurrence "
                  "(%r)" % warned[-1:], warned and "no occurrence" in warned[-1].lower())
        finally:
            ca.assembly_ui.warn = real_ca_warn

        # ---- BUG-354 Activate
        seen.clear()
        select(doc, (asm.Name,))
        tree_action("Assembly_ActivateAssembly")
        settle(0.8)
        edit = FoamGui.ActiveDocument.getInEdit()
        active = None
        try:
            active = FoamGui.activeDocument().activeView().getActiveObject("assembly")
        except Exception:  # noqa: BLE001
            pass
        check("BUG-354: Activate puts the assembly in edit mode (in edit %r, active %r)"
              % (edit, active), edit is not None or active is not None)
        check("BUG-354: Activate says so on the status bar (%r)" % seen[-1:],
              any("activ" in m.lower() for m in seen))
        FoamGui.ActiveDocument.resetEdit()
        settle(0.3)

        # ============================================================= regions
        FoamGui.activateWorkbench("FoamCADWorkbench") if "FoamCADWorkbench" in \
            FoamGui.listWorkbenches() else None
        rdoc = FoamApp.newDocument("R5Regions")
        doc_names.append(rdoc.Name)
        FoamApp.setActiveDocument(rdoc.Name)
        FoamGui.setActiveDocument(rdoc.Name)

        def box(name, size, at=(0, 0, 0)):
            return rdoc.getObject(run(
                "CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size[0]),
                width=mm(size[1]), height=mm(size[2]),
                position=tuple(mm(v) for v in at)).created[0].identifier)

        def face_of(obj, normal):
            for i, f in enumerate(obj.Shape.Faces, 1):
                if (f.normalAt(0.5, 0.5) - FoamApp.Vector(*normal)).Length < 1e-6:
                    return "Face%d" % i
            return "Face1"

        a = box("BodyA", (10, 10, 10))
        b = box("BodyB", (10, 10, 10), (30, 0, 0))
        fa, fb = face_of(a, (-1, 0, 0)), face_of(b, (1, 0, 0))
        run("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=["BodyA." + fa])
        run("SEM.SURFACE.CREATE", name="outlet", role="outlet", members=["BodyB." + fb])
        rdoc.recompute()
        FoamGui.activeDocument().activeView().viewAxonometric()
        tab("Regions")

        from Gui import commands_regions as cr
        from Gui import panel_regions as pr
        from PySide6 import QtTest
        calls = []
        real_invoke = cr.invoke

        def fake_invoke(operation, **params):
            calls.append((operation, params))
            return real_invoke(operation, **params)

        def type_name_and_commit(dock, text):
            """Real key input on the form's name field: type, then Return commits."""
            edit = dock._foamcad_fields["name"][0]
            edit.setFocus()
            settle(0.1)
            edit.selectAll()
            QtTest.QTest.keyClicks(edit, text)
            settle(0.1)
            QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
            settle(1.0)

        cr.invoke = fake_invoke
        try:
            # W3b (BUG-1601 follow-up): the prompt chains became an Options-dock form (N9-18b),
            # so the old getItem/getText mocks are never reached; drive the form itself.
            close_options()
            FoamGui.Selection.clearSelection()
            press("FoamCAD_CreatePeriodicInterface")
            dock = last_options_dock()
            check("BUG-351: with no selection Periodic Pair opens its form titled periodic (%s)"
                  % (dock.windowTitle() if dock else None),
                  dock is not None and "eriodic" in dock.windowTitle())
            if dock is not None:
                fields = dock._foamcad_fields
                check("BUG-351: with no selection both sides wait for a choice",
                      fields["side_a"][0].currentText() == pr.CHOOSE_REGION
                      and fields["side_b"][0].currentText() == pr.CHOOSE_REGION
                      and "kind" not in fields)
            close_options()
            calls.clear()

            select(rdoc, ("BodyA", fa), ("BodyB", fb))
            press("FoamCAD_CreatePeriodicInterface")
            dock = last_options_dock()
            check("BUG-351: two faces from two regions fill both sides of the form",
                  dock is not None
                  and dock._foamcad_fields["side_a"][0].currentText().startswith("inlet")
                  and dock._foamcad_fields["side_b"][0].currentText().startswith("outlet"))
            if dock is not None:
                type_name_and_commit(dock, "R5 pair")
            made = [c for c in calls if c[0] == "SEM.INTERFACE.CREATE"]
            check("BUG-351: Periodic Pair created a 'periodic' interface (%s)"
                  % [c[1].get("kind") for c in made],
                  len(made) == 1 and made[0][1].get("kind") == "periodic")
            close_options()
            calls.clear()

            run("SEM.SURFACE.CREATE", name="inlet2", role="inlet", members=["BodyA." +
                face_of(a, (0, -1, 0))])
            select(rdoc, ("BodyA", fa), ("BodyB", fb))
            press("FoamCAD_CreateInterface")
            dock = last_options_dock()
            if dock is not None:
                type_name_and_commit(dock, "R5 iface")
            made = [c for c in calls if c[0] == "SEM.INTERFACE.CREATE"]
            check("BUG-351: Interface Pair also uses the face selection (%s)"
                  % [c[1].get("kind") for c in made],
                  len(made) == 1 and made[0][1].get("kind") == "interface")
        finally:
            cr.invoke = real_invoke
            close_options()

        # ========================================================== parameters
        pdoc = FoamApp.newDocument("R5Params")
        doc_names.append(pdoc.Name)
        FoamApp.setActiveDocument(pdoc.Name)
        FoamGui.setActiveDocument(pdoc.Name)
        pbox = pdoc.addObject("Part::Box", "PBox")
        pdoc.recompute()
        tab("Parameters")
        from Gui import panel_param as pp

        # A6-12: Register and Bind are forms in the Parameters panel (no modal); they are driven there.
        tells = []
        real_tell = pp._tell

        def fake_tell(title, text, detail="", icon="information"):
            tells.append((title, text))

        def inline_title():
            dock = pp._find_dock("FoamCADParameters")
            form = getattr(dock, "_foamcad_inline", None) if dock is not None else None
            return form.windowTitle() if form is not None else ""

        pp._tell = fake_tell
        try:
            for name in ("FoamCAD_ParamBindProperty", "FoamCAD_ParamBindSketch",
                         "FoamCAD_ParamBindSpreadsheet", "FoamCAD_ParamBindDirectEdit"):
                tells.clear()
                press(name)
                check("BUG-353: %s opens Register in the panel (%r)" % (name, inline_title()),
                      inline_title() == "Register parameter")
                pp.close_inline()  # Cancel
                check("BUG-353: %s cancelled Register shows no second box (%s)" % (name, tells),
                      not tells and inline_title() == "")
            tells.clear()
            press("FoamCAD_ParamBindProperty")
            form = pp._find_dock("FoamCADParameters")._foamcad_inline
            form._foamcad_fields["name"].setText("Width")
            form._foamcad_fields["ok"].click()
            for _ in range(40):
                if inline_title().startswith("Bind"):
                    break
                settle(0.25)
            check("BUG-353: accepted Register continues into the bind form (%r)" % inline_title(),
                  inline_title().startswith("Bind"))
            check("BUG-353: and no 'No parameters' box appears (%s)" % tells,
                  not any("No parameters" in t[1] for t in tells))
            check("A6-12: no modal dialog in the Register -> Bind flow (%s)" % tells, not tells)
            pp.close_inline()
        finally:
            pp._tell = real_tell
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        close_options()
        for name in doc_names:
            if FoamApp.getDocument(name):
                FoamApp.closeDocument(name)
    print("ASSEMBLY REGIONS PARAMS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_regions_params_gui_check"):
    sys.exit(main())
