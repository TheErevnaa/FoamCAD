# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI access to IB-13 (per-face enclosure padding) and IA-A-12 (surface-quality
colours). Runs without FoamCAD: only the pure value translations are tested
here; the live panels are driven by the GUI harness."""

from __future__ import annotations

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
    from foamcad.cfd.domain import PADDING_FACES  # noqa: E402
    from foamcad.facade import Quantity  # noqa: E402
    from foamcad.facade.params import DECLARED  # noqa: E402
    from Gui import commands  # noqa: E402
    from Gui import commands_gp7  # noqa: E402
    from Gui import commands_publish  # noqa: E402
    from Gui.ribbon_spec import iter_buttons  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class EnclosurePaddingTests(unittest.TestCase):
    def test_every_box_face_has_one_field(self):
        self.assertEqual(sorted(commands.ENCLOSURE_PADDING_FIELDS.values()), sorted(PADDING_FACES))

    def test_padding_mapping(self):
        values = {name: Quantity(i, "mm") for i, name in enumerate(commands.ENCLOSURE_PADDING_FIELDS)}
        padding = commands.enclosure_padding(values)
        self.assertEqual(padding["-x"].value, 0)
        self.assertEqual(padding["+z"].value, 5)
        self.assertIn("padding", DECLARED["CFD.ENCLOSURE.BOX"])
        self.assertIn("obstacles", DECLARED["CFD.SUBTRACT_OBSTACLE"])

    def test_the_cylinder_tooltip_names_its_panel_fields(self):
        """M7 D-B029-11: it said the clearances are refined "through the operation record"."""
        tip = commands_publish.EnclosureCylinder.tool_tip
        self.assertNotIn("operation record", tip)
        for label in ("Upstream", "Downstream", "Radial"):
            self.assertIn(label, tip)

    def test_per_face_starts_from_the_clearances_set(self):
        """M7 D-B029-10: Per face opened at 60/120/60... while External showed 300/600/300/300/300."""
        from foamcad.cfd.domain import Bounds, Margins, box_enclosure  # noqa: PLC0415
        clear = {"upstream": 300.0, "downstream": 600.0, "side": 250.0, "top": 200.0, "bottom": 100.0}
        model = Bounds(xmin=0, ymin=0, zmin=0, xmax=60, ymax=40, zmax=10)
        for flow, up in (("+x", "Auto"), ("-x", "Auto"), ("+y", "-z"), ("+z", "Auto"), ("-z", "-x")):
            pad = commands.padding_from_clearances(dict(clear, flow_axis=flow, up_axis=up))
            box = box_enclosure(model, Margins(**clear), flow_axis=flow,
                                up_axis=("+y" if flow.endswith("z") else "+z") if up == "Auto" else up)
            self.assertEqual((pad["pad_xmin"], pad["pad_ymin"], pad["pad_zmin"]),
                             tuple(m - b for m, b in zip(model.minimum, box.minimum)), (flow, up))
            self.assertEqual((pad["pad_xmax"], pad["pad_ymax"], pad["pad_zmax"]),
                             tuple(b - m for m, b in zip(model.maximum, box.maximum)), (flow, up))


class EnclosureFieldsByShapeTests(unittest.TestCase):
    """A6-21: the Enclosure panel shows only the clearances its shape uses."""

    def test_sphere_shows_one_clearance(self):
        shown = commands.enclosure_visible_fields("Sphere", "Uniform")
        self.assertEqual(sorted(k for k in ("upstream", "downstream", "side", "top", "bottom", "flow_axis", "up_axis")
                                if shown[k]), ["side"])
        self.assertFalse(shown["clearance_mode"])

    def test_cylinder_has_no_top_bottom_or_up_axis(self):
        shown = commands.enclosure_visible_fields("Cylinder", "Uniform")
        self.assertTrue(shown["upstream"] and shown["downstream"] and shown["side"] and shown["flow_axis"])
        self.assertFalse(shown["top"] or shown["bottom"] or shown["up_axis"])

    def test_box_per_face_swaps_to_the_padding_fields(self):
        shown = commands.enclosure_visible_fields("Box", "Per face")
        self.assertTrue(all(shown[name] for name in commands.ENCLOSURE_PADDING_FIELDS))
        self.assertFalse(shown["upstream"] or shown["flow_axis"])
        self.assertTrue(commands.enclosure_visible_fields("Box", "Uniform")["up_axis"])
        # BUG-4787: naming the flow's ends uses the flow axis per face too
        self.assertTrue(commands.enclosure_visible_fields("Box", "Per face", tag_flow_ends=True)["flow_axis"])
        self.assertFalse(commands.enclosure_visible_fields("Sphere", "Per face", tag_flow_ends=True)["flow_axis"])


class VolumeExtractAcceptAllTests(unittest.TestCase):
    """A6-22: Accept all ticks every clean opening and never one that needs review; detection runs on open."""

    def test_accept_all_skips_needs_review(self):
        from Gui import volume_extract_panel as panel

        proposals = [{"id": "o1", "status": "proposed"}, {"id": "o2", "status": "needs_review"},
                     {"id": "o3", "status": "proposed"}]
        self.assertEqual(panel.acceptable_ids(proposals), ["o1", "o3"])
        source = open(panel.__file__, encoding="utf-8").read()
        self.assertIn("QTimer.singleShot(0, self.detect)", source)


class EnclosureCustomTests(unittest.TestCase):
    """D9: the Custom Enclosure panel's pure translations."""

    @staticmethod
    def _values(**over):
        values = {"source": "Bounds", "solid": "Tunnel", "subtract_obstacles": False}
        for i, name in enumerate(("xmin", "ymin", "zmin", "xmax", "ymax", "zmax")):
            values[name] = Quantity(float(i), "mm")
        values.update(over)
        return values

    def test_bounds_mode_gives_bounds_and_no_shape(self):
        params = commands_publish.enclosure_custom_params(self._values())
        self.assertEqual(set(params), {"bounds"})
        self.assertEqual([q.value for q in params["bounds"]["min"]], [0.0, 1.0, 2.0])
        self.assertEqual([q.value for q in params["bounds"]["max"]], [3.0, 4.0, 5.0])

    def test_solid_mode_gives_shape_and_no_bounds(self):
        params = commands_publish.enclosure_custom_params(self._values(source="Existing solid"))
        self.assertEqual(params, {"shape": "Tunnel"})

    def test_subtract_is_sent_only_when_set(self):
        self.assertNotIn("subtract_obstacles", commands_publish.enclosure_custom_params(self._values()))
        params = commands_publish.enclosure_custom_params(self._values(subtract_obstacles=True))
        self.assertIs(params["subtract_obstacles"], True)

    def test_every_key_is_declared_by_the_operation(self):
        for source in ("Bounds", "Existing solid"):
            params = commands_publish.enclosure_custom_params(
                self._values(source=source, subtract_obstacles=True))
            self.assertLessEqual(set(params), set(DECLARED["CFD.ENCLOSURE.CUSTOM"]))

    def test_seed_grows_the_model_box_by_the_characteristic_length(self):
        box = types.SimpleNamespace(XMin=0.0, YMin=0.0, ZMin=0.0, XMax=100.0, YMax=40.0, ZMax=20.0)
        seed = commands_publish.enclosure_custom_seed(box, 100.0)
        self.assertEqual(seed, {"xmin": -100.0, "ymin": -100.0, "zmin": -100.0,
                                "xmax": 200.0, "ymax": 140.0, "zmax": 120.0})
        self.assertEqual({name for name, _l, _a in commands_publish.ENCLOSURE_CUSTOM_WALLS}, set(seed))

    def test_solid_chooser_offers_other_solids_only(self):
        def obj(name, solids, null=False):
            shape = types.SimpleNamespace(Solids=solids, isNull=lambda: null)
            return types.SimpleNamespace(Name=name, Shape=shape)

        objects = [obj("Body", [1]), obj("Tunnel", [1]), obj("Skin", []), obj("Empty", [1], null=True),
                   types.SimpleNamespace(Name="Sketch")]
        self.assertEqual(commands_publish.enclosure_custom_solids(objects, ["Body"]), ["Tunnel"])
        self.assertEqual(commands_publish.enclosure_custom_solids([obj("Body", [1])], ["Body"]), [])

    def test_the_command_is_registered_on_the_ribbon_and_previewable(self):
        from foamcad.facade.preview import GEOMETRY_COMMANDS

        self.assertIs(commands_publish.COMMANDS["FoamCAD_EnclosureCustom"], commands_publish.EnclosureCustom)
        self.assertIn("CFD.ENCLOSURE.CUSTOM", GEOMETRY_COMMANDS)
        entries = {b.action: b for _t, _g, b in iter_buttons()}
        self.assertEqual(entries["FoamCAD_EnclosureCustom"].facade, "CFD.ENCLOSURE.CUSTOM")


