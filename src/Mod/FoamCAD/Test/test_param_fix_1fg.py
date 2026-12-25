# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 lane 1FG: the parameter defects BUG-2325, 2333, 2331, 2332, 2329, 2336, 2335 and 2356.

Runs without FoamCAD: the document is faked (the pattern of test_param_binding.py), because what is
under test is the handler's decision. The geometry side (a real sketch angle, a real rotation, the
FoamScan probes) is in Test/param_fix_1fg_check.py.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import math
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Quantity, Source  # noqa: E402
from foamcad.facade.params import InvalidParameter  # noqa: E402
from foamcad.param import register_all  # noqa: E402
from foamcad.param.formula import rename_identifier  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


class _Constraint:
    def __init__(self, name, kind, value):
        self.Name, self.Type, self.Value = name, kind, value


class _Sketch:
    Name = "Sketch"
    State = []
    Shape = None

    def __init__(self):
        self.Constraints = [_Constraint("twist", "Angle", 0.0), _Constraint("width", "Distance", 10.0)]
        self.datums = {}

    def setDatum(self, index, value):
        self.Constraints[index].Value = value
        self.datums[index] = value


class _Sweep:
    """A sweep whose twist law is a list of numbers (BUG-2336)."""

    Name = "Sweep"
    State = []
    Shape = None
    PropertiesList = ("Twist", "Label")

    def __init__(self):
        self.Twist = [0.0, 0.0, 0.0]


class _Rotation:
    """Enough of Base.Rotation: Axis (a copy), Angle (radians), Q, built from (axis, degrees) normalised."""

    def __init__(self, axis=(0.0, 0.0, 1.0), degrees=0.0):
        if not isinstance(axis, tuple):
            axis = (axis.x, axis.y, axis.z)
        n = math.sqrt(sum(c * c for c in axis)) or 1.0
        self._axis = tuple(c / n for c in axis)
        self.Angle = math.radians(degrees)
        self.Q = (0, 0, 0, 1)

    @property
    def Axis(self):
        return types.SimpleNamespace(x=self._axis[0], y=self._axis[1], z=self._axis[2])


class _Placement:
    def __init__(self):
        self.Rotation = _Rotation()
        self.Base = types.SimpleNamespace(x=0.0, y=0.0, z=0.0)


class _Tilted:
    """A body whose placement rotation is bound component by component; counts the writes."""

    Name = "Body"
    State = []
    Shape = None
    PropertiesList = ("Placement", "Label")

    def __init__(self):
        object.__setattr__(self, "writes", 0)
        object.__setattr__(self, "_placement", _Placement())

    @property
    def Placement(self):
        copy = _Placement()
        copy.Rotation = self._placement.Rotation
        copy.Base = self._placement.Base
        return copy

    @Placement.setter
    def Placement(self, value):
        object.__setattr__(self, "writes", self.writes + 1)
        object.__setattr__(self, "_placement", value)


class _Document:
    Name = "doc"

    def __init__(self):
        self.sketch, self.sweep, self.body = _Sketch(), _Sweep(), _Tilted()
        self.Objects = [self.sketch, self.sweep, self.body]

    def getObject(self, name):
        return {o.Name: o for o in self.Objects}.get(name)

    def recompute(self):
        pass


class _Case(unittest.TestCase):
    def setUp(self):
        self.document = _Document()
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.document)
        register_all(self.facade)
        self._keys = 0

    def run_command(self, command_id, actor=Actor.USER, **params):
        self._keys += 1
        source = Source.GUI if actor is Actor.USER else Source.FOAMAGENT
        return self.facade.execute(Command(command_id=command_id, actor=actor, source=source,
                                           expected_revision=self.graph.head,
                                           idempotency_key=f"1fg-{self._keys}", params=params))

    def ok(self, command_id, actor=Actor.USER, **params):
        result = self.run_command(command_id, actor, **params)
        self.assertTrue(result.succeeded, result.message)
        return result

    def registry(self):
        return self.regions.__foamcad_parameters__

    def value(self, export_name):
        return self.registry().find_by_export_name(export_name).value

    def refused(self, result, *fragments):
        self.assertIsNot(result.status, LifecycleState.COMMITTED, result.message)
        for fragment in fragments:
            self.assertIn(fragment, result.message)


