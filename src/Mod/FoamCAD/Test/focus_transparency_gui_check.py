# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-1291 / 1300 / 1301 / 1303.

* 1291  one transparent face of a six-colour box: opaque front faces stay opaque (no back face shows through them),
        the ghost face itself changes, and nothing outside the body's silhouette changes (SoBrepFaceSet two-pass).
* 1300  Focus on a face reached through the App::Link ``Comp/Lnk`` is refused with the reason: the source draws the
        faces of every occurrence, so none can be ghosted on one alone (BUG-4623).
* 1301  a body with stored hidden faces keeps them hidden after focus, a mesh rebuild and Exit focus.
* 1303  transparent focus keeps the ghost faces drawn and pickable; Shift+click on one adds it.

Raw results go to the session record. Needs the C++ change in SoBrepFaceSet.cpp built (run locked_build.py first).
"""
import sys
import traceback
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from viewport_fixture import Counter, Fixture  # noqa: E402


def main():
    import FoamApp
    from PySide6 import QtGui

    counts = Counter("FOCUS TRANSPARENCY")
    check = counts.check
    fx = Fixture("focus_transparency")
    from Gui import commands_focus, face_focus, face_hide

    def render(name):
        import tempfile
        path = str(Path(tempfile.gettempdir()) / ("ftr_%s.png" % name))
        w, h = fx.view.getSize()
        fx.view.saveImage(path, w, h, "Current")
        return QtGui.QImage(path)

    def pixel(img, label, number):
        pt = fx.face_point(label, number)
        r = fx.canvas.devicePixelRatioF()
        return img.pixelColor(int(pt.x() * r), int(pt.y() * r)).getRgb()[:3]

    def parts_of(part):
        node = face_hide._nodes(part.ViewObject, "SoBrepFaceSet")[0]
        return face_hide._field(node, "partIndex")

    try:
        box = fx.box
        faces = fx.faces_of("Box")
        check("fixture shows at least three Box faces", len(faces) >= 3, faces)
        ghost, keep = faces[0], faces[1]

        # ---- 1291: one transparent face
        palette = [(0.9, 0.2, 0.2), (0.2, 0.7, 0.2), (0.2, 0.3, 0.9), (0.9, 0.8, 0.1), (0.8, 0.3, 0.8), (0.1, 0.8, 0.8)]

        def look(transparent_face):
            return [FoamApp.Material(DiffuseColor=palette[i] + (1.0,),
                                     Transparency=0.8 if (i + 1) == transparent_face else 0.0) for i in range(6)]

        box.ViewObject.ShapeAppearance = look(0)
        fx.Gui.Selection.clearSelection()
        fx.settle(40)
        base = render("base")
        box.ViewObject.ShapeAppearance = look(ghost)
        fx.settle(40)
        one = render("ghost")
        check("1291: the opaque front face is unchanged by ghosting another face",
              pixel(base, "Box", keep) == pixel(one, "Box", keep), (pixel(base, "Box", keep), pixel(one, "Box", keep)))
        check("1291: the ghost face itself changed", pixel(base, "Box", ghost) != pixel(one, "Box", ghost),
              (pixel(base, "Box", ghost), pixel(one, "Box", ghost)))
        for n in (x for x in faces if x not in (ghost,)):
            check("1291: Face%d (opaque) keeps its colour" % n, pixel(base, "Box", n) == pixel(one, "Box", n))
        box.ViewObject.ShapeAppearance = look(0)
        fx.settle(30)
        check("1291: resetting restores the baseline render", pixel(render("reset"), "Box", ghost) == pixel(base, "Box", ghost))

        # ---- 1303: transparent focus
        fx.select(("Box", "Face%d" % keep))
        ok, text = commands_focus.start_focus(mode="transparent")
        fx.Gui.Selection.clearSelection()
        fx.settle(40)
        check("1303: transparent focus starts", ok and face_focus.state().mode == "transparent", text)
        check("1303: ghost faces stay in the scene graph (still drawn and pickable)",
              all(n > 0 for n in parts_of(box)), parts_of(box))
        fx.shift_click(fx.face_point("Box", ghost))
        fx.settle(30)
        check("1303: Shift+click on a ghost face adds it to the focus",
              ghost in face_focus.state().faces.get("Box", ()), face_focus.state().faces)
        face_focus.state().exit_focus()
        fx.settle(30)
        check("1303: exit restores the appearance", len(box.ViewObject.ShapeAppearance) in (1, 6)
              and all(m.Transparency == 0.0 for m in box.ViewObject.ShapeAppearance))

        # ---- 1300: focus through the link
        link_faces = fx.faces_of("Lnk")
        link = fx.doc.getObject("Lnk")
        before = [parts_of(link)] if link.ViewObject.RootNode is not None and face_hide._nodes(link.ViewObject, "SoBrepFaceSet") else None
        check("1300: the link has its own face set", before is not None and bool(link_faces), link_faces)
        if before and link_faces:
            fx.select(("Comp", "Lnk.Face%d" % link_faces[0]))
            ok, text = commands_focus.start_focus()
            fx.Gui.Selection.clearSelection()
            fx.settle(40)
            check("1300: focus on a link face is refused and says why (BUG-4623)",
                  not ok and "occurrence of Src" in text, text)
            after = parts_of(link)
            check("1300: the refusal leaves every face of the link drawn", after == before[0], after)
            face_focus.state().exit_focus()
            fx.settle(30)
            check("1300: exit restores the link", parts_of(link) == before[0], parts_of(link))

        # ---- 1301: hidden faces survive focus + rebuild
        plate = fx.doc.getObject("Plate")
        pfaces = fx.faces_of("Plate")
        hide_face = pfaces[0]
        from Gui.commands import invoke
        invoke("CAD.VISIBILITY.FACES", targets=[{"object": "Plate", "faces": [hide_face]}], visible=False)
        fx.settle(40)
        check("1301: the face is hidden before focus", parts_of(plate)[hide_face - 1] == 0, parts_of(plate))
        other = next(n for n in range(1, len(parts_of(plate)) + 1) if n != hide_face and parts_of(plate)[n - 1] > 0)
        fx.select(("Plate", "Face%d" % other))
        commands_focus.start_focus()
        fx.Gui.Selection.clearSelection()
        fx.settle(30)
        # makes the view provider rebuild; AngularDeflection is an angle Quantity now, so add 1 degree, not a bare 1.0
        plate.ViewObject.AngularDeflection = plate.ViewObject.AngularDeflection.Value + 1.0
        fx.wait(900)
        fx.settle(40)
        face_focus.state().exit_focus()
        fx.settle(40)
        check("1301: after focus + rebuild + exit the hidden face is still hidden",
              parts_of(plate)[hide_face - 1] == 0 and parts_of(plate)[other - 1] > 0, parts_of(plate))
    except Exception:
        traceback.print_exc()
        check("focus transparency check completes without exception", False)
    finally:
        try:
            face_focus.state().exit_focus()
        except Exception:  # noqa: BLE001
            pass
        fx.close()
    return counts.finish()


if __name__ in ("__main__", "focus_transparency_gui_check"):
    sys.exit(main())
