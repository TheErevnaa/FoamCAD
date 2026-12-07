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
    def __init__(self, log, zoom):
        self.log, self.zoom = log, zoom
        viewport = types.SimpleNamespace(repaint=lambda: log.append(("paint", zoom.value)))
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
        group = types.SimpleNamespace(GetString=lambda *a: "", SetString=lambda *a: None)
        app = types.SimpleNamespace(ParamGet=lambda path: group)
        with patch_modules({"FoamApp": app}), \
                mock.patch.object(rig, "effects_in", return_value=["shadows"]), \
                mock.patch.object(navigation, "resume_now", lambda v: None), \
                mock.patch.object(navigation, "held", contextlib.nullcontext), \
                mock.patch.object(capture, "_zoom_field", return_value=("height", zoom)), \
                mock.patch.object(capture, "_fit", lambda *a: None):
            capture.grab(view, "x.png", 1400, 1820, "Current")
        steps = [(step, round(value, 6)) for step, value in log]
        self.assertIn(("paint", 156.0), steps)
        self.assertLess(steps.index(("paint", 156.0)), steps.index(("save", 156.0)))
        self.assertEqual(zoom.value, 120.0)


if __name__ == "__main__":
    unittest.main()
