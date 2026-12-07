# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.DISPLAY.SET (BUG-2262): view-provider properties through the facade, on fakes.

The live path (a real ViewProviderPartExt re-tessellating) is the MCP check in
Plan/artifacts/mcp-coverage-20261108/; this pins the handler's rules.
"""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import display_properties as dp  # noqa: E402
from foamcad.cad import handlers  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402

_TYPES = {"Deviation": "App::PropertyFloatConstraint", "AngularDeflection": "App::PropertyAngle",
          "DisplayMode": "App::PropertyEnumeration", "PointSize": "App::PropertyFloatConstraint",
          "Lighting": "App::PropertyEnumeration", "BoundingBox": "App::PropertyBool",
          "Visibility": "App::PropertyBool", "Transparency": "App::PropertyPercent",
          "ShapeColor": "App::PropertyColor", "PointColor": "App::PropertyColor", "Proxy": "App::PropertyPythonObject",
          "OnTopWhenSelected": "App::PropertyEnumeration"}
_ENUMS = {"DisplayMode": ["Flat Lines", "Shaded", "Wireframe", "Points"],
          "Lighting": ["One side", "Two side"], "OnTopWhenSelected": ["Disabled", "Enabled"]}


class _Angle:
    def __init__(self, value):
        self.Value = value


class _VObj:
    """A Part view provider's View tab: constraint clamping included, as FoamCAD does it."""

    def __init__(self):
        object.__setattr__(self, "values", {"Deviation": 0.5, "AngularDeflection": _Angle(28.5),
                                            "DisplayMode": "Flat Lines", "PointSize": 2.0,
                                            "Lighting": "Two side", "BoundingBox": False, "Visibility": True,
                                            "Transparency": 0, "ShapeColor": (0.8, 0.8, 0.8), "PointColor": (0, 0, 0), "Proxy": None,
                                            "OnTopWhenSelected": "Disabled"})

    PropertiesList = property(lambda self: list(_TYPES))

    def getTypeIdOfProperty(self, prop):  # noqa: N802 - FoamCAD API
        return _TYPES[prop]

    def getEditorMode(self, prop):  # noqa: N802
        return ["Hidden"] if prop == "OnTopWhenSelected" else []

    def getEnumerationsOfProperty(self, prop):  # noqa: N802
        return _ENUMS[prop]

    def __getattr__(self, prop):
        return self.values[prop]

    def __setattr__(self, prop, value):
        if prop == "Deviation":
            value = min(max(value, 0.001), 100.0)
        if prop == "AngularDeflection":
            value = _Angle(min(max(value, 1.0), 180.0))
        self.values[prop] = value


class _Obj:
    def __init__(self, name, vobj=True, group=None, folder=False):
        self.Name, self.Label, self.TypeId = name, name, "App::DocumentObjectGroup" if folder else "Part::Feature"
        self.ViewObject = _VObj() if vobj else None
        self.Shape = None if folder else object()
        self.Group = group or []
        self._folder = folder

    def isDerivedFrom(self, kind):  # noqa: N802
        return self._folder and kind == "App::DocumentObjectGroup"


