# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 fix lane R: a frame capture wider or taller than the view zooms the camera out, and the view is painted
before the grab. Without anti-aliasing the core's GrabFramebuffer only reads the last painted frame, so a tall
capture came out of the un-zoomed frame (cropped and blown up, the box's shadow outside it). Plain CPython."""
import contextlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import patch_modules  # noqa: E402

from Gui.scene_fx import capture, navigation, rig  # noqa: E402


class _Zoom:
    def __init__(self, value):
        self.value = value

    def getValue(self):
        return self.value

    def setValue(self, value):
        self.value = value


class _View:
    def __init__(self, log, zoom, minimised=False, exposed=True, visible=True):
        self.log, self.zoom = log, zoom
        window = types.SimpleNamespace(deliver=lambda: log.append(("paint", zoom.value)), isMinimized=lambda: minimised,
                                       windowHandle=lambda: types.SimpleNamespace(isExposed=lambda: exposed))
        viewport = types.SimpleNamespace(update=lambda: log.append(("queue", zoom.value)), window=lambda: window,
                                         isVisible=lambda: visible)
        self.graphicsView = lambda: types.SimpleNamespace(viewport=lambda: viewport)

    def getSize(self):
        return (1400, 500)

    def getCameraNode(self):
        return object()

    def redraw(self):
        self.log.append(("redraw", self.zoom.value))

    def saveImage(self, path, width, height, background):
        self.log.append(("save", self.zoom.value))


class FrameCaptureTest(unittest.TestCase):
    def test_a_tall_capture_paints_the_zoomed_frame_before_the_grab(self):
        log, zoom = [], _Zoom(120.0)
        view = _View(log, zoom)
        group = types.SimpleNamespace(GetString=lambda *a: "", SetString=lambda *a: None, GetInt=lambda *a: 3)
        app = types.SimpleNamespace(ParamGet=lambda path: group)
        # BUG-5037: Qt only queues a paint of an OpenGL view; it comes with the window's update request
        qt = types.SimpleNamespace(
            QEvent=type("QEvent", (), {"Type": types.SimpleNamespace(UpdateRequest=77), "__init__": lambda *a: None}),
            QCoreApplication=types.SimpleNamespace(sendEvent=lambda window, event: window.deliver()))
        with patch_modules({"FoamApp": app, "PySide6": types.SimpleNamespace(QtCore=qt), "PySide6.QtCore": qt}), \
                mock.patch.object(rig, "effects_in", return_value=["shadows"]), \
                mock.patch.object(navigation, "resume_now", lambda v: None), \
                mock.patch.object(navigation, "held", contextlib.nullcontext), \
                mock.patch.object(capture, "_zoom_field", return_value=("height", zoom)), \
                mock.patch.object(capture, "_fit", lambda *a: None):
            capture.grab(view, "x.png", 1400, 1820, "Current")
        steps = [(step, round(value, 6)) for step, value in log]
        self.assertIn(("paint", 156.0), steps)
        self.assertLess(steps.index(("queue", 156.0)), steps.index(("paint", 156.0)))
        self.assertLess(steps.index(("paint", 156.0)), steps.index(("save", 156.0)))
        self.assertEqual(zoom.value, 120.0)

    def test_a_minimised_window_is_drawn_offscreen(self):
        # BUG-5073: it paints no frame, and the frame read back was garbage
        log = []
        with patch_modules({"FoamApp": types.SimpleNamespace()}), \
                mock.patch.object(rig, "effects_in", return_value=["shadows"]):
            how = capture.grab(_View(log, _Zoom(120.0), minimised=True), "x.png", 400, 300, "Current")
        self.assertEqual(log, [("save", 120.0)])
        self.assertEqual(how["method"], "offscreen")
        self.assertIn("minimised", how["note"])
        self.assertIn("shadows", how["note"])

    def test_a_hidden_window_is_drawn_offscreen(self):
        # H118: hidden by another program (Erevnaa.AI, for a tab behind another) Qt still calls it visible
        for state in ({"exposed": False}, {"visible": False}):
            log = []
            with self.subTest(state), patch_modules({"FoamApp": types.SimpleNamespace()}), \
                    mock.patch.object(rig, "effects_in", return_value=["shadows"]):
                how = capture.grab(_View(log, _Zoom(120.0), **state), "x.png", 400, 300, "Current")
            self.assertEqual(log, [("save", 120.0)])
            self.assertEqual(how["method"], "offscreen")
            for words in ("is hidden", "shadows", "left out"):
                self.assertIn(words, how["note"])

    def test_anti_aliasing_turned_off_after_the_view_was_opened(self):
        # H118: the core then reads the view's multi-sampled frame directly, which fails: a picture of noise
        for setting, samples, during in ((0, 4, 3), (0, 8, 4), (0, 0, 0), (3, 0, 3)):
            log, zoom, now = [], _Zoom(120.0), {"AntiAliasing": setting}
            view = _View(log, zoom)
            view.saveImage = lambda *a: log.append(now["AntiAliasing"])
            group = types.SimpleNamespace(GetString=lambda *a: "", SetString=lambda *a: None,
                                          GetInt=lambda name, _default: now[name], SetInt=now.__setitem__)
            with self.subTest(setting=setting, samples=samples), \
                    patch_modules({"FoamApp": types.SimpleNamespace(ParamGet=lambda path: group)}), \
                    mock.patch.object(rig, "effects_in", return_value=["shadows"]), \
                    mock.patch.object(navigation, "resume_now", lambda v: None), \
                    mock.patch.object(navigation, "held", contextlib.nullcontext), \
                    mock.patch.object(capture, "_zoom_field", return_value=(None, None)), \
                    mock.patch.object(capture, "_render_now", lambda v: None), \
                    mock.patch.object(capture, "_samples", return_value=samples, create=True), \
                    mock.patch.object(capture, "_fit", lambda *a: None):
                capture.grab(view, "x.png", 400, 300, "Current")
            self.assertEqual(log[-1], during)
            self.assertEqual(now["AntiAliasing"], setting)


if __name__ == "__main__":
    unittest.main()