class SurfaceQualityTests(unittest.TestCase):
    def test_each_analysis_is_one_tool(self):
        """PLAN-021 A4-21: Surface Quality opens the tool that owns each analysis, so the two entries
        share one field table and one implementation (the table is that tool's own)."""
        from Gui import commands_datum_analysis, commands_surface  # noqa: PLC0415

        owners = {"FoamCAD_CurvatureMap": commands_gp7.CurvatureMap,
                  "FoamCAD_DraftAnalysis": commands_datum_analysis.DraftAnalysis,
                  "FoamCAD_SurfaceDeviation": commands_surface.SurfaceDeviation}
        self.assertEqual(sorted(commands_gp7.QUALITY_TOOLS), ["Curvature", "Deviation", "Draft"])
        registry = dict(commands_gp7.COMMANDS, **commands_datum_analysis.COMMANDS, **commands_surface.COMMANDS)
        actions = {button.action for _tab, _group, button in iter_buttons()}
        for kind, command in commands_gp7.QUALITY_TOOLS.items():
            self.assertIs(registry[command], owners[command], kind)
            self.assertIn(command, actions, kind)  # the same tool its own ribbon entry opens
        # PLAN-024 W3-H (BUG-2860): Surface Quality runs PREP.ANALYZE itself with every surface-quality key
        # (the shared Check Geometry fields); "Show in the view" still opens the tool above.
        import ast  # noqa: PLC0415
        import inspect  # noqa: PLC0415

        source = inspect.getsource(commands_gp7.SurfaceQuality)
        fields = [n for n in ast.walk(ast.parse(source))
                  if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "OptionField"]
        self.assertEqual(sorted(f.args[0].value for f in fields), ["show_in_view", "surface_quality"])
        self.assertIn("surface_quality_fields(", source)
        self.assertIn("invoke_then(self.operation_id", source)

    def test_ribbon_entry(self):
        actions = {button.action: button for _tab, _group, button in iter_buttons()}
        self.assertEqual(actions["FoamCAD_SurfaceQuality"].facade, "PREP.ANALYZE")
        self.assertIn("FoamCAD_SurfaceQuality", commands_gp7.COMMANDS)


