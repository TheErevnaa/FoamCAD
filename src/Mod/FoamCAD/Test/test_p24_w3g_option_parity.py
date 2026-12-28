# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-G: every key of the BIM / CFD / Prepare tools reaches the facade from the GUI.

For each operation the panel's parameter builders are driven through every mode with non-default values,
and the keys they send are compared with the operation's non-refused keys. A key the selection supplies
(target, walls, around...) or that is meaningless in a GUI (D8 MCP-only list below) is not asked of a panel.
Plain CPython; FoamApp/FoamGui stubbed.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_param_gui import _STUBS  # noqa: E402  FoamApp / FoamGui stand-ins while this runs

with _STUBS:
    from foamcad.cfd import volume_review as vr  # noqa: E402
    from foamcad.facade.param_spec import SPEC  # noqa: E402
    from foamcad.facade.value_types import Refused  # noqa: E402
    from Gui import commands  # noqa: E402
    from Gui import commands_autoprep  # noqa: E402
    from Gui import commands_cfd_solver  # noqa: E402
    from Gui import commands_publish  # noqa: E402
    from Gui import commands_volume  # noqa: E402
    from Gui import commands_wrap  # noqa: E402
    from Gui import panel_document  # noqa: E402
    from Gui.options_host import FieldError  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

#: Keys the selection or pick fields fill, not an option of the panel.
SELECTION_KEYS = {"target", "walls", "around", "fluid", "faces", "targets", "enclosure", "obstacle", "obstacles",
                  "background"}

#: D8: keys with no GUI control, and why (copied to W3/G/MCP-ONLY.md for the owner).
MCP_ONLY = {
    "CFD.EXTRACT_INTERNAL": {
        "caps": "explicit cap discs (centre, normal, radius); the GUI route (CFD.EXTRACT_PREPARED) builds the caps "
                "from the openings the user accepts in the review list",
        "enclosures": "derived by CFD.EXTRACT_PREPARED from the capped surface walls; a user list would only "
                      "repeat or contradict what the capping found",
    },
}


def spec_keys(op):
    return {key for key, param in SPEC[op].items() if not isinstance(param.type, Refused)}


class _Coverage(unittest.TestCase):
    def assertCovered(self, op, sent):  # noqa: N802
        wanted = spec_keys(op) - SELECTION_KEYS - set(MCP_ONLY.get(op, {}))
        self.assertEqual(sorted(wanted - set(sent)), [], "%s: keys the panel never sends" % op)
        self.assertEqual(sorted(set(sent) - spec_keys(op)), [], "%s: keys the facade does not take" % op)


BUDGET = {"policy": "unbounded", "tolerance": 0.05, "max_deviation": 0.2}


def _sent_budget():
    from foamcad.facade import Quantity
    return {"policy": "unbounded", "tolerance": Quantity(0.05, "mm"), "max_deviation": Quantity(0.2, "mm")}


class RepairBudget(unittest.TestCase):
    def test_fields_and_defaults_not_sent(self):
        names = [f.name for f in commands.repair_budget_fields()]
        self.assertEqual(names, ["policy", "tolerance", "max_deviation"])
        self.assertTrue(all(f.group == "Advanced" for f in commands.repair_budget_fields()))
        self.assertEqual([f.name for f in commands.repair_budget_fields(tolerance=False)], ["policy", "max_deviation"])
        self.assertEqual(commands.repair_budget_params(
            {"policy": "declared_tolerance", "tolerance": 0.0, "max_deviation": 0.0}), {})
        from foamcad.facade import Quantity
        # the facade takes length Quantities (a bare 2.5 was refused live: routes2-run1, Remove Fillets)
        self.assertEqual(commands.repair_budget_params(BUDGET),
                         {"policy": "unbounded", "tolerance": Quantity(0.05, "mm"),
                          "max_deviation": Quantity(0.2, "mm")})
        kept = Quantity(1.0, "mm")
        self.assertIs(commands.repair_budget_params({"tolerance": kept})["tolerance"], kept)


