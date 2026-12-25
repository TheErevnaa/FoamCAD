# SPDX-License-Identifier: LGPL-2.1-or-later
"""A7 (parity completion, wave A): feature-option parameters and panel text parsers. Runs without FoamCAD.

The geometry itself is checked by Test/a7_*_check.py (FoamCADCmd); this pins the parameter surface the
panels and MCP callers use, and the text-to-parameter parsers the options panels share.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.cad import draft_ext, measure_ext, pattern_ext  # noqa: E402
from foamcad.facade import param_spec  # noqa: E402


def _gui_functions(*names):
    """The named module-level functions of Gui/commands.py, compiled without importing FoamGui."""
    tree = ast.parse((ROOT / "Gui" / "commands.py").read_text(encoding="utf-8"))
    wanted = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert {n.name for n in wanted} == set(names), "missing: %s" % (set(names) - {n.name for n in wanted})
    scope = {"Quantity": lambda value, unit: (value, unit), "tr": lambda text: text}  # BUG-2459: messages use tr()
    exec(compile(ast.Module(wanted, []), "commands.py", "exec"), scope)  # noqa: S102
    return scope


GUI = _gui_functions("hole_points", "hole_series", "pattern_spacings", "pattern_table", "pattern_points",
                     "shell_face_thickness")


class TestParameterSurface(unittest.TestCase):
    def keys(self, op):
        return set(param_spec.SPEC[op])

    def test_hole_options(self):
        for key in ("positions", "series", "up_to", "end_offset", "slot_length", "slot_angle", "thread"):
            self.assertIn(key, self.keys("CAD.HOLE"))

    def test_chamfer_options(self):
        for key in ("mode", "vertices", "distance2", "distance3", "angle"):
            self.assertIn(key, self.keys("CAD.CHAMFER"))

    def test_shell_per_face_thickness_on_both_shell_ops(self):
        self.assertIn("face_thickness", self.keys("CAD.SHELL"))
        self.assertIn("face_thickness", self.keys("DIRECT.SHELL"))

    def test_draft_options_and_optional_faces(self):
        for key in ("outward", "draft_mode", "propagation", "pull_direction", "parting_height", "steps"):
            self.assertIn(key, self.keys("CAD.DRAFT"))
        self.assertFalse(param_spec.SPEC["CAD.DRAFT"]["faces"].required)
        self.assertFalse(param_spec.SPEC["CAD.DRAFT"]["neutral_face"].required)

    def test_pattern_options(self):
        for key in ("axis2", "count2", "spacing2", "spacings", "spacings2", "skip", "up_to", "faces"):
            self.assertIn(key, self.keys("CAD.PATTERN.LINEAR"))
        for key in ("skip", "faces"):
            self.assertIn(key, self.keys("CAD.PATTERN.CIRCULAR"))
        for key in ("driver", "reference", "points", "table", "count", "spacing", "layout", "margin"):
            self.assertIn(key, self.keys("CAD.PATTERN.DRIVEN"))
        self.assertIn("scope", self.keys("CAD.MIRROR"))

    def test_measure_options(self):
        for key in ("mass", "project_on", "section_plane", "section_offset"):
            self.assertIn(key, self.keys("CAD.MEASURE"))


class TestKernelHelpers(unittest.TestCase):
    def test_parse_skip(self):
        self.assertEqual(pattern_ext.parse_skip("2, 5-7"), [2, 5, 6, 7])
        self.assertEqual(pattern_ext.parse_skip(""), [])
        self.assertEqual(pattern_ext.parse_skip([3, 1, 3]), [1, 3])

    def test_linear_offsets(self):
        self.assertEqual(pattern_ext.linear_offsets(3, 10.0), [0.0, 10.0, 20.0])
        self.assertEqual(pattern_ext.linear_offsets(3, 10.0, [5.0, 15.0]), [0.0, 5.0, 20.0])
        with self.assertRaises(pattern_ext.PatternExtError):
            pattern_ext.linear_offsets(3, 10.0, [5.0])

    def test_count_up_to(self):
        self.assertEqual(pattern_ext.count_up_to(50.0, 10.0), 6)
        with self.assertRaises(pattern_ext.PatternExtError):
            pattern_ext.count_up_to(-5.0, 10.0)

    def test_density_for_mass(self):
        self.assertAlmostEqual(measure_ext.density_for_mass(2.5, 1000.0), 2.5e6)
        with self.assertRaises(measure_ext.MeasureExtError):
            measure_ext.density_for_mass(-1.0, 1000.0)

    def test_draft_modes(self):
        self.assertIn("parting_line", draft_ext.DRAFT_MODES)
        self.assertIn("tangent", draft_ext.PROPAGATIONS)


class _FakeSolid:
    def __init__(self, volume):
        self.Volume = volume


class _Fake:
    """A shape for pattern_ext.fuse_copies: volume, solids, validity, and what fusing returns."""

    def __init__(self, volume, solids=1, valid=True, fuse=None, refine_raises=False):
        self.Volume, self._valid, self._fuse, self._raise = volume, valid, fuse, refine_raises
        self.Solids = [_FakeSolid(volume / solids) for _ in range(solids)]  # pattern_ext sums the solids' volumes
        self.calls = []

    def isNull(self):
        return False

    def isValid(self):
        return self._valid

    def multiFuse(self, others):
        return self._fuse["multi"]

    def fuse(self, other, tolerance=0.0):
        self.calls.append(tolerance)
        return self._fuse["seq"]

    def removeSplitter(self):
        if self._raise:
            raise RuntimeError("Bnd_Box is void")
        return self


class TestFuseCopies(unittest.TestCase):
    """BUG-2506: copies that all meet on the pattern axis; the one-shot fuse leaves them unfused."""

    def test_falls_back_to_a_fuzzy_fuse_one_copy_at_a_time(self):
        unfused = _Fake(300.0, solids=4, refine_raises=True)  # the one-shot result: copies left apart
        good = _Fake(270.0)
        good._fuse = {"seq": good}  # the running union fuses the next copy into itself
        first = _Fake(100.0, fuse={"multi": unfused, "seq": good})
        self.assertIs(pattern_ext.fuse_copies([first, _Fake(100.0), _Fake(100.0)]), good)
        self.assertEqual(first.calls + good.calls, [pattern_ext.FUSE_FUZZY_MM] * 2)

    def test_an_implausible_union_is_refused_in_plain_words(self):
        first = _Fake(100.0, fuse={"multi": _Fake(0.0, solids=0), "seq": _Fake(90.0)})  # smaller than one copy
        with self.assertRaises(pattern_ext.PatternExtError) as caught:
            pattern_ext.fuse_copies([first, _Fake(100.0)])
        self.assertIn("flat face of the base holds the pattern axis", str(caught.exception))

    def test_the_union_is_measured_by_its_solids_not_as_one_compound(self):
        # Three disjoint lofted blades: OCCT gave the compound 2298.50 mm3 and each solid 762.28 mm3 (BUG-2478).
        blades = _Fake(2298.501149, solids=3)
        blades.Solids = [_FakeSolid(762.281234)] * 3
        first = _Fake(762.281234, fuse={"multi": blades, "seq": None})
        self.assertIs(pattern_ext.fuse_copies([first, _Fake(762.281234), _Fake(762.281234)]), blades)

    def test_a_good_one_shot_fuse_is_kept(self):
        one = _Fake(190.0)
        first = _Fake(100.0, fuse={"multi": one, "seq": None})
        self.assertIs(pattern_ext.fuse_copies([first, _Fake(100.0)]), one)
        self.assertEqual(first.calls, [])


class TestPanelParsers(unittest.TestCase):
    def test_hole_points(self):
        self.assertEqual(GUI["hole_points"]("10,5,0; 20,5,0"), [((10.0, "mm"), (5.0, "mm"), (0.0, "mm")),
                                                               ((20.0, "mm"), (5.0, "mm"), (0.0, "mm"))])
        self.assertEqual(GUI["hole_points"](""), [])
        with self.assertRaises(ValueError) as caught:
            GUI["hole_points"]("10,5")
        self.assertIn("x,y,z", str(caught.exception))

    def test_hole_series(self):
        self.assertEqual(GUI["hole_series"]("6:10; 10"), [{"diameter": (6.0, "mm"), "depth": (10.0, "mm")},
                                                         {"diameter": (10.0, "mm")}])
        with self.assertRaises(ValueError):
            GUI["hole_series"]("six")
        self.assertEqual(GUI["hole_series"]("6,5:10,25"), [{"diameter": (6.5, "mm"), "depth": (10.25, "mm")}])

    def test_pattern_spacings_and_points(self):
        self.assertEqual(GUI["pattern_spacings"]("15; 30"), [(15.0, "mm"), (30.0, "mm")])
        self.assertEqual(GUI["pattern_spacings"](""), [])
        with self.assertRaises(ValueError):
            GUI["pattern_spacings"]("a")
        self.assertEqual(GUI["pattern_points"]("1,2,3"), [((1.0, "mm"), (2.0, "mm"), (3.0, "mm"))])

    def test_pattern_table(self):
        rows = GUI["pattern_table"]("30,0,0; 60,0,0,45")
        self.assertEqual(len(rows[0]), 3)
        self.assertEqual(rows[1][3], (45.0, "deg"))
        with self.assertRaises(ValueError):
            GUI["pattern_table"]("1,2")

    def test_shell_face_thickness(self):
        self.assertEqual(GUI["shell_face_thickness"]("3:4; 5:1.5"),
                         [{"face": 3, "thickness": (4.0, "mm")}, {"face": 5, "thickness": (1.5, "mm")}])
        with self.assertRaises(ValueError):
            GUI["shell_face_thickness"]("x")


if __name__ == "__main__":
    unittest.main()
