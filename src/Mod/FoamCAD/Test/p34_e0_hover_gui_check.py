# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-034 E0 (D16, tool explanations on hover), BUG-4705 and BUG-4713.

    python Distribution/gui_evidence.py --script Test/p34_e0_hover_gui_check.py

- Ribbon: on every tab, live buttons with a written purpose carry the tool's name, its shortcut where it has one,
  the purpose line and "F1: more" in their tip. F1 over Pull opens the help box with the purpose line. With a tip
  up, a click on a face in the 3D view still picks the face.
- Panels (Pull, Fillet, Auto-Classify, Projected View, Sketch Fillet): one visible line of at most 14 words, the
  full text in that line's tip and in the tip of the tool's name. With "Show tool guidance in panels" on, the full
  text is the visible line and there is no tip. Defeature's warning (Apply DELETES) is visible in both states.
- BUG-4705: Projected View with a typed Gap, Undo with the panel open, then one click on Done: the panel says what
  Done will do and Done adds the view (it does not sit there doing nothing).
- BUG-4713: in a 900 px wide window with Pull open, a warning raises no bubble over the panel, the widget under
  Done's centre is Done, and the first click applies. The same for Subtract Obstacle's first Done.
"""
import html
import sys
import time
from pathlib import Path

import Part
import Sketcher
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_live  # noqa: E402 - BUG-4533
from job_wait import resolve, wait_idle  # noqa: E402
from p28_sr2_gui_common import App, Gui, check, finish, new_doc, note, settle, view_of  # noqa: E402
from Gui import command_help, drawing_panels, input_tools, options_host, sketch_fillet, statusbar  # noqa: E402
from Gui import tool_guidance  # noqa: E402
from Gui.commands import invoke  # noqa: E402
from Gui.i18n import tr  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

V = App.Vector
BUBBLE = options_host.BUBBLE_NAME
MAX_WORDS = tool_guidance.PROMPT_MAX_WORDS
PER_TAB = 4


def wait_for(condition, seconds=10.0):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        settle(50)
    return bool(condition())


def plain(rich):
    """A tip's text as the user reads it, on one line."""
    document = QtGui.QTextDocument()
    document.setHtml(rich or "")
    return " ".join(document.toPlainText().split())


def one_line(text):
    return " ".join(str(text or "").split())


def options_dock():
    dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    try:
        return dock if dock is not None and dock.isVisible() and hasattr(dock, "_foamcad_apply_button") else None
    except RuntimeError:  # deleted when its tool closed
        return None


def close_options():
    dock = options_dock()
    if dock is not None:
        dock._foamcad_close()
    wait_for(lambda: options_dock() is None, 5.0)
    settle(200)


def open_tool(command, title, seconds=20.0):
    """Run ``command`` as the ribbon does and give its Options panel, or None."""
    close_options()
    Gui.runCommand(command)
    wait_for(lambda: options_dock() is not None and title in options_dock().windowTitle(), seconds)
    dock = options_dock()
    return dock if dock is not None and title in dock.windowTitle() else None


def ribbon_tabs():
    return Gui.getMainWindow().findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")


def ribbon_button(tab, command):
    tabs = ribbon_tabs()
    for i in range(tabs.count() if tabs is not None else 0):
        if tabs.tabText(i) == tab:
            tabs.setCurrentIndex(i)
    settle(300)
    # The Design tab holds the button twice (the full page and the Compact page, one of them hidden): the one on
    # screen is the one a user hovers. The hidden one's centre lies over another button (Paste).
    found = Gui.getMainWindow().findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + command)
    return next((button for button in found if button.isVisible()), found[0] if found else None)


def bubbles():
    return [w for w in _qt_live.top_level_widgets() if w.isVisible() and w.objectName() == BUBBLE]


def report_text():
    view = Gui.getMainWindow().findChild(QtWidgets.QTextEdit, "Report view")
    return view.toPlainText() if view is not None else ""


def box_doc(name):
    doc = new_doc(name)
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    doc.recompute()
    view = view_of(doc)
    view.setAnimationEnabled(False)
    view.viewAxonometric()
    view.fitAll()
    settle(500)
    return doc, box


