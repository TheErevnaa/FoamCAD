# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wave D2: the pure side of the CFD solver-prep panels and the declared parameters of their operations.

Runs without FoamCAD: registration, the declared keys, the ribbon routes and the panel value translations.
The geometry is `Test/cfd_solver_prep_check.py`; the panels are `Test/cfd_solver_prep_gui_check.py`.
"""

from __future__ import annotations

import inspect
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module  # BUG-2453: in sys.modules only while this module imports and runs
    return module


_stub("FoamApp").ActiveDocument = None
_stub("FoamGui")

with _STUBS:
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.cfd import solver_prep  # noqa: E402
    from foamcad.cfd.handlers import HANDLERS  # noqa: E402
    from foamcad.facade import Quantity  # noqa: E402
    from foamcad.facade.param_spec import SPEC  # noqa: E402
    from foamcad.facade.params import DECLARED  # noqa: E402
    from Gui import commands as base  # noqa: E402
    from Gui import commands_cfd_solver as gui  # noqa: E402
    from Gui.ribbon_spec import iter_buttons  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

NEW_OPS = ("CFD.FAN_SURFACE", "CFD.POROUS_JUMP", "CFD.CAP_ALL_OPENINGS", "SEM.SELECT_ADJACENT",
           "CFD.SIZE_HINT", "CFD.PROXIMITY_HINTS", "PUB.EXPORT_FOR_SOLVER")


def mm(v):
    return Quantity(float(v), "mm")


class RegistrationTests(unittest.TestCase):
    def test_every_handler_is_registered_in_its_family(self):
        for op in ("CFD.FAN_SURFACE", "CFD.POROUS_JUMP", "CFD.CAP_ALL_OPENINGS", "CFD.SIZE_HINT",
                   "CFD.PROXIMITY_HINTS", "CFD.REFINEMENT_VOLUME", "CFD.ENCLOSURE.BOX", "CFD.CHT_SPLIT",
                   "CFD.SUBTRACT_OBSTACLE", "PREP.SHARE_TOPOLOGY", "CFD.BAFFLE_DEFINE"):
            self.assertIs(inspect.unwrap(HANDLERS[op]), solver_prep.HANDLERS[op], op)

    def test_matrix_rows_valid_for_the_new_operations(self):
        registry = CapabilityRegistry.from_csv()
        for op in NEW_OPS:
            self.assertNotIn(op, registry.rejected, registry.rejected.get(op))
            self.assertIn(op, registry)

    def test_every_key_is_declared(self):
        for op in NEW_OPS:
            self.assertEqual(set(DECLARED[op]), set(SPEC[op]), op)

    def test_new_options_exist_on_the_old_operations(self):
        self.assertTrue({"preset"} <= set(SPEC["CFD.REFINEMENT_VOLUME"]))
        self.assertTrue({"sides", "thickness"} <= set(SPEC["CFD.BAFFLE_DEFINE"]))
        self.assertTrue({"tag_faces"} <= set(SPEC["CFD.ENCLOSURE.BOX"]))
        self.assertTrue({"axis_from", "zone_margin"} <= set(SPEC["CFD.ROTATING_REGION"]))
        self.assertTrue({"axis_from", "zone_margin"} <= set(SPEC["CFD.POROUS_REGION"]))
        self.assertTrue({"close_gap"} <= set(SPEC["CFD.CHT_SPLIT"]))
        self.assertTrue({"auto_tolerance", "overlap_owner"} <= set(SPEC["PREP.SHARE_TOPOLOGY"]))
        self.assertTrue({"name_walls", "wall_prefix"} <= set(SPEC["CFD.SUBTRACT_OBSTACLE"]))
        self.assertFalse(SPEC["PREP.SHARE_TOPOLOGY"]["bodies"].required)

    def test_ribbon_routes(self):
        routed = {b.facade: b.action for _, _, b in iter_buttons() if b.facade in NEW_OPS}
        self.assertEqual(set(routed), set(NEW_OPS))
        self.assertEqual(set(gui.COMMANDS), set(routed.values()))
        for name, cls in gui.COMMANDS.items():
            self.assertIn(cls.operation_id, NEW_OPS)
            self.assertEqual(routed[cls.operation_id], name)


class PanelValueTests(unittest.TestCase):
    def test_cap_all_extension_only_when_positive(self):
        values = {"name_caps": True, "name": "Air", "region_name": "Air"}
        self.assertNotIn("extension", gui.cap_all_params({**values, "extension": mm(0)}, ["W"]))
        params = gui.cap_all_params({**values, "extension": mm(5)}, ["W"])
        self.assertEqual(params["extension"].value, 5)
        self.assertEqual(set(params) - set(DECLARED["CFD.CAP_ALL_OPENINGS"]), set())

    def test_fan_and_jump_numbers_ride_as_ratio_quantities(self):
        fan = gui.fan_params({"direction": "reverse", "pressure_rise_pa": 120.0, "name": "F"}, "Disk")
        self.assertEqual((fan["direction"], fan["pressure_rise_pa"].unit), ("reverse", "ratio"))
        self.assertNotIn("pressure_rise_pa", gui.fan_params({"direction": "normal", "pressure_rise_pa": 0.0}, "D"))
        jump = gui.jump_params({"loss_coefficient": 2.5, "name": "S"}, "Sheet")
        self.assertEqual(jump["loss_coefficient"].unit, "ratio")
        blank = gui.jump_params({"loss_coefficient": 0.0, "name": ""}, "S")
        self.assertNotIn("loss_coefficient", blank)
        self.assertNotIn("name", blank)

    def test_adjacent_uses_seed_faces_not_faces(self):
        params = gui.adjacent_params({"rings": 2, "save_as": "Around"}, ["B.Face1"])
        self.assertEqual(params, {"seed_faces": ["B.Face1"], "rings": 2, "save_as": "Around"})
        self.assertEqual(set(params) - set(DECLARED["SEM.SELECT_ADJACENT"]), set())

    def test_region_choice_defaults_to_the_region_holding_the_pick(self):
        rows = [{"display_name": "A", "sem_id": "surfreg_1", "members": ["Box.Face1"]},
                {"display_name": "B", "sem_id": "surfreg_2", "members": ["Box.Face6"]}]
        labels, default, ids = gui.region_choices(rows, ["Box.Face6"])
        self.assertEqual(ids[default], "surfreg_2")
        self.assertEqual(labels, ["A", "B"])

    def test_region_choice_takes_the_picked_face_only(self):
        """BUG-4913: Face1 was found in the region of Face12, and Box in BigBox."""
        rows = [{"display_name": "A", "sem_id": "surfreg_1", "members": ["Doc#Box.Face12", "Doc#BigBox.Face1"]},
                {"display_name": "B", "sem_id": "surfreg_2", "members": ["Doc#Box.Face1"]}]
        _labels, default, ids = gui.region_choices(rows, ["Box.Face1"])
        self.assertEqual(ids[default], "surfreg_2")

    def test_region_choice_shows_names_and_asks_for_a_choice(self):
        """M7 D-B032-1: "Inlet  [surfreg_01M9N74D95V69HC91SJV8" was cut off, and Done put the hint on Inlet."""
        rows = [{"display_name": "Inlet", "sem_id": "surfreg_1", "members": ["Box.Face1"]},
                {"display_name": "Inlet", "sem_id": "surfreg_2", "members": ["Box.Face2"]}]
        labels, default, ids = gui.region_choices(rows, [])
        self.assertEqual(labels, [gui.REGION_PROMPT, "Inlet", "Inlet (2)"])
        self.assertEqual(default, gui.REGION_PROMPT)
        with self.assertRaises(ValueError):
            gui.region_id(ids, default)
        self.assertEqual(gui.region_id(ids, "Inlet (2)"), "surfreg_2")

    def test_size_hint_values(self):
        self.assertEqual(gui.size_hint_params({"clear": True}, "s"), {"regions": ["s"], "clear": True})
        params = gui.size_hint_params({"clear": False, "target_size": mm(0.5), "curvature_points": 24}, "s")
        self.assertEqual((params["curvature_points"], params["target_size"].value), (24, 0.5))
        self.assertEqual(gui.size_hint_params({"clear": False, "target_size": mm(0), "curvature_points": 0}, "s"),
                         {"regions": ["s"]})

    def test_export_needs_a_folder(self):
        with self.assertRaises(ValueError):
            gui.export_params({}, "  ")
        params = gui.export_params({"preset": "per_patch", "package": False}, "C:/out")
        self.assertEqual((params["preset"], params["package"]), ("per_patch", False))
        self.assertEqual(set(params) - set(DECLARED["PUB.EXPORT_FOR_SOLVER"]), set())

    def test_export_reaches_every_solver_option(self):
        # A6-24: combined, units, format, deviation, regions and project id are in the panel.
        values = {"preset": "per_patch", "combined": False, "combined_name": " all ", "units": "m",
                  "format": "binary", "deviation_mm": mm(0.05), "regions": "inlet, outlet,",
                  "project_id": "wing"}
        params = gui.export_params(values, "C:/out")
        self.assertEqual(set(params) - set(DECLARED["PUB.EXPORT_FOR_SOLVER"]), set())
        self.assertEqual((params["combined"], params["combined_name"], params["units"], params["format"]),
                         (False, "all", "m", "binary"))
        self.assertEqual((params["regions"], params["project_id"]), (["inlet", "outlet"], "wing"))
        self.assertEqual(params["deviation_mm"].value, 0.05)
        defaults = gui.export_params({"units": "preset", "format": "preset", "deviation_mm": mm(0),
                                      "regions": "", "combined_name": ""}, "C:/out")
        self.assertFalse({"units", "format", "deviation_mm", "regions", "combined_name"} & set(defaults))
        self.assertIn("Browse", str(self._refusal()))

    def _refusal(self):
        try:
            gui.export_params({}, "")
        except ValueError as exc:
            return exc
        return None


class ExistingPanelTranslationTests(unittest.TestCase):
    def test_refinement_preset_replaces_margin_level_and_extension(self):
        # the level field shows the preset's level (wake: 2), so an untouched level is not sent
        values = {"level": 2, "margin": mm(5), "uniform": True, "flow_axis": "+x", "extend_upstream": mm(0),
                  "extend_downstream": mm(50), "preset": "wake", "name": "R"}
        self.assertEqual(base.refinement_params(values), {"preset": "wake", "flow_axis": "+x", "name": "R"})

    def test_a_level_typed_over_the_preset_is_sent(self):
        """BUG-2544: with a preset the card keeps the level (a number field for Enter); a typed level wins."""
        values = {"level": 4, "margin": mm(5), "uniform": True, "flow_axis": "+x", "preset": "wake", "name": ""}
        self.assertEqual(base.refinement_params(values), {"preset": "wake", "level": 4, "flow_axis": "+x"})
        self.assertEqual(base.refinement_preset_level("near_wall"), 4)

    def test_refinement_without_preset_is_unchanged(self):
        values = {"level": 2, "margin": mm(5), "uniform": True, "flow_axis": "None", "preset": "None", "name": ""}
        self.assertEqual(base.refinement_params(values), {"level": 2, "margin": mm(5)})

    def test_enclosure_tags_from_the_panel(self):
        values = {"tag_ground": "-z", "tag_symmetry": "None", "tag_flow_ends": True, "tag_rest": "Farfield",
                  "flow_axis": "+x"}
        tags = base.enclosure_tag_faces(values)
        self.assertEqual((tags["-z"], tags["-x"], tags["+x"], tags["+y"]), ("ground", "inlet", "outlet", "farfield"))
        none = {"tag_ground": "None", "tag_symmetry": "None", "tag_flow_ends": False, "tag_rest": "None"}
        self.assertIsNone(base.enclosure_tag_faces(none))


class ProximityDefaultTests(unittest.TestCase):
    def test_the_starting_largest_gap_covers_the_gap(self):
        """D-B031-7: two blocks 4 mm apart started at 1.90326 mm and found nothing."""
        self.assertEqual(gui.default_max_gap([4.0], 95.163), 5.0)
        self.assertEqual(gui.default_max_gap([0.0, 2.0, 4.0], 95.163), 5.0)
        self.assertEqual(gui.default_max_gap([0.0], 100.0), 2.0)  # all touching: diagonal / 50


if __name__ == "__main__":
    unittest.main()
