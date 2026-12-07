# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2226 (R30 part B G1e), plain CPython: the G1e gate compares two frames taken from the same camera.

R30 found 164,104 (pavilion) and 181,522 (plate900) pixels differing between the vertex-array and the per-corner face
draw. Lane H run 4 probe h12 (ERE-3, R30 build) showed the per-corner draw against itself differs by the same 164,104
pixels in the gate's sequence and 0 with the camera animation stopped: view.setCameraOrientation starts a 500 ms camera
animation (UseNavigationAnimations, AnimationDuration), the last one of the gate's turn still ran, and it moved the
camera 36 degrees after setCamera restored it, so the second frame showed another view. The gate now stops the
animation before restoring the camera. Here gate_g1e runs against a view whose animation behaves that way.

R31 G1e: with UseVBO on, the shape drew from its vertex buffer in both runs (0 array draws, frames equal by
construction). The gate now compares the two draws with UseVBO off and turns it back on afterwards."""
import ast
import pathlib
import types
import unittest

GATE = pathlib.Path(__file__).resolve().parent / "async_display_gui_check.py"


class AnimatedView:
    """setCameraOrientation starts an animation that sets the orientation once 0.5 s of pumping have passed, whatever
    setCamera did in between (Gui::NavigationAnimator); stopAnimating cancels it."""

    def __init__(self):
        self.orientation = 0.0
        self.animation = None  # [target, seconds left]
        self.clock = 0.0

    def getCamera(self):
        return "camera at %.1f" % self.orientation

    def setCamera(self, text):
        self.orientation = float(text.split()[-1])

    def getCameraOrientation(self):
        return Rotation(self.orientation)

    def setCameraOrientation(self, rotation):
        self.animation = [rotation.angle, 0.5]

    def stopAnimating(self):
        self.animation = None

    def advance(self, seconds):
        if self.animation is not None:
            self.animation[1] -= seconds
            if self.animation[1] <= 0:
                self.orientation, self.animation = self.animation[0], None

    def redraw(self):
        pass


class Rotation:
    def __init__(self, angle, *_):
        self.angle = angle

    def __mul__(self, other):
        return Rotation(self.angle + other.angle)


class Params:
    def __init__(self, vbo):
        self.vbo = vbo
        self.history = []

    def GetBool(self, name, default):  # noqa: N802 - FoamApp parameter API
        return self.vbo if name == "UseVBO" else default

    def SetBool(self, name, value):  # noqa: N802
        if name == "UseVBO":
            self.vbo = value
            self.history.append(value)


def run_gate(view, params=None):
    checks = []
    arrays = {"on": True, "draws": 0}
    params = params or Params(False)

    def pump(seconds, until=None):
        view.advance(seconds)

    def frame_of(v):
        v.redraw()
        pump(0.5)
        if params.vbo:  # a big shape draws from its buffer: neither path
            return "buffer frame at %.1f" % v.orientation
        if arrays["on"]:
            arrays["draws"] += 1
        return "frame at %.1f" % v.orientation

    class Stamp:
        passes = [1.0]

        def attach(self):
            return self

        def detach(self):
            pass

    namespace = {
        "FoamGui": types.SimpleNamespace(ActiveDocument=types.SimpleNamespace(ActiveView=view)),
        "FoamApp": types.SimpleNamespace(Rotation=lambda _axis, angle: Rotation(angle), Vector=lambda *a: None,
                                         ParamGet=lambda _path: params),
        "PartGui": types.SimpleNamespace(setFaceArrays=lambda on: arrays.update(on=on)),
        "find": lambda obj, name: types.SimpleNamespace(touch=lambda: None),
        "stats": lambda: {"array_draws": arrays["draws"]},
        "frame_of": frame_of, "pump": pump, "RenderStamp": Stamp,
        "differing_pixels": lambda a, b: 0 if a == b else 1,
        "check": lambda label, ok: checks.append((label, ok)),
        "print": lambda *a, **k: None,
    }
    tree = ast.parse(GATE.read_text(encoding="utf-8"))
    keep = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "gate_g1e"]
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(GATE), "exec"), namespace)  # noqa: S102
    namespace["gate_g1e"]("pavilion", object())
    return checks


class G1eComparesFramesFromOneCamera(unittest.TestCase):
    def test_both_frames_from_the_restored_camera(self):
        checks = run_gate(AnimatedView())
        same = [ok for label, ok in checks if "give the same frame" in label]
        self.assertEqual(same, [True], checks)

    def test_camera_is_restored_after_the_gate(self):
        view = AnimatedView()
        run_gate(view)
        view.advance(5.0)  # an animation left running would move it later
        self.assertEqual(view.orientation, 0.0)


class G1eComparesTheTwoDrawsWithTheBufferOff(unittest.TestCase):
    def test_array_draws_counted_with_usevbo_on(self):
        params = Params(True)
        checks = run_gate(AnimatedView(), params)
        drew = [ok for label, ok in checks if "drew as vertex arrays" in label]
        self.assertEqual(drew, [True], checks)
        self.assertEqual(params.history, [False, True])
        self.assertTrue(params.vbo)

    def test_usevbo_off_left_alone(self):
        params = Params(False)
        checks = run_gate(AnimatedView(), params)
        self.assertTrue(all(ok for _, ok in checks), checks)
        self.assertEqual(params.history, [])


if __name__ == "__main__":
    unittest.main()
