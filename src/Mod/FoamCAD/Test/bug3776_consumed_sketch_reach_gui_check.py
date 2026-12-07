# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-3776, the sketch a feature used is reached from the part in the view.

A sketch used by Pull Sketch Region or Pad is hidden by the feature (stock PartDesign, lead ruling 2026-11-30: the
look stays as it is). SolidWorks and SpaceClaim still reach it from the part in the graphics area, so a real
right-click on a face of the result now offers Show sketch and Edit sketch:

1. Pull Sketch Region of a rectangle: the sketch is hidden after the commit, and the commit's note names the view
   route; a real right-click on the result's top face lists Show sketch and Edit sketch; clicking Show sketch shows
   the sketch (one undo step) and it is drawn and pickable in the view; Undo hides it again.
2. Edit sketch from the same menu opens the hidden sketch in edit; leaving the edit leaves it hidden as before.
3. CAD.PAD into a Body: the same rows on the Body's face; Show sketch shows the Pad's profile.

The fixture camera, picks and popups are `viewport_fixture`'s (real QTest input on the 3D canvas). A 500 ms guard
closes and records any modal dialog; one recorded modal fails the run.
"""
from job_wait import wait_idle as _idle  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui

    here = Path(__file__).resolve().parent
    for entry in (str(here), str(here.parent)):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    from viewport_fixture import Counter, Fixture

    FoamGui.activateWorkbench("FoamCADModel")
    from Gui import gestures, statusbar
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    counts = Counter("BUG-3776 CONSUMED SKETCH REACH GUI")
    check = counts.check
    fx = Fixture("b3776")
    QtCore, QtWidgets = fx.QtCore, fx.QtWidgets
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    modals = []

    def close_modal():
        widget = QtWidgets.QApplication.activeModalWidget()
        if widget is None:
            return
        texts = [label.text() for label in widget.findChildren(QtWidgets.QLabel) if label.text()]
        modals.append("%s: %s" % (widget.windowTitle(), " | ".join(texts)[:200]))
        print("[INFO] closed an unexpected modal dialog: %s" % modals[-1], flush=True)
        if isinstance(widget, QtWidgets.QDialog):
            widget.reject()
        else:
            widget.close()

    modal_guard = QtCore.QTimer()
    modal_guard.setInterval(500)
    modal_guard.timeout.connect(close_modal)
    modal_guard.start()

    # FoamCAD's own right-click menu (the CAD navigation style), as viewport_menu_gui_check sets it up
    gestures.install_gestures()
    statusbar.install_statusbar()
    FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").SetBool("ViewportContextActions", True)
    fx.view.setNavigationType("Gui::CADNavigationStyle")
    fx.settle(10)
    doc = fx.doc

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        _idle()
        fx.settle(20)
        return result

    def sketch_rect(name, x0, y0, x1, y1):
        run("CAD.SKETCH.CREATE", name=name, plane="XY")
        run("CAD.SKETCH.RECTANGLE", sketch=name, points=[[mm(x0), mm(y0)], [mm(x1), mm(y1)]])
        return doc.getObject(name)

    def new_solids(before):
        """The new shown parts: a Body's own features (its shown tip) are the Body, not a second part."""
        return [o for o in doc.Objects if o.Name not in before and getattr(o, "Visibility", False)
                and getattr(getattr(o, "Shape", None), "Solids", None)
                and not any(p.TypeId == "PartDesign::Body" for p in o.InList)]

    def top_face_point(obj, z):
        """A Qt point on the visible top face (normal +Z at height *z*) of *obj*, checked by a real pick."""
        fx.axonometric()
        for face in obj.Shape.Faces:
            centre = face.CenterOfMass
            if abs(centre.z - z) > 1e-6:
                continue
            pt = fx.to_qt(centre)
            info = fx.pick_at(pt) or {}
            parent = info.get("ParentObject")
            root = parent.Name if parent is not None else info.get("Object")
            tip = getattr(getattr(obj, "Tip", None), "Name", None)
            if root in (obj.Name, tip) or info.get("Object") in (obj.Name, tip):
                return pt
            print("[INFO] top face centre picks %r" % (root,), flush=True)
        return None

    def menu_at(pt):
        rows = fx.right_click_menu(pt, delay=3000)
        return [r.strip().replace(" (disabled)", "") for r in (rows or [])]

    def sketch_hits(sketch):
        fx.view.viewBottom()
        fx.view.fitAll()
        fx.stable()
        hits = []
        for edge in sketch.Shape.Edges:
            pt = fx.to_qt(edge.valueAt(edge.FirstParameter + 0.37 * (edge.LastParameter - edge.FirstParameter)))
            for dx, dy in ((0, 0), (1, 0), (0, 1), (-1, 0), (0, -1)):
                info = fx.pick_at(QtCore.QPoint(pt.x() + dx, pt.y() + dy)) or {}
                parent = info.get("ParentObject")
                sub = str(info.get("SubName") or "")
                # a sketch inside a Body is picked as Body + "SkPull.Edge1": the sketch is on the sub-name path
                hits.append(sketch.Name if (sketch.Name + ".") in sub or info.get("Object") == sketch.Name
                            else (parent.Name if parent is not None else info.get("Object")))
        return hits

    def sketch_drawn(sketch, cover):
        """The sketch is shown and a pick on one of its edges hits it. Its edges lie on the solid's bottom edges; when
        the solid wins those picks, the solid is hidden for the probe only (the sketch must still be in the pick
        path)."""
        if not sketch.ViewObject.Visibility:
            return False
        hits = sketch_hits(sketch)
        how = "with the solid shown"
        cover = getattr(cover, "Tip", None) or cover  # hiding a Body would hide the sketch in it too
        if sketch.Name not in hits and cover is not None:
            cover.ViewObject.Visibility = False
            fx.settle(20)
            hits = sketch_hits(sketch)
            cover.ViewObject.Visibility = True
            how = "with the solid hidden for the probe"
        fx.axonometric()
        print("[INFO] picks on %s's edges (%s): %s" % (sketch.Name, how, sorted(set(str(h) for h in hits))),
              flush=True)
        return sketch.Name in hits

    try:
        check("canvas found", fx.canvas is not None)

        # ---- 1. Pull Sketch Region
        sk = sketch_rect("SkPull", 80, 0, 110, 20)
        before = {o.Name for o in doc.Objects}
        result = run("DIRECT.PULL.SKETCH_REGION", base=sk.Name, distance=mm(20))
        solids = new_solids(before)
        check("Pull Sketch Region made one shown solid", len(solids) == 1, [o.Name for o in solids])
        check("the sketch is hidden after the Pull (look as it is)", not sk.ViewObject.Visibility)
        notes = " | ".join(str(w) for w in (getattr(result, "warnings", None) or ()))
        check("the commit's note names the view route (Show sketch)", "Show sketch" in notes, notes[:200])
        pulled = solids[0] if solids else None
        pt = top_face_point(pulled, 20.0) if pulled is not None else None
        check("the pulled solid's top face is pickable", pt is not None)
        if pt is not None:
            fx.clear()
            fx.left_click(pt)
            rows = menu_at(pt)
            check("BUG-3776: right-click on the face lists Show sketch and Edit sketch",
                  "Show sketch" in rows and "Edit sketch" in rows, rows)
            undo0 = doc.UndoCount
            _rows, hit = fx.pick_menu_row(lambda: fx.right_click(pt), "Show sketch", delay=3000)
            _idle()
            fx.settle(30)
            check("Show sketch was clicked in the popup", hit)
            check("Show sketch shows the sketch, one undo step",
                  sk.ViewObject.Visibility and doc.UndoCount == undo0 + 1, "undo %d -> %d" % (undo0, doc.UndoCount))
            check("the shown sketch is drawn and pickable in the view", sketch_drawn(sk, pulled))
            doc.undo()
            _idle()
            fx.settle(30)
            check("Undo hides the sketch again", not sk.ViewObject.Visibility)

            # ---- 2. Edit sketch
            pt = top_face_point(pulled, 20.0)
            fx.clear()
            fx.left_click(pt)
            _rows, hit = fx.pick_menu_row(lambda: fx.right_click(pt), "Edit sketch", delay=3000)
            fx.settle(60)
            gui_doc = FoamGui.getDocument(doc.Name)
            in_edit = gui_doc.getInEdit()
            check("BUG-3776: Edit sketch opens the used sketch in edit",
                  hit and in_edit is not None and in_edit.Object.Name == sk.Name,
                  getattr(getattr(in_edit, "Object", None), "Name", None))
            if in_edit is not None:
                gui_doc.resetEdit()
                _idle()
                fx.settle(60)
            check("leaving the edit leaves the sketch hidden as before", not sk.ViewObject.Visibility)

        # ---- 3. Pad into a Body
        pad_sketch = sketch_rect("SkPad", 80, 40, 110, 60)
        before = {o.Name for o in doc.Objects}
        run("CAD.PAD", profile=pad_sketch.Name, length=mm(15), body=True)
        body = next((o for o in doc.Objects if o.Name not in before and o.TypeId == "PartDesign::Body"), None)
        check("Pad made a Body", body is not None)
        check("the Pad's sketch is hidden after the Pad", not pad_sketch.ViewObject.Visibility)
        pt = top_face_point(body, 15.0) if body is not None else None
        check("the Body's top face is pickable", pt is not None)
        if pt is not None:
            fx.clear()
            fx.left_click(pt)
            rows = menu_at(pt)
            check("right-click on the Body's face lists Show sketch and Edit sketch",
                  "Show sketch" in rows and "Edit sketch" in rows, rows)
            _rows, hit = fx.pick_menu_row(lambda: fx.right_click(pt), "Show sketch", delay=3000)
            _idle()
            fx.settle(30)
            check("Show sketch shows the Pad's profile", hit and pad_sketch.ViewObject.Visibility)

        # ---- the plain box has no such rows
        fx.clear()
        box_pt = fx.face_point("Box", 6) if ("Box", 6) in fx.visible_faces() else None
        if box_pt is None and fx.faces_of("Box"):
            box_pt = fx.face_point("Box", fx.faces_of("Box")[0])
        if box_pt is not None:
            fx.left_click(box_pt)
            rows = menu_at(box_pt)
            check("a body built from no sketch has no Show sketch row", rows and "Show sketch" not in rows, rows)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the check ran to the end", False)
    finally:
        _idle()
        modal_guard.stop()
        fx.close()
    check("no modal dialog appeared (%d): %s" % (len(modals), modals[:2]), not modals)
    return counts.finish()


main()