class Defeature(_Coverage):
    def test_hole_both_panels(self):
        names = {f.name for f in commands.defeature_hole_fields()}
        self.assertLessEqual({"similar", "similar_by", "name", "policy", "tolerance", "max_deviation"}, names)
        picked = commands.defeature_params(
            {"similar": True, "similar_by": "pattern", "name": "Clean", **BUDGET}, "Body", [3, 4])
        self.assertEqual(picked, {"target": "Body", "faces": [3, 4], "similar": True, "similar_by": "pattern",
                                  "name": "Clean", **_sent_budget()})
        size = commands.defeature_params(
            {"max_diameter": 8.0, "hole_type": "blind", "keep_through": True, "name": "", "policy":
             "declared_tolerance", "tolerance": 0.0, "max_deviation": 0.0}, "Body")
        self.assertEqual(size, {"target": "Body", "max_diameter": 8.0, "hole_type": "blind", "keep_through": True})
        self.assertCovered("PREP.DEFEATURE.HOLE", set(picked) | set(size))

    def test_fillet_both_panels(self):
        names = {f.name for f in commands.defeature_output_fields("FilletRemoved")}
        self.assertEqual(names, {"name", "policy", "tolerance", "max_deviation"})
        picked = commands.defeature_params({"name": "R", **BUDGET}, "Body", [5])
        size = commands.defeature_params({"max_radius": 2.0, "name": "R", **BUDGET}, "Body")
        self.assertNotIn("similar", picked)
        self.assertCovered("PREP.DEFEATURE.FILLET", set(picked) | set(size))

    def test_rule_tolerance(self):
        out = panel_document.defeature_output_params("Clean", "unbounded", 0.2, "mm", 0.01)
        self.assertEqual(sorted(out), ["max_deviation", "name", "policy", "tolerance"])
        self.assertEqual(panel_document.defeature_output_params("", "declared_tolerance", 0, "mm", 0), {})


def _enclosure_values(**over):
    values = {"shape": "Box", "template": "External", "upstream": 1.0, "downstream": 2.0, "side": 3.0, "top": 4.0,
              "bottom": 5.0, "flow_axis": "+x", "up_axis": "Auto", "clearance_mode": "Flow-relative",
              "pad_xmin": 1.0, "pad_xmax": 1.0, "pad_ymin": 1.0, "pad_ymax": 1.0, "pad_zmin": 1.0, "pad_zmax": 1.0,
              "sphere_size": "Clearance", "radius": 9.0, "subtract_obstacles": True, "obstacle_surface": "Walls",
              "suggest_farfield": False,
              "tag_ground": "-z", "tag_symmetry": "None", "tag_flow_ends": True, "tag_rest": "None",
              "name": "Domain"}
    values.update(over)
    return values


