# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-34 view_capture arguments and SM-35 loose/tight boxes, without a GUI.

The GUI half of `view_capture` runs only in FoamCAD; here its argument
checks, the camera maths and the named-camera bookkeeping are tested on their
own. A live capture is verified through the MCP against a running FoamCAD.
"""
import math
import sys
import types
import unittest
from pathlib import Path

_MODULE_DIR = Path(__file__).resolve().parents[1]
if str(_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULE_DIR))

from foamcad.agent.errors import CadApiError
from foamcad.agent.mcp import DISPLAY_MODES, TOOLS, validate_view_capture
from Gui.agent_session import _DRAW_STYLES, _camera_axes, _camera_definition, _clip_planes, _fit_camera


def _code(args):
    try:
        validate_view_capture(args)
    except CadApiError as exc:
        return exc.code.value
    return None


class ValidationTests(unittest.TestCase):
    def test_accepts_the_supported_combinations(self):
        for args in ({"path": "C:/a.png"},
                     {"path": "C:/a.png", "display": "wireframe", "view": "top", "fit": False},
                     {"path": "C:/a.png", "direction": [1, -1, -0.5], "up": [0, 0, 1], "fit_target": "Body"},
                     {"path": "C:/a.png", "camera": "side", "display": "transparent", "fit": True},
                     {"path": "C:/a.png", "save_camera": "front", "view": "front",
                      "clip": {"point": [0, 0, 0], "normal": [1, 0, 0]}}):
            with self.subTest(args=args):
                self.assertIsNone(_code(args))

    def test_curvature_is_offered_with_its_options(self):
        # SM-32: curvature left the planned list; its options are checked up front.
        self.assertIsNone(_code({"path": "C:/a.png", "display": "curvature"}))
        self.assertIsNone(_code({"path": "C:/a.png", "display": "curvature",
                                 "curvature": {"quantity": "gaussian", "range": [-0.01, 0.01], "combs": True,
                                               "comb_samples": 60, "comb_scale": 20}}))
        for bad in ({"quantity": "torsion"}, {"range": [1, 0]}, {"combs": "yes"}, {"comb_samples": 1},
                    {"comb_scale": -1}, {"colour": "red"}):
            with self.subTest(bad=bad):
                self.assertEqual(_code({"path": "C:/a.png", "display": "curvature", "curvature": bad}),
                                 "INVALID_INPUT")
        self.assertEqual(_code({"path": "C:/a.png", "display": "zebra", "curvature": {}}), "INVALID_INPUT")

    def test_zebra_is_offered_with_its_options(self):
        # SM-31: zebra left the planned list; its options are checked up front.
        self.assertIsNone(_code({"path": "C:/a.png", "display": "zebra"}))
        self.assertIsNone(_code({"path": "C:/a.png", "display": "zebra",
                                 "zebra": {"style": "isophote", "direction": "z", "stripes": 24, "width": 0.3}}))
        for bad in ({"style": "chrome"}, {"direction": "w"}, {"stripes": 0}, {"stripes": 2.5},
                    {"width": 1.0}, {"colour": "red"}):
            with self.subTest(bad=bad):
                self.assertEqual(_code({"path": "C:/a.png", "display": "zebra", "zebra": bad}), "INVALID_INPUT")
        self.assertEqual(_code({"path": "C:/a.png", "display": "shaded", "zebra": {}}), "INVALID_INPUT")

    def test_refuses_what_the_view_could_only_half_honour(self):
        cases = {
            "unknown display": {"display": "toon"},
            "tiny image": {"width": 10},
            "huge image": {"height": 16385},  # BUG-2784: the Capture Image range is 16..16384
            "blank camera": {"camera": "  "},
            "long camera": {"save_camera": "x" * 65},
            "camera with view": {"camera": "side", "view": "top"},
            "camera with direction": {"camera": "side", "direction": [1, 0, 0]},
            "direction with view": {"direction": [1, 0, 0], "view": "top"},
            "zero direction": {"direction": [0, 0, 0]},
            "two numbers": {"direction": [1, 0]},
            "boolean": {"direction": [True, 0, 0]},
            "infinite": {"direction": [math.inf, 0, 0]},
            "up alone": {"up": [0, 0, 1]},
            "parallel up": {"direction": [0, 0, -2], "up": [0, 0, 1]},
            "empty fit_target": {"fit_target": []},
            "blank fit_target": {"fit_target": ["Body", ""]},
            "fit_target without fit": {"fit_target": "Body", "fit": False},
            "clip without normal": {"clip": {"point": [0, 0, 0]}},
            "clip extra key": {"clip": {"point": [0, 0, 0], "normal": [0, 0, 1], "offset": 2}},
            "zero clip normal": {"clip": {"point": [0, 0, 0], "normal": [0, 0, 0]}},
        }
        for label, extra in cases.items():
            with self.subTest(label):
                self.assertEqual(_code({"path": "C:/a.png", **extra}), "INVALID_INPUT")

    def test_schema_offers_every_display_and_the_camera_arguments(self):
        row = next(row for row in TOOLS if row[0] == "view_capture")
        properties = row[2]
        self.assertEqual(set(properties["display"]["enum"]), set(DISPLAY_MODES))
        self.assertEqual(properties["curvature"]["type"], "object")
        self.assertIn("zebra", DISPLAY_MODES)
        self.assertEqual(properties["zebra"]["type"], "object")
        for key in ("direction", "up", "fit_target", "camera", "save_camera"):
            self.assertIn("description", properties[key])

    def test_display_modes_are_stock_draw_styles(self):
        # Reuse FoamCAD's own Std_DrawStyle modes; no new rendering.
        self.assertLessEqual({mode for mode in DISPLAY_MODES.values() if mode}, set(_DRAW_STYLES))


class CameraMathTests(unittest.TestCase):
    def assertVector(self, actual, expected):
        for a, e in zip(actual, expected):
            self.assertAlmostEqual(a, e, places=9)

    def test_front_direction_gives_the_front_view_axes(self):
        right, up, back = _camera_axes([0, 1, 0], [0, 0, 1])
        self.assertVector(right, (1, 0, 0))
        self.assertVector(up, (0, 0, 1))
        self.assertVector(back, (0, -1, 0))

    def test_up_defaults_to_z_or_y_when_looking_along_z(self):
        self.assertVector(_camera_axes([1, 0, 0])[1], (0, 0, 1))
        right, up, back = _camera_axes([0, 0, -1])
        self.assertVector(up, (0, 1, 0))
        self.assertVector(right, (1, 0, 0))

    def test_axes_are_orthonormal_for_a_skew_up(self):
        right, up, back = _camera_axes([1, 2, -3], [0.3, 0.1, 1])
        for a, b in ((right, up), (up, back), (back, right)):
            self.assertAlmostEqual(sum(x * y for x, y in zip(a, b)), 0, places=12)
        for axis in (right, up, back):
            self.assertAlmostEqual(math.hypot(*axis), 1, places=12)

    def test_orthographic_fit_frames_the_box_on_the_narrow_side(self):
        axes = _camera_axes([0, 1, 0], [0, 0, 1])  # screen x = world x, screen y = world z
        box = (0, 0, 0, 400, 100, 100)
        position, distance, height = _fit_camera(box, axes, aspect=2.0, orthographic=True, margin=1.0)
        self.assertAlmostEqual(height, 200)  # 400 wide at aspect 2 needs 200 tall
        self.assertVector((position[0], position[2]), (200, 50))
        self.assertLess(position[1], 0)  # in front of the box, looking along +Y
        self.assertGreater(distance, 50)
        _, _, height = _fit_camera(box, axes, aspect=0.5, orthographic=True, margin=1.0)
        self.assertAlmostEqual(height, 400)  # the width is the narrow side: 400 across

    def test_perspective_fit_backs_off_to_see_the_sphere(self):
        axes = _camera_axes([0, 0, -1])
        position, distance, height = _fit_camera((-1, -1, -1, 1, 1, 1), axes, 1.0, False, math.pi / 2, 1.0)
        self.assertIsNone(height)
        self.assertAlmostEqual(distance, math.sqrt(3) / math.sin(math.pi / 4))
        self.assertVector(position, (0, 0, distance))

    def test_a_point_box_still_gets_a_usable_camera(self):
        _, distance, height = _fit_camera((5, 5, 5, 5, 5, 5), _camera_axes([1, 0, 0]), 1.0, True)
        self.assertGreaterEqual(height, 1.0)
        self.assertGreater(distance, 0)

    def test_clip_planes_hold_the_whole_box(self):
        # BUG-126: the planes are set with the camera, since saveImage does not auto-clip.
        near, far = _clip_planes((-1, -1, -1, 1, 1, 1), (0, 0, 10), (0, 0, 1))
        self.assertLess(near, 9)
        self.assertGreater(far, 11)
        self.assertGreater(near, 0)

    def test_clip_planes_stay_positive_with_the_camera_inside_the_box(self):
        near, far = _clip_planes((-10, -10, -10, 10, 10, 10), (0, 0, 0), (0, 0, 1))
        self.assertGreater(near, 0)
        self.assertGreater(far, 10)


class NamedCameraTests(unittest.TestCase):
    def test_defaults_follow_the_target(self):
        view, name = _camera_definition("Car", {"path": "p"}, "view")
        self.assertEqual((view["view"], view["fit"], name), ("iso", True, None))
        window, _ = _camera_definition("Car", {"path": "p"}, "window")
        self.assertEqual((window["view"], window["fit"]), ("current", False))

    def test_custom_direction_and_fit_target(self):
        definition, _ = _camera_definition("Car", {"direction": [0, 1, 0], "up": [0, 0, 1], "fit_target": "Body",
                                                   "fit": False}, "view")
        self.assertEqual(definition, {"view": None, "direction": [0, 1, 0], "up": [0, 0, 1], "fit_target": ["Body"],
                                      "fit": True})

    def test_recall_reads_the_document_store_and_lists_its_names(self):
        """BUG-2779: save_camera / camera are the document's camera store (CAD.CAMERA.*, the named views), not a
        per-process table: a recalled camera is the exact camera stored."""
        stored = {"side": {"camera": {"eye": [0, -9, 0], "target": [0, 0, 0]}, "photo": None}}
        definition, name = _camera_definition("Car", {"camera": "side"}, "view", stored)
        self.assertEqual((definition["view"], definition["exact"], definition["fit"], name),
                         ("exact", stored["side"]["camera"], False, "side"))
        self.assertTrue(_camera_definition("Car", {"camera": "side", "fit": True}, "view", stored)[0]["fit"])
        with self.assertRaises(CadApiError) as caught:
            _camera_definition("Wing", {"camera": "side"}, "view", {})
        self.assertEqual(caught.exception.code.value, "MISSING_REFERENCE")
        with self.assertRaises(CadApiError) as caught:
            _camera_definition("Car", {"camera": "top"}, "view", stored)
        self.assertIn("'side'", str(caught.exception))


class _Box:
    def __init__(self, low, high):
        self.XMin, self.YMin, self.ZMin = low
        self.XMax, self.YMax, self.ZMax = high
        self.XLength, self.YLength, self.ZLength = (b - a for a, b in zip(low, high))


class _SplineShape:
    """A body whose loose box overshoots its tight one, as an OCCT spline's does."""

    Faces = Edges = ()
    Solids = (object(),)
    Volume = Area = 1.0
    BoundBox = _Box((-10, -10, -10), (110, 110, 110))

    def isNull(self):
        return False

    def isValid(self):
        return True

    def optimalBoundingBox(self, use_triangulation=True, use_shape_tolerance=False):
        return _Box((0, 0, 0), (100, 100, 100))


class LooseAndTightBoxTests(unittest.TestCase):
    def test_inspect_reports_both_boxes(self):
        from foamcad.agent.inspection import inspect_document

        body = types.SimpleNamespace(TypeId="Part::Feature", Name="Body", Label="Body", Shape=_SplineShape())
        geometry = inspect_document(types.SimpleNamespace(Name="Doc", Objects=[body]))["objects"][0]["geometry"]
        self.assertEqual((geometry["bbox"]["xmin"], geometry["bbox"]["xmax"]), (-10, 110))  # unchanged key
        self.assertEqual((geometry["bbox_tight"]["xmin"], geometry["bbox_tight"]["xmax"]), (0, 100))

    def test_box_helper_reports_min_and_max(self):
        from foamcad.cad.handlers import _box_mm

        self.assertEqual(_box_mm(_Box((0, 1, 2), (3, 4, 5.0000000001))), {"min": [0, 1, 2], "max": [3, 4, 5.0]})


if __name__ == "__main__":
    unittest.main()
