# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, H118 item 2: ``view_capture`` never answers with a noisy picture as a success.

With shadows and ambient occlusion on, both targets are taken while the FoamCAD window is seen, covered by another
window, hidden by another program (as Erevnaa.AI hides the window of a tab that is not in front), hidden and resized,
hidden by Qt and minimised, and with the 3D view behind another tab; anti-aliasing off, on, and changed after the view
was opened. Before each capture the camera is turned, so a frame of before is told from a new one. A picture is
compared with those of the seen window taken with effects and without; a refusal must give a reason and no file.
Run: Distribution/gui_evidence.py --script Test/h118_pictures_gui_check.py --json <out>
"""
import ctypes
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import (App, Gui, OUT, QtGui, QtWidgets, add_sun, box, check, finish,  # noqa: E402
                                gl_viewport, new_doc, note, scene_set, settle, top_view, wait_effects)
from PySide6 import QtCore  # noqa: E402

from Gui.agent_session import capture_view  # noqa: E402

VIEW = "User parameter:BaseApp/Preferences/View"
SIZE = (640, 480)
LIMIT = 6.0  #: mean RGB difference (sum of three channels) of two pictures of the same thing
user32 = ctypes.windll.user32
user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
SW_HIDE, SW_SHOWNA, NO_Z_NO_ACTIVATE = 0, 8, 0x0014


def difference(a, b, area=None):
    """Mean |RGB| difference of two pictures at every fourth pixel; None when their sizes differ."""
    if a.isNull() or b.isNull() or a.size() != b.size():
        return None
    x0, y0, x1, y1 = area or (0, 0, a.width(), a.height())
    total = count = 0
    for x in range(x0 + 2, x1 - 2, 4):
        for y in range(y0 + 2, y1 - 2, 4):
            p, q = a.pixel(x, y), b.pixel(x, y)
            total += sum(abs((p >> s & 255) - (q >> s & 255)) for s in (0, 8, 16))
            count += 1
    return round(total / max(count, 1), 2)


def take(doc, target, path):
    """(reply, refusal) of one capture from an isometric camera after a frame from the top was shown."""
    path.unlink(missing_ok=True)
    view = Gui.getDocument(doc.Name).mdiViewsOfType("Gui::View3DInventor")[0]
    view.viewTop()
    settle(300)
    asked = {"path": str(path), "target": target, "view": "iso", "fit": True}
    if target == "view":
        asked.update(width=SIZE[0], height=SIZE[1])
    try:
        return capture_view(doc, asked), None
    except Exception as exc:  # noqa: BLE001 - the refusal is what is looked at
        return None, "%s" % exc


def view_area(doc, picture):
    """The 3D view's part of a picture of the window, without the navigation cube on its right and the edges."""
    gl = gl_viewport(Gui.getDocument(doc.Name).mdiViewsOfType("Gui::View3DInventor")[0])
    window = Gui.getMainWindow()
    ratio = picture.width() / window.width()
    at = gl.mapTo(window, QtCore.QPoint(0, 0))
    return tuple(int(v * ratio) for v in (at.x() + 5, at.y() + 5, at.x() + 0.8 * gl.width(), at.y() + gl.height() - 5))