class Enclosure(_Coverage):
    #: what EnclosureBox.Activated's run() adds to every shape
    RUN_KEYS = {"around", "subtract_obstacles"}

    def test_run_adds_subtract_obstacles(self):
        source = ast.unparse(next(n for n in ast.parse(Path(commands.__file__).read_text(encoding="utf-8")).body
                                  if isinstance(n, ast.ClassDef) and n.name == "EnclosureBox"))
        self.assertIn("operation_params['subtract_obstacles'] = True", source)
        self.assertIn("enclosure_params(values)", source)

    def test_box(self):
        op, flow = commands.enclosure_params(_enclosure_values())
        op2, per_face = commands.enclosure_params(_enclosure_values(clearance_mode="Per face"))
        self.assertEqual((op, op2), ("CFD.ENCLOSURE.BOX", "CFD.ENCLOSURE.BOX"))
        self.assertEqual(flow["name"], "Domain")
        self.assertCovered(op, set(flow) | set(per_face) | self.RUN_KEYS)

    def test_cylinder(self):
        op, params = commands.enclosure_params(_enclosure_values(shape="Cylinder"))
        self.assertEqual(op, "CFD.ENCLOSURE.CYLINDER")
        self.assertCovered(op, set(params) | self.RUN_KEYS)

    def test_sphere_by_clearance_or_radius(self):
        op, by_clearance = commands.enclosure_params(_enclosure_values(shape="Sphere"))
        _op, by_radius = commands.enclosure_params(_enclosure_values(shape="Sphere", sphere_size="Radius"))
        self.assertEqual(op, "CFD.ENCLOSURE.SPHERE")
        self.assertEqual(by_clearance, {"clearance": 3.0, "name": "Domain", "obstacle_surface": "Walls"})
        self.assertEqual(by_radius, {"radius": 9.0, "name": "Domain", "obstacle_surface": "Walls"})  # never both: they are exclusive
        self.assertCovered(op, set(by_clearance) | set(by_radius) | self.RUN_KEYS)

    def test_blank_name_keeps_default(self):
        _op, params = commands.enclosure_params(_enclosure_values(name="  "))
        self.assertNotIn("name", params)

    def test_sphere_fields_shown_only_for_sphere(self):
        shown = commands.enclosure_visible_fields("Sphere", "Flow-relative", "Radius")
        self.assertTrue(shown["radius"] and shown["sphere_size"])
        self.assertFalse(shown["side"])
        self.assertTrue(commands.enclosure_visible_fields("Sphere", "Flow-relative")["side"])
        self.assertFalse(commands.enclosure_visible_fields("Box", "Flow-relative")["radius"])


class EnclosureButtons(_Coverage):
    """The Cylindrical / Spherical / Custom Enclosure buttons (commands_publish) send the same keys."""

    def test_cylinder_button(self):
        values = {"upstream": 1.0, "downstream": 2.0, "side": 3.0, "flow_axis": "-y", "subtract_obstacles": True,
                  "obstacle_surface": "Walls", "name": "Tube"}
        params = commands_publish.enclosure_cylinder_params(values)
        self.assertEqual(params, {"flow_axis": "-y", "margins": {"upstream": 1.0, "downstream": 2.0, "side": 3.0},
                                  "subtract_obstacles": True, "obstacle_surface": "Walls", "name": "Tube"})
        self.assertCovered("CFD.ENCLOSURE.CYLINDER", set(params) | {"around"})

    def test_sphere_button(self):
        base = {"clearance": 4.0, "radius": 8.0, "subtract_obstacles": False, "obstacle_surface": "Walls", "name": " "}
        by_clearance = commands_publish.enclosure_sphere_params({**base, "size_by": "Clearance"})
        by_radius = commands_publish.enclosure_sphere_params({**base, "size_by": "Radius", "name": "Ball",
                                                              "subtract_obstacles": True})
        self.assertEqual(by_clearance, {"clearance": 4.0})
        self.assertEqual(by_radius, {"radius": 8.0, "name": "Ball", "subtract_obstacles": True,
                                     "obstacle_surface": "Walls"})
        self.assertCovered("CFD.ENCLOSURE.SPHERE", set(by_clearance) | set(by_radius) | {"around"})

    def test_custom_name(self):
        params = commands_publish.enclosure_custom_params({"source": "Existing solid", "solid": "Box",
                                                           "name": "Hall"})
        self.assertEqual(params, {"shape": "Box", "name": "Hall"})


class SubtractObstacle(_Coverage):
    def test_names(self):
        names = {f.name for f in commands.subtract_obstacle_fields("Box", ("Cyl",))}
        self.assertLessEqual({"name", "region_name"}, names)
        params = commands.subtract_obstacle_params({"enclosure": "Box", "obstacles": ("Cyl",), "name_walls":
                                                    "Combined", "wall_prefix": "W", "name": "Air",
                                                    "region_name": "Air zone"})
        self.assertEqual(params["name"], "Air")
        self.assertEqual(params["region_name"], "Air zone")
        self.assertCovered("CFD.SUBTRACT_OBSTACLE", set(params))


