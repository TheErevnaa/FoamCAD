# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-027 fix lane AQ, the replay rows of BUG-3833, BUG-4112, BUG-4115,
BUG-4118 and BUG-4122, each through the window's own commands, buttons and view clicks.

1. BUG-3833 (R113): M10, PullRadius.Edge152 (its faces meet tangentially), Fillet radius 1 Done and Chamfer Done
   say why ("Edge152: its two faces already meet smoothly (tangent) ..."), not "the radius is probably too large".
2. BUG-4112 (R117): a circle sketched on a box's top face, Close (the region on Box_Imprint is selected), Pad Done
   pads the circle; no "'Box_Imprint' is a solid, not a sketch".
3. BUG-4115 (R307): the Pad panel opened with the sketch alone and with the sketch plus 40 picked bodies puts its
   Length field at the same height (it moved 130-230 px as the Target text grew).
4. BUG-4118 (R847): A1, a click on the hinge pin in the view, Move Face, Done with the default Target Face: the
   refusal names the component (Open Part), never "No object named 'Hole'".
5. BUG-4122 (R845): a part copied with its .workflow folder, its record naming the old folder; Save (Ctrl+S) never
   reads that folder (it sat on a spun-down disk: a 5 s hang) and records the folder beside the copy.
"""
import json
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

M10 = r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions\w3-M8M10\M10.foamcad"
A1_DIR = r"N:\FoamCAD\Plan\artifacts\plan-027-20261124\replays\results\P13c\work\a847"


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def notices():
        for name, module in list(sys.modules.items()):
            log = getattr(module, "NOTICES", None)
            if name.endswith("notices") and hasattr(log, "entries"):
                return [n.text for n in log.entries()]
        return []

    def jobs_done(doc_name, limit=120.0):
        in_flight = None
        for name, module in list(sys.modules.items()):
            if name.endswith("job_host") and hasattr(module, "in_flight"):
                in_flight = module.in_flight
        end = time.time() + limit
        while time.time() < end:
            settle(0.3)
            if in_flight is None or not in_flight(doc_name):
                settle(0.8)
                if in_flight is None or not in_flight(doc_name):
                    return True
        return False

    def open_copy(path, folder):
        doc = FoamApp.openDocument(str(path))
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle(2.0)
        jobs_done(doc.Name)
        return doc

    def dock():
        docks = [d for d in window.findChildren(QtWidgets.QDockWidget, "FoamCADOptions")
                 if d.isVisible() and not getattr(d, "_foamcad_retired", False)]
        return docks[-1] if docks else None

    def button(widget, text):
        for b in widget.findChildren(QtWidgets.QPushButton):
            if b.isVisible() and b.text().replace("&", "") == text:
                return b
        return None

    def status_text(panel):
        label = panel.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus") if panel else None
        return label.text() if label is not None else ""

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def type_into(widget, text):
        widget.setFocus()
        settle(0.1)
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_A, QtCore.Qt.KeyboardModifier.ControlModifier)
        QtTest.QTest.keyClicks(widget, text)
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key.Key_Tab)
        settle(0.3)

    def cancel():
        panel = dock()
        if panel is not None and button(panel, "Cancel") is not None:
            click(button(panel, "Cancel"))
            settle(0.8)

    def run_tool(command, doc_name, field=None, value=None):
        """Open the tool, optionally type a value, click Done; returns (status text, new notices, panel seen)."""
        before = len(notices())
        FoamGui.runCommand(command)
        settle(1.5)
        panel = dock()
        if panel is None:
            return "", notices()[before:], False
        if field is not None:
            widget = panel._foamcad_fields[field][0]
            type_into(widget, value)
        click(button(panel, "Done"))
        jobs_done(doc_name)
        settle(1.0)
        panel_now = dock()
        text = status_text(panel_now)
        return text, notices()[before:], True

    folder = Path(tempfile.mkdtemp(prefix="foamcad-p27aq-"))
    opened = []
    try:
        # ---------------------------------------------------------------- 1. BUG-3833
        try:
            path = folder / "M10.foamcad"
            shutil.copy(M10, path)
            doc = open_copy(path, folder)
            opened.append(doc.Name)
            check("3833: M10 opens with PullRadius", doc.getObject("PullRadius") is not None)
            for command, field, noun in (("FoamCAD_Fillet", "radius", "round"), ("FoamCAD_Chamfer", None, "chamfer")):
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(doc.Name, "PullRadius", "Edge152")
                settle(0.5)
                text, said, seen = run_tool(command, doc.Name, field, "1 mm" if field else None)
                words = " | ".join([text] + said)
                check("3833: %s on Edge152 opens its panel" % command, seen)
                check("3833: %s says Edge152's faces meet smoothly (tangent)" % command,
                      "Edge152: its two faces already meet smoothly (tangent)" in words, words[:400])
                check("3833: %s does not blame the size" % command, "probably too large" not in words, words[:400])
                cancel()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check("3833 section ran to its end", False)

        # ---------------------------------------------------------------- 2./3. BUG-4112, BUG-4115
        try:
            import Part  # noqa: PLC0415
            import Sketcher  # noqa: PLC0415

            doc = FoamApp.newDocument("P27AQPad")
            opened.append(doc.Name)
            FoamApp.setActiveDocument(doc.Name)
            FoamGui.setActiveDocument(doc.Name)
            box = doc.addObject("Part::Box", "Box")
            box.Length, box.Width, box.Height = 60, 40, 20
            sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
            sketch.AttachmentSupport = [(box, "Face6")]
            sketch.MapMode = "FlatFace"
            doc.recompute()
            sketch.addGeometry(Part.Circle(FoamApp.Vector(30, 20, 0), FoamApp.Vector(0, 0, 1), 8))
            sketch.addConstraint(Sketcher.Constraint("Radius", 0, 8.0))
            doc.recompute()
            gui = FoamGui.getDocument(doc.Name)
            FoamGui.SendMsgToActiveView("ViewFit")
            gui.setEdit("Sketch")
            settle(1.5)
            closed = button(window, "Close")
            check("4112: the sketch's task panel Close button is found", closed is not None)
            click(closed)
            jobs_done(doc.Name)
            settle(1.0)
            picks = [(e.ObjectName, tuple(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx()]
            check("4112: Close selects the circle's region on the imprint", any(
                name == "Box_Imprint" and subs for name, subs in picks), str(picks))
            before = {o.Name for o in doc.Objects}
            text, said, seen = run_tool("FoamCAD_Pad", doc.Name)
            words = " | ".join([text] + said)
            made = sorted({o.Name for o in doc.Objects} - before)
            check("4112: Pad on the region is not refused as a solid", "is a solid, not a sketch" not in words,
                  words[:300])
            pads = [doc.getObject(n) for n in made if doc.getObject(n).TypeId.startswith(("PartDesign::Pad",
                                                                                          "Part::Extrusion"))
                    or "Pad" in n]
            check("4112: Pad made a feature (%s)" % made, bool(pads), words[:300])
            solids = [o for o in doc.Objects if o.TypeId == "PartDesign::Body" or o.Name.startswith("Pad")]
            volumes = [round(o.Shape.Volume, 1) for o in solids if getattr(o, "Shape", None) and o.Shape.Solids]
            check("4112: the circle is padded onto the box (48000 + pi*8^2*10 = 50010.6 in %s)" % volumes,
                  any(abs(v - 50010.6) < 1.0 for v in volumes))
            cancel()

            # 3. BUG-4115: the Length field's height with one pick and with 41 picks
            doc2 = FoamApp.newDocument("P27AQPanel")
            opened.append(doc2.Name)
            FoamApp.setActiveDocument(doc2.Name)
            FoamGui.setActiveDocument(doc2.Name)
            sk = doc2.addObject("Sketcher::SketchObject", "Profile")
            sk.addGeometry(Part.Circle(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), 5))
            bodies = []
            for i in range(40):
                b = doc2.addObject("Part::Box", "Keep%02d" % i)
                b.Placement.Base = FoamApp.Vector(100 + 15 * i, 0, 0)
                bodies.append(b.Name)
            doc2.recompute()
            heights = []
            for names in ((), tuple(bodies)):
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(doc2.Name, "Profile")
                for name in names:
                    FoamGui.Selection.addSelection(doc2.Name, name)
                settle(0.3)
                panel = None
                for _attempt in range(2):  # the 4112 panel's close can still be settling on the first try
                    FoamGui.runCommand("FoamCAD_Pad")
                    for _ in range(20):
                        settle(0.25)
                        panel = dock()
                        if panel is not None:
                            break
                    if panel is not None:
                        break
                if panel is None:
                    heights.append(None)
                    continue
                key = next(k for k in panel._foamcad_fields if k in ("length", "distance", "size"))
                field = panel._foamcad_fields[key][0]
                target = panel.findChild(QtWidgets.QLabel, "FoamCADOptionsTarget")
                heights.append(field.mapTo(panel, QtCore.QPoint(0, 0)).y())
                print("    Pad panel with %d picks: Length y %s, Target %r" % (
                    len(names) + 1, heights[-1], target.text()[:120] if target else None), flush=True)
                cancel()
            check("4115: the Pad panel opens both times (%s)" % heights, None not in heights)
            if None not in heights:
                check("4115: the Length field stays put as the picks grow (y %s -> %s)" % tuple(heights),
                      abs(heights[1] - heights[0]) <= 20)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check("4112/4115 section ran to its end", False)

        # ---------------------------------------------------------------- 4. BUG-4118
        try:
            a1 = folder / "a1"
            shutil.copytree(A1_DIR, a1)
            doc = open_copy(a1 / "A1.foamcad", folder)
            opened.extend(d for d in FoamApp.listDocuments() if d not in opened)
            hinge = doc.getObject("Hinge")
            check("4118: A1 opens with the Hinge component", hinge is not None)
            view = FoamGui.getDocument(doc.Name).ActiveView
            view.viewIsometric()
            view.fitAll()
            settle(1.0)
            hit = None
            gl = view.graphicsView().viewport()
            width, height = view.getSize()
            seen = {}
            for gy in range(4, 60):  # a grid over the view, as a user's eye finds the green pin
                for gx in range(4, 80):
                    x, y = width * gx // 84, height * gy // 64
                    info = view.getObjectInfo((x, y))
                    if not info:
                        continue
                    key = (info.get("Object"), str(info.get("SubName", "")).split(".")[0])
                    seen.setdefault(key, info)
                    if hit is None and "Hinge" in str(info.get("SubName", "")) + str(info.get("Object", ""))                             and "Face" in str(info.get("Component", "")):
                        hit = (x, y, info)
            print("    seen in the view: %s" % sorted(seen)[:12], flush=True)
            check("4118: a point of the hinge pin is found in the view", hit is not None, str(hit and hit[2]))
            if hit:
                FoamGui.Selection.clearSelection()
                ratio = gl.devicePixelRatioF()
                pos = QtCore.QPoint(int(hit[0] / ratio), int((view.getSize()[1] - hit[1] - 1) / ratio))
                QtTest.QTest.mouseMove(gl, pos)
                settle(0.2)
                QtTest.QTest.mouseClick(gl, QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
                                        pos)
                settle(0.8)
                picks = [(e.DocumentName, e.ObjectName, tuple(e.SubElementNames))
                         for e in FoamGui.Selection.getSelectionEx("", 0)]
                print("    picked: %s" % picks, flush=True)
                check("4118: the click picks a face", any(any("Face" in s for s in p[2]) for p in picks), str(picks))
                text, said, seen = run_tool("FoamCAD_MoveFace", doc.Name, "distance", "2 mm")
                words = " | ".join([text] + said)
                print("    Move Face: %s" % words[:400], flush=True)
                check("4118: Move Face opens on the pick", seen)
                check("4118: no \"No object named 'Hole'\"", "No object named" not in words, words[:400])
                check("4118: the refusal sends the user to Open Part on the component",
                      "Open Part" in words and "Hinge" in words, words[:400])
                cancel()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check("4118 section ran to its end", False)

        # ---------------------------------------------------------------- 5. BUG-4122
        try:
            from foamcad.agent import workflow  # noqa: PLC0415

            for name in reversed(opened):  # the A1 set (and its linked M9) closed first: M9 opens on its own
                try:
                    FoamApp.closeDocument(name)
                except Exception:  # noqa: BLE001
                    pass
            opened.clear()
            settle(1.0)
            alone = folder / "m9"
            alone.mkdir()
            shutil.copy(Path(A1_DIR) / "M9_hinge_final.foamcad", alone)
            shutil.copytree(Path(A1_DIR) / "M9_hinge_final.workflow", alone / "M9_hinge_final.workflow")
            part = alone / "M9_hinge_final.foamcad"
            doc = open_copy(part, folder)
            opened.append(doc.Name)
            old = folder / "old-drive" / "M9_hinge_final.workflow" / "checkpoints"
            shutil.copytree(alone / "M9_hinge_final.workflow" / "checkpoints", old)
            payload = json.loads(getattr(doc, workflow.PROPERTY))
            payload["checkpoint_folder"] = {"path": str(old), "file": str(old.parent.parent / part.name)}
            setattr(doc, workflow.PROPERTY, json.dumps(payload, sort_keys=True))
            read = []
            original = workflow._sha256

            def watched(path):  # observation only: records which files the save hashes
                read.append(str(path))
                return original(path)

            workflow._sha256 = watched
            try:
                FoamApp.setActiveDocument(doc.Name)
                FoamGui.setActiveDocument(doc.Name)
                FoamGui.getDocument(doc.Name).ActiveView  # noqa: B018 - its tab exists
                settle(0.5)
                mdi = window.findChild(QtWidgets.QMdiArea)
                sub = next((w for w in mdi.subWindowList() if doc.Name in w.windowTitle()
                            or doc.Label in w.windowTitle()), None) if mdi else None
                if sub is not None:
                    mdi.setActiveSubWindow(sub)
                settle(0.5)
                doc.Label = doc.Label  # a change, so Save writes
                stamp = part.stat().st_mtime
                began = time.time()
                window.activateWindow()
                QtTest.QTest.keyClick(window, QtCore.Qt.Key.Key_S, QtCore.Qt.KeyboardModifier.ControlModifier)
                jobs_done(doc.Name)
                route = "Ctrl+S"
                if part.stat().st_mtime <= stamp:  # the window is not the active one under the runner: the
                    # shortcut's own action (File > Save), as Ctrl+S triggers it
                    save = next(a for a in window.findChildren(QtGui.QAction) if a.objectName() == "Std_Save")
                    save.trigger()
                    jobs_done(doc.Name)
                    route = "File > Save"
                print("    saved through %s" % route, flush=True)
                took = time.time() - began
            finally:
                workflow._sha256 = original
            record = json.loads(getattr(doc, workflow.PROPERTY)).get("checkpoint_folder") or {}
            beside = alone / "M9_hinge_final.workflow" / "checkpoints"
            check("4122: Save writes the part (%.1f s)" % took, part.stat().st_mtime > stamp)
            check("4122: the save never read the old folder", not [p for p in read if str(old) in p],
                  "%d hashed there" % len([p for p in read if str(old) in p]))
            check("4122: the record names the folder beside the copy (%s)" % record.get("path"),
                  Path(record.get("path", "x")).resolve() == beside.resolve())
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check("4122 section ran to its end", False)
    finally:
        for name in reversed(opened):
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001 - already closed
                pass
        shutil.rmtree(folder, ignore_errors=True)
    print("P27 AQ ROWS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p27_aq_rows_gui_check"):
    sys.exit(main())