def select(doc, name, sub=""):
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, name, sub)
    settle(500)


def narrow(part):
    """Run ``part`` in a 900 px wide window: a notification bubble (about 800 px) reaches over a docked panel."""
    window = Gui.getMainWindow()
    geometry, state = window.geometry(), window.windowState()
    window.showNormal()
    window.setGeometry(0, 30, 900, 1035)
    settle(500)
    try:
        part()
    finally:
        window.setGeometry(geometry)
        window.setWindowState(state)
        settle(300)


def first_done(label, dock, doc):
    """One real click on the panel's Done: nothing lies over it, and it applies (one undo step)."""
    done = dock._foamcad_apply_button
    at = done.mapToGlobal(done.rect().center())
    over = [w.geometry().getRect() for w in bubbles() if w.geometry().contains(at)]
    check(not over, "%s: no notification bubble lies over the panel's Done at %s (%s)" % (label, at.toTuple(), over))
    under = QtWidgets.QApplication.widgetAt(at)
    if under is None:  # another program's window lies there (a shared desktop): what this window has at the point
        window = done.window()
        under = window.childAt(window.mapFromGlobal(at))
    check(under is done or (under is not None and done.isAncestorOf(under)),
          "%s: the widget under Done's centre is Done (%s)" % (label, under.objectName() if under else None))
    undo = doc.UndoCount
    QtTest.QTest.mouseClick(done, QtCore.Qt.MouseButton.LeftButton)
    applied = wait_for(lambda: doc.UndoCount == undo + 1, 60.0)
    wait_idle(60.0)
    settle(300)
    status = ""
    live = options_dock()
    if live is not None:
        status = live._foamcad_status.text()
    check(applied and doc.UndoCount == undo + 1, "%s: the first click on Done applies, one undo step (undo %d -> %d; "
          "status %r)" % (label, undo, doc.UndoCount, status))


# ------------------------------------------------------------------ ribbon tips
def ribbon_tips():
    doc, box = box_doc("P34E0Ribbon")
    select(doc, box.Name)
    settle(1200)  # the ribbon's refresh has run on the selection
    tabs = ribbon_tabs()
    check(tabs is not None, "ribbon: the tab bar is there")
    if tabs is None:
        return
    more = html.escape(tr("F1: more"))
    sampled_tabs, total = 0, 0
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        settle(400)
        name = tabs.tabText(index)
        rows, bad = [], []
        for button in tabs.widget(index).findChildren(QtWidgets.QToolButton):
            action = getattr(button, "_foamcad_action_name", "")
            if not (action and button.isVisible() and button.isEnabled() and tool_guidance.purpose(action)):
                continue
            if any(action == seen for seen, _tip in rows):
                continue
            rows.append((action, button.toolTip()))
            if len(rows) == PER_TAB:
                break
        for action, tip in rows:
            wanted = [("purpose line", html.escape(tr(tool_guidance.purpose(action)))), ("F1: more", more)]
            try:
                shortcut = str(Gui.Command.get(action).getInfo().get("shortcut") or "").strip()
            except Exception:  # noqa: BLE001 - a ui: control is not a command
                shortcut = ""
            if shortcut:
                wanted.append(("shortcut", "(" + html.escape(shortcut) + ")"))
            missing = [what for what, text in wanted if text not in tip]
            if "<b>" not in tip or "</b>" not in tip or tip.index("</b>") - tip.index("<b>") < 4:
                missing.append("name")
            if missing:
                bad.append((action, missing, tip))
        if not rows:
            note("ribbon, %s: no live button with a written purpose on a selected body" % name)
            continue
        sampled_tabs += 1
        total += len(rows)
        check(not bad, "ribbon, %s: %d live buttons carry name, shortcut, purpose line and 'F1: more' (%s)"
              % (name, len(rows), bad or [a for a, _t in rows]))
    check(sampled_tabs * 4 >= tabs.count() * 3,
          "ribbon: buttons were read on %d of %d tabs (%d buttons)" % (sampled_tabs, tabs.count(), total))