class ReachableOptionTests(unittest.TestCase):
    """PREP.SHARE_TOPOLOGY, CHT tolerance and baffle faces are reachable from the GUI."""

    def test_share_topology_has_a_ribbon_button_and_command(self):
        actions = {button.action: button for _tab, _group, button in iter_buttons()}
        self.assertEqual(actions["FoamCAD_ShareTopology"].facade, "PREP.SHARE_TOPOLOGY")
        self.assertIs(commands.COMMANDS["FoamCAD_ShareTopology"], commands.ShareTopology)
        self.assertEqual(set(DECLARED["PREP.SHARE_TOPOLOGY"]),
                         {"bodies", "tolerance", "name_interfaces", "auto_tolerance", "overlap_owner"})

    def test_baffle_faces_field(self):
        self.assertEqual(commands.baffle_faces("1, 3 Face5"), [1, 3, 5])
        self.assertEqual(commands.baffle_faces(""), [])
        with self.assertRaises(ValueError):
            commands.baffle_faces("Edge2")

    def test_blank_names_keep_the_handler_default(self):
        values = commands._named({"name": "", "region_name": "Rotor", "radius": 1},
                                 "name", "region_name")
        self.assertEqual(values, {"region_name": "Rotor", "radius": 1})
        for key in ("name", "region_name", "outside_name", "outside_region_name"):
            self.assertIn(key, DECLARED["CFD.ROTATING_REGION"])
        self.assertIn("faces", DECLARED["CFD.BAFFLE_DEFINE"])
        self.assertIn("tolerance", DECLARED["CFD.CHT_SPLIT"])


if __name__ == "__main__":
    unittest.main()
