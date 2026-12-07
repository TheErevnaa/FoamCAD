# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 fix round 2, H-11: exchange regressions in plain CPython (the kernel is doubled).

- BUG-1842: the B-spline swap for OffsetSurface faces must never call `toNurbs()` on the model's own shape (it
  converts the geometry in place and left the GUI process with an invalid solid), must keep the offset surface when
  the copy is invalid or its volume differs, and must always put the model's shape back. The old (W3) function is
  embedded below as `_w3_offset_surfaces_as_bsplines`: the red leg proves this check catches it.
- BUG-1881: the user-data rule, the Part 21 string coding, the property sets written into / read from STEP text, and
  a source scan that fails when the product uses a property group `step_properties.INTERNAL_GROUPS` does not list.
"""

from __future__ import annotations

import ast
import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.publish import handlers, step_properties  # noqa: E402


# ---------------------------------------------------------------------------------------------------- BUG-1842
class OffsetSurface:
    """Name matters: `_offset_surface_owners` looks for a face whose surface type is called this."""


class _Face:
    Surface = OffsetSurface()


class _Shape:
    """A shape whose geometry state is shared between a shape and the shapes made from it by `toNurbs` (OCCT's
    TShape handles), and independent after `copy()` (a deep copy)."""

    def __init__(self, state=None, corrupt_on_nurbs=True):
        self.state = state if state is not None else {"valid": True, "volume": 100.0}
        self.corrupt_on_nurbs = corrupt_on_nurbs
        self.nurbs_volume = None            # what the converted shape measures; None = as the corrupted state
        self.Faces = [_Face()]
        self.Solids = [self]

    Volume = property(lambda self: self.state["volume"])

    def isNull(self):  # noqa: N802 - FoamCAD API
        return False

    def isValid(self):  # noqa: N802 - FoamCAD API
        return self.state["valid"]

    def copy(self):
        clone = _Shape(dict(self.state), self.corrupt_on_nurbs)
        clone.nurbs_volume = self.nurbs_volume
        return clone

    def toNurbs(self):  # noqa: N802 - FoamCAD API
        """In place on the geometry it holds (BUG-1842): the shape it was called on is the one corrupted."""
        if self.corrupt_on_nurbs:
            self.state["valid"] = False
            self.state["volume"] = 103.0
        elif self.nurbs_volume is not None:
            return _Shape({"valid": True, "volume": self.nurbs_volume}, False)
        return _Shape(self.state, self.corrupt_on_nurbs)


class _Obj:
    Name = "Dash"
    Label = "Dash"
    TypeId = "Part::Feature"
    OutListRecursive = ()

    def __init__(self, shape):
        self.Shape = shape
        self.writes = []                    # the shapes the writer would have seen, in order

    def setPropertyStatus(self, *_args):  # noqa: N802 - FoamCAD API
        pass

    def purgeTouched(self):  # noqa: N802 - FoamCAD API
        pass

    def __setattr__(self, name, value):
        if name == "Shape" and "writes" in self.__dict__:
            self.writes.append(value)
        object.__setattr__(self, name, value)


# The W3 implementation (before F-B), kept verbatim as the red leg.
@contextlib.contextmanager
def _w3_offset_surfaces_as_bsplines(objects):
    swapped, converted = [], []
    try:
        for obj in handlers._offset_surface_owners(objects):
            original = obj.Shape
            try:
                nurbs = original.toNurbs()
            except Exception:  # noqa: BLE001
                continue
            handlers._set_shape_quietly(obj, nurbs)
            swapped.append((obj, original))
            converted.append(obj.Name)
        yield converted
    finally:
        for obj, original in reversed(swapped):
            handlers._set_shape_quietly(obj, original)


def _run(convert, shape):
    obj = _Obj(shape)
    original = obj.Shape
    seen = {}
    with convert([obj]) as converted:
        seen["during"] = obj.Shape
        seen["converted"] = list(converted)
    return obj, original, seen


class TestOffsetSurfaceSwap(unittest.TestCase):
    def test_corrupting_toNurbs_never_touches_the_models_shape(self):
        obj, original, seen = _run(handlers._offset_surfaces_as_bsplines, _Shape())
        self.assertTrue(original.isValid())
        self.assertEqual(original.Volume, 100.0)
        self.assertIs(obj.Shape, original)

    def test_an_invalid_copy_is_not_written(self):
        _obj, original, seen = _run(handlers._offset_surfaces_as_bsplines, _Shape())
        self.assertEqual(seen["converted"], [])
        self.assertIs(seen["during"], original)          # the offset surface is written, the read-back check judges it

    def test_a_copy_with_another_volume_is_not_written(self):
        shape = _Shape(corrupt_on_nurbs=False)
        shape.nurbs_volume = 101.0                      # 1 % off: outside the 0.1 % gate
        _obj, original, seen = _run(handlers._offset_surfaces_as_bsplines, shape)
        self.assertEqual(seen["converted"], [])
        self.assertIs(seen["during"], original)

    def test_a_faithful_copy_is_written_and_the_model_shape_restored(self):
        shape = _Shape(corrupt_on_nurbs=False)
        shape.nurbs_volume = 100.05                     # 0.05 %: inside the gate
        obj, original, seen = _run(handlers._offset_surfaces_as_bsplines, shape)
        self.assertEqual(seen["converted"], ["Dash"])
        self.assertIsNot(seen["during"], original)
        self.assertIs(obj.Shape, original)

    def test_a_raising_toNurbs_keeps_the_offset_surface(self):
        shape = _Shape()
        shape.copy = lambda: SimpleNamespace(toNurbs=lambda: (_ for _ in ()).throw(RuntimeError("access violation")))
        _obj, original, seen = _run(handlers._offset_surfaces_as_bsplines, shape)
        self.assertEqual(seen["converted"], [])
        self.assertIs(seen["during"], original)

    def test_red_the_w3_function_corrupts_the_model_shape(self):
        """The same scenario against the W3 code: the model's shape comes back invalid. This is why the fix exists."""
        _obj, original, _seen = _run(_w3_offset_surfaces_as_bsplines, _Shape())
        self.assertFalse(original.isValid())
        self.assertEqual(original.Volume, 103.0)