class DisplaySet(unittest.TestCase):
    def setUp(self):
        self.body, self.other = _Obj("Body"), _Obj("Other")
        self.folder = _Obj("Folder", group=[self.other], folder=True)
        self.headless = _Obj("Headless", vobj=False)
        objects = {o.Name: o for o in (self.body, self.other, self.folder, self.headless)}
        self.doc = types.SimpleNamespace(Name="Doc", getObject=objects.get)
        self.recorded = []
        patcher = mock.patch.object(handlers, "_record", lambda ctx, obj, created=True: self.recorded.append(obj.Name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_op(self, **params):
        ctx = types.SimpleNamespace(document=self.doc, artifacts=[],
                                    command=types.SimpleNamespace(command_id="CAD.DISPLAY.SET", params=params))
        dp.set_display(ctx)
        return ctx.artifacts[0].payload

    def refused(self, **params):
        with self.assertRaises(handlers.GeometryError) as caught:
            self.run_op(**params)
        return str(caught.exception)

    def test_tessellation_is_set_and_recorded(self):
        payload = self.run_op(objects=["Body"], deviation=0.02, angular_deflection=Quantity(5, "deg"))
        vobj = self.body.ViewObject
        self.assertEqual(vobj.Deviation, 0.02)
        self.assertEqual(vobj.AngularDeflection.Value, 5.0)
        self.assertEqual(payload["applied"]["Body"], {"Deviation": 0.02, "AngularDeflection": 5.0})
        self.assertEqual(payload["changed"], ["Body"])
        self.assertEqual(self.recorded, ["Body"])

    def test_unchanged_value_records_nothing(self):
        payload = self.run_op(objects=["Body"], deviation=0.5)
        self.assertEqual(payload["changed"], [])
        self.assertEqual(self.recorded, [])

    def test_display_mode_and_generic_properties(self):
        self.run_op(objects="Body", display_mode="Shaded", point_size=4,
                    properties={"Lighting": "One side", "BoundingBox": True})
        vobj = self.body.ViewObject
        self.assertEqual((vobj.DisplayMode, vobj.PointSize, vobj.Lighting, vobj.BoundingBox),
                         ("Shaded", 4.0, "One side", True))

    def test_folder_sets_every_body_below_it(self):
        self.run_op(objects=["Folder"], deviation=0.1)
        self.assertEqual(self.other.ViewObject.Deviation, 0.1)

    def test_bad_values_are_refused_and_nothing_is_written(self):
        cases = {"display_mode": "Glossy", "point_size": True}
        for key, value in cases.items():
            self.assertIn("Body", self.refused(objects=["Body"], **{key: value}))
        self.assertIn("one of", self.refused(objects=["Body"], properties={"Lighting": "Three side"}))
        self.assertIn("true or false", self.refused(objects=["Body"], properties={"BoundingBox": 1}))
        self.assertIn("explicit unit", self.refused(objects=["Body"], angular_deflection=5))  # Contract A.3: unit needed
        self.assertEqual(self.body.ViewObject.DisplayMode, "Flat Lines")

    def test_out_of_range_value_is_refused_and_rolled_back(self):
        message = self.refused(objects=["Body"], deviation=0.0001, display_mode="Shaded")
        self.assertIn("outside its range", message)
        self.assertEqual(self.body.ViewObject.Deviation, 0.5)
        self.assertEqual(self.recorded, [])

    def test_properties_owned_by_other_ops_point_to_them(self):
        self.assertIn("CAD.VISIBILITY.SET", self.refused(objects=["Body"], properties={"Visibility": False}))
        self.assertIn("CAD.APPEARANCE.SET", self.refused(objects=["Body"], properties={"Transparency": 50}))

    def test_unsupported_hidden_and_missing_properties(self):
        self.assertIn("App::PropertyColor", self.refused(objects=["Body"], properties={"PointColor": [1, 0, 0]}))
        self.assertIn("not editable", self.refused(objects=["Body"], properties={"OnTopWhenSelected": "Enabled"}))
        self.assertIn("no view property", self.refused(objects=["Body"], properties={"Nope": 1}))

    def test_headless_object_is_refused(self):
        self.assertIn("GUI session", self.refused(objects=["Headless"], deviation=0.1))

    def test_the_refusal_names_a_gui_module_that_left_sys_modules(self):
        # BUG-2275: with FoamGui out of sys.modules every ViewObject is None; the message says so.
        with patch_modules():
            sys.modules.pop("FoamGui", None)
            self.assertIn("left sys.modules", self.refused(objects=["Headless"], deviation=0.1))
            self.assertEqual(dp.view_provider(self.headless)[0], None)
            self.assertIs(dp.view_provider(self.body)[0], self.body.ViewObject)
        with patch_modules({"FoamGui": types.ModuleType("FoamGui")}):
            self.assertIn("no view provider for it", self.refused(objects=["Headless"], deviation=0.1))

    def test_nothing_requested_and_duplicates_are_refused(self):
        self.assertIn("give deviation", self.refused(objects=["Body"]))
        self.assertIn("twice", self.refused(objects=["Body"], deviation=0.1, properties={"Deviation": 0.2}))


class Registration(unittest.TestCase):
    def test_op_is_declared_display_only_and_dimensionless(self):
        from foamcad.facade.dispatch import DISPLAY_ONLY_OPERATIONS
        from foamcad.facade.params import DECLARED, DIMENSIONLESS
        self.assertIn("CAD.DISPLAY.SET", DISPLAY_ONLY_OPERATIONS)
        self.assertEqual(DECLARED["CAD.DISPLAY.SET"], frozenset(
            {"objects", "deviation", "angular_deflection", "display_mode", "point_size", "properties"}))
        self.assertEqual(DIMENSIONLESS["CAD.DISPLAY.SET"], frozenset({"deviation", "point_size"}))

    def test_module_never_imports_gui(self):
        import ast
        tree = ast.parse(Path(dp.__file__).read_text(encoding="utf-8"))
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertNotIn("FoamGui", imported)
        self.assertFalse([m for m in imported if m == "Gui" or m.startswith("Gui.")])


if __name__ == "__main__":
    unittest.main()