class TestBareNumberFormula(_Case):
    """BUG-2325: a formula of plain numbers takes the declared dimension, in its canonical unit."""

    def test_bare_number_formula_on_a_length(self):
        self.ok("PARAM.REGISTER", name="offset", dimension="length", formula="-14 - 4")
        self.assertAlmostEqual(self.value("offset"), -18.0)

    def test_bare_number_formula_on_an_angle(self):
        self.ok("PARAM.REGISTER", name="tilt", dimension="angle", formula="30")
        self.assertAlmostEqual(self.value("tilt"), 30.0)

    def test_a_formula_reading_a_scalar_parameter_into_a_length_is_still_refused(self):
        self.ok("PARAM.REGISTER", name="n", dimension="scalar", value=Quantity(3.0, ""))
        self.refused(self.run_command("PARAM.REGISTER", name="gap", dimension="length", formula="n * 2"))


class TestSketchAngleInRadians(_Case):
    """BUG-2333: an angle parameter driving a sketch Angle constraint writes radians."""

    def setUp(self):
        super().setUp()
        self.ok("PARAM.REGISTER", name="twist", value=Quantity(30.0, "deg"))
        self.ok("PARAM.BIND.SKETCH", parameter="twist", object="Sketch", constraint="twist")

    def test_set_rebuild_writes_radians(self):
        self.ok("PARAM.SET", parameter="twist", value=Quantity(50.0, "deg"), rebuild=True)
        self.assertAlmostEqual(self.document.sketch.Constraints[0].Value, math.radians(50.0))

    def test_regenerate_writes_radians_and_then_holds(self):
        for degrees in (30.0, 50.0, 0.0, -40.0):
            self.ok("PARAM.REGENERATE", values={"twist": Quantity(degrees, "deg")})
            self.assertAlmostEqual(self.document.sketch.Constraints[0].Value, math.radians(degrees))
        self.document.sketch.datums.clear()
        self.ok("PARAM.REGENERATE", values={"twist": Quantity(-40.0, "deg")})
        self.assertEqual(self.document.sketch.datums, {}, "an unchanged angle is not written again")

    def test_a_length_on_a_distance_is_unchanged(self):
        self.ok("PARAM.REGISTER", name="width", value=Quantity(12.0, "mm"))
        self.ok("PARAM.BIND.SKETCH", parameter="width", object="Sketch", constraint="width")
        self.ok("PARAM.SET", parameter="width", value=Quantity(14.0, "mm"), rebuild=True)
        self.assertEqual(self.document.sketch.Constraints[1].Value, 14.0)


class TestRenameIdentifier(unittest.TestCase):
    def test_references_are_renamed_and_nothing_else(self):
        self.assertEqual(rename_identifier("2*width + 10 mm", "width", "span"), "2*span + 10 mm")
        self.assertEqual(rename_identifier("sin(width) + pi", "width", "span"), "sin(span) + pi")
        self.assertEqual(rename_identifier("widths + width_2", "width", "span"), "widths + width_2")
        self.assertEqual(rename_identifier("mm + 3 mm", "mm", "span"), "span + 3 mm")
        self.assertEqual(rename_identifier("floor + floor(floor)", "floor", "g"), "g + floor(g)")  # BUG-2356


