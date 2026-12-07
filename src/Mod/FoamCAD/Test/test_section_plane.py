# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2A (finding A2-25): DIRECT.SECTION_EDIT through any plane (plain CPython).

The geometry runs in Test/section_plane_native_check.py; this covers the plane forms and the refusals.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: FoamApp, and Part (imported lazily by the code under test), are in sys.modules only while this
# module imports and runs: a module-level setdefault left them there for every test discover runs, and
# test_feature_history / test_edge_refind took the empty Part.
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "Part": types.ModuleType("Part")})
with _STUBS:
    from foamcad.direct import stack  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402
    from foamcad.facade.param_spec import SPEC  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def mm(*values):
    return [Quantity(v, "mm") for v in values]


class SectionPlaneTest(unittest.TestCase):
    def test_no_normal_is_the_axis_form(self):
        self.assertEqual(stack.section_plane("y", 5.0, True), ("axis", "Y", 5.0, True))

    def test_a_zero_normal_is_the_axis_form(self):
        # the Normal property's default on a node made with axis + offset
        self.assertEqual(stack.section_plane("X", 2.0, False, (0.0, 0.0, 0.0)), ("axis", "X", 2.0, False))

    def test_an_axis_normal_is_the_axis_form(self):
        self.assertEqual(stack.section_plane("Z", 7.0, True, (0.0, 3.0, 0.0)), ("axis", "Y", 7.0, True))

    def test_a_negative_axis_normal_flips_offset_and_side(self):
        self.assertEqual(stack.section_plane("Z", 7.0, True, (0.0, 0.0, -2.0)), ("axis", "Z", -7.0, False))

    def test_an_oblique_normal_is_unit(self):
        form, unit, offset, keep = stack.section_plane("Z", 4.0, True, (1.0, 1.0, 0.0))
        self.assertEqual((form, offset, keep), ("plane", 4.0, True))
        self.assertAlmostEqual(unit[0], 2 ** -0.5)
        self.assertAlmostEqual(unit[1], 2 ** -0.5)

    def test_a_bad_axis_is_still_refused(self):
        with self.assertRaises(stack.DirectEditError):
            stack.section_plane("W", 1.0, False)

    def test_the_stack_node_keeps_the_normal(self):
        options = {keyword for _n, _t, keyword, _d in stack._OPTIONS[stack.KIND_SECTION_EDIT]}
        self.assertEqual(options, {"axis", "keep_positive", "normal"})

    def test_declared(self):
        self.assertTrue({"point", "normal", "axis", "offset", "keep_positive"} <= set(SPEC["DIRECT.SECTION_EDIT"]))


class SectionHandlerTest(unittest.TestCase):
    def setUp(self):
        from foamcad.direct import handlers
        self.handlers = handlers

    def run_with(self, **params):
        ctx = types.SimpleNamespace(command=types.SimpleNamespace(command_id="DIRECT.SECTION_EDIT",
                                                                  params={"base": "Box", **params}))
        with mock.patch.object(self.handlers, "_object", return_value=object()), \
                mock.patch.object(self.handlers, "_push") as push:
            self.handlers.section_edit(ctx)
        return push

    def refused(self, **params):
        with self.assertRaises(self.handlers.GeometryError) as caught:
            self.run_with(**params)
        return str(caught.exception)

    def test_both_forms_are_refused(self):
        text = self.refused(point=mm(0, 0, 5), normal=[0, 0, 1], offset=Quantity(5, "mm"))
        self.assertEqual(text, "DIRECT.SECTION_EDIT: give the plane either as axis + offset or as point + "
                               "normal, not both")
        self.assertIn("not both", self.refused(point=mm(0, 0, 5), normal=[0, 0, 1], axis="Z"))

    def test_point_without_normal_is_refused(self):
        self.assertIn("needs both point and normal", self.refused(point=mm(0, 0, 5)))

    def test_a_zero_normal_is_refused(self):
        self.assertIn("non-zero", self.refused(point=mm(0, 0, 5), normal=[0, 0, 0]))

    def test_the_node_gets_the_unit_normal_and_the_signed_distance(self):
        push = self.run_with(point=mm(3.0, 1.0, 0.0), normal=[2.0, 0.0, 0.0], keep_positive=True)
        args, kwargs = push.call_args
        self.assertEqual(args[2], stack.KIND_SECTION_EDIT)
        self.assertAlmostEqual(args[4], 3.0)
        self.assertEqual(kwargs["options"], {"normal": (1.0, 0.0, 0.0), "keep_positive": True})

    def test_the_axis_form_is_unchanged(self):
        push = self.run_with(axis="x", offset=Quantity(4.0, "mm"))
        args, kwargs = push.call_args
        self.assertEqual(kwargs["options"], {"axis": "X", "keep_positive": False})



if __name__ == "__main__":
    unittest.main()
