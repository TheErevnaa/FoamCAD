"""CAD.SURFACE.THICKEN parameter spec after T2 (Plan/artifacts/thicken-t2-20261013/CONTRACT.md).

Plain CPython: the MCP input schema (`declared_parameters`) and the Facade's pre-handler check
(`params.check`) are both generated from `param_spec`, so a refusal here is what an agent gets before any
geometry runs.

- BUG-292: the schema publishes offset1 / offset2 / reverse, the one-of rules, a positive bound on
  thickness and tolerance, and a `source` pattern that admits faces and whole objects but not edges or
  vertices (T0 found `(Face|Edge|Vertex)` and no bound).
- BUG-291 (spec half): the structural contract rules are refused by `params.check`, i.e. at workflow_put
  and at the facade, as INVALID_INPUT, before anything runs.
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.discovery import declared_parameters  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402
from foamcad.facade import params  # noqa: E402

OP = "CAD.SURFACE.THICKEN"


def mm(v):
    return Quantity(v, "mm")


def patterns(node):
    """Every `pattern` string below a JSON-schema node."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "pattern":
                yield value
            else:
                yield from patterns(value)
    elif isinstance(node, list):
        for item in node:
            yield from patterns(item)


class ThickenSpecTests(unittest.TestCase):
    def setUp(self):
        self.declared = declared_parameters(OP)
        self.schema = self.declared["input_schema"]
        self.props = self.schema["properties"]

    def check(self, **given):
        params.check(OP, given)

    def refused(self, **given):
        with self.assertRaises(params.InvalidParameter, msg=str(sorted(given))) as ctx:
            self.check(**given)
        return str(ctx.exception)

    # ---------------------------------------------------------------- schema (BUG-292)

    def test_schema_lists_every_key(self):
        self.assertEqual(set(self.props), {"name", "source", "thickness", "side", "offset1", "offset2", "reverse",
                                           "tolerance", "walls", "wall_direction", "result", "target",
                                           "face_offsets", "replace"})
        self.assertEqual(self.props["reverse"]["type"], "boolean")
        for key in ("offset1", "offset2", "thickness", "tolerance"):
            self.assertEqual(self.props[key]["type"], "object", key)
            self.assertEqual(self.props[key]["properties"]["$type"], {"const": "quantity"}, key)
        self.assertEqual(self.props["side"]["enum"], ["normal", "reverse", "symmetric"])

    def test_only_source_is_unconditionally_required(self):
        self.assertEqual(self.schema["required"], ["source"])
        self.assertNotIn("thickness", self.declared["required"])
        self.assertNotIn("offset1", self.declared["required"])

    def test_the_one_of_rules_are_published(self):
        self.assertTrue(self.schema.get("allOf"), "the conditional rules must be in the input schema (allOf)")
        text = " ".join(self.declared.get("conditional", []))
        for key in ("thickness", "offset1", "offset2", "side", "reverse"):
            self.assertIn(key, text, "the rule text must name %s" % key)

    def test_thickness_and_tolerance_are_positive_offsets_are_signed(self):
        for key in ("thickness", "tolerance"):
            self.assertEqual(self.props[key]["properties"]["value"].get("exclusiveMinimum"), 0, key)
        for key in ("offset1", "offset2"):
            value = self.props[key]["properties"]["value"]
            self.assertNotIn("exclusiveMinimum", value, key)
            self.assertNotIn("minimum", value, key)

    def test_source_pattern_admits_faces_and_objects_not_edges_or_vertices(self):
        found = list(patterns(self.props["source"]))
        self.assertTrue(found, "source has a face-reference pattern")
        for ref in ("Src.Face1", "My Body.Face12"):
            self.assertTrue(any(re.match(p, ref) for p in found), ref)
        for ref in ("Src.Edge1", "Src.Vertex3", "Src.Edge12"):
            self.assertFalse(any(re.match(p, ref) for p in found), ref + " must not be a thicken source")

    # ---------------------------------------------------------------- accepted forms

    def test_legacy_and_t2_forms_pass(self):
        self.check(source=["Src.Face1"], thickness=mm(1))
        self.check(source="Src", thickness=mm(1), side="Symmetric", tolerance=mm(0.1))
        self.check(source=["Src.Face1"], offset1=mm(1))
        self.check(source=["Src.Face1"], offset1=mm(2), offset2=mm(1), reverse=True, name="T")
        self.check(source=["Src.Face1"], offset1=mm(-0.5), offset2=mm(1))
        self.check(source=["Src.Face1"], offset1=mm(0), offset2=mm(1))

    # ---------------------------------------------------------------- refusals (BUG-291, spec half)

    def test_thickness_and_offset1_together_are_refused(self):
        self.refused(source=["Src.Face1"], thickness=mm(1), offset1=mm(1))

    def test_neither_thickness_nor_offset1_is_refused(self):
        self.refused(source=["Src.Face1"])
        self.refused(source=["Src.Face1"], offset2=mm(1))
        self.refused(source=["Src.Face1"], side="normal")

    def test_side_only_with_thickness(self):
        self.refused(source=["Src.Face1"], offset1=mm(1), side="reverse")

    def test_offset2_and_reverse_only_with_offset1(self):
        self.refused(source=["Src.Face1"], thickness=mm(1), offset2=mm(1))
        self.refused(source=["Src.Face1"], thickness=mm(1), reverse=True)

    def test_values_are_typed_and_bounded(self):
        self.refused(source=["Src.Face1"], thickness=mm(0))
        self.refused(source=["Src.Face1"], thickness=mm(-1))
        self.refused(source=["Src.Face1"], offset1=mm(1), tolerance=mm(0))
        self.refused(source=["Src.Face1"], offset1="one mm")  # "1 mm" is a Quantity since BUG-3636
        self.refused(source=["Src.Face1"], offset1=mm(1), reverse="yes")
        self.refused(source=["Src.Face1"], offset1=mm(1), offset3=mm(1))
        self.refused(source=["Src.Edge1"], thickness=mm(1))
        self.refused(source=["Src.Vertex1"], offset1=mm(1))
        self.refused(source=[], offset1=mm(1))

    def test_refusals_name_the_keys_involved(self):
        message = self.refused(source=["Src.Face1"], thickness=mm(1), offset1=mm(1))
        self.assertIn("thickness", message)
        self.assertIn("offset1", message)


if __name__ == "__main__":
    unittest.main()
