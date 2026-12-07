# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 Phase 1 live check (wave V task 0.2): the viewport right-click and filter rows.

Run in ``Distribution/gui_evidence.py``. Every input is a real QTest mouse event on the GL
canvas (``Test/viewport_fixture.py``); menus are read from the popup that appears. The rows
follow PLAN-016 §3.1-3.6 and the BUG numbers it fixes:

    3.1  BUG-1230  right-click acts on what is under the cursor
    3.2  BUG-1232  multi-selection keeps the operations the commands support
    3.3  BUG-1233  Body / Component filter promotes a face pick
    3.4            Select > submenu
    3.5  BUG-1231  honest "Hide body" on sub-element selections
    3.6  BUG-1234  honest Delete

Today's build (before wave V) is red on 1230, 1231, 1232 and 1233. A row that cannot run
(for example a face of the link is not visible) is reported as a FAIL, never skipped.
"""

from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

#: Stock navigation styles probed for the right-drag rows (§3.1, task 0.5).
STYLES = ("Gui::InventorNavigationStyle", "Gui::CADNavigationStyle", "Gui::RevitNavigationStyle",
          "Gui::BlenderNavigationStyle", "Gui::MayaGestureNavigationStyle",
          "Gui::OpenCascadeNavigationStyle", "Gui::OpenSCADNavigationStyle",
          "Gui::TinkerCADNavigationStyle", "Gui::TouchpadNavigationStyle",
          "Gui::GestureNavigationStyle")


#: Styles whose plain right-drag pans or orbits (wave V task 0.5, V1/rmb-ownership.md).
RMB_DRAG_STYLES = ("OpenSCAD", "TinkerCAD", "Gui::GestureNavigationStyle")


def _has(rows, text):
    return any(r.replace(" (disabled)", "") == text or r.startswith(text) for r in rows or ())


def _title(rows):
    return (rows or [""])[0]


def _popup_time(fx, pt, limit=3.0):
    """Seconds from a real right-click at *pt* to the context popup being shown (None = none in *limit*).

    A 10 ms timer polls for the popup (the menu's ``exec`` blocks the click), closes it once seen.
    """
    seen = {"at": None}
    timer = fx.QtCore.QTimer()
    timer.setInterval(10)

    def poll():
        pop = fx.app.activePopupWidget()
        if pop is not None and pop.isVisible():
            if seen["at"] is None:
                seen["at"] = time.perf_counter()
            timer.stop()
            pop.close()
        elif time.perf_counter() - started > limit:
            timer.stop()

    timer.timeout.connect(poll)
    started = time.perf_counter()
    timer.start()
    fx.right_click(pt)
    while seen["at"] is None and timer.isActive():
        fx.wait(20)
    timer.stop()
    fx.settle()
    return None if seen["at"] is None else seen["at"] - started


def section_31(fx, c):
    """Right-click picks what is under the cursor."""
    print("-- 3.1 right-click target", flush=True)
    f = fx.faces_of("Box")
    b2, b3 = fx.face_point("Box", f[0]), fx.face_point("Box", f[1])
    c1 = fx.face_point("Cyl", fx.faces_of("Cyl")[0])

    fx.clear()
    rows = fx.right_click_menu(b2)
    c.check("3.1a RMB on an unselected face selects it", fx.selection() == ["Box[Face%d]" % f[0]],
            fx.selection())
    c.check("3.1a the menu is the face menu for Box", "Face" in _title(rows) and "Box" in _title(rows), rows)
    took = _popup_time(fx, b2)
    c.check("3.1a ... the context popup appears within 0.7 s of the right-click (BUG-2178) (%s)"
            % ("%.2f s" % took if took is not None else "no popup in 3 s"),
            took is not None and took <= 0.7, took)

    fx.select("Box.Face%d" % f[0])
    rows = fx.right_click_menu(b3)
    c.check("3.1b RMB on face B while A is selected replaces A with B",
            fx.selection() == ["Box[Face%d]" % f[1]], fx.selection())

    fx.select("Box.Face%d" % f[0])
    rows = fx.right_click_menu(b2)
    c.check("3.1c RMB on the already selected face keeps it", fx.selection() == ["Box[Face%d]" % f[0]],
            fx.selection())

    fx.select("Box", "Cyl")
    rows = fx.right_click_menu(c1)
    c.check("3.1d RMB on a face of one of 2 selected bodies keeps both bodies",
            sorted(fx.selection()) == ["Box[WHOLE]", "Cyl[WHOLE]"], fx.selection())

    fx.select("Box.Face%d" % f[0])
    rows = fx.right_click_menu(fx.blank_point())
    c.check("3.1e RMB on empty space keeps the selection", fx.selection() == ["Box[Face%d]" % f[0]],
            fx.selection())

    fx.set_filter("Edge")  # refuses a face hit
    fx.select("Box.Face%d" % f[0])
    before = fx.selection()
    rows = fx.right_click_menu(c1)
    c.check("3.1f filter rejecting the hit keeps the selection (Q9)", fx.selection() == before, fx.selection())
    c.check("3.1f ... and the prompt says the filter rejected it", "rejected" in fx.prompt().lower(),
            fx.prompt())
    fx.set_filter("Smart")

    lnk = fx.faces_of("Lnk")
    if lnk:
        fx.clear()
        rows = fx.right_click_menu(fx.face_point("Lnk", lnk[0]))
        sel = fx.selection_items()
        c.check("3.1g RMB on a link face selects that face by its full path",
                len(sel) == 1 and sel[0][0] == "Comp" and sel[0][1].endswith("Face%d" % lnk[0]), sel)
    else:
        c.check("3.1g a link face is visible in the fixture", False, "no visible face on Lnk")

    fx.clear()


def section_31_drag(fx, c):
    """A right-drag that navigates opens no menu, in every stock navigation style (§3.1, task 0.5)."""
    print("-- 3.1h right-drag per navigation style", flush=True)
    f = fx.faces_of("Box")
    view = fx.view
    pref = fx.FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
    original = pref.GetString("NavigationStyle", "")
    try:
        styles = tuple(view.listNavigationTypes())
    except Exception:  # noqa: BLE001
        styles = STYLES
    print("INFO 3.1h navigation styles: %s (current %r)" % (styles, original), flush=True)
    c.check("3.1h at least 5 navigation styles are probed", len(styles) >= 5, styles)
    fx.select("Box.Face%d" % f[0])
    start = fx.QtCore.QPoint(fx.blank_point().x() + 100, fx.blank_point().y() + 100)
    try:
        for style in styles:
            try:
                view.setNavigationType(style)
            except Exception as exc:  # noqa: BLE001
                c.check("3.1h style %s is selectable" % style, False, exc)
                continue
            fx.settle()
            before = (tuple(round(v, 4) for v in view.viewPosition().Base),
                      tuple(round(v, 4) for v in view.viewPosition().Rotation.Q))
            shown = {"menu": False}

            def watch():
                if fx.app.activePopupWidget() is not None:
                    shown["menu"] = True
                    fx.app.activePopupWidget().close()

            fx.QtCore.QTimer.singleShot(600, watch)
            fx.right_drag(start, fx.QtCore.QPoint(start.x() + 80, start.y() + 60))
            fx.wait(700)
            after = (tuple(round(v, 4) for v in view.viewPosition().Base),
                     tuple(round(v, 4) for v in view.viewPosition().Rotation.Q))
            moved = after != before
            print("INFO 3.1h %s: right-drag moved camera=%s menu=%s" % (style, moved, shown["menu"]), flush=True)
            if any(k in style for k in RMB_DRAG_STYLES):  # V1 rmb-ownership.md: stock RMB drag navigates
                c.check("3.1h %s: the right-drag still navigates (not swallowed)" % style, moved)
            c.check("3.1h %s: a right-drag that navigates opens no menu" % style,
                    not (moved and shown["menu"]), "moved=%s menu=%s" % (moved, shown["menu"]))
            c.check("3.1h %s: a right-drag leaves the selection alone" % style,
                    fx.selection() == ["Box[Face%d]" % f[0]], fx.selection())
            view.viewAxonometric()
            fx.settle()
    finally:
        if original:
            try:
                view.setNavigationType(original)
            except Exception:  # noqa: BLE001
                pass
        fx.clear()


def section_32(fx, c):
    """Multi-selection keeps the operations the commands support."""
    print("-- 3.2 multi-selection rows", flush=True)
    f = fx.faces_of("Box")
    p = fx.face_point("Box", f[0])

    fx.select("Box.Face%d" % f[0], "Box.Face%d" % f[1])
    rows = fx.right_click_menu(p)
    c.check("3.2a 2 faces of one body: Pull, Offset, Fill, Appearance, Measure offered",
            all(_has(rows, t) for t in ("Pull", "Offset", "Fill", "Appearance", "Measure")), rows)
    c.check("3.2a ... the title names the count", "2 faces" in _title(rows), _title(rows))
    c.check("3.2a ... the selection is kept", len(fx.selection_items()) == 2, fx.selection())

    fx.select("Box.Edge1", "Box.Edge2")
    rows = fx.right_click_menu(fx.blank_point())
    c.check("3.2b 2 edges of one body: Round, Chamfer, Measure offered",
            all(_has(rows, t) for t in ("Round", "Chamfer", "Measure")), rows)

    fx.select("Box.Face%d" % f[0], "Cyl.Face1")
    rows = fx.right_click_menu(fx.blank_point())
    # Offset and Fill commit one CAD.BATCH over both bodies (PLAN-016 §4.2.1, V5); Pull stays one body.
    c.check("3.2c faces on 2 bodies: Offset and Fill offered, no Pull row",
            _has(rows, "Offset") and _has(rows, "Fill") and not _has(rows, "Pull"), rows)
    c.check("3.2c ... Measure and Appearance remain", _has(rows, "Measure") and _has(rows, "Appearance"), rows)

    fx.select("Box", "Cyl")
    rows = fx.right_click_menu(fx.blank_point())
    c.check("3.2d exactly 2 bodies: Combine offered", _has(rows, "Combine"), rows)

    fx.select("Box.Face%d" % f[0], "Box.Edge1")
    rows = fx.right_click_menu(fx.blank_point())
    c.check("3.2e mixed face + edge: no Pull / Round row",
            not any(_has(rows, t) for t in ("Pull", "Round", "Chamfer")), rows)
    fx.clear()


def section_33(fx, c):
    """Body / Component filter promotes."""
    print("-- 3.3 filter promotion", flush=True)
    f = fx.faces_of("Box")
    p = fx.face_point("Box", f[0])
    fx.set_filter("Body")
    fx.clear()
    fx.left_click(p)
    c.check("3.3a Body filter + face click selects the whole body", fx.selection() == ["Box[WHOLE]"],
            fx.selection())
    c.check("3.3a ... the prompt says 'Body filter: selected Box'", "Body filter: selected Box" in fx.prompt(),
            fx.prompt())

    fx.set_filter("Component")
    fx.clear()
    lnk = fx.faces_of("Lnk")
    if lnk:
        fx.left_click(fx.face_point("Lnk", lnk[0]))
        items = fx.selection_items()
        c.check("3.3b Component filter + click on a link face selects the component",
                len(items) == 1 and not items[0][1].rpartition(".")[2].startswith("Face"), items)
    else:
        c.check("3.3b a link face is visible in the fixture", False, "no visible face on Lnk")
    inner = fx.faces_of("Inner")
    if inner:
        fx.clear()
        fx.left_click(fx.face_point("Inner", inner[0]))
        c.check("3.3g Component filter + face of a body owned by a component selects the component",
                fx.selection() == ["Comp[WHOLE]"], fx.selection())
        c.check("3.3g ... the prompt names it", "Component filter: selected Comp" in fx.prompt(), fx.prompt())
        from Gui import statusbar as _sb  # BUG-2178: an elided display keeps the full text in the tooltip
        c.check("3.3g ... and its tooltip holds the full text",
                "Component filter: selected Comp" in _sb._BODY[0]._foamcad_prompt.toolTip(),
                _sb._BODY[0]._foamcad_prompt.toolTip())
    else:
        c.check("3.3g a face of Inner is visible in the fixture", False)
    fx.clear()
    fx.left_click(p)
    c.check("3.3c Component filter + face of a plain body still rejects", fx.selection() == [], fx.selection())

    for mode in ("Face", "Edge", "Vertex"):
        fx.set_filter(mode)
        fx.clear()
        fx.left_click(p)
        sel = fx.selection()
        if mode == "Face":
            ok = sel == ["Box[Face%d]" % f[0]]
        else:
            ok = sel == []
        c.check("3.3d %s filter + face click %s" % (mode, "selects the face" if mode == "Face" else "rejects it"),
                ok, sel)
    if lnk:  # regression: a Face filter must still accept a pick through a link
        fx.set_filter("Face")
        fx.clear()
        fx.left_click(fx.face_point("Lnk", lnk[0]))
        items = fx.selection_items()
        c.check("3.3f Face filter + click on a link face selects that face",
                len(items) == 1 and items[0][1].endswith("Face%d" % lnk[0]), items)
    fx.set_filter("Smart")
    fx.clear()
    fx.left_click(p)
    c.check("3.3e Smart filter + face click selects the face", fx.selection() == ["Box[Face%d]" % f[0]],
            fx.selection())
    fx.clear()


def section_34(fx, c):
    """Select > submenu is selection only."""
    print("-- 3.4 Select submenu", flush=True)
    f = fx.faces_of("Box")
    p = fx.face_point("Box", f[0])
    fx.select("Box.Face%d" % f[0])
    undo = fx.undo_depth()
    rows, hit = fx.pick_menu_row(lambda: fx.right_click(p), "Body")
    c.check("3.4a the face menu has a Select submenu", any(r.strip().startswith("Select") for r in rows or ()),
            rows)
    c.check("3.4b Select > Body picks the whole body", hit and fx.selection() == ["Box[WHOLE]"],
            (hit, fx.selection()))
    c.check("3.4c ... without an undo step", fx.undo_depth() == undo, (undo, fx.undo_depth()))
    fx.clear()


def section_35(fx, c):
    """Honest Hide on sub-element selections."""
    print("-- 3.5 Hide body", flush=True)
    f = fx.faces_of("Box")
    fx.select("Box.Face%d" % f[0], "Box.Face%d" % f[1])
    rows = fx.right_click_menu(fx.face_point("Box", f[0]))
    c.check("3.5a 2 faces selected: rows read 'Hide body' and 'Isolate body'",
            _has(rows, "Hide body") and _has(rows, "Isolate body"), rows)
    c.check("3.5a ... there is no bare 'Hide' row", not any(r.replace(" (disabled)", "") == "Hide" for r in rows or ()),
            rows)
    rows, hit = fx.pick_menu_row(lambda: fx.right_click(fx.face_point("Box", f[0])), "Hide body")
    c.check("3.5b Hide body hides the whole body", hit and not fx.box.ViewObject.Visibility,
            (hit, fx.box.ViewObject.Visibility))
    fx.Gui.runCommand("FoamCAD_ShowAll")
    fx.settle(30)
    c.check("3.5c Show all brings it back", bool(fx.box.ViewObject.Visibility))
    fx.clear()


def section_36(fx, c):
    """Honest Delete."""
    print("-- 3.6 Delete", flush=True)
    f = fx.faces_of("Box")
    for kind, sel in (("edge", "Box.Edge1"), ("vertex", "Box.Vertex1")):
        fx.select(sel)
        rows = fx.right_click_menu(fx.blank_point())
        c.check("3.6a Delete is absent for a %s" % kind, not _has(rows, "Delete"), rows)

    fx.select("Box.Face%d" % f[0], "Box.Face%d" % f[1])
    rows = fx.right_click_menu(fx.face_point("Box", f[0]))
    c.check("3.6b 2 faces: the row reads 'Delete face (heal)'", _has(rows, "Delete face (heal)"), rows)

    # one undo step: heal the through-hole of the Plate, selected by API, menu opened over empty space
    hole = [i + 1 for i, face in enumerate(fx.plate.Shape.Faces) if face.Surface.__class__.__name__ == "Cylinder"]
    if hole:
        fx.select(("Plate", "Face%d" % hole[0]))
        undo = fx.undo_depth()
        rows, hit = fx.pick_menu_row(lambda: fx.right_click(fx.blank_point()), "Delete face (heal)")
        c.check("3.6c Delete face (heal) runs from the menu", hit, rows)
        # PLAN-019 P3: the Fill commits from a job; wait for the commit, then make sure no second step follows.
        # The time is from the menu row firing (pick_menu_row returned) to the undo step.
        started = time.perf_counter()
        for _ in range(500):
            if fx.undo_depth() != undo:
                break
            fx.wait(20)
        took = time.perf_counter() - started
        fx.wait(500)
        c.check("3.6c ... and commits exactly one undo step", fx.undo_depth() == undo + 1,
                (undo, fx.undo_depth(), "%.2f s after the menu row" % took))
        c.check("3.6c ... the undo step lands within 1.0 s of the menu row (%.2f s)" % took,
                fx.undo_depth() == undo + 1 and took <= 1.0, took)
        fx.doc.undo()
        fx.settle(20)
    else:
        c.check("3.6c the Plate fixture has a cylindrical hole face", False)
    fx.clear()


def main():
    c = None
    fx = None
    try:
        from viewport_fixture import Counter, Fixture

        c = Counter("VIEWPORT CONTEXT GUI")
        fx = Fixture("vp_context")
        c.check("canvas found", fx.canvas is not None)
        c.check("fixture: Box, Cyl, Plate, Inner and the link Lnk have visible faces",
                all(fx.faces_of(n) for n in ("Box", "Cyl", "Plate", "Lnk", "Inner")),
                {n: fx.faces_of(n) for n in ("Box", "Cyl", "Plate", "Lnk", "Inner")})
        for section in (section_31, section_32, section_33, section_34, section_35, section_36, section_31_drag):
            try:
                section(fx, c)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                c.check("%s completes without exception" % section.__name__, False)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        if c is not None:
            c.check("fixture builds", False)
    finally:
        if fx is not None:
            try:
                fx.set_filter("Smart")
            except Exception:  # noqa: BLE001
                pass
            fx.close()
    return c.finish() if c is not None else 1


if __name__ in ("__main__", "viewport_context_gui_check"):
    sys.exit(main())
