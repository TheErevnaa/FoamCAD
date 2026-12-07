# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 parity lane PC: the dynamic grid brought to the upstream behaviour (GR02, GR13, GR15, GR16, GR23,
GR24, GR25, GR28, GR29).

Plain CPython: foamcad.scene.grid, the CAD.SCENE.GRID.SET handler on the stand-in document of test_scene_ops,
and the pure helpers of Gui/commands_scene_display (FoamApp/FoamGui stand-ins while it imports)."""

from __future__ import annotations

import math
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _module_stubs import ModuleStubs  # noqa: E402
from test_scene_ops import Doc, payload, run  # noqa: E402

from foamcad.facade import param_spec  # noqa: E402
from foamcad.scene import grid as g  # noqa: E402
from foamcad.scene import model as m  # noqa: E402
from foamcad.scene import objects as so  # noqa: E402

_app = types.ModuleType("FoamApp")
_app.ActiveDocument = None
_STUBS = ModuleStubs({"FoamApp": _app, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import commands_scene_display as panel  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

BOX = (0.0, 0.0, -5.0, 100.0, 0.0, 0.0)  # diagonal 100.12


class FitTests(unittest.TestCase):
    def test_nice_rounds_up(self):
        self.assertEqual(g.nice(150.2), 200)
        self.assertEqual(g.nice(100.0), 100)
        self.assertEqual(g.nice(0.0), 1.0)
        self.assertEqual(g.nice(110.0, g.ROSE_NICE_STEPS), 120)

    def test_gr23_rose_is_fitted_more_finely(self):
        self.assertEqual(g.fit(BOX, "Grid"), (200.0, 10.0))
        size, spacing = g.fit(BOX, "Compass rose")
        self.assertEqual(size, 120.0)  # nice(100.12) with the rose steps, not 200
        self.assertEqual(spacing, 10.0)

    def test_fit_keeps_fractions_and_refuses_an_empty_box(self):
        self.assertIsNone(g.fit(None))
        self.assertIsNone(g.fit((1, 1, 1, 1, 1, 1)))
        self.assertAlmostEqual(g.fit((0, 0, 0, 3, 0, 0))[1], 0.25)  # GR05 improved: under 1 mm


class RoseTests(unittest.TestCase):
    def test_gr15_dashed_circle_and_ticks_no_arrow(self):
        self.assertEqual((g.ROSE_DASH, g.ROSE_DASH_WIDTH), (0xCCCC, 1.6))
        points, counts = g.rose(50.0)
        self.assertEqual(counts, [g.ROSE_SEGMENTS + 1, 2, 2, 2, 2])
        inner, outer = g.rose_ticks(50.0)[0]
        self.assertAlmostEqual(inner[1], 50.0)
        self.assertAlmostEqual(outer[1], 54.0)

    def test_gr16_letters(self):
        letters = g.rose_letters(50.0)
        self.assertEqual("".join(k for k, _ in letters), "NESW")
        self.assertAlmostEqual(letters[0][1][1], 60.0)  # N on +Y at 1.2 x the radius
        self.assertAlmostEqual(letters[1][1][0], 60.0)  # E on +X
        self.assertEqual(g.LETTER_SIZE, 14)

    def test_gr13_y_axis_is_pure_green(self):
        self.assertEqual(g.axes(10.0)[1][0], (0.0, 1.0, 0.0))


class PositionTests(unittest.TestCase):
    SCENE = (-10.0, 20.0, -5.0, 30.0, 60.0, 15.0)

    def test_gr02_fixed_grid_sits_at_its_placement(self):
        self.assertEqual(g.position(self.SCENE, False, 0.0, True, (5.0, 6.0, 7.0)), (5.0, 6.0, 7.0))
        self.assertEqual(g.position(self.SCENE, False, 2.0, False, (5.0, 6.0, 7.0)), (5.0, 6.0, 9.0))

    def test_gr02_dynamic_keeps_x_y_unless_centred(self):
        self.assertEqual(g.position(self.SCENE, True, 0.0, False, (5.0, 6.0, 7.0)), (5.0, 6.0, -5.0))
        self.assertEqual(g.position(self.SCENE, True, 1.0, True, (5.0, 6.0, 7.0)), (10.0, 40.0, -4.0))

    def test_a_grid_without_placement_keeps_the_old_place(self):
        self.assertEqual(g.position(self.SCENE, False, 3.0, True), (0.0, 0.0, 3.0))
        self.assertEqual(g.position(self.SCENE, True, 0.0, False), (0.0, 0.0, -5.0))


class PlacementValueTests(unittest.TestCase):
    def test_parse_placement(self):
        base, q = m.parse_placement({"base": [1, 2, 3], "axis": [0, 0, 1], "angle": 90})
        self.assertEqual(base, (1.0, 2.0, 3.0))
        self.assertAlmostEqual(q[2], math.sin(math.pi / 4))
        self.assertAlmostEqual(q[3], math.cos(math.pi / 4))
        self.assertEqual(m.parse_placement({"rotation": [0, 0, 0, 2]}), ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)))
        for bad in ([1, 2, 3], {"spin": 1}, {"rotation": [0, 0, 0, 0]}, {"rotation": [0, 0, 0, 1], "angle": 5},
                    {"axis": [0, 0, 0]}):
            with self.assertRaises(m.SceneError):
                m.parse_placement(bad)

    def test_spec_takes_placement_grid_and_add(self):
        spec = param_spec.SPEC[m.OP_GRID_SET]
        for key in ("placement", m.GRID_REF_KEY, m.GRID_ADD_KEY):
            self.assertIn(key, spec)


class SeveralGridsTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()

    def test_gr24_a_new_grid_is_fitted_to_the_model(self):
        run(self.doc, m.OP_GRID_SET, scene_box=list(BOX))
        grid = so.grid_of(self.doc)
        self.assertEqual((grid.Size, grid.Spacing), (200.0, 10.0))

    def test_given_size_is_kept(self):
        run(self.doc, m.OP_GRID_SET, size=500, scene_box=list(BOX))
        self.assertEqual(so.grid_of(self.doc).Size, 500.0)

    def test_a_change_of_style_fits_again(self):
        run(self.doc, m.OP_GRID_SET, size=500, scene_box=list(BOX))
        run(self.doc, m.OP_GRID_SET, style="Compass rose", scene_box=list(BOX))
        self.assertEqual(so.grid_of(self.doc).Size, 120.0)
        run(self.doc, m.OP_GRID_SET, style="Compass rose", size=80, scene_box=list(BOX))
        self.assertEqual(so.grid_of(self.doc).Size, 80.0)  # the same style with a size: no refit

    def test_without_a_model_a_new_grid_keeps_the_defaults(self):
        run(self.doc, m.OP_GRID_SET)
        grid = so.grid_of(self.doc)
        self.assertEqual((grid.Size, grid.Spacing), (100.0, 10.0))
        with self.assertRaises(Exception):
            run(self.doc, m.OP_GRID_SET, fit=True)  # an explicit fit with nothing visible is refused

    def test_gr25_add_name_and_remove(self):
        first = payload(run(self.doc, m.OP_GRID_SET, size=100))["grid_name"]
        second = payload(run(self.doc, m.OP_GRID_SET, add=True, size=300))["grid_name"]
        self.assertNotEqual(first, second)
        self.assertEqual(len(so.grids_of(self.doc)), 2)
        run(self.doc, m.OP_GRID_SET, grid=second, spacing=50)
        self.assertEqual(so.find_grid(self.doc, second).Spacing, 50.0)
        self.assertEqual(so.find_grid(self.doc, first).Spacing, 10.0)
        state = payload(run(self.doc, m.OP_GRID_SET, grid=first, size=110))
        self.assertEqual([r["name"] for r in state["grids"]], [first, second])
        run(self.doc, m.OP_GRID_SET, grid=second, remove=True)
        self.assertEqual([o.Name for o in so.grids_of(self.doc)], [first])
        for bad in ({"grid": "Nope", "size": 5}, {"grid": first, "add": True}, {"add": "yes"}):
            with self.assertRaises(Exception):
                run(self.doc, m.OP_GRID_SET, **bad)

    def test_gr02_placement_round_trip(self):
        run(self.doc, m.OP_GRID_SET, dynamic=False, placement={"base": [1, 2, 3], "axis": [1, 0, 0], "angle": 90})
        base, q = so.read_fields(so.grid_of(self.doc), m.GRID_FIELDS)["placement"]
        self.assertEqual(base, (1.0, 2.0, 3.0))
        self.assertAlmostEqual(q[0], math.sin(math.pi / 4))


class PanelHelperTests(unittest.TestCase):
    def test_gr24_a_new_grid_starts_fitted(self):
        values = panel.grid_values(Doc(), "", BOX)
        self.assertEqual((values["size"], values["spacing"]), (200.0, 10.0))
        self.assertEqual(values["height"], 0.0)
        self.assertEqual(panel.grid_values(Doc(), "", None)["size"], 100.0)

    def test_gr02_height_is_the_placement_z(self):
        doc = Doc()
        run(doc, m.OP_GRID_SET, size=100, placement={"base": [4, 5, 6]})
        values = panel.grid_values(doc)
        self.assertEqual(values["height"], 6.0)
        stored = so.read_fields(so.grid_of(doc), m.GRID_FIELDS)["placement"]
        params = panel.grid_params({"height": 9.0, "size": 100.0}, float, stored, None)
        self.assertEqual(params["placement"]["base"], [4.0, 5.0, 9.0])
        fields = panel.panel_fields({"height": 9.0}, float, stored)
        self.assertEqual(fields["placement"][0], (4.0, 5.0, 9.0))

    def test_an_unchanged_height_writes_no_placement_on_an_old_grid(self):
        self.assertNotIn("placement", panel.grid_params({"height": 0.0}, float, None, 0.0))
        self.assertIn("placement", panel.grid_params({"height": 2.0}, float, None, 0.0))

    def test_gr29_presets_and_chips(self):
        self.assertEqual(m.GRID_COLOR_PRESETS, ("#808080", "#b0b0b0", "#5a5a5a", "#3d7bd6"))
        self.assertEqual(len(m.GROUND_COLOR_PRESETS), 4)
        self.assertEqual(panel.model_chips(BOX), [("Model bottom", "-5.0 mm"), ("Model size", "100.1 mm")])
        self.assertEqual(panel.model_chips(None), [])
        self.assertEqual(panel.fmt_len(2500.0), "2.50 m")


if __name__ == "__main__":
    unittest.main()