# ---------------------------------------------------------------------------------------------------- BUG-1881
class _Prop:
    def __init__(self, value, kind="App::PropertyString", group="Data", status=(21,)):
        self.value, self.kind, self.group, self.status = value, kind, group, list(status)


class _Doc:
    """A document object that has properties by name."""

    def __init__(self, name, label=None, props=None, proxy=None):
        self.__dict__["_props"] = dict(props or {})
        self.__dict__["Name"] = name
        self.__dict__["Label"] = label or name
        self.__dict__["Proxy"] = proxy
        self.__dict__["Group"] = []

    PropertiesList = property(lambda self: list(self._props))

    def __getattr__(self, name):
        try:
            return self.__dict__["_props"][name].value
        except KeyError:
            raise AttributeError(name) from None

    def getPropertyStatus(self, name):  # noqa: N802 - FoamCAD API
        return self._props[name].status

    def getGroupOfProperty(self, name):  # noqa: N802 - FoamCAD API
        return self._props[name].group

    def getTypeIdOfProperty(self, name):  # noqa: N802 - FoamCAD API
        return self._props[name].kind

    def isDerivedFrom(self, _kind):  # noqa: N802 - FoamCAD API
        return False

    def hasExtension(self, kind):  # noqa: N802 - FoamCAD API
        return kind == "App::GroupExtension" and bool(self.Group)


class TestUserDataRule(unittest.TestCase):
    def rec(self, obj):
        return {(e["name"]): e for e in step_properties.user_properties(obj)}

    def test_user_added_properties_are_user_data(self):
        obj = _Doc("Plate", props={"Material": _Prop("Steel"), "Mass": _Prop(12.5, "App::PropertyFloat")})
        found = self.rec(obj)
        self.assertEqual({k: v["value"] for k, v in found.items()}, {"Material": "Steel", "Mass": "12.5"})

    def test_static_properties_are_not(self):
        obj = _Doc("Plate", props={"Length": _Prop(5.0, "App::PropertyLength", "Box", status=())})
        self.assertEqual(self.rec(obj), {})

    def test_foamcad_internal_properties_are_not(self):
        obj = _Doc("Plate", props={
            "Radius": _Prop(3.0, "App::PropertyFloat", "Fillet"),             # an internal group
            "FoamCADHidden": _Prop("x"),                                       # FoamCAD-named
            "Anything": _Prop("x", group="FoamCAD Scale"),                      # FoamCAD-prefixed group
            "FileColours": _Prop("x", group="File"),                           # exchange-owned
            "Scratch": _Prop("x", status=(21, "Transient")),                    # not saved
        })
        self.assertEqual(self.rec(obj), {})

    def test_a_foamcad_feature_object_has_no_user_data(self):
        class Feature:
            __module__ = "foamcad.cad.features"

        obj = _Doc("Hole", props={"Anything": _Prop("x")}, proxy=Feature())
        self.assertEqual(self.rec(obj), {})

    def test_the_bom_group_and_the_custom_table_are_user_data(self):
        obj = _Doc("Fastener", props={
            "FoamCADPartNumber": _Prop("FB-100", group="FoamCAD BOM"),
            "FoamCADCustomProperties": _Prop({"Supplier": "ACME", "Lot": "7"}, "App::PropertyMap", "FoamCAD BOM"),
        })
        found = self.rec(obj)
        self.assertEqual({k: v["value"] for k, v in found.items()},
                         {"FoamCADPartNumber": "FB-100", "Supplier": "ACME", "Lot": "7"})

    def test_a_link_is_listed_with_its_reason_not_dropped(self):
        obj = _Doc("Plate", props={"Reference": _Prop(object(), "App::PropertyLink")})
        entry = self.rec(obj)["Reference"]
        self.assertIsNone(entry["value"])
        self.assertIn("PropertyLink", entry["reason"])

    def test_every_literal_group_the_product_uses_is_classified(self):
        """A new internal property group must be added to INTERNAL_GROUPS or it would be exported as user data."""
        root = Path(__file__).resolve().parents[1]
        used = set()
        for folder in ("foamcad", "Gui"):
            for path in (root / folder).rglob("*.py"):
                try:
                    tree = ast.parse(path.read_text(encoding="utf-8"))
                except (SyntaxError, OSError, UnicodeDecodeError):
                    continue
                for node in ast.walk(tree):
                    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                            and node.func.attr == "addProperty" and len(node.args) >= 3
                            and isinstance(node.args[2], ast.Constant) and isinstance(node.args[2].value, str)):
                        used.add(node.args[2].value)
        unknown = {g for g in used if not g.startswith("FoamCAD") and g not in step_properties.INTERNAL_GROUPS}
        self.assertEqual(unknown, set(), "add these property groups to step_properties.INTERNAL_GROUPS")


