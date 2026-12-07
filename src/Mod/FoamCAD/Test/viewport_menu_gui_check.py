# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-016 wave V, V2 -- the menu content, through the real popup.

What it proves, with real QTest mouse input on the popup it opens:

* the rows (and their honest labels) of the viewport menu for each selection kind,
  read from the popup that actually appears, not from the model;
* clicking "Hide body", "Select > Body" and "Show all" with the mouse does what the label says;
* "Delete" is absent for edges/vertices and "Delete face (heal)" is present for faces.

Two ways to open the menu, recorded in the output:

* ``real``: a right-click on the canvas at a blank point (the menu is for the current selection)
  once ``gestures.show_viewport_context_menu`` renders ``viewport_menu`` (V1's wiring);
* ``direct``: the same ``viewport_menu`` rows rendered into a QMenu popped at the canvas
  centre (used while V1's wiring is not in the tree).
"""
import json
import os
import tempfile
import sys
import time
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

    FoamGui.activateWorkbench("FoamCADModel")  # InitGui installs the hidden-face mirror, like a first launch
    from Gui import gestures, viewport_menu
    from Gui.viewport_menu import Pick

    out = Path(os.environ.get("FOAMCAD_V2_OUT") or os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-viewport_menu_gui_check"))
    counts = Counter("V2 VIEWPORT MENU")
    check = counts.check
    fx = Fixture("v2_menu")
    QtCore = fx.QtCore
    record = {}

    # FoamCAD owns the right button in the CAD style (V1's rmb-ownership.md); the Gesture style
    # keeps the stock menu, which would make every row below read the stock popup.
    from Gui import statusbar
    gestures.install_gestures()
    statusbar.install_statusbar()  # the selection observer (filter, Body promotion) lives here
    view_pref = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
    previous_style = view_pref.GetString("NavigationStyle", "")
    FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").SetBool("ViewportContextActions", True)
    fx.view.setNavigationType("Gui::CADNavigationStyle")
    fx.settle(10)
    wired = "viewport_menu" in Path(gestures.__file__).read_text(encoding="utf-8")
    mode = "real" if wired else "direct"
    print("menu path: " + mode, flush=True)
    record["path"] = mode
    app = fx.app

    def direct_popup():
        """Render the model for the live selection and show it as a popup (non-blocking)."""
        picks = viewport_menu.picks_from_entries(FoamGui.Selection.getSelectionEx())
        scope = viewport_menu.scope_of(picks)
        state = viewport_menu.runtime_state(picks)
        menu = fx.QtWidgets.QMenu(fx.window)
        viewport_menu.populate_menu(menu, viewport_menu.menu_model(picks, scope, state))
        center = fx.canvas.mapToGlobal(fx.canvas.rect().center())
        menu.popup(center)
        fx._direct_menu = menu

    def open_menu():
        if mode == "real":
            fx.right_click(fx.blank_point())
        else:
            direct_popup()

    def popup_rows(delay=700):
        seen = {}

        def read(pop):
            seen["rows"] = fx.menu_rows(pop)
            pop.close()

        for _attempt in range(3):  # a slow machine can miss the popup window once
            # BUG-3180: polled (`_when_popup`), so a popup closed again by another application's activation, or
            # shown late, is still read
            fx._when_popup(read, max(delay, 3000), open_menu)
            fx.settle()
            if seen.get("rows"):
                break
        return seen.get("rows")

    def click_path(path, delay=700):
        """Open the menu and click, with the real mouse, the action at *path* (labels; submenus open on hover).

        P24 1-I r4 (BUG-3180): the popup is found by the fixture's 10 ms poll (`_when_popup`, BUG-2178), not one read
        at *delay*: a popup another application's activation closed again before then, or one a loaded machine
        showed late, read as "no popup". A menu that never showed (or closed before a submenu opened) is opened again,
        at least 3 times and for up to 60 s; a row once clicked is never clicked twice."""
        done = {}

        def act(pop):
            done.clear()
            for depth, label in enumerate(path):
                target = None
                for action in pop.actions():
                    if action.text().replace("&", "") == label:
                        target = action
                        break
                if target is None:
                    done["error"] = "no row " + label
                    pop.close()
                    return
                rect = pop.actionGeometry(target)
                if depth < len(path) - 1:
                    fx.QtTest.QTest.mouseMove(pop, rect.center())
                    sub = target.menu()
                    for _tick in range(35):  # the submenu opens on hover after Qt's delay: up to 700 ms
                        fx.QtTest.QTest.qWait(20)
                        if sub is None or sub.isVisible() or not pop.isVisible():
                            break
                    if sub is not None and not sub.isVisible() and pop.isVisible():
                        pop.setActiveAction(target)  # hover did not open it: ask the menu to
                        fx.QtTest.QTest.keyClick(pop, QtCore.Qt.Key_Right)
                        fx.QtTest.QTest.qWait(500)
                    if sub is None or not sub.isVisible():
                        # P24 1-I r4 r2: say why, so a retry can be told from a menu fault
                        done["error"] = "submenu did not open %s (menu shown: %s, has submenu: %s, enabled: %s)" % (
                            label, pop.isVisible(), sub is not None, target.isEnabled())
                        if app.activePopupWidget() is not None:
                            app.activePopupWidget().close()
                        return
                    pop = sub
                else:
                    fx.QtTest.QTest.mouseClick(pop, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, rect.center())
                    done["clicked"] = label

        tries = []
        start = time.monotonic()
        # a menu other windows keep closing (menu shown: False) is opened again for up to 60 s, at least 3 times
        while len(tries) < 3 or time.monotonic() - start < 60.0:
            done.clear()
            done["error"] = "no popup"
            fx._when_popup(act, max(delay, 3000), open_menu)
            fx.wait(900)
            tries.append(done.get("clicked") or done.get("error"))
            if "clicked" in done or str(done.get("error", "")).startswith("no row"):
                break
            while app.activePopupWidget() is not None:  # a half-open menu left by a lost submenu
                app.activePopupWidget().close()
            fx.wait(400)
        if len(tries) > 1:
            done["tries"] = tries
        return done

    def rows_have(rows, *labels):
        text = [r.strip().replace(" (disabled)", "") for r in (rows or [])]
        return all(label in text for label in labels)

    def top_lack(rows, *labels):
        """Absent as a top-level row (submenu entries are indented in the read-out)."""
        return not any(r in labels for r in (rows or []) if not r.startswith(" "))

    def rows_lack(rows, *labels):
        text = [r.strip().replace(" (disabled)", "") for r in (rows or [])]
        return not any(label in text for label in labels)

    try:
        check("canvas found", fx.canvas is not None)

        # ---- rows per selection kind, read from the popup ----
        fx.clear()
        rows = popup_rows()
        record["empty"] = rows
        check("empty space: Select All, Select visible, Invert selection, Display style, View, Find command",
              rows_have(rows, "Select All", "Select visible", "Invert selection", "Display style", "View",
                        "Find command…"), rows)
        check("empty space: no heading and no operation rows", rows_lack(rows, "Pull", "Move", "Hide body"), rows)

        fx.select("Box.Face1")
        rows = popup_rows()
        record["face"] = rows
        check("face: heading names the face and the body", rows_have(rows, "Face: Box"), rows)
        check("face: Pull, Offset, Fill, Look at, Select submenu",
              rows_have(rows, "Pull", "Offset", "Fill", "Select", "Look at", "Plane from face"), rows)
        check("face: Hide/Isolate/Show say body", rows_have(rows, "Hide body", "Isolate body", "Show body"), rows)
        check("face: plain 'Hide' is not offered under a Face heading", rows_lack(rows, "Hide", "Isolate"), rows)
        check("face: Delete reads 'Delete face (heal)'", rows_have(rows, "Delete face (heal)") and rows_lack(rows, "Delete"), rows)

        fx.select("Box.Face1", "Box.Face2")
        rows = popup_rows()
        record["two_faces_one_body"] = rows
        check("2 faces of one body: heading '2 faces — Box'", rows_have(rows, "2 faces — Box"), rows)
        check("2 faces of one body: Pull, Offset, Fill, Measure", rows_have(rows, "Pull", "Offset", "Fill", "Measure"), rows)
        check("2 faces of one body: no Move/Tangent (single-pick tools)", top_lack(rows, "Move", "Tangent"), rows)

        fx.select("Box.Face1", "Cyl.Face1")
        rows = popup_rows()
        record["faces_two_bodies"] = rows
        check("faces on 2 bodies: heading, Offset/Fill/Measure (V5 built them), no Pull and no Delete",
              rows_have(rows, "Faces on 2 bodies", "Offset", "Fill", "Measure")
              and rows_lack(rows, "Pull", "Delete", "Delete face (heal)"), rows)

        fx.select("Box.Edge1", "Cyl.Edge1")
        rows = popup_rows()
        record["edges_two_bodies"] = rows
        check("edges on 2 bodies: Round, Chamfer, Measure", rows_have(rows, "Edges on 2 bodies", "Round", "Chamfer", "Measure"), rows)

        fx.select("Box", "Cyl", "Plate")
        rows = popup_rows()
        record["three_bodies"] = rows
        check("3 bodies: Combine and Subtract, no Intersect", rows_have(rows, "3 bodies", "Combine", "Subtract")
              and rows_lack(rows, "Intersect"), rows)

        fx.select("Box.Edge1")
        rows = popup_rows()
        record["edge"] = rows
        check("edge: Round, Chamfer, no Delete", rows_have(rows, "Round", "Chamfer") and rows_lack(rows, "Delete", "Delete face (heal)"), rows)

        fx.select("Box.Edge1", "Box.Edge2")
        rows = popup_rows()
        record["two_edges"] = rows
        check("2 edges of one body: Round, Chamfer, Measure", rows_have(rows, "2 edges — Box", "Round", "Chamfer", "Measure"), rows)

        fx.select("Box.Vertex1")
        rows = popup_rows()
        record["vertex"] = rows
        check("vertex: Measure, no Delete", rows_have(rows, "Measure") and rows_lack(rows, "Delete", "Delete face (heal)"), rows)

        fx.select("Box")
        rows = popup_rows()
        record["body"] = rows
        check("body: Move, Subtract, Split, Copy, Rename, Make Component, Suppress, Go to tree",
              rows_have(rows, "Move", "Subtract", "Split", "Copy", "Rename…", "Make Component", "Suppress", "Go to tree"), rows)
        check("body: plain Hide/Isolate and Delete", rows_have(rows, "Hide", "Isolate", "Delete") and rows_lack(rows, "Hide body"), rows)

        fx.select("Box", "Cyl")
        rows = popup_rows()
        check("2 bodies: Combine and Copy, no single-body rows", rows_have(rows, "Combine", "Copy")
              and rows_lack(rows, "Rename…", "Make Component", "Suppress"), rows)

        fx.select("Box.Face1", "Box.Edge1")
        rows = popup_rows()
        record["mixed"] = rows
        check("mixed face+edge: Measure only, no Delete", rows_have(rows, "Measure") and rows_lack(rows, "Delete", "Round", "Pull"), rows)

        # ---- clicks with the real mouse on the popup ----
        fx.select("Box.Face1", "Box.Face2")
        undo = fx.undo_depth()
        result = click_path(["Select", "Body"])
        check("clicking Select > Body selects the whole body", fx.selection() == ["Box[WHOLE]"], (result, fx.selection()))
        check("Select > Body adds no undo step", fx.undo_depth() == undo, (undo, fx.undo_depth()))

        fx.select("Box.Face1", "Box.Face2")
        fx.box.Visibility = True
        result = click_path(["Hide body"])
        check("clicking 'Hide body' with 2 faces selected hides the body", fx.box.Visibility is False, result)
        fx.clear()
        result = click_path(["Show all"])
        check("clicking Show all brings it back", fx.box.Visibility is True, result)

        fx.select("Cyl.Face1")
        result = click_path(["Select", "Coplanar"])
        check("Select > Coplanar ran as a selection (cylinder face stays selected)", "Cyl" in " ".join(fx.selection()), (result, fx.selection()))

        # face focus rows (V7's face_focus), through the real popup
        from Gui import face_focus
        fx.select("Box.Face1", "Cyl.Face1")
        rows = popup_rows()
        check("faces on 2 parts: 'Focus on faces' offered, 'Hide other faces of this part' not",
              rows_have(rows, "Focus on faces") and rows_lack(rows, "Hide other faces of this part"), rows)
        result = click_path(["Focus and hide faces", "Focus on faces"])  # BUG-2879: one submenu
        check("clicking 'Focus on faces' starts focus", face_focus.active(), result)
        rows = popup_rows()
        check("while focused the menu offers 'Exit focus'", rows_have(rows, "Exit focus"), rows)
        result = click_path(["Exit focus"])
        check("clicking 'Exit focus' ends it", not face_focus.active(), result)

        # Hide faces / Show hidden faces (V6's CAD.VISIBILITY.FACES), through the real popup and the real pick
        from foamcad.cad.face_visibility import hidden_faces
        box_faces = fx.faces_of("Box")
        target = box_faces[0] if box_faces else 1
        point = fx.face_point("Box", target)

        def hit_face(pt):
            info = fx.pick_at(pt) or {}
            return str(info.get("Object", "")) == "Box" and str(info.get("Component", "")) == "Face%d" % target

        check("before hiding, the face is pickable", hit_face(point), fx.pick_at(point))
        fx.select("Box.Face%d" % target)
        rows = popup_rows()
        check("face menu offers 'Hide faces' and not 'Show hidden faces'",
              rows_have(rows, "Hide faces") and rows_lack(rows, "Show hidden faces"), rows)
        undo = fx.undo_depth()
        result = click_path(["Focus and hide faces", "Hide faces"])  # BUG-2879: one submenu
        check("clicking 'Hide faces' hides the face", hidden_faces(fx.box) == [target], (result, hidden_faces(fx.box)))
        fx.settle(10)
        check("the hidden face is no longer under the pointer", not hit_face(point), fx.pick_at(point))
        check("'Hide faces' is one undo step", fx.undo_depth() == undo + 1, (undo, fx.undo_depth()))
        other = [n for n in box_faces if n != target]
        fx.select("Box.Face%d" % other[0])
        rows = popup_rows()
        check("a visible face of that body now also offers 'Show hidden faces'", rows_have(rows, "Hide faces", "Show hidden faces"), rows)
        result = click_path(["Focus and hide faces", "Show hidden faces"])  # BUG-2879
        fx.settle(10)
        check("clicking 'Show hidden faces' brings the face back", hidden_faces(fx.box) == [] and hit_face(point),
              (result, hidden_faces(fx.box), fx.pick_at(point)))

        # a link path (component) case
        fx.select(("Comp", "Lnk.Face1"))
        rows = popup_rows()
        record["link_face"] = rows
        check("face inside a component: Face heading and Hide body", rows_have(rows, "Hide body") and any(r.startswith("Face:") for r in rows or []), rows)
    except Exception:
        traceback.print_exc()
        check("menu fixture completes without exception", False)
    finally:
        if previous_style:
            try:
                fx.view.setNavigationType(previous_style if previous_style.startswith("Gui::")
                                          else "Gui::" + previous_style)
            except Exception:  # noqa: BLE001
                pass
        fx.close()
        try:
            (out / "viewport_menu_rows.json").write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    return counts.finish()


if __name__ in ("__main__", "viewport_menu_gui_check"):
    sys.exit(main())