class TestRename(_Case):
    """BUG-2331: PARAM.RENAME rewrites formulas, constraints and configurations in one revision."""

    def setUp(self):
        super().setUp()
        self.ok("PARAM.REGISTER", name="width", value=Quantity(10.0, "mm"))
        self.ok("PARAM.REGISTER", name="gap", formula="2*width + 1 mm", constraints=["width > 1 mm"])
        self.ok("PARAM.CONFIG.ADD", name="A", values={"width": Quantity(20.0, "mm")})

    def test_rename_rewrites_every_reader(self):
        head = self.graph.head
        result = self.ok("PARAM.RENAME", parameter="width", new_name="span")
        self.assertEqual(self.graph.get(self.graph.head).parent, head, "one revision")
        registry = self.registry()
        self.assertIsNone(registry.find_by_export_name("width"))
        self.assertEqual(registry.find_by_export_name("span").value, 10.0)
        gap = registry.find_by_export_name("gap")
        self.assertEqual(gap.formula, "2*span + 1 mm")
        self.assertEqual(tuple(gap.constraints), ("span > 1 mm",))
        self.assertIn("span", registry.configurations[0]["values"])
        self.assertNotIn("width", registry.configurations[0]["values"])
        payload = next(a.payload for a in result.artifacts if a.kind == "parameter_renamed")
        self.assertEqual((payload["from"], payload["to"], payload["rewritten"]), ("width", "span", ["gap"]))
        self.ok("PARAM.SET", parameter="span", value=Quantity(4.0, "mm"))
        self.assertAlmostEqual(self.value("gap"), 9.0)

    def test_a_taken_name_is_refused_and_nothing_changes(self):
        self.refused(self.run_command("PARAM.RENAME", parameter="width", new_name="gap"), "gap")
        self.assertEqual(self.registry().find_by_export_name("gap").formula, "2*width + 1 mm")

    def test_a_constant_name_is_refused_and_a_function_name_is_not(self):
        # BUG-2356: a bare function name reads the parameter; a bare constant is the constant.
        self.refused(self.run_command("PARAM.RENAME", parameter="width", new_name="pi"), "reserved")
        self.ok("PARAM.RENAME", parameter="width", new_name="floor")
        self.assertEqual(self.registry().find_by_export_name("gap").formula, "2*floor + 1 mm")
        self.ok("PARAM.SET", parameter="floor", value=Quantity(4.0, "mm"))
        self.assertAlmostEqual(self.value("gap"), 9.0)


class TestFunctionNamedParameters(_Case):
    """BUG-2356: a parameter named like a formula function is read where the name stands bare."""

    def test_a_bare_function_name_reads_the_parameter(self):
        self.ok("PARAM.REGISTER", name="floor", dimension="length", value=Quantity(5.0, "mm"), unit="mm")
        self.ok("PARAM.REGISTER", name="body_floor_z", dimension="length", formula="((0 * 1 mm) + floor)")
        self.assertAlmostEqual(self.value("body_floor_z"), 5.0)
        self.ok("PARAM.SET", parameter="floor", value=Quantity(7.5, "mm"))
        self.assertAlmostEqual(self.value("body_floor_z"), 7.5)

    def test_a_call_is_still_the_function(self):
        self.ok("PARAM.REGISTER", name="floor", dimension="length", value=Quantity(5.7, "mm"), unit="mm")
        self.ok("PARAM.REGISTER", name="max", dimension="length", value=Quantity(2.0, "mm"), unit="mm")
        self.ok("PARAM.REGISTER", name="z", dimension="length", formula="floor(floor / 1 mm) * 1 mm + max(max, 3 mm)")
        self.assertAlmostEqual(self.value("z"), 8.0)

    def test_a_bare_function_name_with_no_parameter_is_an_unresolved_reference(self):
        result = self.ok("PARAM.REGISTER", name="z", dimension="length", formula="floor + 1 mm")
        self.assertTrue(any("floor" in w for w in result.warnings), result.warnings)
        self.assertEqual(self.registry().find_by_export_name("z").dependencies(), {"floor"})

    def test_a_constant_name_is_reserved(self):
        for name in ("pi", "e", "tau", "Pi"):
            self.refused(self.run_command("PARAM.REGISTER", name=name, dimension="length",
                                          value=Quantity(5.0, "mm")), "reserved")
        self.ok("PARAM.REGISTER", name="r", dimension="length", formula="2 * pi * 1 mm")
        self.assertAlmostEqual(self.value("r"), 2 * math.pi)

    def test_a_batch_refuses_a_constant_name(self):
        self.refused(self.run_command("PARAM.REGISTER.BATCH", parameters=[
            {"name": "w", "value": Quantity(1.0, "mm")}, {"name": "e", "value": Quantity(2.0, "mm")}]),
            "parameters[1]", "reserved")
        registry = getattr(self.regions, "__foamcad_parameters__", None)
        self.assertTrue(registry is None or registry.find_by_export_name("w") is None)

    def test_rename_of_a_function_named_parameter_rewrites_its_bare_uses(self):
        self.ok("PARAM.REGISTER", name="floor", dimension="length", value=Quantity(5.0, "mm"), unit="mm")
        self.ok("PARAM.REGISTER", name="z", dimension="length", formula="floor + floor(floor / 1 mm) * 1 mm")
        self.ok("PARAM.RENAME", parameter="floor", new_name="ground")
        self.assertEqual(self.registry().find_by_export_name("z").formula,
                         "ground + floor(ground / 1 mm) * 1 mm")