def f1_and_picking():
    doc, box = box_doc("P34E0Pick")
    window = Gui.getMainWindow()
    window.raise_()
    window.activateWindow()
    button = ribbon_button("Design", "FoamCAD_Pull")
    check(button is not None, "F1: the Design tab has Pull")
    if button is None:
        return
    at = button.mapToGlobal(button.rect().center())
    QtGui.QCursor.setPos(at)
    hovered = wait_for(QtWidgets.QToolTip.isVisible, 3.0)
    if not hovered:  # the window is not the active one on a shared desktop: put the same tip up
        QtWidgets.QToolTip.showText(at, button.toolTip(), button)
        settle(300)
    note("picking: Pull's tip is up by %s: %r" % ("hover" if hovered else "showText", QtWidgets.QToolTip.text()[:80]))
    check(QtWidgets.QToolTip.isVisible(), "picking: Pull's tip is up")
    Gui.Selection.clearSelection()
    sequence = input_tools._pointer(doc, {"action": "click", "point": [20.0, 15.0, 20.0]})
    wait_for(sequence._done.is_set, 10.0)
    settle(700)
    picked = [(e.Object.Name, tuple(e.SubElementNames)) for e in Gui.Selection.getSelectionEx()]
    check(picked == [(box.Name, ("Face6",))], "picking: with the tip up, a click on the top face picks it (%s)" % picked)
    note("picking: tip still up after the click: %s" % QtWidgets.QToolTip.isVisible())

    Gui.Selection.clearSelection()
    QtGui.QCursor.setPos(at)
    settle(200)
    QtTest.QTest.keyClick(button, QtCore.Qt.Key.Key_F1)

    def help_box():
        box_ = command_help._OPEN[0]
        try:
            return box_ if box_ is not None and box_.isVisible() else None
        except RuntimeError:
            return None

    opened = wait_for(lambda: help_box() is not None, 5.0)
    check(opened, "F1: F1 over Pull opens the help box")
    if opened:
        text = help_box().text()
        line = tr(tool_guidance.purpose("FoamCAD_Pull"))
        check(line in text, "F1: the help box shows Pull's purpose line (%r in %r)" % (line, text[:200]))
        check(len(one_line(text)) > len(line) + 20, "F1: the help box says more than the purpose line")
        help_box().close()
        settle(200)


# ------------------------------------------------------------------ panels
def prompt_row(label, dock, action="", full=False):
    """The panel's explanation: one short visible line with the full text in the tips (guidance off), or the full
    text in the panel (guidance on). Gives (visible line, tip text)."""
    heading = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsHeading")
    prompt = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsPrompt")
    check(heading is not None and prompt is not None and prompt.isVisible(), "%s: the panel has its line" % label)
    if heading is None or prompt is None:
        return "", ""
    shown, tip, head = one_line(prompt.text()), plain(prompt.toolTip()), plain(heading.toolTip())
    if full:
        check(not tip, "%s, guidance on: the visible text has no tip of its own (%r)" % (label, tip[:60]))
        return shown, tip
    check(0 < tool_guidance.words(shown) <= MAX_WORDS,
          "%s: one visible line of at most %d words (%d: %r)" % (label, MAX_WORDS, tool_guidance.words(shown), shown))
    check(len(tip) > len(shown), "%s: the line's tip has the full text (%r)" % (label, tip[:100]))
    check(tip and tip in head, "%s: the tip of the tool's name has the full text too (%r)" % (label, head[:100]))
    if action:
        line = tr(tool_guidance.purpose(action))
        check(line and line in head, "%s: the tip of the tool's name starts with what the tool does (%r)"
              % (label, line))
    return shown, tip


def fillet_note(dock):
    line = tr("Type the radius, then pick corners or two lines.")
    for found in dock.findChildren(QtWidgets.QLabel):
        if found.isVisible() and (one_line(found.text()).startswith(line[:-1])):
            return found
    return None


