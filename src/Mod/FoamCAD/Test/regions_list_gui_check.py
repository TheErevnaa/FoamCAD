# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence for A6-02 / A6-09 (PLAN-021 lane 3E): the Named Regions list is a selection surface.

Fixture: a 10 mm box with three surface regions -- Wall (Face1, Face2), Wall 2 (Face3), both role wall,
and Inlet (Face4). Driven with real Qt input events on the Surfaces table:

  R1  a mouse click on the Wall row selects Box.Face1 and Box.Face2 in the view;
  R2  picking Box.Face3 in the view selects the Wall 2 row;
  R3  F2 on the Wall display-name cell edits it in place; typing Hull + Return renames it (one undo step);
  R4  a double-click on Inlet's export-name cell, typing inlet_main + Return, renames the export name;
  R5  Ctrl+click on both wall rows, a right-click (QContextMenuEvent) opens the row menu, and its
      "Merge selected into this region" leaves one wall region holding Face1-Face3;
  R6  the Classify button drops a role menu (no prompt);
  R7  no modal dialog was open at any point;
  R8  Suggest Names: ticking a row and accepting creates the region on Slab.FaceN (the advisor's bare
      'FaceN' is qualified with its object), one undo step;
  R9  Suggest Groups (ribbon command on a selected Slab2) opens the group table with Create ticks,
      none pre-ticked; ticking one group and pressing Create makes one region with all its faces;
  R10 Structure dock (A6-27): the Groups tab lists the regions and a click selects the region's faces;
      the Selection tab lists the related selections of a picked face; the Views and Layers tabs are
      lists; typing in the tree's search box filters the native tree live and clearing restores it.

Run:  python Distribution/gui_evidence.py --script Test/regions_list_gui_check.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import _qt_live  # noqa: E402  BUG-4533: top-level widgets through the helper
import FoamGui  # noqa: E402
import Part  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
from PySide6 import QtCore, QtGui, QtTest, QtWidgets  # noqa: E402

Q = QtCore.Qt
_failures = []
_modal_seen = []


def check(condition, description):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", description), flush=True)
    if not condition:
        _failures.append(description)
    return bool(condition)


_skips = []
_deactivated = [0, None, False]   # BUG-2430: times FoamCAD lost the desktop focus; count at the gate; hooked


def _count_deactivation(state):
    if state != Q.ApplicationActive:
        _deactivated[0] += 1


def judged(condition, description):
    """A gated row's verdict: a failure after FoamCAD lost the desktop focus since `active` is a SKIP (rerun) --
    Qt closes popups and editors, and drops keys, in an inactive window (BUG-2430)."""
    if not condition and _deactivated[1] is not None and _deactivated[0] != _deactivated[1]:
        print("  [SKIP] window lost focus during the row: %s" % description, flush=True)
        _skips.append(description)
        return False
    return check(condition, description)


def active(labels):
    """Keys and Ctrl+clicks need the active window: raise FoamCAD and wait up to 2 s. Without it the rows are
    a SKIP (rerun them), never a PASS or a FAIL -- the desktop is shared with other sessions."""
    app = QtWidgets.QApplication.instance()
    if not _deactivated[2]:
        app.applicationStateChanged.connect(_count_deactivation)
        _deactivated[2] = True
    window = FoamGui.getMainWindow()
    window.raise_()
    window.activateWindow()
    end = time.time() + 2.0
    while app.activeWindow() is None and time.time() < end:
        app.processEvents()
        time.sleep(0.05)
    if app.activeWindow() is not None:
        _deactivated[1] = _deactivated[0]
        return True
    for label in labels:
        print("  [SKIP] window not active: %s" % label, flush=True)
        _skips.append(label)
    return False


def settle(seconds=0.5):
    app = QtWidgets.QApplication.instance()
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        modal = app.activeModalWidget()
        if modal is not None:
            _modal_seen.append(modal.windowTitle())
        time.sleep(0.02)
    wait_idle()


def view_picks():
    return sorted("%s.%s" % (s.ObjectName, sub) for s in FoamGui.Selection.getSelectionEx()
                  for sub in s.SubElementNames)