class TestRegisterBatch(_Case):
    """BUG-2329 (D4): N parameters in one command and one revision; a bad entry registers none.
    The batch is an agent/script operation (gui=hidden in the capability table)."""

    def test_batch_registers_all_in_one_revision(self):
        head = self.graph.head
        entries = [{"name": "a", "value": Quantity(2.0, "mm")}]
        entries += [{"name": f"d{i}", "formula": f"a * {i + 1}"} for i in range(10)]
        self.ok("PARAM.REGISTER.BATCH", Actor.AGENT, parameters=entries)
        self.assertEqual(self.graph.get(self.graph.head).parent, head, "one revision")
        self.assertAlmostEqual(self.value("d9"), 20.0)

    def test_one_bad_entry_registers_none(self):
        entries = [{"name": "a", "value": Quantity(2.0, "mm")}, {"name": "b", "formula": "nope * 2"}]
        result = self.run_command("PARAM.REGISTER.BATCH", Actor.AGENT, parameters=entries)
        self.refused(result, "parameters[1]")
        registry = getattr(self.regions, "__foamcad_parameters__", None)  # absent: the revision was discarded
        self.assertTrue(registry is None or registry.find_by_export_name("a") is None)

    def test_a_refused_batch_leaves_the_existing_registry_as_it_was(self):
        self.ok("PARAM.REGISTER", name="z", value=Quantity(1.0, "mm"))
        entries = [{"name": "b", "formula": "z * 2"}, {"name": "z", "value": Quantity(3.0, "mm")}]
        self.refused(self.run_command("PARAM.REGISTER.BATCH", Actor.AGENT, parameters=entries), "parameters[1]")
        self.assertIsNone(self.registry().find_by_export_name("b"))
        self.assertEqual(self.value("z"), 1.0)

    def test_a_bare_float_in_an_entry_is_refused(self):
        result = self.run_command("PARAM.REGISTER.BATCH", Actor.AGENT, parameters=[{"name": "a", "value": 2.0}])
        self.refused(result, "parameters[0]")


class TestIndexedNumberLeaf(_Case):
    """BUG-2336: `Twist[i]`, one number of a number list, is a bindable leaf."""

    def test_bind_and_regenerate_twist_item(self):
        self.ok("PARAM.REGISTER", name="t1", value=Quantity(15.0, "deg"))
        self.ok("PARAM.BIND.PROPERTY", parameter="t1", object="Sweep", property="Twist[1]")
        self.ok("PARAM.REGENERATE", values={"t1": Quantity(25.0, "deg")})
        self.assertEqual(self.document.sweep.Twist, [0.0, 25.0, 0.0])

    def test_an_index_past_the_end_is_refused_at_bind(self):
        self.ok("PARAM.REGISTER", name="t9", value=Quantity(15.0, "deg"))
        self.refused(self.run_command("PARAM.BIND.PROPERTY", parameter="t9", object="Sweep", property="Twist[9]"))