def sketch_fillet_dock(doc):
    sketch = doc.addObject("Sketcher::SketchObject", "SkFillet")
    corners = [V(60, 0, 0), V(90, 0, 0), V(90, 20, 0), V(60, 20, 0)]
    for i in range(4):
        sketch.addGeometry(Part.LineSegment(corners[i], corners[(i + 1) % 4]), False)
    for i in range(4):
        sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
    doc.recompute()
    Gui.Selection.clearSelection()
    Gui.getDocument(doc.Name).setEdit(sketch.Name)
    settle(800)
    Gui.runCommand("FoamCAD_SketchFillet")

    def dock():
        found = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, sketch_fillet.DOCK_NAME)
        try:
            return found if found is not None and found.isVisible() else None
        except RuntimeError:
            return None

    wait_for(lambda: dock() is not None, 15.0)
    return dock()


def leave_sketch(doc):
    sketch_fillet.close()
    settle(200)
    Gui.getDocument(doc.Name).resetEdit()
    settle(600)


def panels():
    doc, box = box_doc("P34E0Panels")
    parameters = App.ParamGet(tool_guidance.PREF_GROUP)
    before = parameters.GetBool(tool_guidance.PREF_KEY, False)
    parameters.SetBool(tool_guidance.PREF_KEY, False)
    full_texts = {}
    try:
        for label, command, title, target, action in (
                ("Pull", "FoamCAD_Pull", "Pull", "Face6", "FoamCAD_Pull"),
                ("Fillet", "FoamCAD_Fillet", "Fillet", "Edge1", "FoamCAD_Fillet"),
                ("Auto-Classify (BIM)", "FoamCAD_IfcClassify", "Auto-Classify", "", "")):
            select(doc, box.Name, target)
            dock = open_tool(command, title)
            check(dock is not None, "%s: the panel opens" % label)
            if dock is not None:
                full_texts[label] = prompt_row(label, dock, action)[1]
            close_options()

        dock = sketch_fillet_dock(doc)
        check(dock is not None, "Sketch Fillet: the panel opens over a sketch in edit")
        if dock is not None:
            found = fillet_note(dock)
            check(found is not None, "Sketch Fillet: the panel has its line")
            if found is not None:
                shown, tip = one_line(found.text()), plain(found.toolTip())
                check(tool_guidance.words(shown) <= MAX_WORDS, "Sketch Fillet: one visible line of at most %d words "
                      "(%d: %r)" % (MAX_WORDS, tool_guidance.words(shown), shown))
                check(len(tip) > len(shown) + 20,
                      "Sketch Fillet: the line's tip has the full text (%r)" % tip[:120])
                full_texts["Sketch Fillet"] = tip
        leave_sketch(doc)

        select(doc, box.Name)
        Gui.runCommand("FoamCAD_DefeatureRule")
        window = Gui.getMainWindow()

        def warning():
            dock_ = window.findChild(QtWidgets.QDockWidget, "FoamCADDefeatureRule")
            if dock_ is None or not dock_.isVisible():
                return None
            return next((w for w in dock_.findChildren(QtWidgets.QLabel) if "DELETES" in w.text()), None)

        wait_for(lambda: warning() is not None and warning().isVisible(), 15.0)
        found = warning()
        check(found is not None and found.isVisible(), "Defeature: the warning that Apply deletes is in the panel -- %s"
              % [(d.objectName(), d.isVisible(), [w.text() for w in d.findChildren(QtWidgets.QLabel)][-6:])
                 for d in window.findChildren(QtWidgets.QDockWidget, "FoamCADDefeatureRule")])
        if found is not None:
            check(tool_guidance.words(found.text()) <= MAX_WORDS and len(plain(found.toolTip())) > len(found.text()),
                  "Defeature: the warning is one line of at most %d words, the rest in its tip (%r)"
                  % (MAX_WORDS, found.text()))
            window.findChild(QtWidgets.QDockWidget, "FoamCADDefeatureRule").close()
            settle(300)

        # ---- "Show tool guidance in panels" on: the full text is in the panel again
        parameters.SetBool(tool_guidance.PREF_KEY, True)
        select(doc, box.Name, "Face6")
        dock = open_tool("FoamCAD_Pull", "Pull")
        check(dock is not None, "Pull, guidance on: the panel opens")
        if dock is not None:
            shown, _tip = prompt_row("Pull", dock, full=True)
            check(bool(full_texts.get("Pull")) and shown == full_texts["Pull"],
                  "Pull, guidance on: the panel shows the full text (%r)" % shown[:100])
        close_options()
        dock = sketch_fillet_dock(doc)
        if dock is not None:
            texts = [one_line(w.text()) for w in dock.findChildren(QtWidgets.QLabel) if w.isVisible()]
            check(bool(full_texts.get("Sketch Fillet")) and full_texts["Sketch Fillet"] in texts,
                  "Sketch Fillet, guidance on: the panel shows the full text")
        else:
            check(False, "Sketch Fillet, guidance on: the panel opens")
        leave_sketch(doc)
        select(doc, box.Name)
        Gui.runCommand("FoamCAD_DefeatureRule")
        wait_for(lambda: warning() is not None and warning().isVisible(), 15.0)
        found = warning()
        check(found is not None and found.isVisible() and not found.toolTip(),
              "Defeature, guidance on: the warning is in the panel with its full text")
        if found is not None:
            window.findChild(QtWidgets.QDockWidget, "FoamCADDefeatureRule").close()
            settle(300)
    finally:
        parameters.SetBool(tool_guidance.PREF_KEY, before)
        close_options()


