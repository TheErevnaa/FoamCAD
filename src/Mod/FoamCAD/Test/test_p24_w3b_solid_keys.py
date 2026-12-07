# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-B / BUG-2764: the Solid-feature panel keys (Round Edge, Fillet, Datum, Loft, Sweep).

Pure: the parameter builders behind the panels, and every key they send is a key the operation takes.
Plain CPython; FoamApp/FoamGui stubbed for Gui.commands.
"""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType("FoamApp")
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({"FoamApp": _foamapp_stub, "FoamGui": types.ModuleType("FoamGui")})

with _STUBS:
    from Gui.commands import datum_create_params, primitive_placement  # noqa: E402
    from Gui import commands_gp7 as gp7  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402
from foamcad.facade.param_spec import SPEC  # noqa: E402
from foamcad.facade.value_types import Refused  # noqa: E402
from Gui import fillet_stations as fs  # noqa: E402
from Gui import surface_keys_params as kp  # noqa: E402

setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def accepted(op):
    return {k for k, p in SPEC[op].items() if not isinstance(p.type, Refused)}


ROUND = {"mode": "Round", "distance": 2.0, "radius_mode": "Constant", "width": 3.0, "distance1": 1.0,
         "distance2": 2.0, "rho": 0.5, "hold_line": "", "setback": 0.0, "radius_rows": "", "keep_features": (),
         "propagate": True, "method": "Edge", "name": ""}


class RoundEdge(unittest.TestCase):
    def req(self, **change):
        return fs.edge_round_request(dict(ROUND, **change), "Box", [1, 2])

    def test_plain_round_keeps_its_old_payload(self):
        self.assertEqual(self.req(), ("DIRECT.PULL.EDGE_ROUND", {"base": "Box", "edges": [1, 2], "distance": 2.0}))

    def test_every_round_type_sends_its_keys(self):
        self.assertEqual(self.req(radius_mode="Chordal width")[1]["width"], 3.0)
        conic = self.req(radius_mode="Conic")[1]
        self.assertEqual(conic["distances"], [1.0, 2.0])
        self.assertIn("rho", conic)
        self.assertEqual(self.req(radius_mode="Hold line", hold_line="Box.Edge3")[1]["hold_line"], "Box.Edge3")
        self.assertEqual(float(self.req(setback=1.5)[1]["setback"]), 1.5)
        self.assertEqual(len(self.req(radius_rows="1:5")[1]["rows"]), 2)
        self.assertEqual(self.req(keep_features=("Box.Face2",))[1]["keep_features"], [2])
        self.assertIs(self.req(propagate=False)[1]["propagate"], False)
        self.assertEqual(self.req(method="Rolling ball")[1]["method"], "rolling_ball")
        self.assertEqual(self.req(name=" R1 ")[1]["name"], "R1")

    def test_chamfer_and_its_name(self):
        self.assertEqual(self.req(mode="Chamfer", name="C"),
                         ("CAD.CHAMFER", {"base": "Box", "edges": [1, 2], "distance": 2.0, "name": "C"}))

    def test_every_sent_key_is_taken_by_the_operation(self):
        cases = ({}, {"radius_mode": "Chordal width"}, {"radius_mode": "Conic"},
                 {"radius_mode": "Hold line", "hold_line": "Box.Edge3"}, {"setback": 1.5}, {"radius_rows": "1:5"},
                 {"keep_features": ("Box.Face2",)}, {"propagate": False}, {"method": "Rolling ball"},
                 {"name": "R"}, {"mode": "Chamfer", "name": "C"})
        for change in cases:
            op, params = self.req(**change)
            self.assertEqual(sorted(set(params) - accepted(op)), [], change)

    def test_no_edges_is_refused(self):
        with self.assertRaisesRegex(ValueError, "selected edges"):
            fs.edge_round_request(dict(ROUND), "Box", [])

    def test_every_round_type_has_its_field_list(self):
        self.assertEqual(set(fs.EDGE_ROUND_FIELDS), set(fs.EDGE_ROUND_MODES))
        shown = {name for names in fs.EDGE_ROUND_FIELDS.values() for name in names}
        self.assertEqual(shown, set(fs.EDGE_ROUND_ALL))


class FilletName(unittest.TestCase):
    VALUES = {"radius_mode": "Constant", "radius": 2.0, "radius_start": 2.0, "radius_end": 4.0, "stations": "",
              "radius_rows": "", "width": 3.0, "propagate": True, "method": "Edge"}

    def test_name_is_sent_only_when_typed(self):
        self.assertNotIn("name", fs.request(dict(self.VALUES, name="  "), "Block", [3])[1])
        self.assertEqual(fs.request(dict(self.VALUES, name="F1"), "Block", [3])[1]["name"], "F1")
        op, params = fs.request(dict(self.VALUES, radius_mode="Variable", name="V1"), "Block", [3])
        self.assertEqual((op, params["name"]), ("CAD.FILLET.VARIABLE", "V1"))


class _Q:
    def __init__(self, value):
        self.value = value


def _datum(**over):
    values = dict(kind="Plane", reference="World", mode="Auto", plane="XY", axis="Z", offset=_Q(0.0),
                  angle=_Q(0.0), rotation=_Q(0.0), flip=False, parameter=0.0, position_x=_Q(0.0),
                  position_y=_Q(0.0), position_z=_Q(0.0), body=False, size=_Q(100.0))
    values.update(over)
    return values


class DatumName(unittest.TestCase):
    def test_name_is_sent_only_when_typed(self):
        self.assertNotIn("name", datum_create_params(_datum(name="")))
        self.assertEqual(datum_create_params(_datum(name=" Top ")).get("name"), "Top")
        self.assertIn("name", accepted("CAD.DATUM.CREATE"))


class LoftSweepKeys(unittest.TestCase):
    def test_loft_and_sweep_advanced_keys(self):
        self.assertEqual([k.name for k in kp.ADVANCED["CAD.LOFT"]],
                         ["name", "check_compatibility", "mode", "binormal", "auxiliary", "transition",
                          "profile_orientation"])
        self.assertEqual([k.name for k in kp.ADVANCED["CAD.SWEEP"]], ["name", "guide_scale", "helix_origin"])
        for op in ("CAD.LOFT", "CAD.SWEEP"):
            for k in kp.ADVANCED[op]:
                self.assertIn(k.name, accepted(op), "%s.%s" % (op, k.name))

    def test_untouched_loft_and_sweep_keys_send_nothing(self):
        for op in ("CAD.LOFT", "CAD.SWEEP"):
            values = {k.name: kp.field_kwargs(op, k)["default"] for k in kp.ADVANCED[op]}
            self.assertEqual(kp.params(op, values), {}, op)

    def test_set_loft_keys_are_sent(self):
        out = kp.params("CAD.LOFT", {"name": "L", "check_compatibility": False, "mode": "frenet",
                                     "binormal": "0, 0, 1", "auxiliary": "Aux", "transition": "Round corner",
                                     "profile_orientation": "normal_to_path"})
        self.assertEqual(out, {"name": "L", "check_compatibility": False, "mode": "frenet", "binormal": [0, 0, 1],
                               "auxiliary": "Aux", "transition": "Round corner",
                               "profile_orientation": "normal_to_path"})

    def test_sweep_helix_origin_is_three_lengths(self):
        out = kp.params("CAD.SWEEP", {"helix_origin": "10, 0, 5", "guide_scale": "across"})
        self.assertEqual(out["guide_scale"], "across")
        self.assertEqual(out["helix_origin"], [Quantity(10.0, "mm"), Quantity(0.0, "mm"), Quantity(5.0, "mm")])
        with self.assertRaises(ValueError) as caught:
            kp.params("CAD.SWEEP", {"helix_origin": "1, 2"})
        self.assertEqual(getattr(caught.exception, "field", None), "helix_origin")
        with self.assertRaises(ValueError):
            kp.params("CAD.SWEEP", {"helix_origin": "1, 2, 3; 4, 5, 6"})

    def test_panel_fields_are_not_repeated(self):
        sweep_own = ("solid", "mode", "binormal", "transition", "scale", "twist", "helix_axis", "tolerance")
        self.assertEqual([k.name for k in kp.specs("CAD.SWEEP", sweep_own)], ["name", "guide_scale", "helix_origin"])


class PrimitiveAndUpToName(unittest.TestCase):
    def test_primitive_name_only_when_typed(self):
        base = {"radius": 5.0, "x": 0.0, "y": 0.0, "z": 0.0, "reference": "World", "axis": "Z", "rotation": 0.0}
        self.assertNotIn("name", primitive_placement(dict(base, name=" ")))
        self.assertEqual(primitive_placement(dict(base, name=" Ball "))["name"], "Ball")
        self.assertIn("name", accepted("CAD.PRIMITIVE.CREATE"))

    def test_pull_up_to_name_only_when_typed(self):
        values = {"faces": ("Box.Face6",), "up_to": "Wall.Face1", "offset": 0.0, "result_policy": "Modify",
                  "target_body": "", "component_name": "Component"}
        self.assertNotIn("name", gp7.up_to_request(dict(values, name="")))
        out = gp7.up_to_request(dict(values, name="ToWall"))
        self.assertEqual(out["name"], "ToWall")
        self.assertEqual(sorted(set(out) - accepted("DIRECT.PULL.UP_TO")), [])


if __name__ == "__main__":
    unittest.main()