class TestRotationWrittenOnce(_Case):
    """BUG-2335: a rotation bound by axis components is written once per regeneration, from all its values."""

    def setUp(self):
        super().setUp()
        self.ok("PARAM.REGISTER", name="alpha", value=Quantity(30.0, "deg"))
        self.ok("PARAM.REGISTER", name="phi", value=Quantity(90.0, "deg"))
        for component, formula in (("x", "cos(phi)"), ("y", "sin(phi)"), ("z", "0")):
            self.ok("PARAM.REGISTER", name=f"a{component}", dimension="scalar", formula=formula)
            self.ok("PARAM.BIND.PROPERTY", parameter=f"a{component}", object="Body",
                    property=f"Placement.Rotation.Axis.{component}")
        self.ok("PARAM.BIND.PROPERTY", parameter="alpha", object="Body", property="Placement.Rotation.Angle")

    def test_one_write_with_every_component(self):
        self.document.body.writes = 0
        self.ok("PARAM.REGENERATE", values={"alpha": Quantity(40.0, "deg")})
        self.assertEqual(self.document.body.writes, 1)
        rotation = self.document.body.Placement.Rotation
        self.assertAlmostEqual(math.degrees(rotation.Angle), 40.0)
        self.assertAlmostEqual(rotation.Axis.y, 1.0)


class TestPartialAxisBinding(_Case):
    """Lead follow-up to BUG-2335: x and y bound, z not (FoamScan tilt_xy) is stateless: an unbound component is 0."""

    def setUp(self):
        super().setUp()
        self.ok("PARAM.REGISTER", name="alpha", value=Quantity(30.0, "deg"))
        self.ok("PARAM.REGISTER", name="phi", value=Quantity(0.0, "deg"))
        for component, formula in (("x", "cos(phi)"), ("y", "sin(phi)")):
            self.ok("PARAM.REGISTER", name=f"a{component}", dimension="scalar", formula=formula)
            self.ok("PARAM.BIND.PROPERTY", parameter=f"a{component}", object="Body",
                    property=f"Placement.Rotation.Axis.{component}")
        self.ok("PARAM.BIND.PROPERTY", parameter="alpha", object="Body", property="Placement.Rotation.Angle")

    def axis_at(self, *phis):
        for phi in phis:
            self.ok("PARAM.REGENERATE", values={"phi": Quantity(float(phi), "deg")})
        axis = self.document.body.Placement.Rotation.Axis
        return round(axis.x, 9), round(axis.y, 9), round(axis.z, 9)

    def test_the_same_values_give_the_same_axis_whatever_came_before(self):
        self.assertEqual(self.axis_at(45), (round(math.sqrt(0.5), 9), round(math.sqrt(0.5), 9), 0.0))
        self.assertEqual(self.axis_at(90, 0, 135, 45), self.axis_at(45))


class TestZeroAxis(_Case):
    def test_an_axis_whose_bound_components_are_all_zero_is_refused(self):
        self.ok("PARAM.REGISTER", name="only_x", dimension="scalar", value=Quantity(1.0, ""))
        self.ok("PARAM.BIND.PROPERTY", parameter="only_x", object="Body", property="Placement.Rotation.Axis.x")
        self.ok("PARAM.REGENERATE", values={})
        self.assertAlmostEqual(self.document.body.Placement.Rotation.Axis.x, 1.0)  # (1, 0, 0): z counts as 0
        self.refused(self.run_command("PARAM.REGENERATE", values={"only_x": Quantity(0.0, "")}),
                     "all 0", "needs a length")
        self.assertAlmostEqual(self.document.body.Placement.Rotation.Axis.x, 1.0)