# ------------------------------------------------------------------ BUG-4705
def run(operation, **params):
    result = resolve(invoke(operation, **params))
    if result is None or not result.succeeded:
        raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
    wait_idle(60.0)
    return result


def projected_view_after_undo():
    doc, box = box_doc("P34E0Drawing")

    def views():
        return drawing_panels._objects(doc, drawing_panels.VIEW_TYPE)

    sheet = run("DRAWING.NEW_SHEET", name="Sheet").created[0].identifier
    base = run("DRAWING.VIEW.BASE", sheet=sheet, source=[box.Name], direction="front").created[0].identifier
    run("DRAWING.VIEW.PROJECTED", base=base, direction=drawing_panels.M.PROJECTED_VIEWS[0])
    Gui.getDocument(doc.Name).getObject(sheet).doubleClicked()
    settle(1500)
    check(len(views()) == 2, "4705: a sheet with a base view and one projected view (%s)" % views())

    select(doc, base)
    dock = open_tool("FoamCAD_DrawingProjectedView", "Projected View")
    check(dock is not None, "4705: the Projected View panel opens")
    if dock is None:
        return
    prompt_row("Projected View (Drawing)", dock, "FoamCAD_DrawingProjectedView")
    window = Gui.getMainWindow()
    window.raise_()
    window.activateWindow()
    gap = dock._foamcad_fields["gap"][0]
    edit = gap.lineEdit() if hasattr(gap, "lineEdit") else gap
    edit.setFocus()
    typed = wait_for(edit.hasFocus, 3.0)
    edit.selectAll()
    QtTest.QTest.keyClicks(edit, "25")
    settle(300)
    note("4705: Gap typed with the keyboard in the field: %s (%r)" % (typed, edit.text()))

    Gui.runCommand("Std_Undo")
    wait_for(lambda: len(views()) == 1, 15.0)
    settle(1200)  # the panel's own poll has seen the model change
    check(len(views()) == 1, "4705: Undo with the panel open takes the projected view back (%s)" % views())
    same = options_dock()
    check(same is dock, "4705: the panel is still open after the Undo")
    if same is None:
        return
    said = same._foamcad_status.text()
    check(said == options_host.stale_text(True), "4705: the panel says what Done will do (%r)" % said)
    undo = doc.UndoCount
    QtTest.QTest.mouseClick(same._foamcad_apply_button, QtCore.Qt.MouseButton.LeftButton)
    added = wait_for(lambda: len(views()) == 2, 60.0)
    wait_idle(60.0)
    settle(500)
    live = options_dock()
    check(added and doc.UndoCount == undo + 1,
          "4705: one click on Done after the Undo adds the projected view, one undo step (views %s, undo %d -> %d, "
          "panel %s, status %r)" % (views(), undo, doc.UndoCount, "open" if live is not None else "closed",
                                    live._foamcad_status.text() if live is not None else ""))
    close_options()


