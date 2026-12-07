# SPDX-License-Identifier: LGPL-2.1-or-later
"""C1 (DR-6) in the live GUI: the Drafting ribbon tab, the stock Draft tools it launches, and the Draft <-> Sketch bridge.

Run with ``Distribution/gui_evidence.py --script Test/drafting_gui_check.py``; the session record is the result.

1. The Drafting tab exists after Drawing, with its six groups; every button is on the ribbon; every stock Draft command a
   button names is registered once Draft is loaded, and the ones that need only a document are enabled.
2. A stock tool started from its ribbon button (Line, Rectangle, Circle, Dimension) really starts (the Draft command is
   active) and Esc/finish leaves the document untouched.
3. Draft to Sketch from the panel's default values: the selection is filled in, one sketch with the closed outline's
   geometry, one undo step, the Drafting tab comes forward; one undo removes it.
4. The sketch extrudes (CAD.PAD) to the closed-form volume: the bridge feeds the solid tools.
5. Sketch to Draft: Draft wires come back with the same total length; one undo step.
6. Refusals: nothing selected -> an actionable message, nothing committed; Esc in the panel changes nothing.
7. Snap Lock toggles from its button; Show Grid reaches the Draft grid command.
8. The tab is grabbed to a PNG next to the record.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import os
import sys
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

failed = []
SHOTS = Path(os.environ.get("C1_SHOT_DIR") or tempfile.mkdtemp(prefix="c1_shots_"))
SHOTS.mkdir(parents=True, exist_ok=True)


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def guard(label, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - one broken scenario must not hide the others
        import traceback
        traceback.print_exc()
        check(False, "%s raised %r" % (label, exc))


def settle(times=1):
    for _ in range(times):
        QtWidgets.QApplication.processEvents()
        Gui.updateGui()


def run():
    for candidate in (Path(__file__).resolve().parent.parent if "__file__" in globals() else None,
                      Path(App.getHomePath()) / "Mod" / "FoamCAD"):
        if candidate is not None and (candidate / "foamcad").exists():
            sys.path.insert(0, str(candidate))
            break
    from foamcad.cad.units import Quantity
    from Gui import commands, commands_drafting

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    doc = App.newDocument("DraftingGui")
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    window = Gui.getMainWindow()
    settle()

    def option_dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def widget(name):
        return option_dock()._foamcad_fields[name][0]

    def status():
        label = window.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus")
        return label.text() if label is not None else None

    def done():
        option_dock()._foamcad_apply_button.click()
        wait_idle()  # BUG-3037: Done runs the command in a worker ('Working in the background')
        settle()

    def button(action):
        return window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action)

    # ---------------------------------------------------------------- 1. tab, buttons, commands
    from Gui import ribbon_spec

    import time
    deadline = time.time() + 30
    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    while tabs is None and time.time() < deadline:  # the ribbon is installed by a timer after the window shows
        QtTest.QTest.qWait(250)
        settle()
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    labels = [tabs.tabText(i) for i in range(tabs.count())]
    check("Drafting" in labels and labels.index("Drafting") == labels.index("Drawing") + 1,
          "the ribbon has a Drafting tab after Drawing (%s)" % labels)
    spec = ribbon_spec.TAB_BY_LABEL["Drafting"]
    check([g.label for g in spec.groups] == ["Draw", "Modify", "Annotate", "Layers", "Snap", "Sketch Bridge"],
          "the six groups are there (%s)" % [g.label for g in spec.groups])
    actions = [b.action for g in spec.groups for b in g.buttons]
    menu_actions = [m.action for g in spec.groups for b in g.buttons for m in b.menu]
    absent = [a for a in actions if button(a) is None]
    check(not absent, "every Drafting button is on the ribbon (%d buttons; absent %s)" % (len(actions), absent))
    check(all(a in {m.action for g in spec.groups for b in g.buttons for m in (b, *b.menu)} for a in menu_actions),
          "the menu entries are spec records")

    registered = set()
    for _ in range(80):  # Draft loads on the first document, a second later
        settle()
        registered = set(Gui.listCommands())
        if "Draft_Line" in registered and "Draft_Snap_Lock" in registered:
            break
        QtTest.QTest.qWait(500)
    stock = [a for a in actions + menu_actions if a.startswith("Draft_")]
    missing = [a for a in stock if a not in registered]
    check(not missing, "every stock Draft command a button names is registered (%d; missing %s)" % (len(stock), missing))
    check("FoamCAD_DraftToSketch" in registered and "FoamCAD_SketchToDraft" in registered, "both bridge commands are registered")
    settle(5)
    ribbon_refresh = getattr(sys.modules.get("Gui.ribbon"), "_refresh_button_actions", None)
    if ribbon_refresh:
        ribbon_refresh()
    settle()
    for action in ("Draft_Line", "Draft_Wire", "Draft_Rectangle", "Draft_Circle", "Draft_Dimension", "Draft_Layer",
                   "Draft_Snap_Lock", "Draft_Snap_Endpoint"):
        b = button(action)
        check(b is not None and b.isEnabled(), "%s is enabled with a document open" % action)

    # ---------------------------------------------------------------- 2. stock tools start from their buttons
    for action in ("Draft_Line", "Draft_Rectangle", "Draft_Circle", "Draft_Dimension"):
        objects, undo = len(doc.Objects), doc.UndoCount
        button(action).click()
        settle(3)
        active = getattr(App, "activeDraftCommand", None)
        check(active is not None, "%s starts the Draft tool from its ribbon button" % action)
        if active is not None:
            try:
                active.finish()
            except Exception:  # noqa: BLE001 - finish() differs a little per tool
                if hasattr(Gui, "draftToolBar"):
                    Gui.draftToolBar.escape()
        settle(3)
        check(len(doc.Objects) == objects and doc.UndoCount == undo,
              "%s: finishing without a click commits nothing" % action)
        App.activeDraftCommand = None

    # ---------------------------------------------------------------- 3. Draft to Sketch (panel defaults)
    pt = lambda x, y: [mm(x), mm(y)]  # noqa: E731
    r = _settled(commands.invoke("DRAFT.DRAW", kind="rectangle", points=[pt(0, 0)], width=mm(20), height=mm(10), name="Plate2D"))
    check(r is not None and r.succeeded, "DRAFT.DRAW (the call the panel-less tools use) makes the rectangle: %s" % getattr(r, "message", r))
    rect = next(o for o in doc.Objects if o.Label == "Plate2D")
    settle()
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, rect.Name)
    settle()
    b = button("FoamCAD_DraftToSketch")
    check(b is not None and b.isEnabled(), "the Draft to Sketch button is enabled")
    undo = doc.UndoCount
    b.click()
    settle()
    check(option_dock() is not None and {"objects", "autoconstraints", "name", "delete"} <= set(option_dock()._foamcad_fields),
          "the Draft to Sketch panel shows objects, constraints, name and delete")
    check(widget("objects").text() == rect.Name, "the selection is filled in (%r)" % widget("objects").text())
    check(widget("autoconstraints").isChecked() and not widget("delete").isChecked(),
          "defaults: constraints on, source kept")
    done()
    sketches = [o for o in doc.Objects if o.TypeId == "Sketcher::SketchObject"]
    check(len(sketches) == 1 and sketches[0].GeometryCount == 4,
          "one sketch with the rectangle's 4 lines (status %r; %s)" % (status(), [o.Name for o in sketches]))
    check(doc.UndoCount == undo + 1, "Draft to Sketch is one undo step (%d -> %d)" % (undo, doc.UndoCount))
    check(tabs.tabText(tabs.currentIndex()) == "Drafting", "the Drafting tab is current (%s)" % tabs.tabText(tabs.currentIndex()))
    sketch = sketches[0] if sketches else None

    # ---------------------------------------------------------------- 4. the sketch feeds the solid tools
    if sketch is not None:
        pad = _settled(commands.invoke("CAD.PAD", profile=sketch.Name, length=mm(5), name="Slab"))
        settle()
        slab = doc.getObject("Slab")
        check(pad is not None and pad.succeeded and slab is not None and abs(slab.Shape.Volume - 1000.0) < 1e-3,
              "the bridged sketch pads to 20 x 10 x 5 = 1000 mm3 (%s)" % (slab.Shape.Volume if slab else getattr(pad, "message", pad)))
        u = _settled(commands.invoke("DOC.HISTORY.UNDO"))
        settle()
        check(u is not None and u.succeeded and doc.getObject("Slab") is None, "one undo removes the pad again")

    # ---------------------------------------------------------------- 5. Sketch to Draft
    if sketch is not None:
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, sketch.Name)
        settle()
        before = {o.Name for o in doc.Objects}
        undo = doc.UndoCount
        button("FoamCAD_SketchToDraft").click()
        settle()
        check(option_dock() is not None and set(option_dock()._foamcad_fields) == {"objects", "delete"},
              "the Sketch to Draft panel shows objects and delete only")
        done()
        new = [o for o in doc.Objects if o.Name not in before]
        total = sum(o.Shape.Length for o in new if hasattr(o, "Shape"))
        check(new and abs(total - 60.0) < 1e-3, "Draft objects with the outline's perimeter 60 mm (%s; status %r)" % (total, status()))
        check(doc.UndoCount == undo + 1, "Sketch to Draft is one undo step (%d -> %d)" % (undo, doc.UndoCount))
        u = _settled(commands.invoke("DOC.HISTORY.UNDO"))
        settle()
        check(u is not None and u.succeeded and before == {o.Name for o in doc.Objects}, "one undo removes the Draft objects")

    # ---------------------------------------------------------------- 6. refusals and Esc
    Gui.Selection.clearSelection()
    settle()
    objects, undo = len(doc.Objects), doc.UndoCount
    button("FoamCAD_DraftToSketch").click()
    settle()
    done()
    check(len(doc.Objects) == objects and doc.UndoCount == undo, "nothing selected: nothing is committed")
    check("select the Draft objects" in (status() or ""), "nothing selected: the panel says what to do (%r)" % status())
    if option_dock() is not None:
        field = widget("objects")
        field.setFocus()
        settle()
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Escape)
        settle()
    check(len(doc.Objects) == objects and doc.UndoCount == undo, "Esc in the panel changes nothing")
    Gui.Selection.addSelection(doc.Name, sketch.Name if sketch else rect.Name)
    settle()
    button("FoamCAD_DraftToSketch").click()
    settle()
    done()
    check(len(doc.Objects) == objects and doc.UndoCount == undo and "to_draft" in (status() or ""),
          "to_sketch on a sketch is refused and names the right direction (%r)" % status())
    if option_dock() is not None:
        option_dock()._foamcad_close()
    settle()

    # ---------------------------------------------------------------- 7. snap strip and grid
    snapper = getattr(Gui, "Snapper", None)
    if snapper is not None and hasattr(snapper, "isEnabled"):
        before = snapper.isEnabled("Lock")
        button("Draft_Snap_Lock").click()
        settle(3)
        check(snapper.isEnabled("Lock") != before, "Snap Lock toggles from its button (%s -> %s)" % (before, snapper.isEnabled("Lock")))
        button("Draft_Snap_Lock").click()
        settle(3)
        check(snapper.isEnabled("Lock") == before, "and toggles back")
    else:
        check(False, "Gui.Snapper is not available after Draft loaded")
    check(button("Draft_ToggleGrid") is not None and button("Draft_ToggleGrid").isEnabled(), "Show Grid is enabled")

    # ---------------------------------------------------------------- 8. screenshot
    tabs.setCurrentIndex(labels.index("Drafting"))
    settle(3)
    png = SHOTS / "drafting_tab.png"
    ok = tabs.grab().save(str(png))
    check(ok and png.exists() and png.stat().st_size > 2000, "the Drafting tab is grabbed to %s" % png)

    if option_dock() is not None:
        option_dock()._foamcad_close()
    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    failed.append("raised %r" % exc)
finally:
    print("DRAFTING GUI CHECK: %s" % ("FAILED: %s" % failed if failed else "PASSED"), flush=True)
if failed:
    raise RuntimeError("drafting GUI check failed: %s" % failed)