def one_case(tag, setting, opened_with):
    group = App.ParamGet(VIEW)
    group.SetInt("AntiAliasing", opened_with)
    new_doc("Spare")  # the next view opened keeps the anti-aliasing of the one before
    doc = new_doc("H118" + tag)
    box(doc, "Ground", -100, -100, -1, 200, 200, 1)
    box(doc, "Box", -10, -10, 0, 40, 20, 40)
    add_sun(azimuth=270.0, elevation=45.0)
    view = top_view(doc)
    window = Gui.getMainWindow()
    group.SetInt("AntiAliasing", setting)
    gl = gl_viewport(view)
    gl.makeCurrent()
    samples = gl.context().functions().glGetIntegerv(0x80A9)  # GL_SAMPLES of the view's own frame
    gl.doneCurrent()
    check((samples > 0) == (opened_with > 0), "%s: fixture: the view has %s samples" % (tag, samples))
    clean = {}
    for target in ("view", "window"):
        path = OUT / ("%s-clean-%s.png" % (tag, target))
        reply, refusal = take(doc, target, path)
        clean[target] = [QtGui.QImage(str(path))]
        check(reply is not None, "%s: a clean picture of the %s without effects %s" % (tag, target, refusal or ""))
    scene_set(shadows=True, shadow_darkness=0.8, ambient_occlusion=True)
    check(wait_effects(view, {"shadows", "ambient_occlusion"}), "%s: shadows and ambient occlusion on" % tag)

    for state, (enter, leave) in states(window).items():
        enter()
        settle(700)
        gl = gl_viewport(view)
        handle = window.windowHandle()
        note("%s %s: window shown by Qt %s, by Windows %s, exposed %s; view shown %s" % (
            tag, state, window.isVisible(), bool(user32.IsWindowVisible(int(window.winId()))),
            handle.isExposed() if handle else None, gl.isVisible()))
        try:
            for target in ("view", "window"):
                path = OUT / ("%s-%s-%s.png" % (tag, state, target))
                reply, refusal = take(doc, target, path)
                label = "%s %s: target %s" % (tag, state, target)
                if reply is None:
                    note("%s refused: %s" % (label, refusal))
                    check(len(refusal) > 20 and not path.exists() and target == "window"
                          and state in ("minimised", "qthidden"),
                          label + " gives the reason and no file")
                    continue
                picture = QtGui.QImage(str(path))
                area = view_area(doc, picture) if target == "window" else None
                if target == "view" and state == "behind":  # a small view: the navigation cube is in its frame
                    area = (0, 0, int(SIZE[0] * 0.6), SIZE[1])
                if state == "shown" and 1 < (difference(picture, clean[target][0], area) or 0) < 30:
                    clean[target].append(picture)
                found = [difference(picture, other, area) for other in clean[target]]
                if state == "resized" and target == "window":
                    found = [None]  # another size: looked at by eye, and in the view alone
                    check(picture.width() < clean[target][0].width(), label + " has the new size")
                note("%s: differs %s from without / with effects; effects %s; %s" % (
                    label, found, reply["effects"], reply["effects_note"]))
                if state == "behind" and target == "window":  # the area's height may have changed since the start
                    behind = (path, area)
                elif found != [None]:
                    near = [d for d in found if d is not None]
                    if state == "shown":
                        check(1 < near[0] < 30, label + " shows the effects, and no noise")
                    else:
                        limit = LIMIT if state != "behind" else 10.0  # a small frame, enlarged: coarser edges
                        check(near and min(near) < limit, label + " is a clean picture of the camera asked for")
                # hosted (EREVNAA_HOSTED), a minimised window comes back by itself: then it is a seen one
                if state in ("hidden", "resized", "qthidden") or window.isMinimized():
                    text = reply["effects_note"] or ""
                    check("left out" in text and "shadows" in text, label + " says the effects were left out")
        finally:
            leave()
            settle(700)
    path = OUT / ("%s-after-window.png" % tag)
    take(doc, "window", path)
    found = difference(QtGui.QImage(str(behind[0])), QtGui.QImage(str(path)), behind[1])
    check(found is not None and found < LIMIT, "%s behind: target window is as with the view in front (%s)"
          % (tag, found))
    path = OUT / ("%s-after-view.png" % tag)
    take(doc, "view", path)
    found = difference(QtGui.QImage(str(path)), clean["view"][-1])
    check(found is not None and found < LIMIT, "%s: shown again, the effects are in the picture (%s)" % (tag, found))
    scene_set(shadows=False, ambient_occlusion=False)


def states(window):
    hwnd = int(window.winId())
    cover, front_doc = [], []

    def covered():
        top = QtWidgets.QWidget(None, QtCore.Qt.WindowType.Tool | QtCore.Qt.WindowType.WindowStaysOnTopHint
                                | QtCore.Qt.WindowType.FramelessWindowHint)
        top.setStyleSheet("background: #308030")
        top.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)
        top.setGeometry(window.screen().geometry())
        # no picture of FoamCAD shows a splash screen: it stands in for a window of another program
        top.setWindowFlag(QtCore.Qt.WindowType.SplashScreen, True)
        top.show()
        cover.append(top)

    def resized():
        window.showNormal()
        settle(300)
        user32.ShowWindow(hwnd, SW_HIDE)
        user32.SetWindowPos(hwnd, None, 60, 60, 1150, 760, NO_Z_NO_ACTIVATE)

    def back():
        user32.ShowWindow(hwnd, SW_SHOWNA)
        window.showMaximized()

    def behind():
        front_doc.append(App.newDocument("InFront"))
        settle(300)

    def front():
        App.closeDocument(front_doc.pop().Name)

    return {
        "shown": (lambda: None, lambda: None),
        "covered": (covered, lambda: cover[-1].close()),
        "hidden": (lambda: user32.ShowWindow(hwnd, SW_HIDE), lambda: user32.ShowWindow(hwnd, SW_SHOWNA)),
        "resized": (resized, back),
        "qthidden": (window.hide, window.showMaximized),
        "minimised": (window.showMinimized, window.showMaximized),
        "behind": (behind, front),
    }


def run():
    Gui.getMainWindow().showMaximized()
    settle(500)
    group = App.ParamGet(VIEW)
    kept = group.GetInt("AntiAliasing", 0)
    try:
        one_case("Off", 0, 0)
        one_case("On", 3, 3)
        one_case("TurnedOff", 0, 3)
        one_case("TurnedOn", 3, 0)
    finally:
        group.SetInt("AntiAliasing", kept)


try:
    run()
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check(False, "raised %r" % exc)
finally:
    finish("H118 PICTURES GUI CHECK")