class TestObjectLabelFallback(unittest.TestCase):
    """BUG-2332 (D3): an object reference that is a unique Label resolves to the Name; a shared one is refused, and so
    is a name no object has (PLAN-038 F-16-5)."""

    def _app(self, objects):
        doc = types.SimpleNamespace(
            getObject=lambda name: next((o for o in objects if o.Name == name), None),
            getObjectsByLabel=lambda label: [o for o in objects if o.Label == label])
        return types.SimpleNamespace(getDocument=lambda name: doc)

    def test_unique_and_ambiguous_labels(self):
        from foamcad.facade.params import _by_label

        objects = [types.SimpleNamespace(Name="Sketch", Label="Rib"),
                   types.SimpleNamespace(Name="Sketch001", Label="Twin"),
                   types.SimpleNamespace(Name="Sketch002", Label="Twin")]
        with patch_modules({"FreeCAD": self._app(objects)}):
            self.assertEqual(_by_label("X", "object", "Sketch", "doc"), "Sketch")
            self.assertEqual(_by_label("X", "object", "Rib", "doc"), "Sketch")
            self.assertEqual(_by_label("X", "object", "", "doc"), "")
            self.assertEqual(_by_label("X", "object", "Sketch.Face1", "doc"), "Sketch.Face1")  # the handler's to read
            with self.assertRaisesRegex(InvalidParameter, "object: no object named 'Nothing' in document 'doc'") as caught:
                _by_label("X", "object", "Nothing", "doc")
            self.assertEqual(caught.exception.error_code, "MISSING_REFERENCE")
            with self.assertRaises(InvalidParameter) as caught:
                _by_label("X", "object", "Twin", "doc")
            self.assertIn("Sketch001, Sketch002", str(caught.exception))
        self.assertEqual(_by_label("X", "object", "Rib", "doc"), "Rib")  # no FreeCAD: unchanged

    def test_dotted_references_and_any_of_strings(self):
        """Lead follow-up: "Label.Face3" / "Label.Edge2" resolve the object part too; an AnyOf word stays."""
        from foamcad.facade import value_types as vt
        from foamcad.facade.params import _resolve_value

        objects = [types.SimpleNamespace(Name="Pad", Label="Wing.Root"),
                   types.SimpleNamespace(Name="Box", Label="normal")]
        either, direction = vt.AnyOf(vt.OBJECT, vt.DOTTED), vt.AnyOf(vt.Enum(("normal", "X")), vt.OBJECT)
        with patch_modules({"FreeCAD": self._app(objects)}):
            run = lambda value, kind: _resolve_value("X", "k", value, kind, "doc")  # noqa: E731
            self.assertEqual(run("Wing.Root.Face3", vt.DOTTED), "Pad.Face3")
            self.assertEqual(run("Wing.Root.Edge2", vt.FACE_DOTTED), "Pad.Edge2")
            self.assertEqual(run("Pad.Face3", vt.DOTTED), "Pad.Face3")
            self.assertEqual(run(["Wing.Root.Vertex1"], vt.ListOf(vt.DOTTED)), ["Pad.Vertex1"])
            self.assertEqual(run("Wing.Root.Face1", either), "Pad.Face1")
            self.assertEqual(run("Wing.Root", either), "Pad")
            self.assertEqual(run("normal", direction), "normal")  # the enum word, not the object labelled so
            for value, kind in (("Ghost.Face1", vt.DOTTED), ("Ghost", vt.WHOLE_OBJECT), ("Ghost", direction)):
                with self.assertRaisesRegex(InvalidParameter, "no object named 'Ghost'"):
                    run(value, kind)