STEP_TEXT = """ISO-10303-21;
HEADER;
ENDSEC;
DATA;
#1 = APPLICATION_CONTEXT('x');
#5 = PRODUCT_DEFINITION('design','',#6,#9);
#6 = PRODUCT_DEFINITION_FORMATION('','',#7);
#7 = PRODUCT('Plate','Plate','',(#8));
#8 = PRODUCT_CONTEXT('',#1,'mechanical');
#9 = PRODUCT_DEFINITION_CONTEXT('part definition',#1,'design');
#15 = PRODUCT_DEFINITION('design','',#16,#9);
#16 = PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE('','',#17,.NOT_KNOWN.);
#17 = PRODUCT('Twin','Twin','',(#8));
#25 = PRODUCT_DEFINITION('design','',#26,#9);
#26 = PRODUCT_DEFINITION_FORMATION('','',#27);
#27 = PRODUCT('Twin','Twin','',(#8));
ENDSEC;
END-ISO-10303-21;
"""


class TestStepPropertySets(unittest.TestCase):
    def test_part21_string_coding_round_trips(self):
        for text in ("Steel", "O'Brien", "a\\b", "äö mm²", "x\U0001F600y", "", "''", "\\X2\\00E4\\X0\\"):
            self.assertEqual(step_properties.decode(step_properties.encode(text)), text, text)
        self.assertNotIn("'", step_properties.encode("O'Brien").replace("''", ""))
        self.assertTrue(step_properties.encode("ä").isascii())

    def write(self, records):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.step"
            path.write_text(STEP_TEXT, encoding="latin-1")
            result = step_properties.embed(str(path), records)
            return result, path.read_text(encoding="latin-1")

    def record(self, product, name, value, **extra):
        return {"object": product, "product": product, "name": name, "value": value, "type": "App::PropertyString",
                "reason": "", **extra}

    def test_a_property_is_written_and_read_back_through_the_property_set(self):
        result, text = self.write([self.record("Plate", "Material", "Steel"), self.record("Plate", "Note", "O'Brien ä")])
        self.assertTrue(all(r["carried"] for r in result))
        self.assertEqual(step_properties.read_properties(text), {"Plate": {"Material": "Steel", "Note": "O'Brien ä"}})
        self.assertIn("PROPERTY_DEFINITION('Material','FoamCAD user property',#5)", text)
        self.assertTrue(text.rstrip().endswith("END-ISO-10303-21;"))

    def test_entity_numbers_do_not_collide(self):
        _result, text = self.write([self.record("Plate", "A", "1"), self.record("Plate", "B", "2")])
        numbers = [int(n) for n in __import__("re").findall(r"^#(\d+)\s*=", text, __import__("re").M)]
        self.assertEqual(len(numbers), len(set(numbers)))

    def test_a_product_name_the_file_repeats_is_a_listed_loss(self):
        result, text = self.write([self.record("Twin", "A", "1")])
        self.assertFalse(result[0]["carried"])
        self.assertIn("2 products", result[0]["reason"])
        self.assertEqual(step_properties.read_properties(text), {})

    def test_a_missing_product_is_a_listed_loss(self):
        result, _text = self.write([self.record("Nope", "A", "1")])
        self.assertFalse(result[0]["carried"])
        self.assertIn("no product named", result[0]["reason"])

    def test_a_non_text_value_is_not_written_and_keeps_its_reason(self):
        result, text = self.write([self.record("Plate", "Ref", None, reason="a PropertyLink cannot be written")])
        self.assertFalse(result[0]["carried"])
        self.assertEqual(result[0]["reason"], "a PropertyLink cannot be written")
        self.assertEqual(text.replace("\r", ""), STEP_TEXT)          # nothing to carry: the file is untouched

    def test_summary_separates_carried_from_lost(self):
        result, _ = self.write([self.record("Plate", "A", "1"), self.record("Nope", "B", "2")])
        block = step_properties.summary(result)
        self.assertEqual([c["name"] for c in block["carried"]], ["A"])
        self.assertEqual([c["name"] for c in block["not_carried"]], ["B"])


if __name__ == "__main__":
    unittest.main()