def _zone_values(**over):
    values = {"zone": "cylinder", "zone_body": "", "lengths_x": 1.0, "lengths_y": 2.0, "lengths_z": 3.0,
              "position_x": 4.0, "position_y": 5.0, "position_z": 6.0, "radius": 1.0, "height": 2.0,
              "base_x": 0.0, "base_y": 0.0, "base_z": 0.0, "axis": "+x", "axis_from": "", "zone_margin": 0.5,
              "name": "Rotor", "region_name": "Rotor", "outside_name": "Stator", "outside_region_name": "Stator"}
    values.update(over)
    return values


class Zones(_Coverage):
    def test_box_and_solid_zones(self):
        box = commands.zone_params(_zone_values(zone="box"))
        self.assertEqual(box["zone"], "box")
        self.assertEqual(box["lengths"], [1.0, 2.0, 3.0])
        self.assertEqual(box["position"], [4.0, 5.0, 6.0])
        self.assertNotIn("radius", box)
        solid = commands.zone_params(_zone_values(zone="solid", zone_body="Cylinder001"))
        self.assertEqual(solid["zone"], "Cylinder001")
        with self.assertRaises(ValueError):
            commands.zone_params(_zone_values(zone="solid"))

    def test_every_key(self):
        sent = set()
        for over in ({}, {"zone": "box"}, {"axis_from": "Shaft.Face1"}):
            sent |= set(commands.zone_params(_zone_values(**over)))
        for op in ("CFD.ROTATING_REGION", "CFD.POROUS_REGION"):
            self.assertCovered(op, sent & spec_keys(op))
            self.assertLessEqual(spec_keys(op) - SELECTION_KEYS, sent | {"fluid"}, op)

    def test_visible_fields(self):
        shown = commands.zone_visible_fields("box")
        self.assertTrue(shown["lengths_x"] and not shown["radius"] and not shown["zone_body"])
        self.assertTrue(commands.zone_visible_fields("solid")["zone_body"])


def _refinement_values(**over):
    values = {"preset": "None", "margin": 1.0, "uniform": True, "flow_axis": "None", "flow_ref": "",
              "reverse_flow": False, "extend_upstream": 0.0, "extend_downstream": 5.0, "level": 2, "name": "Ref",
              "margins": False, "margin_upstream": 1.0, "margin_downstream": 2.0, "margin_side": 3.0,
              "margin_top": 4.0, "margin_bottom": 5.0, "up_axis": "+y"}
    values.update({name: 1.0 for name in commands.REFINEMENT_MARGIN_FIELDS})
    values.update(over)
    return values


class Refinement(_Coverage):
    def test_flow_named_margins(self):
        params = commands.refinement_params(_refinement_values(margins=True, flow_axis="+z", up_axis="+y"))
        self.assertEqual(params, {"level": 2, "name": "Ref", "flow_axis": "+z", "up_axis": "+y",
                                  "margins": {"upstream": 1.0, "downstream": 2.0, "side": 3.0, "top": 4.0,
                                              "bottom": 5.0}})
        with self.assertRaises(FieldError) as caught:
            commands.refinement_params(_refinement_values(margins=True, flow_axis="+y", up_axis="+y"))
        self.assertEqual(caught.exception.field, "up_axis")
        with self.assertRaises(FieldError):
            commands.refinement_params(_refinement_values(margins=True, flow_axis="Reference"))

    def test_every_key(self):
        sent = set()
        for over in ({}, {"uniform": False, "flow_axis": "+x"}, {"flow_axis": "Reference", "flow_ref": "B.Face1"},
                     {"preset": "wake", "flow_axis": "+x"}, {"margins": True}):
            sent |= set(commands.refinement_params(_refinement_values(**over)))
        self.assertCovered("CFD.REFINEMENT_VOLUME", sent | {"around"})

    def test_visible_fields(self):
        shown = commands.refinement_visible_fields(True, "+x", False, True)
        self.assertTrue(shown["up_axis"] and shown["margin_upstream"])
        self.assertFalse(shown["margin"] or shown["preset"] or shown["extend_downstream"])
        shown = commands.refinement_visible_fields(True, "None", False, False)
        self.assertFalse(shown["up_axis"])
        self.assertTrue(shown["margin"])