class TestLabelsInsideMappings(unittest.TestCase):
    """Lead follow-up to BUG-2332: references inside mapping values resolve by label, at any depth of the spec."""

    LABEL, NAME = "Lbl.Root", "Body"  # a dotted label: no plain string pattern (object name, 'Obj.FaceN') takes it

    def setUp(self):
        body = types.SimpleNamespace(Name=self.NAME, Label=self.LABEL)
        doc = types.SimpleNamespace(getObject=lambda name: body if name == self.NAME else None,
                                    getObjectsByLabel=lambda label: [body] if label == self.LABEL else [])
        patch = patch_modules({"FreeCAD": types.SimpleNamespace(getDocument=lambda name: doc)})
        patch.start()
        self.addCleanup(patch.stop)

    def resolve(self, op, **params):
        from foamcad.facade.params import resolve_qualified

        return resolve_qualified(op, params, "doc")

    def test_named_mappings_by_label_and_by_name(self):
        for ref in (self.LABEL, self.NAME):  # by label, then by internal name (kept)
            got = self.resolve("CAD.SURFACE.FILL", boundaries=[f"{ref}.Edge1", {"edge": f"{ref}.Edge2",
                                                                                "support": f"{ref}.Face1"}])
            self.assertEqual(got["boundaries"], ["Body.Edge1", {"edge": "Body.Edge2", "support": "Body.Face1"}])
            got = self.resolve("CAD.LOFT", end={"condition": "tangent", "face": f"{ref}.Face3"})
            self.assertEqual(got["end"], {"condition": "tangent", "face": "Body.Face3"})
            got = self.resolve("CAD.LOFT", guide_tangents=[{"guide": f"{ref}.Edge4", "face": f"{ref}.Face2"}])
            self.assertEqual(got["guide_tangents"], [{"guide": "Body.Edge4", "face": "Body.Face2"}])
            got = self.resolve("CAD.SURFACE.CONTINUITY", first={"object": ref, "face": 2})
            self.assertEqual(got["first"], {"object": "Body", "face": 2})
        self.assertEqual(self.resolve("CAD.LOFT", end="tangent"), {"end": "tangent"})  # the plain form stays

    def samples(self, kind, seen=()):
        """(value, expected) pairs: one label reference at each place in `kind` an object or element reference may
        stand, wrapped in the lists / mappings that lead to it (required keys filled with None)."""
        from foamcad.facade import params, value_types as vt

        if id(kind) in seen:
            return
        seen = (*seen, id(kind))
        if isinstance(kind, vt.ObjectRef):
            if not kind.qualified:  # qualified keys are the cross-document ops' own (kept as given)
                yield self.LABEL, self.NAME
        elif params._is_dotted(kind):
            yield f"{self.LABEL}.Face3", f"{self.NAME}.Face3"
        elif isinstance(kind, vt.ListOf):
            for value, want in self.samples(kind.item, seen):
                yield [value], [want]
        elif isinstance(kind, vt.Mapping):
            base = dict.fromkeys(kind.required)
            for name, inner in kind.properties.items():
                for value, want in self.samples(inner, seen):
                    yield {**base, name: value}, {**base, name: want}
        elif isinstance(kind, vt.AnyOf):
            for inner in kind.types:
                yield from self.samples(inner, seen)
        elif isinstance(kind, vt.Tagged) and kind.plain is not None:
            yield from self.samples(kind.plain, seen)

    def test_every_reference_in_the_spec_is_reached(self):
        """A later spec entry with a reference the resolver does not walk fails here (the BUG-2332 gap)."""
        from foamcad.facade.param_spec import SPEC
        from foamcad.facade.params import CROSS_DOCUMENT_OPS

        missed, places = [], 0
        for op, entry in SPEC.items():
            if op in CROSS_DOCUMENT_OPS:
                continue
            for key, param in entry.items():
                for value, want in self.samples(getattr(param, "type", None)):
                    places += 1
                    got = self.resolve(op, **{key: value}).get(key)
                    if got != want:
                        missed.append(f"{op}.{key}: {value!r} -> {got!r}")
        self.assertGreater(places, 100)
        self.assertEqual(missed, [])


if __name__ == "__main__":
    unittest.main()
