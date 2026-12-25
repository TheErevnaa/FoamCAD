# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-016 wave V, V4 -- the visibility commands, live.

* §3.5   Hide / Show tooltips say the whole body is affected (read from the registered QAction).
* §5.2   the model-tree menu has one Appearance entry (ours) and keeps the stock Material entry;
         the popup collapses consecutive separators (BUG-1236).
* §5.3   Invert visibility: one undo step swaps shown and hidden leaf bodies; consumed operands,
         links, containers and sketches do not change; undo restores both groups exactly, redo
         re-inverts; a failing step rolls both back; real mouse clicks pick what is shown *after*
         the inversion and nothing where a body was hidden.
* §4.3   Show hidden...: the picker lists the hidden bodies; choosing one with the mouse shows it
         and nothing else; Cancel changes nothing.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
import tempfile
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

    from Gui.commands import invoke
    import Gui.commands_display as display

    out = Path(os.environ.get("FOAMCAD_V4_OUT")
               or os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-viewport_visibility_gui_check"))
    out.mkdir(parents=True, exist_ok=True)  # W7-X27: the record was silently lost when the folder was new
    counts = Counter("V4 VISIBILITY")
    check = counts.check
    fx = Fixture("v4_visibility")
    QtCore, QtGui, QtTest, QtWidgets = fx.QtCore, fx.QtGui, fx.QtTest, fx.QtWidgets
    app, doc, record = fx.app, fx.doc, {}

    def vis(name):
        return bool(doc.getObject(name).Visibility)

    def state():
        return {o.Name: bool(o.Visibility) for o in doc.Objects if hasattr(o, "Visibility")}

    def run(command):
        FoamGui.runCommand(command)
        fx.settle(40)

    try:
        # ---- fixture additions: a hidden body, a cut with consumed operands, a folder ----
        part = fx.Part
        hid = doc.addObject("Part::Feature", "Hid")
        hid.Shape = part.makeBox(20, 20, 20)
        hid.Placement = FoamApp.Placement(FoamApp.Vector(0, -60, 0), FoamApp.Rotation())
        base = doc.addObject("Part::Feature", "Base")
        base.Shape = part.makeBox(20, 20, 20)
        base.Placement = FoamApp.Placement(FoamApp.Vector(40, -60, 0), FoamApp.Rotation())
        tool = doc.addObject("Part::Feature", "Tool")
        tool.Shape = part.makeBox(10, 10, 30)
        tool.Placement = FoamApp.Placement(FoamApp.Vector(45, -55, -5), FoamApp.Rotation())
        cut = doc.addObject("Part::Cut", "CutR")
        cut.Base, cut.Tool = base, tool
        folder = doc.addObject("App::DocumentObjectGroup", "Fld")
        doc.recompute()
        hid.ViewObject.Visibility = False
        for operand in (base, tool):
            operand.ViewObject.Visibility = False
        fx.view.fitAll()
        fx._points = None
        fx.settle(60)

        # ---- §3.5 tooltips ----
        for command in ("FoamCAD_HideSelection", "FoamCAD_ShowSelection"):
            info = FoamGui.Command.get(command).getInfo()
            tip = str(info.get("toolTip") or info.get("tooltip") or "")
            check("§3.5 %s tooltip says the whole body is affected" % command,
                  "whole body" in tip, tip.replace("\n", " ")[:120])

        # ---- §5.3 invert: groups ----
        shown, hidden = display.visibility_groups(doc)
        record["groups"] = {"shown": sorted(shown), "hidden": sorted(hidden)}
        check("§5.3 groups are the shaped leaf bodies (shown %s, hidden %s)" % (sorted(shown), sorted(hidden)),
              sorted(shown) == ["Box", "CutR", "Cyl", "Inner", "Plate"]  # Inner: a body owned by the component
              and hidden == ["Hid"])
        before = state()
        record["before"] = before
        check("§5.3 operands, source and link are hidden/shown as set up",
              not before["Base"] and not before["Tool"] and not before["Src"] and before["Lnk"])

        # real clicks before the inversion
        box_pt = fx.face_point("Box", fx.faces_of("Box")[0])
        fx.clear()
        fx.left_click(box_pt)
        check("§5.3 before: a left click on Box selects it", fx.selection() and fx.selection()[0].startswith("Box["),
              fx.selection())
        hid_faces = [(i + 1, f.CenterOfMass) for i, f in enumerate(hid.Shape.Faces)]
        hid_pts = [(n, fx.to_qt(c)) for n, c in hid_faces]
        # Hid is hidden: no point of it may pick Hid
        check("§5.3 before: no point of the hidden Hid picks Hid",
              all((fx.pick_at(p) or {}).get("Object") != "Hid" for _n, p in hid_pts))

        # ---- invert: one undo step ----
        fx.clear()
        undo0 = fx.undo_depth()
        run("FoamCAD_InvertVisibility")
        after = state()
        record["after"] = after
        check("§5.3 Box, Cyl, Plate and the cut result are now hidden, Hid is shown",
              not any(after[n] for n in ("Box", "Cyl", "Plate", "CutR")) and after["Hid"], after)
        check("§5.3 operands stay hidden (Base, Tool) and the link source (Src) is unchanged",
              not after["Base"] and not after["Tool"] and not after["Src"])
        check("§5.3 the link, its component and the folder are unchanged",
              after["Lnk"] == before["Lnk"] and after["Comp"] == before["Comp"]
              and after["Fld"] == before["Fld"])
        check("§5.3 one undo step (%d -> %d)" % (undo0, fx.undo_depth()), fx.undo_depth() == undo0 + 1)

        # real clicks after the inversion
        fx.clear()
        hid_hit = next((p for _n, p in hid_pts if (fx.pick_at(p) or {}).get("Object") == "Hid"), None)
        check("§5.3 after: some point of Hid now picks Hid", hid_hit is not None)
        if hid_hit is not None:
            fx.left_click(hid_hit)
            check("§5.3 after: a left click on Hid selects it", fx.selection()
                  and fx.selection()[0].startswith("Hid["), fx.selection())
        fx.clear()
        fx.left_click(box_pt)
        check("§5.3 after: a left click where Box was selects nothing of Box",
              not any(s.startswith("Box[") for s in fx.selection()), fx.selection())

        # undo / redo
        fx.clear()
        FoamGui.runCommand("Std_Undo")
        fx.settle(40)
        undone = state()
        check("§5.3 undo restores both groups exactly", undone == before,
              {k: (before[k], undone.get(k)) for k in before if undone.get(k) != before[k]})
        FoamGui.runCommand("Std_Redo")
        fx.settle(40)
        redone = state()
        check("§5.3 redo re-inverts", redone == after,
              {k: (after[k], redone.get(k)) for k in after if redone.get(k) != after[k]})
        run("FoamCAD_InvertVisibility")
        check("§5.3 a second invert returns to the start", state() == before)

        # a failing step rolls back both
        undo1, head_state = fx.undo_depth(), state()
        result = _settled(invoke("CAD.BATCH", steps=display.invert_steps(["Box", "Cyl"], ["Hid", "NoSuchBody"])))
        fx.settle(20)
        check("§5.3 a failing step rolls back the whole batch (succeeded=%s)"
              % getattr(result, "succeeded", None),
              result is not None and not result.succeeded and state() == head_state
              and fx.undo_depth() == undo1, getattr(result, "message", ""))

        # nothing to invert: an empty document
        empty = FoamApp.newDocument("v4_empty")
        FoamApp.setActiveDocument(empty.Name)
        check("§5.3 with no bodies Invert is inactive and does nothing",
              not display.InvertVisibility().IsActive())
        fx.settle()
        before = empty.UndoCount  # PLAN-028 SC19: a new document sets up its scene
        run("FoamCAD_InvertVisibility")
        check("§5.3 ... and adds no undo step", empty.UndoCount == before, "%d -> %d" % (before, empty.UndoCount))
        FoamApp.closeDocument(empty.Name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        fx.settle(30)

        # ---- §4.3 Show hidden... ----
        # Hid is hidden again (start state); also hide Cyl so the picker lists two.
        doc.getObject("Cyl").ViewObject.Visibility = False
        fx.settle(20)
        listed = {}

        def drive(choose):
            def go():
                dialog = next((w for w in _qt_live.top_level_widgets()
                               if w.objectName() == "FoamCADShowHiddenDialog" and w.isVisible()), None)
                if dialog is None:
                    listed["dialog"] = False
                    return
                listed["dialog"] = True
                listing = dialog.findChild(QtWidgets.QListWidget, "FoamCADShowHiddenList")
                listed["items"] = [listing.item(i).text() for i in range(listing.count())]
                if choose is not None:
                    row = listed["items"].index(choose)
                    rect = listing.visualItemRect(listing.item(row))
                    QtTest.QTest.mouseClick(listing.viewport(), QtCore.Qt.LeftButton,
                                            QtCore.Qt.NoModifier, rect.center())
                    app.processEvents()
                    listed["picked"] = [i.text() for i in listing.selectedItems()]
                buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
                which = QtWidgets.QDialogButtonBox.Ok if choose is not None \
                    else QtWidgets.QDialogButtonBox.Cancel
                QtTest.QTest.mouseClick(buttons.button(which), QtCore.Qt.LeftButton)
            return go

        check("§4.3 Show hidden is active when something is hidden", display.ShowHidden().IsActive())
        before_pick = state()
        QtCore.QTimer.singleShot(600, drive(None))
        run("FoamCAD_ShowHidden")
        check("§4.3 the picker lists the hidden bodies (%s)" % listed.get("items"),
              listed.get("dialog") and sorted(listed["items"]) == ["Cyl", "Hid"])
        check("§4.3 Cancel changes nothing", state() == before_pick)
        undo2 = fx.undo_depth()
        QtCore.QTimer.singleShot(600, drive("Hid"))
        run("FoamCAD_ShowHidden")
        picked = state()
        check("§4.3 choosing Hid with the mouse and pressing Show shows only Hid (picked %s)"
              % listed.get("picked"), picked["Hid"] and not picked["Cyl"]
              and {k for k in picked if picked[k] != before_pick[k]} == {"Hid"})
        check("§4.3 ... in one undo step", fx.undo_depth() == undo2 + 1)

        # ---- §5.2 the model-tree menu ----
        tree = next((w for w in fx.window.findChildren(QtWidgets.QTreeWidget)
                     if w.isVisible() and w.topLevelItemCount()), None)
        check("§5.2 the model tree is found", tree is not None)
        if tree is not None:
            tree.expandAll()
            fx.settle(30)
            leaf = None
            doc_item = tree.topLevelItem(0)
            for i in range(doc_item.childCount()):
                if doc_item.child(i).text(0) == "Box":
                    leaf = doc_item.child(i)
            leaf = leaf or doc_item.child(0)
            point = tree.visualItemRect(leaf).center()

            def tree_right():
                ctx = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, point,
                                              tree.viewport().mapToGlobal(point))
                app.sendEvent(tree.viewport(), ctx)

            for label, picks in (("1 body", ("Box",)), ("2 bodies", ("Box", "Cyl"))):
                fx.select(*picks)
                # W7-X27: the menu is read when it is up, not by a 900 ms timer that could fire after the next
                # menu was asked for (rows [] for one menu or the other, alternating between runs). Another
                # session's window taking the foreground closes a popup: activate the window and ask again.
                for attempt in range(1, 4):
                    fx.window.raise_()
                    fx.window.activateWindow()
                    fx.settle(20)
                    seen = {}

                    def read(seen=seen, polls=[0]):
                        pop = app.activePopupWidget()
                        if pop is not None and pop.isVisible():
                            seen["rows"] = fx.menu_rows(pop)
                            seen["collapse"] = pop.separatorsCollapsible()
                            pop.close()
                        elif polls[0] < 30:
                            polls[0] += 1
                            QtCore.QTimer.singleShot(100, read)
                        else:
                            seen["rows"] = []

                    QtCore.QTimer.singleShot(100, read)
                    tree_right()
                    for _ in range(40):
                        if "rows" in seen:
                            break
                        QtTest.QTest.qWait(100)
                    if seen.get("rows"):
                        break
                rows = [r.strip() for r in seen.get("rows") or []]
                record["tree_" + label.replace(" ", "_")] = rows
                record["tree_attempts_" + label.replace(" ", "_")] = attempt
                appearance = [r for r in rows if r in ("Appearance", "Appearance…")]
                check("§5.2 tree menu (%s): exactly one Appearance entry, ours %s" % (label, appearance),
                      appearance == ["Appearance…"])
                check("§5.2 tree menu (%s): the Material entry stays" % label, "Material" in rows)
                check("§5.2 tree menu (%s): consecutive separators collapse in the popup" % label,
                      seen.get("collapse") is True)
    except Exception:
        traceback.print_exc()
        check("fixture completes without an exception", False)
    finally:
        try:
            (out / "viewport_visibility_record.json").write_text(
                json.dumps(record, indent=2, default=str), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        fx.close()
    return counts.finish()


if __name__ in ("__main__", "viewport_visibility_gui_check"):
    sys.exit(main())
