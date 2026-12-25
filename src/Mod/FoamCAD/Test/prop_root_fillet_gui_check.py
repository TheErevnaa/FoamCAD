# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-057, the prop blade-root fillet from the GUI.

Build the quadcopter propeller hub + blades, select the twelve blade/hub
junction edges in the viewer, click Fillet on the ribbon. The Options dock
shows Radius; Esc cancels with nothing created. Opened again at r 0.6 the
live preview draws the rounded root (OCCT's own fillet refuses it; CAD.FILLET
falls back to a rolling-ball fillet), and Enter commits one undo step: one
valid solid that only gains material. Undo removes it.

Run: python Distribution/gui_evidence.py --script Test/prop_root_fillet_gui_check.py --timeout 600
(BUG-3041: measured 238 s on 2026-11-22, W7-X34, beside other sessions; the rolling-ball preview and commit of the
twelve root edges take 30 s or more each, so a 300 s session's 270 s watchdog cut it off under load.)
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import sys
import time
import traceback
from pathlib import Path

STATIONS = [(7.0, 8.0, 0.20, 40.0), (12.0, 10.0, 0.18, 38.0), (20.0, 13.0, 0.15, 32.0),
            (36.0, 14.0, 0.12, 25.0), (52.0, 11.0, 0.10, 19.0), (68.0, 7.0, 0.09, 14.0),
            (77.6, 4.0, 0.085, 11.0), (80.0, 2.0, 0.08, 10.0)]


def section_points(c, t, beta, n=24, g=0.12):
    """parts_PROP.blade_section: NACA-like section, TE upper -> LE -> TE lower, pitched."""
    def h(s):
        u = s * s
        f = 0.2969 * s - 0.1260 * u - 0.3516 * u ** 2 + 0.2843 * u ** 3 - 0.1036 * u ** 4
        return 5 * t * c * f + (g / 2.0) * u ** 4
    ss = [i / n for i in range(n + 1)]
    pts = [(c * s * s, h(s)) for s in reversed(ss)] + [(c * s * s, -h(s)) for s in ss[1:]]
    b = math.radians(beta)
    # BUG-4003: the section is (world Z, world Y), as the benchmark built it; since D47 (BUG-3609) a YZ sketch's
    # local (x, y) is world (Y, Z), so the pair is given swapped and the prop stays the solid the checks measured.
    return [(-(x - 0.25 * c) * math.cos(b) + v * math.sin(b),
             (x - 0.25 * c) * math.sin(b) + v * math.cos(b)) for x, v in pts]


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import preview as preview_module
    from Gui.commands import invoke
    from foamcad.cad import rolling_fillet
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.8):  # > the ribbon's 350 ms state timer
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def wait_for(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if condition():
                return True
            app.processEvents()
            time.sleep(0.05)
        return condition()

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
    doc = None
    try:
        doc = FoamApp.newDocument("PropRootFilletGUI")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle()
        sections = []
        for i, (r, c, t, beta) in enumerate(STATIONS):
            name = run("CAD.SKETCH.CREATE", name=f"S{i}", plane="YZ",
                       position=[mm(r), mm(0), mm(40.5)]).created[0].identifier
            pts = section_points(c, t, beta)
            run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="bspline",
                points=[[mm(x), mm(y)] for x, y in pts])
            run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line",
                start=[mm(pts[-1][0]), mm(pts[-1][1])], end=[mm(pts[0][0]), mm(pts[0][1])])
            sections.append(name)
        run("CAD.LOFT", sections=sections, solid=True, ruled=False, name="Blade1")
        run("CAD.PATTERN.CIRCULAR", base="Blade1", count=3, angle=deg(360), axis="Z",
            name="Blades")
        run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Hub", radius=mm(8), height=mm(5),
            position=[mm(0), mm(0), mm(38)], rotation=deg(60), axis="Z")
        run("CAD.BOOLEAN.FUSE", base="Hub", tools=["Blades"], name="Fused", refine=True)
        fused = doc.getObject("Fused")
        shape = fused.Shape.copy()
        junction = [i for i, e in enumerate(shape.Edges, 1) if rolling_fillet.concave(shape, e)]
        check("the blade/hub junction is 12 concave edges (%s)" % junction, len(junction) == 12)
        FoamGui.SendMsgToActiveView("ViewFit")

        def select_junction():
            FoamGui.Selection.clearSelection()
            for i in junction:
                FoamGui.Selection.addSelection(doc.Name, fused.Name, "Edge%d" % i)
            settle()

        def open_fillet():
            select_junction()
            button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Fillet")
            enabled = button is not None and button.isEnabled()
            if enabled:
                button.click()
                settle()
            return enabled, window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

        def one_step(before):
            """One new undo entry; FoamCAD caps the stack (20), dropping the oldest."""
            after = list(doc.UndoNames)
            return len(after) == len(before) + 1 or (
                len(after) == len(before) and after != before
                and (after[1:] == before[:-1] or after[:-1] == before[1:]))

        def closed(dock):
            try:
                return not dock.isVisible()
            except RuntimeError:  # the dock deleted itself on commit
                return True

        def fillets():
            return [o.Name for o in doc.Objects if o.Name not in names_before]

        names_before = {o.Name for o in doc.Objects}
        undo_before = list(doc.UndoNames)

        # ---- Esc cancels: nothing created, no undo step, no preview left.
        enabled, dock = open_fillet()
        check("ribbon Fillet is enabled with the junction edges selected", enabled)
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        check("Fillet opens the Options dock with Radius (%s)" % sorted(fields),
              dock is not None and dock.isVisible() and "radius" in fields)
        if "radius" not in fields:
            raise RuntimeError("no Radius field")
        radius = fields["radius"][0]
        print("     default radius %.4f" % radius.value(), flush=True)
        # BUG-5051: r 0.02 needs more stations than the ball takes; the panel says which radius works, not "too large"
        note = getattr(dock, "_foamcad_status", None)
        start = time.time()
        wait_for(lambda: "Not applied" in note.text(), 90)
        check("the default radius is refused with the radius that works, in %.1f s (%s)"
              % (time.time() - start, note.text()[:400]), "radius of at least" in note.text())
        radius.setFocus()
        settle(0.3)
        QtTest.QTest.keyClick(radius, QtCore.Qt.Key_Escape)
        settle(1.5)
        check("Esc closes the dock", closed(dock))
        check("... nothing is created (%s) and no undo step (%s)"
              % (fillets(), list(doc.UndoNames)[:2]),
              not fillets() and list(doc.UndoNames) == undo_before)
        check("... and no preview is left", preview_module._OVERLAY[0] is None)

        # ---- r 0.6: live preview, then Enter commits one undo step.
        enabled, dock = open_fillet()
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        radius = fields["radius"][0]
        radius.setValue(0.6)
        dock._foamcad_request_preview()
        start = time.time()
        shown = wait_for(lambda: preview_module._OVERLAY[0] is not None, 300)
        check("the live preview draws the rounded root at r0.6 (%.1f s)" % (time.time() - start),
              shown)
        status = getattr(dock, "_foamcad_status", None)
        print("     status: %s" % (status.text() if status is not None else None), flush=True)
        check("... and the preview creates nothing (%s)" % fillets(), not fillets())
        shots = Path(FoamApp.getUserAppDataDir()) / "evidence"
        shots.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(shots / "gui-prop-root-fillet-preview.png"))

        radius.setFocus()
        settle(0.3)
        start = time.time()
        QtTest.QTest.keyClick(radius, QtCore.Qt.Key_Return)
        committed = wait_for(lambda: bool(fillets()), 300)
        settle(1.0)
        made = fillets()
        print("     Enter committed %s in %.1f s" % (made, time.time() - start), flush=True)
        fil = doc.getObject(made[0]) if made else None
        check("Enter commits one fillet feature (%s)" % made, committed and len(made) == 1)
        check("... as one undo step (%s -> %s)" % (undo_before[:2], list(doc.UndoNames)[:2]),
              one_step(undo_before))
        # OD-1 (owner 2026-12-19, replaces D9): a tool started by one click works once and closes with its commit.
        undo_after = list(doc.UndoNames)
        settle(1.5)
        check("... the tool closes with it (one click, one use), with no second undo step",
              closed(dock) and list(doc.UndoNames) == undo_after)
        if fil is not None:
            check("... a rolling-ball fillet of the 12 edges at r0.6 (%s Edges=%s Radius=%s)"
                  % (fil.TypeId, list(getattr(fil, "Edges", [])), getattr(fil, "Radius", None)),
                  fil.TypeId == "Part::FeaturePython" and list(fil.Edges) == junction
                  and abs(fil.Radius.Value - 0.6) < 1e-9)
            check("... one valid solid (valid=%s solids=%d)"
                  % (fil.Shape.isValid(), len(fil.Shape.Solids)),
                  fil.Shape.isValid() and len(fil.Shape.Solids) == 1)
            added = fil.Shape.cut(shape)
            removed = shape.cut(fil.Shape).Volume
            check("... that only adds material (+%.4f mm3 in %d pieces, -%.6f mm3)"
                  % (added.Volume, len(added.Solids), removed),
                  len(added.Solids) == 3 and added.Volume > 1.0 and removed < 1e-3)
            check("... shown, with the base hidden",
                  fil.ViewObject.Visibility and not fused.ViewObject.Visibility)
            FoamGui.Selection.clearSelection()
            settle()
            window.grab().save(str(shots / "gui-prop-root-fillet.png"))

            # The Feature Browser edits Radius (CAD.FEATURE.SET) as one undo step.
            from Gui.panel import edit_feature_parameter
            from foamcad.cad.browser import build

            node = build(doc).get(fil.Name)
            parameter = next((p for p in (node.parameters if node else [])
                              if p.name == "Radius"), None)
            check("the Feature Browser lists Radius (%s)" % (parameter and parameter.value),
                  parameter is not None and abs(parameter.value - 0.6) < 1e-9)
            if parameter is not None:
                steps = list(doc.UndoNames)
                _settled(edit_feature_parameter(fil.Name, parameter, 0.3, invoke))
                settle()
                smaller = fil.Shape.cut(shape)
                check("editing Radius to 0.3 rebuilds one valid solid (+%.4f mm3), one undo step"
                      % smaller.Volume,
                      abs(fil.Radius.Value - 0.3) < 1e-9 and fil.Shape.isValid()
                      and len(fil.Shape.Solids) == 1 and 0.5 < smaller.Volume < added.Volume
                      and one_step(steps))
                doc.undo()
                doc.recompute()
                settle()
                check("undo restores Radius 0.6 (%s)" % fil.Radius, abs(fil.Radius.Value - 0.6) < 1e-9)
            doc.undo()
            settle()
            check("undo removes it and shows the base again (%s)" % fillets(),
                  not fillets() and fused.ViewObject.Visibility)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            if dock is not None and dock.isVisible() and hasattr(dock, "_foamcad_close"):
                dock._foamcad_close()
        except Exception:  # noqa: BLE001 - already closed
            pass
        try:
            if doc is not None and FoamApp.getDocument(doc.Name):
                FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001 - already closed
            pass
    print("PROP ROOT FILLET GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "prop_root_fillet_gui_check"):
    sys.exit(main())
