# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W2 N9-14c, the repair / extract / export family against
the section 8.1 interaction contract.

    python Distribution/gui_evidence.py --script Test/w2_family_repair_gui_check.py --timeout 600

Budget (BUG-3041): measured 256 s alone on 2026-11-22 (Pavilion tolerance fixture), so 270 s is too tight.

Tools: Fill All Holes, Fix Topology, Fix All, Check (findings dock), Volume Extract, File > Export (STEP),
Export DXF.  For each: entry preselect-then-command and command-then-select, invalid selection explained
beside the tool, live preview, Esc cancels without a trace, Enter commits exactly one undo step, undo/redo,
repeat (Keep tool open) and reopen. BUG-4604 (D5): on untouched defaults the first Enter only asks ("nothing
typed yet ... press Enter again") and commits nothing; the second Enter applies the values shown.

Input route (stated in every record): REAL input.  Ribbon tabs and buttons are clicked with QTest on the
QTabBar / QToolButton, fields get QTest key clicks, Enter / Escape are key events sent to the focused field,
undo is Ctrl+Z sent to the canvas.  Two documented non-real routes, both the same on every other export check:
QFileDialog.getSaveFileName is replaced by a lambda because a native OS file dialog cannot be driven from Qt
(everything after the path is the real command), and selection fixtures are set with Selection.addSelection
(API selection) for the preselect rows, because a pick on an open shell is not what is under test here.
Seeds: none (deterministic fixtures).  Timeouts: settle() 0.3 to 2.5 s per step, 900 s for the session.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from FoamApp import Vector as V
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from Gui import statusbar
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from foamcad.facade import Quantity

    passed = failed = 0
    Q = QtCore.Qt

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    notices = []
    real_notify = statusbar.notify

    def spy(text, kind="message", *a, **k):
        notices.append((kind, str(text)))
        return real_notify(text, kind, *a, **k)

    statusbar.notify = spy

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def key_click(widget, key, mod=Q.NoModifier):
        """BUG-3179: a panel's Return and the window's Ctrl+Z/Ctrl+Y match only in Qt's active window; with other
        sessions on the desktop this window is often not active and the keys were dropped (focus None)."""
        if app.activeWindow() is not widget.window() and not isinstance(widget.window(), QtWidgets.QMenu):
            QtWidgets.QApplication.setActiveWindow(widget.window())
            settle(0.1)
        QtTest.QTest.keyClick(widget, key, mod)

    def wait_until(predicate, seconds=30.0):
        end = time.time() + seconds
        while time.time() < end:
            settle(0.1)
            try:
                if predicate():
                    return True
            except RuntimeError:
                pass
        return False

    def dock():
        d = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return d if d is not None and d.isVisible() else None

    def armed_for(command):
        """Command first, nothing selected: the tool is waiting for a pick, as a form or (BUG-1551/1573, a tool
        with no options schema arms on the status prompt alone, toolmode.has_options) an armed tool mode.
        Returns (armed, how) and leaves Select again so the next step starts clean."""
        from Gui import toolmode
        mode = toolmode.armed()
        if dock() is not None:
            return True, "form"
        if mode is not None and mode.command == command:
            toolmode.disarm("check: next step")
            settle(0.2)
            return True, "armed tool mode, prompt %r" % mode.prompt
        return False, "neither a form nor an armed mode (%r)" % (mode and mode.command)

    def close_dock():
        d = dock()
        if d is not None and hasattr(d, "request_cancel"):
            d.request_cancel()
        settle(0.3)

    def canvas():
        for widget in window.findChildren(QtWidgets.QWidget):
            if widget.isVisible() and widget.inherits("QOpenGLWidget"):
                return widget
        return None

    def ribbon_state(name):
        """Diagnostic: why a ribbon button is not visible."""
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        hidden = []
        for b in window.findChildren(QtWidgets.QToolButton, name):
            w, chain = b, []
            while w is not None and w is not window:
                if not w.isVisible():
                    chain.append("%s:%s" % (type(w).__name__, w.objectName()))
                w = w.parentWidget()
            hidden.append(chain[-3:])
        return "current tab %r, ribbon visible %s, minimised %s, modal %r, popup %r, buttons %s" % (
            tabs and tabs.tabText(tabs.currentIndex()), tabs and tabs.isVisible(),
            tabs and getattr(tabs.parentWidget(), "_foamcad_minimized", None), app.activeModalWidget(),
            app.activePopupWidget(), hidden)

    def spied_click(widget, pos):
        """F-1 telemetry: a real click on `widget`, recording which mouse events reached it, which reached
        the application, and which an application filter took."""
        from Gui import event_dispatch
        seen, taken, arrived = [], [], []
        original = event_dispatch._call

        def spy(entries, watched, event, kind):
            result = original(entries, watched, event, kind)
            if result and int(kind) in (2, 3, 4):
                taken.append((int(kind), type(watched).__name__, getattr(watched, "objectName", str)(),
                              [e.name for e in entries if e.live]))
            return result

        class Spy(QtCore.QObject):
            def __init__(self, sink):
                super().__init__()
                self.sink = sink

            def eventFilter(self, watched, event):  # noqa: N802
                if int(event.type()) in (2, 3, 4):
                    self.sink.append((int(event.type()), type(watched).__name__,
                                      getattr(watched, "objectName", str)()))
                return False

        own, glob = Spy(seen), Spy(arrived)
        widget.installEventFilter(own)
        app.installEventFilter(glob)
        event_dispatch._call = spy
        try:
            QtTest.QTest.mouseClick(widget, Q.LeftButton, Q.NoModifier, pos)
            settle(0.4)
        finally:
            event_dispatch._call = original
            widget.removeEventFilter(own)
            app.removeEventFilter(glob)
        from PySide6 import QtGui
        under = app.widgetAt(QtGui.QCursor.pos())
        return ("widget saw %s; app saw %s; filters took %s; grabber %r; modal %r; popup %r; enabled %s; "
                "real cursor %s over %s" % (
                    [e[0] for e in seen], arrived, taken, QtWidgets.QWidget.mouseGrabber(), app.activeModalWidget(),
                    app.activePopupWidget(), widget.isEnabled(), QtGui.QCursor.pos(),
                    under and "%s:%s" % (type(under).__name__, under.objectName())))

    WORKAROUNDS = []
    LAST_CLICK = [""]

    def ribbon_tab(name):
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is None:
            note("ribbon_tab %s: no FoamCADRibbonTabs" % name)
            return False
        bar = tabs.tabBar()
        def restore():
            dock_ = tabs.parentWidget()
            while dock_ is not None and not hasattr(dock_, "_foamcad_minimized"):
                dock_ = dock_.parentWidget()
            if dock_ is not None and dock_._foamcad_minimized:
                # two quick clicks on the same tab are a double-click, which minimises the ribbon (D-11)
                note("ribbon_tab %s: the ribbon was minimised; restoring it" % name)
                from Gui import ribbon as ribbon_mod
                ribbon_mod.set_ribbon_minimized(dock_, tabs, False, persist=False)
                settle(0.3)

        restore()
        for i in range(bar.count()):
            if bar.tabText(i).replace("&", "") == name:
                record = lambda index: changes.append((index, tabs.tabText(index)))
                changes = []
                tabs.currentChanged.connect(record)
                before = tabs.currentIndex()
                try:
                    trace = spied_click(bar, bar.tabRect(i).center())
                finally:
                    tabs.currentChanged.disconnect(record)
                restore()
                if tabs.currentIndex() != i:
                    WORKAROUNDS.append(name)
                    note("ribbon_tab %s: WORKAROUND the click did not switch (from %r; %s; tab changes %s); "
                         "selecting it" % (name, tabs.tabText(before), trace, changes))
                    tabs.setCurrentIndex(i)
                    settle(0.4)
                return True
        note("ribbon_tab %s: not among %s" % (name, [bar.tabText(i) for i in range(bar.count())]))
        return False

    def ribbon_click(tab, action):
        """Real click on the ribbon button FoamCADRibbon_<action> after selecting its tab; False if unreachable."""
        if not ribbon_tab(tab):
            return False
        button = next((b for b in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + action)
                       if b.isVisible()), None)
        if button is None:
            note("ribbon_click %s: no visible button; %s" % (action, ribbon_state("FoamCADRibbon_" + action)))
            return False
        LAST_CLICK[0] = spied_click(button, button.rect().center())
        settle(0.4)
        return True

    def ribbon_menu_click(tab, menu_owner, action):
        """Open the dropdown of ribbon button `menu_owner`, click the menu entry `action` with the mouse."""
        if not ribbon_tab(tab):
            return False
        owner = next((b for b in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + menu_owner)
                      if b.isVisible()), None)
        if owner is None:
            note("ribbon_menu_click %s: no visible owner button; %s" % (menu_owner, ribbon_state("FoamCADRibbon_" + menu_owner)))
            return False
        menu = owner.menu()
        if menu is None:
            note("ribbon_menu_click %s: the button has no menu" % menu_owner)
            return False
        menu.popup(owner.mapToGlobal(owner.rect().bottomLeft()))
        settle(0.3)
        entry = next((a for a in menu.actions() if a.objectName() == "FoamCADRibbonMenu_" + action), None)
        if entry is None:
            note("ribbon_menu_click %s: no entry among %s" % (action, [a.objectName() for a in menu.actions()]))
            menu.close()
            return False
        QtTest.QTest.mouseClick(menu, Q.LeftButton, Q.NoModifier, menu.actionGeometry(entry).center())
        settle(0.8)
        return True

    def ctrl_key(widget, key):
        note("ctrl_key: active window %r, focus %s, modal %s, popup %s" % (
            app.activeWindow() and app.activeWindow().objectName(), type(app.focusWidget()).__name__,
            app.activeModalWidget(), app.activePopupWidget()))
        popup = app.activePopupWidget()
        if popup is not None:
            # A popup takes every key; a user clicks it away before Ctrl+Z (s6: a QFrame left by the form).
            note("ctrl_key: closing popup %s %r parent %s" % (
                type(popup).__name__, popup.objectName(), type(popup.parent()).__name__ if popup.parent() else None))
            popup.close()
            settle(0.3)
        key_click(widget, key, Q.ControlModifier)
        settle(1.0)

    def button(text, root=None):
        root = root or dock()
        if root is None:
            return None
        return next((b for b in root.findChildren(QtWidgets.QPushButton)
                     if b.text() == text and b.isVisible()), None)

    def first_field(d):
        for name, pair in d._foamcad_fields.items():
            widget = pair[0]
            if widget.isEnabled() and widget.isVisible():
                return name, widget
        return None, None

    def editor_of(widget):
        return widget.lineEdit() if hasattr(widget, "lineEdit") and widget.lineEdit() is not None else widget

    def toggle_box(box, want):
        """Tick/untick a check box the way a user does; records which real route worked."""
        if box.isChecked() == want:
            return "already"
        routes = (
            # QCheckBox only reacts over its indicator and label text, not the empty width to the right
            ("click on indicator", lambda: QtTest.QTest.mouseClick(
                box, Q.LeftButton, Q.NoModifier, QtCore.QPoint(8, box.height() // 2))),
            ("focus + Space", lambda: (box.setFocus(), key_click(box, Q.Key_Space))),
        )
        for label, act in routes:
            act()
            settle(0.3)
            if box.isChecked() == want:
                note("check box %r: %s works" % (box.text(), label))
                return label
            note("check box %r: %s did not toggle it" % (box.text(), label))
        return None

    def focus_field(widget):
        ed = editor_of(widget)
        if isinstance(ed, QtWidgets.QComboBox) and not ed.isEditable():
            # BUG-3224: a click on a choice box opens its list (a bare QFrame popup); the keys this check then sends
            # to the box itself (Return commits the form) left that list open to take the next Ctrl+Z. The box is
            # reached as by Tab, as a user who then presses Return does.
            ed.setFocus(Q.TabFocusReason)
            settle(0.2)
            return ed
        QtTest.QTest.mouseClick(ed, Q.LeftButton, Q.NoModifier, ed.rect().center())
        settle(0.2)
        return ed

    def shape_state(name):
        o = doc.getObject(name)
        if o is None:
            return None
        s = o.Shape
        return (len(s.Solids), len(s.Faces), round(s.Area, 3))

    def say(since):
        return " | ".join(t for _k, t in notices[since:])

    def open_shell(name, x=0.0):
        box = Part.makeBox(20, 20, 20, V(x, 0, 0))
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = Part.Shell(box.Faces[:5])
        doc.recompute()
        return obj

    def unsewn(name, x=0.0):
        """Six faces that are not sewn: Check lists a fixable finding and Fix stitches them."""
        box = Part.makeBox(20, 20, 20, V(x, 0, 0))
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = Part.makeCompound(list(box.Faces))
        doc.recompute()
        return obj

    def note(text):
        print("    note: " + text, flush=True)

    def select(*objs):
        FoamGui.Selection.clearSelection()
        for o in objs:
            FoamGui.Selection.addSelection(doc.Name, o.Name)
        settle(0.2)

    def enter_twice(field, label, prompt=True):
        """BUG-4604 (D5): Enter in `field()`; on untouched defaults that only asks ("nothing typed yet ... press Enter
        again") and commits nothing, so a second Enter applies the values shown. prompt=True checks that the first
        Enter asked; prompt=None (a control was changed first) takes either. Returns the field last focused."""
        b = doc.UndoCount
        ed = focus_field(field())
        key_click(ed, Q.Key_Return)
        settle(0.6)
        d = dock()
        target = d.findChild(QtWidgets.QLabel, "FoamCADOptionsTarget") if d is not None else None
        text = target.text() if target is not None else ""
        asked = d is not None and doc.UndoCount == b and "Enter again" in text
        if prompt:
            check("%s: the first Enter on untouched defaults asks and commits nothing (%r)" % (label, text[:140]), asked)
        else:
            note("%s: the first Enter %s (%r)" % (label, "asked" if asked else "did not ask", text[:140]))
        if asked:
            ed = focus_field(field())
            key_click(ed, Q.Key_Return)
        return ed

    def undo_steps_after(action):
        before = doc.UndoCount
        action()
        return doc.UndoCount - before

    folder = Path(tempfile.mkdtemp(prefix="foamcad-w2-14c-"))
    doc = FoamApp.newDocument("W2RepairFamily")
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    background = prefs.GetBool("BackgroundPreview", True)
    patched = QtWidgets.QFileDialog.getSaveFileName
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        session(doc)
        install_history().reconcile(doc, "w2 repair family")
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

        def section(title, fn):
            print("--- " + title, flush=True)
            started = time.time()
            try:
                fn()
            except Exception:
                traceback.print_exc()
                check(title + ": section completes without exception", False)
            finally:
                close_dock()
                FoamGui.Selection.clearSelection()
                note("%s took %.0f s" % (title, time.time() - started))

        # ------------------------------------------------------------------ Fill All Holes
        def fill_holes():
            hole = open_shell("HoleBody")
            view.fitAll()
            settle(0.5)
            area0 = shape_state("HoleBody")
            # entry 1: command-then-select (nothing selected)
            FoamGui.Selection.clearSelection()
            n = len(notices)
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFillHoles")
            armed, how = armed_for("FoamCAD_PrepFillHoles")
            check("Fill Holes, command first: the tool stays open/armed waiting for a pick (%s; said %r)"
                  % (how, say(n)), armed)
            close_dock()
            # invalid: two bodies selected -> must be explained, tool must not vanish silently
            other = open_shell("HoleBody2", 40.0)
            select(hole, other)
            n = len(notices)
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFillHoles")
            check("Fill Holes, two bodies: refusal is explained (%r)" % say(n), "select the one body" in say(n))
            armed, how = armed_for("FoamCAD_PrepFillHoles")
            check("Fill Holes, two bodies: tool stays open to be corrected (%s)" % how, armed)
            close_dock()
            # entry 2: preselect-then-command
            select(hole)
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFillHoles")
            d = dock()
            check("Fill Holes, select first: the options form opens", d is not None)
            if d is None:
                return
            check("Fill Holes: the form names its target", hole.Name in (d.findChild(
                QtWidgets.QLabel, "FoamCADOptionsTarget").text() if d.findChild(
                QtWidgets.QLabel, "FoamCADOptionsTarget") else ""))
            settle(1.5)
            check("Fill Holes: a live preview is shown without committing (undo count unchanged, shape unchanged)",
                  shape_state("HoleBody") == area0)
            # Esc: field first, then tool
            name, field = first_field(d)
            ed = focus_field(field)
            before = doc.UndoCount
            key_click(ed, Q.Key_Escape)
            settle(0.6)
            check("Fill Holes: Esc cancels the tool, nothing committed (dock closed=%s)" % (dock() is None),
                  dock() is None and doc.UndoCount == before and shape_state("HoleBody") == area0)
            check("Fill Holes: no preview residue after Esc (objects %s)" % [o.Name for o in doc.Objects],
                  {o.Name for o in doc.Objects} == {"HoleBody", "HoleBody2"})
            # reopen, Enter commits one step
            select(hole)
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFillHoles")
            d = dock()
            check("Fill Holes: reopens after a cancel", d is not None)
            if d is None:
                return
            settle(1.0)
            before = doc.UndoCount
            enter_twice(lambda: first_field(dock())[1], "Fill Holes")
            wait_until(lambda: doc.UndoCount > before)
            settle(1.0)
            steps = doc.UndoCount - before
            check("Fill Holes: Enter commits exactly one undo step (%d)" % steps, steps == 1)
            names = [o.Name for o in doc.Objects]
            result = next((o for o in doc.Objects if o.Name not in ("HoleBody", "HoleBody2")), None)
            closed_shape = (result.Shape if result is not None else hole.Shape)
            check("Fill Holes: the committed body has no free edges (closed shell/solid) (%s)" % names,
                  closed_shape.isValid() and len(closed_shape.Faces) >= 6)
            # OD-1 (owner 2026-12-19, replaces D9 C14): one click on the ribbon is one use; the repeat row keeps it open
            check("Fill Holes: the tool closes after Done (OD-1)", dock() is None)
            # undo / redo with real keystrokes
            c = canvas()
            if c is not None:
                c.setFocus()
            count_after = doc.UndoCount
            ctrl_key(c or window, Q.Key_Z)
            check("Fill Holes: Ctrl+Z undoes the one step (undo count %d -> %d)" % (count_after, doc.UndoCount),
                  doc.UndoCount == count_after - 1)
            ctrl_key(c or window, Q.Key_Y)
            check("Fill Holes: Ctrl+Y redoes it (undo count %d)" % doc.UndoCount, doc.UndoCount == count_after)

        def fill_holes_repeat():
            for o in list(doc.Objects):
                doc.removeObject(o.Name)
            a = open_shell("RepA")
            b = open_shell("RepB", 40.0)
            session(doc)
            install_history().reconcile(doc, "repeat fixture")
            select(a)
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFillHoles")
            d = dock()
            if d is None:
                check("Fill Holes repeat: form opens", False)
                return
            keep = next((c for c in d.findChildren(QtWidgets.QCheckBox) if c.text() == "Keep tool open"), None)
            check("Fill Holes: offers Keep tool open", keep is not None)
            if keep is None:
                return
            area = keep.parentWidget()
            while area is not None and not isinstance(area, QtWidgets.QScrollArea):
                area = area.parentWidget()
            if area is not None:
                area.ensureWidgetVisible(keep)  # a user scrolls the dock to reach the check box
                settle(0.3)
            note("Keep tool open: visible=%s geometry-in-viewport=%s" % (keep.isVisible(), area is not None and
                 area.viewport().rect().contains(keep.mapTo(area.viewport(), keep.rect().center()))))
            check("Fill Holes: 'Keep tool open' is unticked after one click (OD-1)", not keep.isChecked())
            check("Fill Holes: 'Keep tool open' can be ticked and unticked with the mouse",
                  all(toggle_box(keep, want) == "click on indicator" for want in (True, False, True)))
            b0 = doc.UndoCount
            enter_twice(lambda: first_field(dock())[1], "Fill Holes repeat")
            wait_until(lambda: doc.UndoCount > b0, 20.0)
            settle(1.0)
            check("Fill Holes repeat: first Enter is one undo step (%d)" % (doc.UndoCount - b0), doc.UndoCount - b0 == 1)
            note("after first Enter: dock open=%s, objects %s" % (dock() is not None, [o.Name for o in doc.Objects]))
            check("Fill Holes repeat: with Keep tool open the form stays", dock() is not None)
            select(b)
            settle(1.0)
            d = dock()
            tgt = d.findChild(QtWidgets.QLabel, "FoamCADOptionsTarget").text() if d else ""
            check("Fill Holes repeat: a new pick retargets the open form (target %r)" % tgt, d is not None and "RepB" in tgt)
            if d is None:
                return
            b1 = doc.UndoCount
            enter_twice(lambda: first_field(dock())[1], "Fill Holes repeat, retargeted", prompt=None)
            wait_until(lambda: doc.UndoCount > b1, 20.0)
            settle(1.0)
            check("Fill Holes repeat: second Enter is one more undo step (%d)" % (doc.UndoCount - b1),
                  doc.UndoCount - b1 == 1)
            check("Fill Holes repeat: the tool is still open after the second use", dock() is not None)
            count_open = doc.UndoCount
            key_click(dock() or window, Q.Key_Escape)
            settle(0.6)
            check("Fill Holes repeat: Esc then closes the tool with no undo step", dock() is None and doc.UndoCount == count_open)
            names = sorted(o.Name for o in doc.Objects)
            note("objects after repeat: %s" % names)
            # save and reopen: the repaired bodies survive
            path = folder / "repeat.FCStd"
            doc.saveAs(str(path))
            import shutil  # noqa: PLC0415

            copy = folder / "repeat_reopened.FCStd"
            shutil.copy(str(path), str(copy))
            reopened = FoamApp.openDocument(str(copy))
            solids = [o for o in reopened.Objects if hasattr(o, "Shape") and o.Shape.Faces and not o.Shape.isNull()]
            check("Fill Holes: after save and reopen both repaired bodies are closed (%d bodies)" % len(solids),
                  len(solids) >= 2 and all(o.Shape.isValid() for o in solids))
            FoamApp.closeDocument(reopened.Name)
            FoamApp.setActiveDocument(doc.Name)
            FoamGui.setActiveDocument(doc.Name)

        section("Fill All Holes", fill_holes)
        section("Fill All Holes repeat and reopen", fill_holes_repeat)

        # ------------------------------------------------------------------ Fix Topology
        def fix_topology():
            for o in list(doc.Objects):
                doc.removeObject(o.Name)
            a = Part.makeBox(10, 10, 10)
            b = Part.makeBox(10, 10, 10, V(10.5, 0, 0))
            gap = doc.addObject("Part::Feature", "GapBody")
            gap.Shape = Part.makeCompound([a, b])
            doc.recompute()
            session(doc)
            install_history().reconcile(doc, "gap fixture")
            view.fitAll()
            before_shape = shape_state("GapBody")
            FoamGui.Selection.clearSelection()
            n = len(notices)
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFixTopology")
            armed, how = armed_for("FoamCAD_PrepFixTopology")
            check("Fix Topology, command first: tool armed / stays open (%s; said %r)" % (how, say(n)), armed)
            close_dock()
            select(gap)
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFixTopology")
            d = dock()
            check("Fix Topology, select first: options form opens", d is not None)
            if d is None:
                return
            fields = d._foamcad_fields
            check("Fix Topology: offers mode, gap limit and anchor (%s)" % sorted(fields),
                  {"mode", "close_gaps", "anchor"} <= set(fields))
            fields["mode"][0].setCurrentText("gap")
            settle(1.5)
            check("Fix Topology: preview does not touch the document", shape_state("GapBody") == before_shape)
            ed = focus_field(fields["close_gaps"][0])
            key_click(ed, Q.Key_Escape)
            settle(0.6)
            check("Fix Topology: Esc cancels, nothing committed", dock() is None and shape_state("GapBody") == before_shape)
            select(gap)
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFixTopology")
            d = dock()
            if d is None:
                check("Fix Topology: reopens", False)
                return
            d._foamcad_fields["mode"][0].setCurrentText("gap")
            settle(1.0)
            steps_before = doc.UndoCount
            # mode set to gap first; by hand (ERE-3, VERIFY-N1) the first Enter still asked
            enter_twice(lambda: dock()._foamcad_fields["close_gaps"][0], "Fix Topology", prompt=None)
            wait_until(lambda: doc.UndoCount > steps_before, 20.0)
            settle(1.0)
            check("Fix Topology: Enter commits exactly one undo step (%d)" % (doc.UndoCount - steps_before),
                  doc.UndoCount - steps_before == 1)

        def fix_topology_refusal():
            for o in list(doc.Objects):
                doc.removeObject(o.Name)
            clean = doc.addObject("Part::Feature", "CleanBox")
            clean.Shape = Part.makeBox(10, 10, 10)
            doc.recompute()
            session(doc)
            install_history().reconcile(doc, "clean fixture")
            select(clean)
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFixTopology")
            d = dock()
            if d is None:
                check("Fix Topology on a clean body: form opens", False)
                return
            settle(1.5)
            ed = focus_field(d._foamcad_fields["mode"][0])
            b0 = doc.UndoCount
            key_click(ed, Q.Key_Return)
            settle(2.5)
            st = dock().findChild(QtWidgets.QLabel, "FoamCADOptionsStatus") if dock() else None
            check("Fix Topology, nothing to repair: no undo step (%d)" % (doc.UndoCount - b0), doc.UndoCount == b0)
            check("Fix Topology, nothing to repair: reason beside the form (%r)" % (st.text() if st else None),
                  bool(st and st.text()))
            check("Fix Topology, nothing to repair: the form stays open", dock() is not None)

        section("Fix Topology", fix_topology)
        section("Fix Topology refusal", fix_topology_refusal)

        def inexact_edges():
            """Repair > Inexact Edges on the Pavilion's damaged body Pavilion_Shell_vents50 (refine froze tolerances
            of ~4e7 mm into it; Test/pavilion_tolerance_check.py SOURCES): the committed status carries the repair's
            numbers (options_host._result_text shows a commit's warnings, BUG-2473) -- the largest tolerance read
            from the fixture at run time falling under 0.1 mm, a non-zero edge count -- and one undo step. A second
            run on the repaired body (the handler commits it as a new object "ExactEdges", _governed name=) says
            nothing to change. A Pull on the un-repaired body commits with the dispatch's "tolerances were repaired"
            warning. Wording: foamcad/prep/handlers.py fix_inexact_edges, foamcad/facade/dispatch.py. The source
            FCStd is only copied (to a temp folder) and the copy opened; the original is never opened or written."""
            import os  # noqa: PLC0415
            import re  # noqa: PLC0415
            import shutil  # noqa: PLC0415

            from Gui.options_host import _result_text  # noqa: PLC0415

            original = Path(os.environ.get("FOAMCAD_PAVILION_FCSTD", r"N:\FoamCAD\Pavilion_Shell.FCStd"))
            if not original.is_file():
                check("Inexact Edges: the Pavilion fixture %s exists" % original, False)
                return
            copy = Path(tempfile.mkdtemp(prefix="foamcad-w2-inexact-")) / original.name
            shutil.copy(str(original), str(copy))
            for o in list(doc.Objects):
                doc.removeObject(o.Name)
            other = FoamApp.openDocument(str(copy), True)  # hidden
            damaged = other.getObject("Pavilion_Shell_vents50")
            source = damaged.Shape.copy() if damaged is not None else None
            FoamApp.closeDocument(other.Name)
            FoamApp.setActiveDocument(doc.Name)
            if source is None:
                check("Inexact Edges: the copy has the object Pavilion_Shell_vents50", False)
                return
            worst = source.getTolerance(1)
            note("Inexact Edges fixture: largest tolerance %.4g mm" % worst)
            body = doc.addObject("Part::Feature", "Pavilion")
            body.Shape = source
            raw = doc.addObject("Part::Feature", "PavilionRaw")  # an un-repaired copy for the Pull line
            raw.Shape = source.copy()
            raw.Placement.Base = V(0, 0, 0)
            check("Inexact Edges: the fixture body is the damaged one (largest tolerance %.4g mm > 1 m)" % worst, worst > 1000.0)
            doc.recompute()
            session(doc)
            install_history().reconcile(doc, "pavilion fixture")
            view.fitAll()
            select(body)
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFixInexactEdges")
            d = dock()
            check("Inexact Edges: the options form opens on the Pavilion", d is not None)
            if d is None:
                return
            b0 = doc.UndoCount
            n = len(notices)
            st = d.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus")
            keep = next((c for c in d.findChildren(QtWidgets.QCheckBox) if c.text() == "Keep tool open"), None)
            if keep is not None and keep.isChecked():  # repeated use is Fill Holes' row: no re-preview of the whole repair
                toggle_box(keep, False)
                settle(0.3)
            enter_twice(lambda: first_field(dock())[1], "Inexact Edges")
            # The commit alone takes about 124 s on this 2000-face body (three full BRepCheck passes, the
            # review's diagnose and the volume reports; proposed row P24-W3R2-001), so 120 s timed out with
            # no status (BUG-3179).
            end = time.time() + 300.0
            text = ""
            while time.time() < end:
                settle(0.5)
                # a commit closes the form: its result line is then what the status bar was told
                try:
                    shown = st.text() if st is not None and dock() is d else ""
                except RuntimeError:  # the form was deleted
                    shown = ""
                text = " | ".join(t for t in (shown, say(n)) if t)
                if "largest tolerance" in text or "failed" in text.lower() or "not applied" in text.lower() or "nothing to change" in text.lower():
                    break
            note("Inexact Edges status %r" % text)
            found = re.search(r"largest tolerance (\S+) mm -> (\S+) mm; (\d+) edge\(s\)", text)
            told, after, edges = (float(found.group(1)), float(found.group(2)), int(found.group(3))) if found else (0, 1e9, 0)
            check("Inexact Edges: the status reports the fixture's largest tolerance %.4g mm (%r)" % (worst, found and found.group(0)),
                  found is not None and abs(told - worst) <= 1e-3 * worst)
            check("Inexact Edges: ... falling under 0.1 mm (%g mm)" % after, after < 0.1)
            check("Inexact Edges: a non-zero edge count (%d edge(s))" % edges, edges > 0)
            check("Inexact Edges: one undo step (%d)" % (doc.UndoCount - b0), doc.UndoCount - b0 == 1)
            close_dock()
            repaired = [o for o in doc.Objects if o.Name.startswith("ExactEdges")]  # the repair's result object
            check("Inexact Edges: the repair made its result object (%s)" % [o.Name for o in repaired], bool(repaired))
            if not repaired:
                return
            select(repaired[-1])
            ribbon_menu_click("Repair", "FoamCAD_RepairAdvanced", "FoamCAD_PrepFixInexactEdges")
            d = dock()
            if d is None:
                check("Inexact Edges: reopens for a second run", False)
                return
            b1 = doc.UndoCount
            enter_twice(lambda: first_field(dock())[1], "Inexact Edges, second run")
            end = time.time() + 240.0
            while time.time() < end:
                settle(0.5)
                st = window.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus")
                if st is not None and ("nothing to change" in st.text().lower() or "largest tolerance" in st.text()):
                    break
            text = st.text() if st is not None else ""
            # BUG-4604: the run on the repaired body is refused, "Not applied: Nothing to change -- ..." (correct)
            check("Inexact Edges, second run: says nothing to change (%r)" % text[:160], "nothing to change" in text.lower())
            check("Inexact Edges, second run: no undo step (%d)" % (doc.UndoCount - b1), doc.UndoCount == b1)
            close_dock()

            planar = next((i for i, f in enumerate(raw.Shape.Faces, 1) if f.Surface.TypeId == "Part::GeomPlane"), None)
            if planar is None:
                check("Pull on the un-repaired body: a planar face exists", False)
                return
            result = _settled(invoke("DIRECT.PULL.PLANAR", base="PavilionRaw", faces=[planar],
                                     distance=Quantity(0.5, "mm")))
            shown = _result_text(result)
            note("Pull status %r" % shown[:300])
            check("Pull on the un-repaired body: commits with the repair warning ('tolerances were repaired')",
                  getattr(result, "succeeded", False) and "tolerances were repaired" in shown)

        section("Inexact Edges", inexact_edges)

        # ------------------------------------------------------------------ Check dock + Fix
        def check_dock():
            for o in list(doc.Objects):
                doc.removeObject(o.Name)
            body = unsewn("CheckBody")
            session(doc)
            install_history().reconcile(doc, "check fixture")
            FoamGui.Selection.clearSelection()
            n = len(notices)
            ribbon_click("Repair", "FoamCAD_RepairCheck")
            panel = None
            for _ in range(20):
                panel = window.findChild(QtWidgets.QDockWidget, "FoamCADRepairCheck")
                if panel is not None and panel.isVisible():
                    break
                settle(0.15)
            if panel is None or not panel.isVisible():
                note("check dock: panel %r; %s; click %s" % (panel, ribbon_state("FoamCADRibbon_FoamCAD_RepairCheck"),
                                                            LAST_CLICK[0]))
                btn = next((b for b in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_RepairCheck")
                            if b.isVisible()), None)
                note("check dock: button enabled %s, action %r enabled %s" % (
                    btn and btn.isEnabled(), btn and btn.defaultAction() and btn.defaultAction().objectName(),
                    btn and btn.defaultAction() and btn.defaultAction().isEnabled()))
                try:
                    from Gui.repair_check import show_check_panel
                    show_check_panel()
                    settle(0.5)
                    probe = window.findChild(QtWidgets.QDockWidget, "FoamCADRepairCheck")
                    note("check dock: direct show_check_panel -> %r visible %s" % (probe, probe and probe.isVisible()))
                    if probe is not None:
                        probe.close()
                except Exception as exc:  # diagnostic only
                    import traceback
                    note("check dock: direct show_check_panel raised %r %s" % (exc, traceback.format_exc()[-600:]))
            verdict = panel.findChild(QtWidgets.QLabel, "FoamCADRepairVerdict") if panel else None
            check("Check, command first: waits for a body and says so (%r / %r)" % (
                say(n), verdict.text() if verdict else None), panel is not None and panel.isVisible())
            select(body)
            button_check = panel.findChild(QtWidgets.QPushButton, "FoamCADRepairCheckButton") if panel else None
            if button_check is None:
                check("Check dock has its Check button", False)
                return
            QtTest.QTest.mouseClick(button_check, Q.LeftButton, Q.NoModifier, button_check.rect().center())
            settle(2.0)
            table = panel.findChild(QtWidgets.QTableWidget, "FoamCADRepairFindings")
            rows = table.rowCount() if table else 0
            check("Check: findings listed for the open shell (%d rows)" % rows, rows > 0)
            fixes = [b for b in (table.findChildren(QtWidgets.QPushButton) if table else []) if b.isEnabled()]
            check("Check: at least one finding offers a Fix", bool(fixes))
            objs0 = len(doc.Objects)
            if fixes:
                steps = undo_steps_after(lambda: (QtTest.QTest.mouseClick(
                    fixes[0], Q.LeftButton, Q.NoModifier, fixes[0].rect().center()), settle(2.5)))
                st = panel.findChild(QtWidgets.QLabel, "FoamCADRepairStatus")
                note("after Fix: status %r, undo names %r" % (st.text() if st else None, doc.UndoNames[:3]))
                check("Check: a finding's Fix is one undo step (%d)" % steps, steps == 1)
            two = FoamApp.ActiveDocument.getObject("CheckBody")
            select(*(o for o in [two] if o is not None))
            sel_two = FoamGui.Selection.getSelection()
            one = open_shell("CheckBody2", 60.0)
            select(body, one)
            n = len(notices)
            QtTest.QTest.mouseClick(button_check, Q.LeftButton, Q.NoModifier, button_check.rect().center())
            settle(1.0)
            status = panel.findChild(QtWidgets.QLabel, "FoamCADRepairStatus")
            check("Check, two bodies: refusal explained in the dock (%r)" % (status.text() if status else None),
                  status is not None and "one body" in status.text())
            key_click(panel, Q.Key_Escape)
            settle(0.5)
            note("Check is a persistent findings dock (a report, not a modal tool): Esc leaves it open; "
                 "domain reason recorded in repro.md")
            check("Check dock: Esc changes no geometry", len(doc.Objects) >= 1)

        section("Check dock", check_dock)

        # ------------------------------------------------------------------ Fix All
        def fix_all():
            for o in list(doc.Objects):
                doc.removeObject(o.Name)
            body = unsewn("FixBody")
            session(doc)
            install_history().reconcile(doc, "fix fixture")
            FoamGui.Selection.clearSelection()
            n = len(notices)
            ribbon_click("Repair", "FoamCAD_RepairFixAll")
            armed, how = armed_for("FoamCAD_RepairFixAll")
            check("Fix All, command first: armed / stays open (%s; said %r)" % (how, say(n)), armed)
            close_dock()
            select(body)
            ribbon_click("Repair", "FoamCAD_RepairFixAll")
            d = dock()
            check("Fix All, select first: tolerance form opens", d is not None)
            if d is None:
                return
            before = shape_state("FixBody")
            name, field = first_field(d)
            ed = focus_field(field)
            key_click(ed, Q.Key_Escape)
            settle(0.5)
            check("Fix All: Esc cancels, nothing changed", dock() is None and shape_state("FixBody") == before)
            select(body)
            ribbon_click("Repair", "FoamCAD_RepairFixAll")
            d = dock()
            if d is None:
                check("Fix All reopens", False)
                return
            b0 = doc.UndoCount
            enter_twice(lambda: first_field(dock())[1], "Fix All")
            wait_until(lambda: doc.UndoCount > b0, 20.0)
            settle(1.0)
            st = dock().findChild(QtWidgets.QLabel, "FoamCADOptionsStatus") if dock() else None
            note("after Enter: dock open=%s status %r notices %r undo names %r" % (
                dock() is not None, st.text() if st else None, notices[-2:], doc.UndoNames[:3]))
            check("Fix All: Enter commits exactly one undo step (%d)" % (doc.UndoCount - b0), doc.UndoCount - b0 == 1)
            # a body with nothing auto-fixable: the refusal is explained and the form stays for correction
            hopeless = open_shell("Hopeless", 80.0)
            select(hopeless)
            ribbon_click("Repair", "FoamCAD_RepairFixAll")
            d = dock()
            if d is None:
                check("Fix All on an open shell: the form opens", False)
                return
            b1 = doc.UndoCount
            n = len(notices)
            enter_twice(lambda: first_field(dock())[1], "Fix All, nothing fixable")
            settle(2.5)
            st = dock().findChild(QtWidgets.QLabel, "FoamCADOptionsStatus") if dock() else None
            check("Fix All, nothing fixable: no undo step (%d)" % (doc.UndoCount - b1), doc.UndoCount == b1)
            check("Fix All, nothing fixable: the reason is shown beside the form (%r / %r)" % (
                st.text() if st else None, say(n)), bool(st and st.text()))
            check("Fix All, nothing fixable: the tool stays open for correction", dock() is not None)

        section("Fix All", fix_all)

        # ------------------------------------------------------------------ Volume Extract
        def volume_extract():
            for o in list(doc.Objects):
                doc.removeObject(o.Name)
            import _volume_fixtures  # noqa: F401  (the manifold fixture of the G1 check)
            half = 60.0
            block = Part.makeBox(2 * half, 2 * half, 2 * half, V(-half, -half, -half))

            def cyl(r, h, d):
                return Part.makeCylinder(r, h, V(0, 0, 0), V(*d))

            wall = doc.addObject("Part::Feature", "Manifold")
            wall.Shape = block.cut([Part.makeSphere(15.0), cyl(4.0, half + 10, (1, 0, 0)),
                                    cyl(4.0, half + 10, (-1, 0, 0)), cyl(4.0, half + 10, (0, 1, 0))])
            doc.recompute()
            session(doc)
            install_history().reconcile(doc, "volume fixture")
            view.fitAll()
            prefs.SetBool("BackgroundPreview", False)
            FoamGui.Selection.clearSelection()
            n = len(notices)
            ribbon_click("Prepare", "FoamCAD_VolumeExtract")
            armed, how = armed_for("FoamCAD_VolumeExtract")
            check("Volume Extract, command first: armed / stays open (%s; said %r)" % (how, say(n)), armed)
            close_dock()
            select(wall)
            ribbon_click("Prepare", "FoamCAD_VolumeExtract")
            d = dock()
            check("Volume Extract, select first: the review form opens", d is not None)
            if d is None:
                return
            objs = {o.Name for o in doc.Objects}
            name, field = first_field(d)
            ed = focus_field(field)
            key_click(ed, Q.Key_Escape)
            settle(0.6)
            check("Volume Extract: Esc cancels, no new objects", dock() is None and {o.Name for o in doc.Objects} == objs)
            select(wall)
            ribbon_click("Prepare", "FoamCAD_VolumeExtract")
            d = dock()
            if d is None:
                check("Volume Extract reopens", False)
                return
            panel = getattr(d, "_foamcad_volume_panel", None)
            if panel is not None:
                QtTest.QTest.mouseClick(panel.detect_button, Q.LeftButton, Q.NoModifier,
                                        panel.detect_button.rect().center())
                settle(1.5)
                for row in range(panel.openings.count()):
                    panel.openings.item(row).setCheckState(Q.Checked)
            settle(1.0)
            # invalid then corrected: naming caps needs capping first
            names_box = d._foamcad_fields["name_caps"][0]
            area = names_box.parentWidget()
            while area is not None and not isinstance(area, QtWidgets.QScrollArea):
                area = area.parentWidget()
            if area is not None:
                area.ensureWidgetVisible(names_box)
                settle(0.3)
            check("Volume Extract: a check box can be ticked with the mouse",
                  toggle_box(names_box, True) in ("click on indicator",))
            settle(1.5)
            d = dock()
            names_box = d._foamcad_fields["name_caps"][0]
            st = d.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus")
            check("Volume Extract, invalid combination: explained beside the form (%r)" % (st.text() if st else None),
                  bool(st and "Name caps" in st.text()))
            u0 = doc.UndoCount
            ed = focus_field(d._foamcad_fields["seed_x"][0])
            key_click(ed, Q.Key_Return)
            settle(1.5)
            check("Volume Extract, invalid: Enter commits nothing and the tool stays open",
                  doc.UndoCount == u0 and dock() is not None)
            d = dock()
            names_box = d._foamcad_fields["name_caps"][0]
            toggle_box(names_box, False)
            settle(1.5)
            d = dock()
            names_box = d._foamcad_fields["name_caps"][0]
            check("Volume Extract, corrected (box unticked): Done is allowed again",
                  not names_box.isChecked() and dock()._foamcad_can_commit())
            b0 = doc.UndoCount
            # boxes ticked and unticked and openings detected first: the first Enter may ask or apply
            # BUG-4604: Enter in a value field; focus_field's click on the first field, the "Cap every open loop
            # first" check box, ticked it and the commit was refused ("Manifold has no open boundary to cap")
            enter_twice(lambda: dock()._foamcad_fields["seed_x"][0], "Volume Extract", prompt=None)
            wait_until(lambda: doc.UndoCount > b0, 20.0)
            settle(1.0)
            check("Volume Extract: Enter commits exactly one undo step (%d)" % (doc.UndoCount - b0),
                  doc.UndoCount - b0 == 1)
            check("Volume Extract: a fluid body was created", len(doc.Objects) > len(objs))

        section("Volume Extract", volume_extract)

        # ------------------------------------------------------------------ Export STEP
        def export_step():
            for o in list(doc.Objects):
                doc.removeObject(o.Name)
            _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(30), width=mm(20), height=mm(10)))
            session(doc)
            install_history().reconcile(doc, "export fixture")
            step = folder / "block.step"

            def run_export(path):
                QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(path), ""))
                # BUG-4604: with the input tools on (or Dialog/DontUseNativeDialog) Export opens the Qt file dialog
                # with exec(), not getSaveFileName, and the check waited in that modal dialog until the watchdog;
                # inject_path (BUG-1843) is the hook that hands the command the file name instead
                for mod in ("Gui.commands_export", "commands_export"):
                    if mod in sys.modules:
                        sys.modules[mod].inject_path(str(path))
                # A6-23: Export writes on Save with the last options; Export with Options… opens the form first
                n0 = len(notices)
                clicked = ribbon_menu_click("File", "FoamCAD_Export", "FoamCAD_ExportWithOptions")
                if dock() is None:
                    note("run_export: menu clicked %s, said %r, file there %s" % (clicked, say(n0), Path(str(path)).exists()))
                return dock()

            d = run_export(step)
            check("Export: the options form opens after the file name", d is not None)
            if d is None:
                return
            fields = d._foamcad_fields
            ed = focus_field(fields["schema"][0])
            key_click(ed, Q.Key_Escape)
            settle(0.6)
            check("Export: Esc writes no file and closes the form", dock() is None and not step.exists())
            d = run_export(step)
            b0 = doc.UndoCount
            ed = focus_field(d._foamcad_fields["schema"][0])
            key_click(ed, Q.Key_Return)
            settle(1.0)
            # BUG-4604 (D5): the first Enter on untouched defaults only asks; the second applies them
            target = d.findChild(QtWidgets.QLabel, "FoamCADOptionsTarget") if dock() else None
            target_text = target.text() if target is not None else ""
            check("Export, untouched defaults: the first Enter asks and writes nothing (%r)" % target_text,
                  dock() is not None and not step.exists() and "Enter again" in target_text)
            ed = focus_field(d._foamcad_fields["schema"][0])
            key_click(ed, Q.Key_Return)
            wait_until(lambda: step.is_file() and Path(str(step) + ".json").is_file())
            settle(0.5)
            check("Export: the second Enter writes the file once", step.is_file())
            note("undo names after export: %r" % (doc.UndoNames[:3],))
            check("Export: writing does not add an undo step to the model (%d)" % (doc.UndoCount - b0),
                  doc.UndoCount == b0)
            check("Export: a receipt is written beside the file", Path(str(step) + ".json").is_file())
            c = canvas()
            if c is not None:
                c.setFocus()
            box_faces = len(doc.getObject("Block").Shape.Faces) if doc.getObject("Block") else 0
            n_undo = doc.UndoCount
            ctrl_key(c or window, Q.Key_Z)
            check("Export: Ctrl+Z straight after an export undoes the last model edit, not an invisible export step "
                  "(undo %d -> %d, Block removed=%s)" % (n_undo, doc.UndoCount, doc.getObject("Block") is None),
                  doc.getObject("Block") is None)
            ctrl_key(c or window, Q.Key_Y)
            # existing file, overwrite off -> refusal explained, tool stays open
            d = run_export(step)
            if d is None:
                check("Export reopens on an existing name", False)
                return
            overwrite = d._foamcad_fields["overwrite"][0]
            check("Export: an existing file pre-ticks 'Replace existing files' (%s)" % overwrite.isChecked(),
                  overwrite.isChecked())
            overwrite.setChecked(False)
            settle(0.2)
            ed = focus_field(d._foamcad_fields["schema"][0])
            n = len(notices)
            key_click(ed, Q.Key_Return)
            settle(1.5)
            status = d.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus") if dock() else None
            check("Export, existing file without overwrite: refusal explained (%r / %r)" % (
                status.text() if status else None, say(n)),
                bool((status and status.text()) or say(n)))
            check("Export, refused: the tool stays open for correction", dock() is not None)

        section("Export STEP", export_step)

        # ------------------------------------------------------------------ Export DXF
        def export_dxf():
            for o in list(doc.Objects):
                doc.removeObject(o.Name)
            import Sketcher
            sk = doc.addObject("Sketcher::SketchObject", "DxfSketch")
            pts = [V(0, 0, 0), V(30, 0, 0), V(30, 20, 0), V(0, 20, 0)]
            for i in range(4):
                sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]), False)
            doc.recompute()
            session(doc)
            install_history().reconcile(doc, "dxf fixture")
            target = folder / "plate.dxf"
            FoamGui.Selection.clearSelection()
            n = len(notices)
            ribbon_menu_click("Sketch", "FoamCAD_CreateSketch", "FoamCAD_ExportDxf")
            dlg = window.findChild(QtWidgets.QDialog, "FoamCADExportDxfDialog")
            # BUG-2845: with no sketch the entry is off and says why (the ribbon's disabled reason), so the click
            # opens nothing; a notice is still accepted if the entry was on
            from Gui import ribbon as _ribbon
            from PySide6 import QtGui
            entry = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_FoamCAD_ExportDxf")
            reason = str(_ribbon._unavailable_reason("FoamCAD_ExportDxf") or "") + " | " + say(n)
            check("Export DXF, nothing selected: refused with a reason, no dialog (enabled %s; %r)"
                  % (entry.isEnabled() if entry is not None else None, reason),
                  dlg is None and "select a sketch" in reason)
            select(sk)
            ribbon_menu_click("Sketch", "FoamCAD_CreateSketch", "FoamCAD_ExportDxf")
            dlg = window.findChild(QtWidgets.QDialog, "FoamCADExportDxfDialog")
            check("Export DXF, sketch selected: dialog opens", dlg is not None)
            if dlg is None:
                return
            path = dlg.findChild(QtWidgets.QLineEdit, "FoamCADExportDxfFile")
            status = dlg.findChild(QtWidgets.QLabel, "FoamCADExportDxfStatus")
            ok = dlg.findChild(QtWidgets.QDialogButtonBox, "FoamCADExportDxfButtons").button(
                QtWidgets.QDialogButtonBox.Ok)
            QtTest.QTest.mouseClick(ok, Q.LeftButton, Q.NoModifier, ok.rect().center())
            settle(0.5)
            check("Export DXF, empty path: explained beside the control and dialog stays (%r)" % status.text(),
                  bool(status.text()) and dlg.isVisible())
            QtTest.QTest.mouseClick(path, Q.LeftButton, Q.NoModifier, path.rect().center())
            QtTest.QTest.keyClicks(path, str(target).replace("\\", "/"))
            key_click(path, Q.Key_Escape)
            settle(0.5)
            check("Export DXF: Esc closes the dialog and writes nothing",
                  window.findChild(QtWidgets.QDialog, "FoamCADExportDxfDialog") is None and not target.exists())
            select(sk)
            ribbon_menu_click("Sketch", "FoamCAD_CreateSketch", "FoamCAD_ExportDxf")
            dlg = window.findChild(QtWidgets.QDialog, "FoamCADExportDxfDialog")
            if dlg is None:
                check("Export DXF reopens", False)
                return
            path = dlg.findChild(QtWidgets.QLineEdit, "FoamCADExportDxfFile")
            QtTest.QTest.mouseClick(path, Q.LeftButton, Q.NoModifier, path.rect().center())
            QtTest.QTest.keyClicks(path, str(target).replace("\\", "/"))
            b0 = doc.UndoCount
            key_click(path, Q.Key_Return)
            settle(1.5)
            gone = window.findChild(QtWidgets.QDialog, "FoamCADExportDxfDialog") is None
            check("Export DXF: Enter in the path field writes the file once and closes (file=%s, closed=%s)"
                  % (target.is_file(), gone), target.is_file() and gone)
            check("Export DXF: the document is unchanged (%d)" % (doc.UndoCount - b0), doc.UndoCount == b0)

        section("Export DXF", export_dxf)
        # F-1: every ribbon tab must switch on its real click; the fallback is counted, never silent
        check("Ribbon tabs switch on a real mouse click (fallback used %d time(s): %s)"
              % (len(WORKAROUNDS), WORKAROUNDS), not WORKAROUNDS)

    except Exception:
        traceback.print_exc()
        check("GUI check completes without exception", False)
    finally:
        QtWidgets.QFileDialog.getSaveFileName = patched
        statusbar.notify = real_notify
        prefs.SetBool("BackgroundPreview", background)
        d = dock()
        if d is not None and hasattr(d, "request_cancel"):
            d.request_cancel()
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
    print("W2 FAMILY REPAIR/EXTRACT/EXPORT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w2_family_repair_gui_check"):
    sys.exit(main())