# ------------------------------------------------------------------ BUG-4713
def warning_under_done():
    doc, box = box_doc("P34E0Bubble")
    check(wait_for(lambda: not bubbles(), 40.0), "4713: no earlier notification is still up")
    select(doc, box.Name, "Face6")
    dock = open_tool("FoamCAD_Pull", "Pull")
    check(dock is not None and "distance" in getattr(dock, "_foamcad_fields", {}), "4713: Pull opens on the top face")
    if dock is None:
        return
    dock._foamcad_fields["distance"][0].setValue(5.0)
    settle(300)
    wait_idle(60.0)
    said = "[FoamCAD] p34 e0 check: a warning while the Pull panel is open"
    statusbar.user_warning(said + "\n")
    settle(1500)
    check(not bubbles(), "4713: a warning with the panel open raises no notification bubble (%s)"
          % [w.geometry().getRect() for w in bubbles()])
    check(said in report_text(), "4713: the warning is in the Report view")
    frame = dock.frameGeometry()
    frame.moveTopLeft(dock.mapToGlobal(QtCore.QPoint(0, 0)))
    App.Console.PrintWarning("[FoamCAD] p34 e0 check: a warning written straight to the console\n")
    # leftovers item 2: the bubble is off the panel from the moment it is on screen (moved as it is shown), not
    # only once the panel's 200 ms poll has run; it is looked at every few ms from the console write on
    sights, end = [], time.monotonic() + 1.5
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        sights.extend(w.geometry() for w in bubbles())
        time.sleep(0.004)
    early = sorted({r.getRect() for r in sights if r.intersects(frame)})
    check(not early, "4713: a bubble raised by a console warning is never seen over the panel (%d sights, over: %s)"
          % (len(sights), early))
    note("4713: bubble after a console warning: %s; panel %s"
         % (sorted({r.getRect() for r in sights}) or "none on screen", frame.getRect()))
    over = [w.geometry().getRect() for w in bubbles() if w.geometry().intersects(frame)]
    check(not over, "4713: a bubble raised by a console warning does not stay over the panel (%s)" % over)
    volume = box.Shape.Volume
    first_done("4713, Pull", dock, doc)
    solids = [o.Shape.Volume for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids]
    check(any(abs(v - (volume + 40 * 30 * 5.0)) < 1e-3 for v in solids),
          "4713: the pull of 5 mm is in the model (%s)" % [round(v, 3) for v in solids])
    close_options()


def subtract_obstacle_first_done():
    doc = new_doc("P34E0Obstacle")
    enclosure = doc.addObject("Part::Box", "Enclosure")
    enclosure.Length = enclosure.Width = enclosure.Height = 100
    obstacle = doc.addObject("Part::Box", "Obstacle")
    obstacle.Length = obstacle.Width = obstacle.Height = 20
    obstacle.Placement.Base = V(40, 40, 40)
    doc.recompute()
    view_of(doc).fitAll()
    settle(500)
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, enclosure.Name)
    Gui.Selection.addSelection(doc.Name, obstacle.Name)
    settle(500)
    dock = open_tool("FoamCAD_SubtractObstacle", "Subtract Obstacle")
    check(dock is not None, "Subtract Obstacle: the panel opens on the enclosure and the obstacle")
    if dock is None:
        return
    settle(1500)  # whatever notice opening raises is up
    wait_idle(120.0)
    note("Subtract Obstacle: bubbles up before Done: %s; status %r"
         % ([w.geometry().getRect() for w in bubbles()], dock._foamcad_status.text()))
    first_done("Subtract Obstacle", dock, doc)
    volumes = sorted(round(o.Shape.Volume, 1) for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids)
    check(any(abs(v - (100.0 ** 3 - 20.0 ** 3)) < 1.0 for v in volumes),
          "Subtract Obstacle: the cut fluid body is in the model (%s)" % volumes)
    close_options()


def warning_under_done_narrow():
    narrow(warning_under_done)


def subtract_obstacle_first_done_narrow():
    narrow(subtract_obstacle_first_done)


try:
    for part in (ribbon_tips, f1_and_picking, panels, projected_view_after_undo, warning_under_done_narrow,
                 subtract_obstacle_first_done_narrow):
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - a part that raises is a failed check; the others still run
            check(False, "%s raised %r" % (part.__name__, exc))
finally:
    finish("p34_e0_hover_gui_check")