def _overset_values(**over):
    values = {"background": "Fluid", "around": ("Rotor",), "margin": 2.0, "cushion": "Uniform", "upstream": 1.0,
              "downstream": 2.0, "side": 3.0, "top": 4.0, "bottom": 5.0, "flow_axis": "+y", "up_axis": "+z",
              "refinement_level": 2, "target_size": 0.5, "name": "Ov", "region_name": "Overset Volume"}
    values.update(over)
    return values


class Overset(_Coverage):
    def test_modes(self):
        uniform = commands.overset_params(_overset_values())
        self.assertEqual(set(uniform["margins"].values()), {2.0})
        self.assertNotIn("flow_axis", uniform)
        flow = commands.overset_params(_overset_values(cushion="Flow-relative"))
        self.assertEqual(flow["margins"]["downstream"], 2.0)
        self.assertEqual((flow["flow_axis"], flow["up_axis"]), ("+y", "+z"))
        self.assertNotIn("target_size", commands.overset_params(_overset_values(target_size=0.0)))
        with self.assertRaises(FieldError):
            commands.overset_params(_overset_values(cushion="Flow-relative", up_axis="-y"))
        self.assertCovered("CFD.OVERSET_REGION", set(uniform) | set(flow))

    def test_fields(self):
        names = {f.name for f in commands.overset_extra_fields()}
        self.assertLessEqual({"cushion", "flow_axis", "up_axis", "name", "target_size", "refinement_level"}, names)


class VolumeExtract(_Coverage):
    def test_detect_openings_lists_each_opening(self):
        """D-B029-4: the Inspect line lists the openings (id, size, review mark), not only their count."""
        payload = {"needs_review": 1, "proposals": [
            {"id": "open_1", "equivalent_diameter_mm": 4.0, "area_mm2": 12.5, "normal": (0, 0, 1),
             "status": "proposed"},
            {"id": "open_2", "equivalent_diameter_mm": 2.0, "area_mm2": 3.1, "normal": None, "status": "review"}]}
        lines = commands_volume.openings_summary(payload).splitlines()
        self.assertTrue(lines[0].startswith("2 opening(s) proposed, 1 need review"))
        self.assertTrue(lines[1].startswith("open_1") and "A=12.5" in lines[1])
        self.assertIn("[needs review]", lines[2])

    def values(self, **over):
        fields = commands_volume.volume_extract_fields((1.0, 2.0, 3.0), ("Duct.Face1",))
        values = {f.name: f.default for f in fields}
        values.update(over)
        return values

    def test_every_key(self):
        params = commands_volume.volume_base_params(self.values(**{
            **BUDGET, "use_seed": True, "seeds": "1, 2, 3; 4 5 6", "use_outside": True, "leak_max_gap": 5.0,
            "contact_tolerance": 0.01, "name": "Air", "region_name": "Air"}))
        self.assertEqual(params["seeds"], [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]])
        self.assertEqual(params["outside"], [1.0, 2.0, 3.0])
        self.assertEqual(params["openings"], ["Duct.Face1"])
        state = vr.ReviewState([{"id": "W:O1", "status": "proposed"}])
        state.set_accepted("W:O1", True)
        state.set_port_name("W:O1", "In")
        state.set_port_role("W:O1", "inlet")
        review = state.params()
        self.assertEqual(review["port_roles"], {"W:O1": "inlet"})
        sent = set(params) | set(review) | {"walls"}
        self.assertCovered("CFD.EXTRACT_PREPARED", sent)
        self.assertCovered("CFD.EXTRACT_INTERNAL", sent - {"cap_openings", "name_caps"})

    def test_defaults_send_no_options(self):
        params = commands_volume.volume_base_params(self.values(openings=()))
        self.assertEqual(params, {"cap_openings": False, "name_caps": False, "leak_max_gap": 10.0,
                                  "name": "Fluid", "region_name": "Fluid"})

    def test_bad_seed_refused_on_its_field(self):
        with self.assertRaises(FieldError) as caught:
            commands_volume.volume_base_params(self.values(seeds="1, 2"))
        self.assertEqual(caught.exception.field, "seeds")

    def test_role_needs_known_opening_and_role(self):
        state = vr.ReviewState([{"id": "W:O1", "status": "proposed"}])
        with self.assertRaises(vr.OpeningReviewError):
            state.set_port_role("W:O9", "inlet")
        with self.assertRaises(vr.OpeningReviewError):
            state.set_port_role("W:O1", "fluid_volume")
        state.set_accepted("W:O1", True)
        state.set_port_role("W:O1", "outlet")
        self.assertNotIn("port_roles", state.params())  # no name, no role: the facade refuses a nameless role

    def test_detect_openings_budget(self):
        self.assertCovered("CFD.DETECT_OPENINGS", set(commands.repair_budget_params(BUDGET)) | {"walls"})