def row_of(table, name):
    return next((i for i in range(table.rowCount()) if table.item(i, 1).text() == name), -1)


def click_cell(table, row, column, modifier=Q.NoModifier, double=False):
    centre = table.visualItemRect(table.item(row, column)).center()
    if double:
        # BUG-2430: Qt 6's QTest.mouseDClick sends the DblClick event alone; a double-click on a row not pressed
        # before is then only a press to QAbstractItemView (no edit). A person's double-click presses first.
        QtTest.QTest.mouseClick(table.viewport(), Q.LeftButton, modifier, centre)
        QtTest.QTest.mouseDClick(table.viewport(), Q.LeftButton, modifier, centre)
    else:
        QtTest.QTest.mouseClick(table.viewport(), Q.LeftButton, modifier, centre)
    settle(0.3)


def type_into_editor(text):
    editor = QtWidgets.QApplication.instance().focusWidget()
    if not isinstance(editor, QtWidgets.QLineEdit):
        return False
    editor.selectAll()
    QtTest.QTest.keyClicks(editor, text)
    QtTest.QTest.keyClick(editor, Q.Key_Return)
    settle(0.6)
    return True


def main():
    from Gui import panel
    from Gui.commands import invoke, session

    doc = FoamApp.newDocument("RegionsList")
    box = doc.addObject("Part::Feature", "Box")
    box.Shape = Part.makeBox(10, 10, 10)
    doc.recompute()
    for name, role, faces in (("Wall", "wall", ["Box.Face1", "Box.Face2"]), ("Wall 2", "wall", ["Box.Face3"]),
                              ("Inlet", "inlet", ["Box.Face4"])):
        _settled(invoke("SEM.SURFACE.CREATE", name=name, role=role, members=faces))

    def regions():
        return {r["display_name"]: r for r in session(doc).named_regions()}

    dock = panel.show_named_regions_panel()
    settle(0.6)
    table = dock._foamcad_tables["Surfaces"]
    dock._foamcad_tabs.setCurrentIndex(dock._foamcad_tabs.indexOf(table))
    settle(0.3)

    # R1 row -> view
    FoamGui.Selection.clearSelection()
    click_cell(table, row_of(table, "Wall"), 3)
    check(view_picks() == ["Box.Face1", "Box.Face2"], "R1 a click on the Wall row selects its faces: %s" % view_picks())

    # R2 view -> row
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, "Box", "Face3")
    settle(0.4)
    picked = sorted({index.row() for index in table.selectedIndexes()})
    check(picked == [row_of(table, "Wall 2")], "R2 picking Box.Face3 selects the Wall 2 row: rows %s" % picked)

    # R3 F2 rename in place, R4 double-click the export name, R5 Ctrl+click and merge (one chain: R5 merges Hull)
    if active(("R3 F2 + typing renames Wall to Hull in place", "R4 double-click + typing renames the export name",
               "R5 Ctrl+click selects two rows and merges them")):
        row = row_of(table, "Wall")
        click_cell(table, row, 3)
        table.setCurrentCell(row, panel.DISPLAY_COLUMN)
        undo = doc.UndoCount
        QtTest.QTest.keyClick(table, Q.Key_F2)
        settle(0.2)
        typed = type_into_editor("Hull")
        judged(typed and "Hull" in regions() and "Wall" not in regions(),
              "R3 F2 + typing renames Wall to Hull in place: %s" % sorted(regions()))
        judged(doc.UndoCount == undo + 1, "R3 one undo step (%d -> %d)" % (undo, doc.UndoCount))

        # R4 double-click the export-name cell
        app_ = QtWidgets.QApplication.instance()
        it = table.item(row_of(table, "Inlet"), panel.EXPORT_COLUMN)
        print("  [INFO] R4 before: focus %s, active window %s, editable %s, state %s" % (
            type(app_.focusWidget()).__name__, type(app_.activeWindow()).__name__,
            bool(it.flags() & Q.ItemIsEditable), str(table.state())), flush=True)
        _centre = table.visualItemRect(it).center()
        QtTest.QTest.mouseClick(table.viewport(), Q.LeftButton, Q.NoModifier, _centre)
        print("  [INFO] R4 after the press: state %s, focus %s" % (str(table.state()), type(app_.focusWidget()).__name__), flush=True)
        QtTest.QTest.mouseDClick(table.viewport(), Q.LeftButton, Q.NoModifier, _centre)
        print("  [INFO] R4 right after the double-click: state %s, focus %s" % (
            str(table.state()), type(app_.focusWidget()).__name__), flush=True)
        settle(0.3)
        focus = QtWidgets.QApplication.instance().focusWidget()
        guard = getattr(dock, "_foamcad_edit_guard", None)
        # BUG-2430 build-3 evidence: deferred > 0 with an open editor confirms a rebuild was the closer.
        print("  [INFO] R4 after the double-click: focus %s, table state %s, guard deferred %s delivered %s" % (
            type(focus).__name__, str(table.state()), getattr(guard, "deferred", None),
            getattr(guard, "delivered", None)), flush=True)
        lost = app_.activeWindow() is None  # BUG-2430: another process took the desktop focus mid-row
        typed = type_into_editor("inlet_main")
        if not typed and lost:  # Qt closes a cell editor whose window is deactivated: a SKIP (rerun), not a FAIL
            print("  [SKIP] window not active: R4 double-click + typing renames the export name (lost focus "
                  "during the row)", flush=True)
            _skips.append("R4 double-click + typing renames the export name")
        else:
            check(typed and regions().get("Inlet", {}).get("export_name") == "inlet_main",
                  "R4 double-click + typing renames the export name: %r (editor %s)" % (
                      regions().get("Inlet", {}).get("export_name"), typed))

        # R5 multi-select + context menu merge
        click_cell(table, row_of(table, "Wall 2"), 3)
        click_cell(table, row_of(table, "Hull"), 3, Q.ControlModifier)
        rows = sorted({index.row() for index in table.selectedIndexes()})
        judged(len(rows) == 2, "R5 Ctrl+click selects two rows: %s" % rows)
        centre = table.visualItemRect(table.item(row_of(table, "Hull"), 1)).center()
        QtWidgets.QApplication.sendEvent(table.viewport(), QtGui.QContextMenuEvent(
            QtGui.QContextMenuEvent.Mouse, centre, table.viewport().mapToGlobal(centre)))
        settle(0.3)
        menu = table.findChild(QtWidgets.QMenu, "FoamCADRegionsMenu")
        labels = [action.text() for action in menu.actions()] if menu is not None else []
        judged("Rename" in labels and "Merge selected into this region" in labels and "Zoom to" in labels,
              "R5 the right-click menu offers rename, merge, zoom: %s" % labels)
        if menu is not None and "Merge selected into this region" in labels:
            merge = menu.actions()[labels.index("Merge selected into this region")]
            judged(merge.isEnabled(), "R5 merge is enabled with two wall rows selected")
            merge.trigger()
            menu.close()
            settle(0.8)
        walls = [r for r in regions().values() if r["role"] == "wall"]
        members = sorted(m.split("#", 1)[-1] for r in walls for m in r.get("members", ()))
        judged(len(walls) == 1 and members == ["Box.Face1", "Box.Face2", "Box.Face3"],
              "R5 one wall region holds Face1-Face3: %s" % [(r["display_name"], members) for r in walls])

    # R6 classify drops a menu
    click_cell(table, row_of(table, "Inlet"), 3)
    button = dock.findChild(QtWidgets.QPushButton, "FoamCADRegionsClassify")
    if active(("R6 Classify drops the surface role menu",)):
        current = dock._foamcad_tabs.currentWidget()  # BUG-2430: what _selected_sem_id will read at the click
        print("  [INFO] R6 before: button enabled %s visible %s, region tab %s, current row %s, Inlet row %s" % (
            button.isEnabled(), button.isVisible(), current in dock._foamcad_tables.values(),
            getattr(current, "currentRow", lambda: None)(), row_of(table, "Inlet")), flush=True)
        cell = current.item(current.currentRow(), 1) if current in dock._foamcad_tables.values() else None
        print("  [INFO] R6 the row's region id %r, its text %r; document %s, the dock's %s" % (
            cell.data(Q.UserRole) if cell is not None else None, cell.text() if cell is not None else None,
            getattr(FoamApp.ActiveDocument, "Name", None), getattr(getattr(dock, "_foamcad_document", None), "Name",
                                                                   None)), flush=True)
        wait_idle(60.0)
        # A notification toast (the R5 merge's) over the button takes the press to close itself, as it does for a user
        # who clicks on it (NotificationLabel::eventFilter): close it first, as a user would.
        for toast in [w for w in _qt_live.top_level_widgets()
                      if w.isVisible() and "NotificationLabel" in w.metaObject().className()]:
            print("  [INFO] R6 closed a notification over the dock at %s" % toast.geometry(), flush=True)
            toast.close()
            settle(0.3)
        QtTest.QTest.mouseClick(button, Q.LeftButton)
        roles = FoamGui.getMainWindow().findChild(QtWidgets.QMenu, "FoamCADRegionsRoleMenu")  # as the click returns
        at_click = ([action.text() for action in roles.actions()] if roles is not None else [],
                    roles is not None and roles.isVisible())
        settle(0.3)
        roles = FoamGui.getMainWindow().findChild(QtWidgets.QMenu, "FoamCADRegionsRoleMenu")
        offered = [action.text() for action in roles.actions()] if roles is not None else []
        shown = roles is not None and roles.isVisible()
        judged("outlet" in offered and shown,
              "R6 Classify drops the surface role menu, still open after 0.3 s: %s (shown %s; at the click %s; "
              "active window %s)" % (offered, shown, at_click, type(QtWidgets.QApplication.activeWindow()).__name__))
        if roles is not None:
            roles.close()
            settle(0.2)

    # R8 Suggest Names: an accepted row becomes a region on Slab.FaceN (not on an object called FaceN)
    from Gui import panel_regions

    for name in ("Slab", "Slab2"):
        doc.addObject("Part::Feature", name).Shape = Part.makeBox(20, 10, 2)
    doc.recompute()
    suggested = _settled(invoke("SEM.SUGGEST_NAMES", target="Slab", limit=50))
    payload = next((a.payload for a in getattr(suggested, "artifacts", ()) if a.kind == "name_suggestions"), None)
    if check(bool(payload and payload.get("suggestions")), "R8 Suggest Names proposes names on Slab"):
        names_dock = panel_regions.show_suggestions_panel(payload)
        settle(0.3)
        names = names_dock._foamcad_table
        names.item(0, len(panel_regions._SUGGESTION_COLUMNS) - 1).setCheckState(Q.Checked)
        names.item(0, 1).setText("accepted name")
        undo = doc.UndoCount
        panel_regions._accept_suggestions(names_dock)
        settle(0.6)
        made = regions().get("accepted name")
        members = sorted(str(m) for m in (made or {}).get("members", ()))
        check(made is not None and members and all(m.split("#")[-1].startswith("Slab.Face") for m in members),
              "R8 the accepted suggestion is a region on Slab: %s (status %r)" % (
                  members, names_dock._foamcad_status.text()[:120]))
        check(doc.UndoCount == undo + 1, "R8 one undo step (%d -> %d)" % (undo, doc.UndoCount))
        names_dock.close()

    # R9 Suggest Groups: the ribbon command opens a table with Create ticks; Create makes one region
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, "Slab2")
    FoamGui.runCommand("FoamCAD_AutoGroup")
    groups_dock = None
    for _ in range(40):
        settle(0.25)
        groups_dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADGroupSuggestions")
        if groups_dock is not None:
            break
    if check(groups_dock is not None, "R9 Suggest Groups opens the FoamCADGroupSuggestions table"):
        groups = groups_dock._foamcad_table
        create = groups.columnCount() - 1
        ticks = [groups.item(r, create).checkState() for r in range(groups.rowCount())]
        check(groups.rowCount() > 0 and all(s == Q.Unchecked for s in ticks),
              "R9 %d group(s), none pre-ticked" % groups.rowCount())
        group = groups.item(0, 0).data(Q.UserRole) if groups.rowCount() else None
        click_cell(groups, 0, 1)
        check(group is not None and len(view_picks()) == len(group["members"]),
              "R9 selecting a group row selects its faces: %s" % view_picks())
        groups.item(0, create).setCheckState(Q.Checked)
        groups.item(0, 0).setText("suggested group")
        undo = doc.UndoCount
        button = next(b for b in groups_dock.findChildren(QtWidgets.QPushButton) if b.text().startswith("Create"))
        QtTest.QTest.mouseClick(button, Q.LeftButton)
        settle(0.6)
        made = regions().get("suggested group")
        members = sorted(str(m).split("#")[-1] for m in (made or {}).get("members", ()))
        expected = sorted("Slab2.%s" % m for m in (group or {}).get("members", ()))
        check(made is not None and members == expected,
              "R9 Create makes one region with the group's faces: %s vs %s (status %r)" % (
                  members, expected, groups_dock._foamcad_status.text()[:120]))
        check(doc.UndoCount == undo + 1, "R9 one undo step (%d -> %d)" % (undo, doc.UndoCount))
        check(groups.item(0, create).text() == "created", "R9 the row says created")
        groups_dock.close()

    # R10 Structure dock side tabs are lists (A6-27)
    from Gui import structure

    sdock = structure.install_structure()
    settle(0.3)
    stabs = sdock._foamcad_tabs
    lists = getattr(sdock, "_foamcad_lists", {})
    check(sorted(lists) == ["Groups", "Layers", "Selection", "Views"], "R10 four side lists: %s" % sorted(lists))

    def show_tab(label):
        stabs.setCurrentIndex(next(i for i in range(stabs.count()) if stabs.tabText(i) == label))
        settle(0.4)
        widget = lists.get(label)
        return [widget.item(i).text() for i in range(widget.count())] if widget is not None else []

    group_texts = show_tab("Groups")
    inlet = next((i for i, text in enumerate(group_texts) if text.startswith("Inlet")), -1)
    check(inlet >= 0, "R10 the Groups list holds the Inlet region: %s" % group_texts[:6])
    if inlet >= 0:
        FoamGui.Selection.clearSelection()
        widget = lists["Groups"]
        QtTest.QTest.mouseClick(widget.viewport(), Q.LeftButton, Q.NoModifier,
                                widget.visualItemRect(widget.item(inlet)).center())
        settle(0.3)
        check(view_picks() == ["Box.Face4"], "R10 a click on Inlet selects Box.Face4: %s" % view_picks())
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, "Box", "Face1")
    selection_texts = show_tab("Selection")
    for _ in range(20):
        if not any(text.startswith("Counting") for text in selection_texts):
            break
        settle(0.25)
        widget = lists["Selection"]
        selection_texts = [widget.item(i).text() for i in range(widget.count())]
    check(any(":" in text and "faces" in text for text in selection_texts),
          "R10 the Selection list offers related selections of Box.Face1: %s" % selection_texts[:6])
    check(bool(show_tab("Views")) and bool(show_tab("Layers")), "R10 the Views and Layers lists say what they hold")
    stabs.setCurrentIndex(0)
    settle(0.2)
    search = sdock.findChild(QtWidgets.QLineEdit, "FoamCADAssemblyTreeSearch")
    tree = sdock._foamcad_native_tree

    def hidden_count():
        def walk(item):
            return sum([walk(item.child(i)) + (1 if item.child(i).isHidden() else 0) for i in range(item.childCount())])
        return walk(tree.invisibleRootItem())

    before = hidden_count()
    if check(search is not None, "R10 the tree search box is there"):
        search.setText("Slab2")
        settle(0.5)
        filtered = hidden_count()
        search.setText("")
        settle(0.5)
        check(filtered > before and hidden_count() == before,
              "R10 typing filters the tree live and clearing restores it: hidden %d -> %d -> %d" % (
                  before, filtered, hidden_count()))

    check(not _modal_seen, "R7 no modal dialog opened: %s" % sorted(set(_modal_seen)))
    dock.close()
    FoamApp.closeDocument(doc.Name)

    print()
    print("REGIONS LIST GUI CHECK: %s" % ("FAILED (%d)" % len(_failures) if _failures else
                                          "SKIPPED (%d, window not active; rerun)" % len(_skips) if _skips else
                                          "ALL CHECKS PASSED"))
    return 1 if _failures or _skips else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
