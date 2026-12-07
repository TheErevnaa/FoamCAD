# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 §4.6.5 live check: face focus (F2/F4/F5/F6/F8, save during focus).

Run through ``Distribution/gui_evidence.py``.  Faces are picked with real QTest
mouse clicks on the 3D canvas, Esc is a real key event, and the effect is read
both from the scene graph (triangles per face) and from rendered pixels.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import traceback
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from viewport_fixture import Counter, Fixture  # noqa: E402


def looks(part):
    """Triangles per face of the scene-graph face set (0 = the face is not drawn or picked)."""
    from Gui import face_hide

    node = face_hide._nodes(part.ViewObject, "SoBrepFaceSet")[0]
    return face_hide._field(node, "partIndex")


def edge_index(part):
    from Gui import face_hide

    return face_hide._field(face_hide._nodes(part.ViewObject, "SoBrepEdgeSet")[0], "coordIndex")


def main():
    import FoamApp
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    counts = Counter("VIEWPORT FOCUS")
    check = counts.check
    fx = Fixture("focus_fixture")
    from Gui import commands_focus, face_focus

    box, cyl = fx.box, fx.cyl
    fx.settle(30)
    box_before, cyl_before = looks(box), looks(cyl)
    box_edges, cyl_edges = edge_index(box), edge_index(cyl)
    box_faces, cyl_faces = fx.faces_of("Box"), fx.faces_of("Cyl")
    check("fixture shows faces of both parts", len(box_faces) >= 2 and len(cyl_faces) >= 1,
          "Box %s Cyl %s" % (box_faces, cyl_faces))
    check("every face is drawn before focus", all(n > 0 for n in box_before) and all(n > 0 for n in cyl_before),
          (box_before, cyl_before))
    b1, b2 = box_faces[0], box_faces[1]
    c1 = cyl_faces[0]
    other_box = next(n for n in box_faces if n not in (b1, b2)) if len(box_faces) > 2 else None
    probe_face = other_box or b1

    def render(name):
        path = str(Path(tempfile.gettempdir()) / ("focus_%s.png" % name))
        w, h = fx.view.getSize()
        fx.view.saveImage(path, w, h, "Current")
        return QtGui.QImage(path)

    def pixel(img, label, number):
        pt = fx.face_point(label, number)
        r = fx.canvas.devicePixelRatioF()
        return img.pixelColor(int(pt.x() * r), int(pt.y() * r)).getRgb()[:3]

    def drawn(part, number):
        return looks(part)[number - 1] > 0

    try:
        # ---- F2: pick 2 faces of Box and 1 of Cyl with real clicks, then Focus
        fx.left_click(fx.face_point("Box", b1))
        fx.ctrl_click(fx.face_point("Box", b2))
        fx.ctrl_click(fx.face_point("Cyl", c1))
        check("real clicks selected 3 faces on 2 parts", len(fx.selection_items()) == 3, fx.selection())
        picked = fx.selection_items()
        fx.Gui.Selection.clearSelection()  # the selection highlight would colour the sampled pixels
        fx.settle(20)
        before_img = render("before")
        depth0 = fx.undo_depth()
        fx.select(*picked)
        ok, text = commands_focus.start_focus()
        fx.Gui.Selection.clearSelection()
        fx.settle(30)
        check("Focus starts, hiding the others by default", ok and face_focus.state().mode == "hidden", text)
        check("status text counts faces and parts", text == "Focus: 3 faces on 2 parts", text)
        check("the 2 picked Box faces stay drawn", drawn(box, b1) and drawn(box, b2))
        check("every other Box face is not drawn",
              all(not drawn(box, n) for n in range(1, 7) if n not in (b1, b2)), looks(box))
        check("the picked Cyl face stays, its other faces are not drawn",
              drawn(cyl, c1) and all(not drawn(cyl, n) for n in range(1, len(looks(cyl)) + 1) if n != c1),
              looks(cyl))
        check("is_ghosted API agrees", face_focus.is_ghosted(fx.doc, "Box", "Face%d" % b1) is False
              and face_focus.is_ghosted(fx.doc, "Box", "Face%d" % next(
                  n for n in range(1, 7) if n not in (b1, b2))) is True)
        after_img = render("after")
        check("pixels of a focused face are unchanged",
              pixel(before_img, "Box", b1) == pixel(after_img, "Box", b1),
              (pixel(before_img, "Box", b1), pixel(after_img, "Box", b1)))
        if other_box is not None:
            check("pixels of a hidden face changed",
                  pixel(before_img, "Box", other_box) != pixel(after_img, "Box", other_box),
                  (pixel(before_img, "Box", other_box), pixel(after_img, "Box", other_box)))
            fx.left_click(fx.face_point("Box", other_box))
            check("F6: a click over a hidden face never selects it",
                  all(sub != "Face%d" % other_box for _o, sub in fx.selection_items()), fx.selection())
            fx.Gui.Selection.clearSelection()
        label = fx.window.findChild(QtWidgets.QLabel, commands_focus.INDICATOR + "Label")
        check("status bar shows the focus indicator with Exit focus",
              label is not None and "Focus: 3 faces on 2 parts" in label.text()
              and fx.window.findChild(QtWidgets.QPushButton, commands_focus.EXIT_BUTTON) is not None,
              label.text() if label else None)
        check("focus is not an undo step", fx.undo_depth() == depth0, (depth0, fx.undo_depth()))
        check("focus adds no model property", "FoamCADHiddenFaces" not in box.PropertiesList
              or list(box.FoamCADHiddenFaces) == [])

        # ---- exit with a real Esc key
        QtTest.QTest.keyClick(fx.canvas, QtCore.Qt.Key_Escape)
        fx.settle(30)
        check("Esc exits focus", not face_focus.active())
        check("Exit restores Box faces exactly", looks(box) == box_before and edge_index(box) == box_edges,
              looks(box))
        check("Exit restores Cyl exactly", looks(cyl) == cyl_before and edge_index(cyl) == cyl_edges)
        check("pixels equal the pre-focus render",
              pixel(render("exit"), "Box", probe_face) == pixel(before_img, "Box", probe_face))
        check("indicator hidden after exit", label is None or not label.parentWidget().isVisible())

        # ---- exit button
        fx.select(("Box", "Face%d" % b1))
        commands_focus.start_focus()
        btn = fx.window.findChild(QtWidgets.QPushButton, commands_focus.EXIT_BUTTON)
        QtTest.QTest.mouseClick(btn, QtCore.Qt.LeftButton)
        fx.settle(20)
        check("the status bar Exit focus button exits", not face_focus.active() and looks(box) == box_before)

        # ---- Keep-outlines mode: faces go, every edge stays
        other_any = next(n for n in range(1, 7) if n != b1)
        fx.select(("Box", "Face%d" % b1))
        ok, _t = commands_focus.start_focus("wireframe")
        fx.settle(20)
        check("outlines: other faces not drawn, edges all kept",
              ok and not drawn(box, other_any) and edge_index(box) == box_edges, looks(box))
        face_focus.state().exit_focus()
        check("outlines exit restores", looks(box) == box_before)

        # ---- F4: hide other faces of this part only
        fx.select(("Box", "Face%d" % b1))
        ok, _t = commands_focus.start_focus(scope=face_focus.SCOPE_PART)
        fx.settle(20)
        check("F4: other Box faces hidden, the picked one stays",
              drawn(box, b1) and not drawn(box, other_any))
        check("F4: Cyl untouched", looks(cyl) == cyl_before)
        # ---- F5 (API level; V1 wires Shift/Ctrl clicks to these)
        face_focus.add(fx.doc, "Box", "Face%d" % b2)
        check("F5 add: face drawn", drawn(box, b2))
        face_focus.remove(fx.doc, "Box", "Face%d" % b2)
        check("F5 remove: face hidden again", not drawn(box, b2))
        face_focus.state().exit_focus()
        check("F4 exit restores", looks(box) == box_before)

        # ---- Transparent mode ("Focus on faces (ghost others)"). P24 1-I r4, BUG-3169: this block asserted a refusal
        # from before the mode existed (gate G-FT); BUG-1291's SoBrepFaceSet two-pass draw added it (face_focus.MODES,
        # FocusFacesTransparent, focus_transparency_gui_check). Now: every face stays drawn and pickable, the other
        # faces carry the ghost transparency, the picked one keeps its look, Exit puts every look back. An unknown
        # mode is still refused with a reason and leaves the view untouched.
        def transparency(part):
            return [round(float(m.Transparency), 3) for m in part.ViewObject.ShapeAppearance]

        box_look = transparency(box)
        fx.select(("Box", "Face%d" % b1))
        ok, why = commands_focus.start_focus("transparent")
        fx.settle(20)
        ghost = transparency(box)
        check("Transparent mode starts -- %s" % why, ok and face_focus.active(), why)
        check("transparent: every Box face stays drawn and pickable", looks(box) == box_before, looks(box))
        check("transparent: the picked face keeps its look, the others are see-through -- %s" % ghost,
              len(ghost) == len(box_before) and ghost[b1 - 1] == box_look[min(b1 - 1, len(box_look) - 1)]
              and all(t >= face_focus.GHOST_TRANSPARENCY - 1e-3 for n, t in enumerate(ghost, 1) if n != b1), ghost)
        face_focus.state().exit_focus()
        fx.settle(20)
        check("transparent: Exit puts every look back", transparency(box) == box_look and looks(box) == box_before
              and not face_focus.active(), (transparency(box), box_look))
        fx.select(("Box", "Face%d" % b1))
        ok, why = commands_focus.start_focus("no-such-mode")
        check("an unknown focus mode is refused with a reason -- %s" % why, not ok and bool(why), why)
        check("refusal leaves the view untouched", looks(box) == box_before and not face_focus.active())

        # ---- save during focus: the file holds no focus state, the live view keeps it
        fx.select(("Box", "Face%d" % b1))
        commands_focus.start_focus()
        path = str(Path(tempfile.gettempdir()) / "focus_save_check.FCStd")
        fx.doc.saveAs(path)
        fx.settle(20)
        check("still in focus after the save", face_focus.active() and not drawn(box, other_any), looks(box))
        copy = str(Path(tempfile.gettempdir()) / "focus_save_copy.FCStd")
        shutil.copyfile(path, copy)  # opening the saved path would return the live document
        reopened = FoamApp.openDocument(copy)
        fx.settle(30)
        rb = reopened.getObject("Box")
        check("reopened file shows every face", looks(rb) == box_before, looks(rb))
        FoamApp.closeDocument(reopened.Name)
        FoamApp.setActiveDocument(fx.doc.Name)
        face_focus.state().exit_focus()

        # ---- topology change releases the part, with a message
        fx.select(("Box", "Face%d" % b1), ("Cyl", "Face%d" % c1))
        commands_focus.start_focus()
        filleted = fx.Part.makeBox(20, 20, 20)
        box.Shape = filleted.makeFillet(2, [filleted.Edges[0]])
        fx.doc.recompute()
        fx.settle(30)
        check("part with changed topology left focus",
              not face_focus.is_ghosted(fx.doc.Name, "Box", "Face3") and face_focus.active())
        check("the changed part shows every face again", all(n > 0 for n in looks(box)), looks(box))
        check("other parts stay in focus", face_focus.is_ghosted(fx.doc.Name, "Cyl", "Face%d" % (
            1 if c1 != 1 else 2)))
        face_focus.state().exit_focus()

        # ---- F8: Show all clears focus
        box.Shape = fx.Part.makeBox(20, 20, 20)
        fx.doc.recompute()
        fx.settle(20)
        fx.select(("Box", "Face%d" % b1))
        commands_focus.start_focus()
        fx.Gui.runCommand("FoamCAD_ShowAll")
        fx.settle(30)
        check("F8: Show all exits focus", not face_focus.active())
        check("F8: every face drawn again", all(n > 0 for n in looks(box)), looks(box))
    except Exception:
        traceback.print_exc()
        check("focus check completes without exception", False)
    finally:
        try:
            face_focus.state().exit_focus()
        except Exception:  # noqa: BLE001
            pass
        fx.close()
    return counts.finish()


if __name__ in ("__main__", "viewport_focus_gui_check"):
    sys.exit(main())