class CapAll(_Coverage):
    def test_every_key(self):
        names = [f.name for f in commands_cfd_solver.cap_all_fields()]
        self.assertEqual(len(names), len(set(names)))
        params = commands_cfd_solver.cap_all_params(
            {"extension": 5.0, "name_caps": True, "name": "F", "region_name": "F", "leak_max_gap": 2.0, **BUDGET},
            ["Duct"])
        self.assertCovered("CFD.CAP_ALL_OPENINGS", set(params))
        self.assertNotIn("leak_max_gap", commands_cfd_solver.cap_all_params({"leak_max_gap": 0.0}, ["Duct"]))


class Protect(_Coverage):
    def test_regions(self):
        params = commands_autoprep.protect_params({"action": "Protect", "faces": ("Body.Face2",), "label": "P",
                                                   "regions": "Inlet, Seal"}, "Body", set())
        self.assertEqual(params["regions"], ["Inlet", "Seal"])
        only = commands_autoprep.protect_params({"action": "Toggle", "faces": (), "regions": "Seal"}, "Body", {1})
        self.assertEqual(only, {"target": "Body", "action": "add", "regions": ["Seal"]})
        with self.assertRaises(FieldError):
            commands_autoprep.protect_params({"action": "Toggle", "faces": (), "regions": ""}, "Body", set())
        self.assertCovered("PREP.PROTECT", set(params))


class Wrap(_Coverage):
    def test_every_key(self):
        names = {f.name for f in commands_wrap.wrap_output_fields()}
        self.assertEqual(names, {"name", "representation", "export_path", "overwrite"})
        params = commands_wrap.wrap_params(
            {"resolution": 1.0, "gap_close": 0.5, "memory_budget_mb": 512, "max_deviation": 0.3, "name": "Env",
             "representation": "mesh", "export_path": "C:/tmp/env.stl"}, ["Body"],
            [("Port", (0.0, 0.0, 0.0), 0.0)])
        self.assertCovered("PREP.WRAP.ENVELOPE", set(params))
        plain = commands_wrap.wrap_params({"resolution": 1.0, "name": "", "representation": "auto",
                                           "export_path": ""}, ["Body"], [])
        self.assertEqual(sorted(plain), ["gap_close", "resolution", "targets"])


if __name__ == "__main__":
    unittest.main()
