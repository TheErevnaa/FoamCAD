# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-D / BUG-2777: the Advanced-group keys of Surface, Repair and Regions panels (pure)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from foamcad.facade.param_spec import SPEC  # noqa: E402
from Gui import surface_keys_params as kp  # noqa: E402
from Gui import surface_params as sp  # noqa: E402


def key(op, name):
    return next(k for k in kp.ADVANCED[op] if k.name == name)


class Table(unittest.TestCase):
    def test_every_advanced_and_mcp_only_key_is_a_real_key_of_its_operation(self):
        for table in (kp.ADVANCED, kp.MCP_ONLY):
            for op, keys in table.items():
                self.assertIn(op, SPEC, op)
                for k in keys:
                    name = getattr(k, "name", k)
                    self.assertIn(name, SPEC[op], "%s.%s" % (op, name))

    def test_no_key_is_both_advanced_and_mcp_only(self):
        for op, keys in kp.MCP_ONLY.items():
            advanced = {k.name for k in kp.ADVANCED.get(op, ())}
            self.assertFalse(advanced & set(keys), op)
            for reason in keys.values():
                self.assertTrue(reason.strip())

    def test_every_field_builds_in_the_advanced_group(self):
        for op, keys in kp.ADVANCED.items():
            for k in keys:
                kwargs = kp.field_kwargs(op, k)
                self.assertEqual(kwargs["group"], "Advanced")
                self.assertEqual(kwargs["name"], k.name)
                if kwargs["kind"] == "choice":
                    self.assertIn(kwargs["default"], kwargs["choices"], "%s.%s" % (op, k.name))

    def test_choice_uses_the_operation_enum_and_its_default(self):
        kwargs = kp.field_kwargs("PREP.HEAL", key("PREP.HEAL", "policy"))
        self.assertEqual(set(kwargs["choices"]), set(SPEC["PREP.HEAL"]["policy"].type.values))
        self.assertEqual(kwargs["default"], "declared_tolerance")

    def test_specs_skip_fields_the_panel_already_has(self):
        names = [k.name for k in kp.specs("PREP.SEW", ("tolerance",))]
        self.assertNotIn("tolerance", names)
        self.assertIn("policy", names)

    def test_network_fill_types_cover_the_operation_enum(self):
        values = {v.lower() for v in SPEC["CAD.SURFACE.NETWORK"]["fill_type"].type.values}
        self.assertEqual({v.lower() for v in sp.NETWORK_FILL_TYPES}, values)


class Parse(unittest.TestCase):
    def test_untouched_fields_send_nothing(self):
        values = {"name": "", "policy": kp.UNSET, "tolerance": Quantity(0.0, "mm")}
        self.assertEqual(kp.params("PREP.SEW", values), {})
        self.assertEqual(kp.params("PREP.HEAL", {"name": "", "policy": "declared_tolerance"}),
                         {"policy": "declared_tolerance"})

    def test_set_fields_are_sent_and_win_over_the_payload(self):
        payload = {"target": "Body", "name": "Auto"}
        out = kp.with_advanced("PREP.SEW", payload, {"name": " Sewn ", "tolerance": Quantity(0.2, "mm")})
        self.assertEqual(out["name"], "Sewn")
        self.assertEqual(float(out["tolerance"]), 0.2)
        self.assertEqual(out["target"], "Body")

    def test_present_fields_are_not_read(self):
        out = kp.with_advanced("PREP.SEW", {"tolerance": 1}, {"tolerance": Quantity(5, "mm")}, ("tolerance",))
        self.assertEqual(out, {"tolerance": 1})

    def test_text_kinds(self):
        self.assertEqual(kp.parse(key("PREP.REMOVE_SMALL", "faces"), "3, 7"), [3, 7])
        with self.assertRaises(ValueError):
            kp.parse(key("PREP.REMOVE_SMALL", "faces"), "0, x")
        self.assertEqual(kp.parse(key("PREP.ANALYZE", "pull_direction"), "0,0,1"), [0.0, 0.0, 1.0])
        with self.assertRaises(ValueError):
            kp.parse(key("PREP.ANALYZE", "pull_direction"), "0,1")
        self.assertEqual(kp.parse(key("PREP.ANALYZE", "surface_quality"), "Draft, curvature"),
                         ["draft", "curvature"])
        with self.assertRaises(ValueError):
            kp.parse(key("PREP.ANALYZE", "surface_quality"), "colour")
        pts = kp.parse(key("CAD.SURFACE.DEVIATION", "points"), "1,2,3; 4,5,6")
        self.assertEqual([[float(c) for c in p] for p in pts], [[1, 2, 3], [4, 5, 6]])
        with self.assertRaises(ValueError):
            kp.parse(key("CAD.SURFACE.DEVIATION", "points"), "1,2")

    def test_numbers_and_bools_send_only_changes(self):
        self.assertIsNone(kp.parse(key("CAD.SURFACE.NETWORK", "max_degree"), 8))
        self.assertEqual(kp.parse(key("CAD.SURFACE.NETWORK", "max_degree"), 5), 5)
        self.assertIsNone(kp.parse(key("SEM.VALIDATE", "require_fluid_volume"), True))
        self.assertIs(kp.parse(key("SEM.VALIDATE", "require_fluid_volume"), False), False)

    def test_overwrite_choice_becomes_a_bool(self):
        self.assertEqual(kp.params("SEM.BULK_RENAME", {"overwrite": "No"}), {"overwrite": False})
        self.assertEqual(kp.params("SEM.BULK_RENAME", {"overwrite": kp.UNSET}), {})

    def test_a_refusal_names_its_field(self):  # D9: shown beside the field
        with self.assertRaises(ValueError) as caught:
            kp.params("PREP.REMOVE_SMALL", {"faces": "0, x"})
        self.assertEqual(caught.exception.field, "faces")
        self.assertIn("numbers", caught.exception.text)

    def test_faces_pick(self):
        self.assertEqual(kp.params("SEM.INTERFACE.CREATE", {"members": ("B.Face1", "B.Face2")}),
                         {"members": ["B.Face1", "B.Face2"]})


if __name__ == "__main__":
    unittest.main()
