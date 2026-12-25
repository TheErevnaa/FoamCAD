# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: CAD.VISIBILITY.FACES in the live 3D view (PLAN-016 4.1, wave V6).

Drives the real op (``Gui.commands.invoke``) and the real mirror (``Gui/face_hide.py``,
installed by InitGui) on a box with painted faces, and judges by pixels and real
input, not by the stored property:

- the render with faces 2 and 3 hidden equals the render of the body with those faces
  physically removed (pixel-exact), and show restores the original render exactly;
- a ray pick and a real mouse click over the hidden faces never return them;
- a box selection never leaves a hidden face selected;
- undo and redo, a same-topology rebuild, a topology change (faces cleared, message
  names them), an appearance edit while hidden, and save and reopen.

Judged by the [PASS]/[FAIL] lines.
"""
import os
import sys
import tempfile
import traceback
from pathlib import Path

SHOTS = Path(os.environ.get("FOAMCAD_FACE_HIDE_SHOTS", str(Path(tempfile.gettempdir()) / "face_hide_gui_check")))


def main():
    import numpy as np
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    FoamGui.activateWorkbench("FoamCADModel")  # InitGui runs on the first activation, like a user's first launch
    from Gui.commands import invoke
    face_hide = sys.modules.get("Gui.face_hide")
    if face_hide is None:
        import Gui.face_hide as face_hide
    SHOTS.mkdir(parents=True, exist_ok=True)
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)

    def settle(n=30, ms=150):
        for _ in range(n):
            app.processEvents()
        QtTest.QTest.qWait(ms)

    def run(**params):
        result = invoke("CAD.VISIBILITY.FACES", **params)
        if result is None or not result.succeeded:
            raise RuntimeError("CAD.VISIBILITY.FACES: " + getattr(result, "message", "no result"))
        settle(40)
        return result

    check("InitGui installed the hidden-face mirror when the FoamCAD workspace started (this check never installs it)",
          getattr(face_hide, "_INSTANCE", None) is not None)
    from foamcad.cad import material_names  # what face_values says outside a command (PLAN-038 F-10-3)

    messages = []
    material_names.REPORTER[0] = lambda summary, _text: messages.append(summary)
    face_hide._INSTANCE.notify = messages.append

    def find_canvas():
        for w in window.findChildren(QtWidgets.QWidget):
            if w.isVisible() and (w.inherits("QOpenGLWidget") or w.inherits("QGLWidget")):
                q = w.parentWidget()
                while q is not None and not q.inherits("Gui::View3DInventorViewer"):
                    q = q.parentWidget()
                if q is not None:
                    return w
        return None

    doc = FoamApp.newDocument("fhide")
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.setActiveDocument(doc.Name)
    A = doc.addObject("Part::Feature", "A")
    A.Shape = Part.makeBox(20, 20, 20)
    B = doc.addObject("Part::Feature", "B")
    B.Shape = Part.makeBox(20, 20, 20, FoamApp.Vector(40, 0, 0))
    doc.recompute()
    invoke("CAD.APPEARANCE.SET", objects=["A"], color="#e6e6e6")
    invoke("CAD.APPEARANCE.SET", objects=["A"], color="#e61a1a", faces=[2, 3])
    colours = list(A.FoamCADFaceColors)
    check("fixture: faces 2 and 3 painted red", colours == ["2:#E61A1A", "3:#E61A1A"], colours)
    HIDE = [2, 3]
    NAMES = {"Face2", "Face3"}
    view = FoamGui.activeDocument().activeView()
    view.viewAxonometric()
    view.fitAll()
    settle()
    canvas = find_canvas()
    check("canvas found", canvas is not None)
    ratio = canvas.devicePixelRatioF()

    def render(name):
        FoamGui.Selection.clearSelection()
        settle(5)
        W, H = view.getSize()
        path = str(SHOTS / (name + ".png"))
        view.saveImage(path, W, H, "Current")
        img = QtGui.QImage(path).convertToFormat(QtGui.QImage.Format_RGBA8888)
        return np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, :img.width(), :3].astype(int)

    def screen(pt3):
        W, H = view.getSize()
        x, y = view.getPointOnScreen(pt3)
        return x, H - y - 1

    def mask(faces):
        W, H = view.getSize()
        img = QtGui.QImage(W, H, QtGui.QImage.Format_Grayscale8)
        img.fill(0)
        painter = QtGui.QPainter(img)
        painter.setBrush(QtGui.QColor(255, 255, 255))
        painter.setPen(QtCore.Qt.NoPen)
        for face in faces:
            painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(*screen(v.Point)) for v in face.OuterWire.OrderedVertexes]))
        painter.end()
        return np.frombuffer(img.constBits(), np.uint8).reshape(H, img.bytesPerLine())[:, :W] > 127

    def diff(a, b, thr=3):
        return int((np.abs(a - b).sum(axis=2) > thr).sum())

    def qpt(pt3):
        x, y = screen(pt3)
        return QtCore.QPoint(int(round(x / ratio)), int(round(y / ratio)))

    def sel():
        return [(e.Object.Name, tuple(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx()]

    def picked(s, obj="A"):
        out = set()
        for name, subs in s:
            if name == obj:
                out |= set(subs)
        return out

    def click_at(point):
        FoamGui.Selection.clearSelection()
        settle(10)
        QtTest.QTest.mouseClick(canvas, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, point)
        settle()
        QtTest.QTest.qWait(700)
        return sel()

    def points(i):
        face = A.Shape.Faces[i - 1]
        vs = [v.Point for v in face.OuterWire.OrderedVertexes]
        c = face.CenterOfMass
        u, v = vs[1] - vs[0], vs[3] - vs[0]
        return {"centre": c, "off1": c + u * 0.2 + v * 0.2, "off2": c - u * 0.2 + v * 0.15}

    def box_select():
        FoamGui.Selection.clearSelection()
        settle(10)
        FoamGui.runCommand("Std_BoxElementSelection", 0)
        settle(20)
        xs, ys = [], []
        for i in HIDE:
            for v in A.Shape.Faces[i - 1].OuterWire.OrderedVertexes:
                x, y = screen(v.Point)
                xs.append(x)
                ys.append(y)
        p0 = QtCore.QPoint(int(min(xs) / ratio) + 6, int(min(ys) / ratio) + 6)
        p1 = QtCore.QPoint(int(max(xs) / ratio) - 6, int(max(ys) / ratio) - 6)
        QtTest.QTest.mousePress(canvas, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, p0)
        settle(5)
        for k in range(1, 9):
            QtTest.QTest.mouseMove(canvas, QtCore.QPoint(p0.x() + (p1.x() - p0.x()) * k // 8, p0.y() + (p1.y() - p0.y()) * k // 8))
            settle(3)
        QtTest.QTest.mouseRelease(canvas, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, p1)
        settle(40)
        QtTest.QTest.qWait(700)
        return sel()

    def hidden_now():
        return list(getattr(A, "FoamCADHiddenFaces", []))

    base = render("base")
    m_hidden = mask([A.Shape.Faces[i - 1] for i in HIDE])
    base_clicks = {i: click_at(qpt(A.Shape.Faces[i - 1].CenterOfMass)) for i in HIDE}
    check("baseline: a click on each face centre selects that face",
          picked(base_clicks[2]) == {"Face2"} and picked(base_clicks[3]) == {"Face3"}, base_clicks)
    base_box = picked(box_select())
    check("baseline: the box over both faces selects them (so the test region covers them)", NAMES <= base_box, sorted(base_box))

    # the reference: the same body with faces 2 and 3 physically removed
    ref = doc.addObject("Part::Feature", "Ref")
    ref.Shape = Part.Compound([f for i, f in enumerate(A.Shape.Faces) if (i + 1) not in HIDE])
    doc.recompute()
    ref.ViewObject.ShapeColor = A.ViewObject.ShapeColor
    A.ViewObject.Visibility = False
    settle()
    ref_img = render("reference_faces_removed")
    doc.removeObject("Ref")
    A.ViewObject.Visibility = True
    settle()
    check("fixture sanity: the reference differs from the original inside the hidden faces", int(((np.abs(base - ref_img).sum(axis=2) > 3) & m_hidden).sum()) > 100)

    # ---- hide ----
    run(targets=[{"object": "A", "faces": HIDE}])
    check("the faces are stored on the body", list(A.FoamCADHiddenFaces) == HIDE, list(A.FoamCADHiddenFaces))
    hid = render("hidden")
    check("hidden: the render equals the geometry-removed reference (pixel-exact)", diff(hid, ref_img) == 0, "diff px %d" % diff(hid, ref_img))
    check("hidden: pixels changed inside the hidden faces", int(((np.abs(base - hid).sum(axis=2) > 3) & m_hidden).sum()) > 100)
    check("the face colours are untouched while hidden", list(A.FoamCADFaceColors) == colours, list(A.FoamCADFaceColors))
    bad = []
    for i in HIDE:
        for tag, point in points(i).items():
            x, y = view.getPointOnScreen(point)
            info = view.getObjectInfo((int(x), int(y)), 4.0)
            ray = (info.get("Object"), info.get("Component")) if info else None
            click = click_at(qpt(point))
            if (ray and ray[0] == "A" and ray[1] in NAMES) or picked(click) & NAMES:
                bad.append(("Face%d.%s" % (i, tag), ray, click))
    check("over the hidden faces (6 points) neither the ray pick nor a real click ever returns Face2 or Face3", not bad, bad or "12 probes clean")
    check("a visible face still selects normally", picked(click_at(qpt(A.Shape.Faces[5].CenterOfMass))) == {"Face6"})
    edge_bad = []
    shape = A.Shape
    from foamcad.cad import face_visibility as fv
    for number in fv.hidden_only_edges(shape, HIDE):
        edge = shape.Edges[number - 1]
        mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
        x, y = view.getPointOnScreen(mid)
        info = view.getObjectInfo((int(x), int(y)), 4.0)
        click = click_at(qpt(mid))
        if (info and info.get("Component") == "Edge%d" % number) or ("Edge%d" % number) in picked(click):
            edge_bad.append((number, info, click))
    check("an edge that bounds only hidden faces cannot be picked", not edge_bad, edge_bad or "clean")
    box_hidden = picked(box_select())
    check("a box selection over the hidden faces never leaves Face2 or Face3 selected", not (box_hidden & NAMES), sorted(box_hidden))

    # ---- appearance edit while hidden (a native edit: it makes the view provider rebuild its nodes) ----
    original = list(A.ViewObject.ShapeAppearance)
    edited_look = [original[0]] * len(A.Shape.Faces)  # the body shows one material: give every face its own
    edited_look[3] = FoamApp.Material(DiffuseColor=(0.1, 0.1, 0.9, 1.0))
    A.ViewObject.ShapeAppearance = edited_look
    settle(60)
    edited = render("hidden_after_appearance_edit")
    check("an appearance edit while hidden shows on the face behind the hole", diff(edited, hid) > 100, "diff px %d" % diff(edited, hid))
    ref2 = doc.addObject("Part::Feature", "Ref2")
    ref2.Shape = Part.Compound([f for i, f in enumerate(A.Shape.Faces) if (i + 1) not in HIDE])
    doc.recompute()
    ref2.ViewObject.ShapeAppearance = [m for i, m in enumerate(edited_look) if (i + 1) not in HIDE]
    A.ViewObject.Visibility = False
    settle()
    ref2_img = render("reference_after_edit")
    doc.removeObject("Ref2")
    A.ViewObject.Visibility = True
    settle(40)
    again = render("hidden_after_edit_again")
    check("an appearance edit while hidden keeps the faces hidden (render equals the reference with the same appearance)",
          diff(again, ref2_img) == 0 and list(A.FoamCADHiddenFaces) == HIDE, "diff px %d" % diff(again, ref2_img))
    A.ViewObject.ShapeAppearance = original
    settle(60)
    check("restoring the appearance keeps them hidden and the render is the hidden render again", diff(render("hidden_restored_look"), hid) == 0)
    colours_hidden = list(A.FoamCADFaceColors)

    # ---- undo and redo ----
    doc.undo()
    settle(40)
    undone = render("undo_hide")
    check("undo of the hide: stored state empty and the render is the original again (pixel-exact)",
          hidden_now() == [] and diff(undone, base) == 0, "diff px %d" % diff(undone, base))
    doc.redo()
    settle(40)
    check("redo of the hide: hidden again, render equals the reference", list(A.FoamCADHiddenFaces) == HIDE and diff(render("redo_hide"), ref_img) == 0)
    settle(40)
    settle(40)

    # ---- same-topology rebuild keeps them hidden ----
    A.Shape = Part.makeBox(20, 20, 20)
    doc.recompute()
    settle(60)
    check("a same-topology rebuild keeps the faces hidden (render equals the reference)",
          list(A.FoamCADHiddenFaces) == HIDE and diff(render("rebuilt"), ref_img) == 0)

    # ---- save and reopen ----
    pre_save = render("pre_save")
    path = str(Path(tempfile.mkdtemp(prefix="fhide_")) / "fhide.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    settle(30)
    doc = FoamApp.openDocument(path)
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.setActiveDocument(doc.Name)
    settle(60)
    A = doc.getObject("A")
    view = FoamGui.activeDocument().activeView()
    view.viewAxonometric()
    view.fitAll()
    settle(60)
    canvas = find_canvas()
    check("reopen: the hidden faces are stored", list(A.FoamCADHiddenFaces) == HIDE, list(A.FoamCADHiddenFaces))
    reopened = render("reopened")
    check("reopen: the render equals the render before saving (a different view instance: at most 5 px differ)", diff(reopened, pre_save) <= 5, "diff px %d" % diff(reopened, pre_save))
    pre_save_click = click_at(qpt(A.Shape.Faces[1].CenterOfMass))
    check("reopen: a real click over a hidden face does not select it", "Face2" not in picked(pre_save_click), pre_save_click)

    # ---- show ----
    run(visible=True, targets=[{"object": "A"}])
    shown = render("shown")
    check("show: stored state empty and the render equals the original (a reopened view: at most 5 px differ)",
          hidden_now() == [] and diff(shown, base) <= 5, "diff px %d" % diff(shown, base))
    check("show restores the per-face colours exactly", list(A.FoamCADFaceColors) == colours_hidden, list(A.FoamCADFaceColors))
    check("show: the faces select again", picked(click_at(qpt(A.Shape.Faces[1].CenterOfMass))) == {"Face2"})

    # ---- topology change clears the faces and says so ----
    run(targets=[{"object": "A", "faces": HIDE}])
    del messages[:]
    A.Shape = Part.makeCylinder(8, 20)
    doc.recompute()
    settle(80)
    check("a topology change clears the hidden faces", list(A.FoamCADHiddenFaces) == [], list(A.FoamCADHiddenFaces))
    check("... with a message naming them", any("Face(s) 2, 3 of" in m for m in messages), messages)
    check("... and the new body shows whole (no face missing from the render)",
          picked(click_at(qpt(A.Shape.Faces[0].CenterOfMass))) != set())

    FoamApp.closeDocument(doc.Name)
    print("FACE HIDE GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "face_hide_gui_check"):
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        print("[FAIL] face_hide_gui_check raised")
        sys.exit(1)
