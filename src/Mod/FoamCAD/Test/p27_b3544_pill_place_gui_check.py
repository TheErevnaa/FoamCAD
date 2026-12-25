# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3544 (owner D8): the floating value pill is observable and sits beside the handle, off the edited body.

Live Pull on a box's top face at two zoom levels. Oracles:
- ui_state's ``pill`` reports it: visible, ``view_rect`` equal to the widget's own geometry in the 3D view's pixels,
  inside the view, with the handle ``anchor`` and the body's ``model_rect``;
- the pill covers neither the handle's press pixel nor (where the view has room) the edited body's screen box, and
  stays near the handle;
- a placement call without a point leaves it where it is (it used to jump to the top-right corner);
- a window capture (view_capture target=window, ui_state screenshot) shows the pill: its pixels differ from the
  same capture with the pill hidden, and nothing far from it changes.

Run: python Distribution/gui_evidence.py --script Test/p27_b3544_pill_place_gui_check.py
"""
import os
import sys
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import agent_session, input_tools, options_host  # noqa: E402

out = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()) / "foamcad-p27_b3544_pill_place"
out.mkdir(parents=True, exist_ok=True)
failed = []


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if not ok:
        failed.append(label)
    return ok


def overlaps(rect, box, pad=0):
    x, y, w, h = rect
    left, top, right, bottom = box
    return not (x + w + pad < left or x - pad > right or y + h + pad < top or y - pad > bottom)


def mean_diff(a, b, rect):
    x, y, w, h = rect
    total = count = 0
    for px in range(x + 2, x + w - 2, 3):
        for py in range(y + 2, y + h - 2, 3):
            ca, cb = a.pixelColor(px, py), b.pixelColor(px, py)
            total += abs(ca.red() - cb.red()) + abs(ca.green() - cb.green()) + abs(ca.blue() - cb.blue())
            count += 3
    return total / max(count, 1)


doc = App.newDocument("Bug3544Pill")
box = doc.addObject("Part::Box", "Box")
box.Length, box.Width, box.Height = 30, 10, 10
doc.recompute()
view = Gui.activeDocument().activeView()
view.viewAxonometric()
view.fitAll()
QtTest.QTest.qWait(300)
Gui.Selection.clearSelection()
Gui.Selection.addSelection(doc.Name, box.Name, "Face6")
options_host.save_options("Pull", {})
Gui.runCommand("FoamCAD_Pull")
QtTest.QTest.qWait(600)
dock = options_host._find()
handle = getattr(dock, "_foamcad_handle", None)
pill = getattr(handle, "pill", None)
check(pill is not None and pill.widget is not None, "Pull opens with a floating pill")

models = []
for level, zoom_out in (("fit", 1.0), ("zoomed out", 2.5)):
    if zoom_out != 1.0:  # the camera itself: the pill must follow it (Std_ViewZoomOut did nothing in a script)
        camera = view.getCameraNode()
        if hasattr(camera, "height"):
            camera.height.setValue(camera.height.getValue() * zoom_out)
        else:
            camera.heightAngle.setValue(min(2.5, camera.heightAngle.getValue() * zoom_out))
        QtTest.QTest.qWait(400)
    QtTest.QTest.qWait(500)
    state = input_tools._state(doc, {})
    row = state.get("pill")
    if row is not None and row.get("model_rect") is not None:
        models.append(row["model_rect"])
        if len(models) == 2:
            check(models[0] != models[1], level + ": the camera really zoomed (the body's box changed)", models)
    print("   %s: pill %r" % (level, row), flush=True)
    print("   %s: handles %r" % (level, [(h.get("id"), h.get("pixel")) for h in state.get("handles", [])]), flush=True)
    if not check(row is not None and row.get("visible"), level + ": ui_state reports the pill visible"):
        continue
    viewport = input_tools._view_widgets(doc)[1]
    at = pill.widget.mapTo(viewport, QtCore.QPoint(0, 0)) if pill.widget.parentWidget() is not viewport \
        else pill.widget.pos()
    own = [at.x(), at.y(), pill.widget.width(), pill.widget.height()]
    check(row["view_rect"] == own, level + ": view_rect is the widget's own geometry in view pixels",
          "%r vs %r" % (row["view_rect"], own))
    corner = pill.widget.mapToGlobal(QtCore.QPoint(0, 0))
    check(row["global_rect"][:2] == [corner.x(), corner.y()], level + ": global_rect is on the desktop")
    check(row.get("inside_view"), level + ": the pill is inside the view")
    check(row.get("objectName") == "FoamCADFloatingPill" and row.get("value_box") == "FoamCADFloatingPillValue",
          level + ": names the pill and its value box")
    anchor, model = row.get("anchor"), row.get("model_rect")
    check(anchor is not None and model is not None, level + ": anchor and model_rect reported")
    if anchor is None or model is None:
        continue
    presses = [h["pixel"] for h in state.get("handles", []) if h.get("pixel")]
    check(not any(overlaps(row["view_rect"], (px, py, px, py), 6) for px, py in presses),
          level + ": the pill covers no handle press pixel", presses)
    x, y, w, h = row["view_rect"]
    room = (model[1] >= h + 30 or viewport.height() - model[3] >= h + 30
            or model[0] >= w + 30 or viewport.width() - model[2] >= w + 30)
    if room:
        check(not overlaps(row["view_rect"], model), level + ": the pill is off the edited body's screen box",
              "pill %r body %r" % (row["view_rect"], model))
    else:
        print("   %s: the body fills the view; no off-body spot exists" % level, flush=True)
        if level == "zoomed out":
            check(False, level + ": the zoomed-out view leaves room beside the body", model)
    gap = max(x - anchor[0], anchor[0] - (x + w), y - anchor[1], anchor[1] - (y + h), 0)
    check(gap <= 260, level + ": the pill stays beside the handle", "gap %r px" % gap)
    before = pill.widget.pos()
    pill.update_position()
    QtTest.QTest.qWait(100)
    check(pill.widget.pos() == before, level + ": a call without a point does not move the pill",
          "%r -> %r" % (before, pill.widget.pos()))

    # Window capture shows the pill (the scene render used to cover it).
    window = Gui.getMainWindow()
    shown = agent_session.grab_widget(window).toImage()
    pill.widget.hide()
    QtTest.QTest.qWait(150)
    hidden = agent_session.grab_widget(window).toImage()
    pill.widget.show()
    QtTest.QTest.qWait(150)
    ratio = shown.devicePixelRatio()
    top_left = pill.widget.mapTo(window, QtCore.QPoint(0, 0))
    in_window = [round(top_left.x() * ratio), round(top_left.y() * ratio),
                 round(pill.widget.width() * ratio), round(pill.widget.height() * ratio)]
    shown.save(str(out / ("%s-window.png" % level.replace(" ", "-"))))
    diff = mean_diff(shown, hidden, in_window)
    check(diff > 15, level + ": the window capture paints the pill", "mean diff %.1f in %r" % (diff, in_window))
    far = [8, 8, 60, 30]  # the window's top-left corner (menu/ribbon), far from the pill
    check(mean_diff(shown, hidden, far) < 2, level + ": the rest of the capture is unchanged")

handle_dock = options_host._find()
if handle_dock is not None:
    QtTest.QTest.keyClick(Gui.getMainWindow(), QtCore.Qt.Key_Escape)
    QtTest.QTest.qWait(300)
App.closeDocument(doc.Name)
print("BUG-3544 PILL: %s failures" % len(failed), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
