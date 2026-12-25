# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parametric modelling (FC8, §14).

Two clusters, and the first matters more than it looks.

**Formulas are a security boundary.** A formula is a string a user types, saved
in a document, re-evaluated whenever a design point regenerates -- on a build
machine, unattended, under §15.4's automation. If it reached `eval`, opening a
file would execute it, and §21.4's "no unrestricted Python console" would be a
setting with a hole in it. `TestFormulaRefusesEverythingElse` is that wall.

**A rejected design point must leave nothing behind.** §14.3 applies values in
one transaction for a reason: a document half-updated with a design point that
failed its constraints recomputes into a shape from two design points mixed,
and nothing downstream can tell. `TestRegenerateIsAtomic` is that.

Runs without FoamCAD: everything that decides whether a design point is *valid*
is arithmetic, which is exactly why it lives in a pure module.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Quantity,
    Source,
)
from foamcad.observer.dependency import Artifact, ImpactDeclaration  # noqa: E402
from foamcad.param import (  # noqa: E402
    FormulaError,
    Parameter,
    ParameterError,
    ParameterRegistry,
    ParameterType,
    dependencies,
    evaluate,
    new_parameter_id,
)
from foamcad.param import register_all  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import NameTriple, RegionTable  # noqa: E402


def param(name, **kw) -> Parameter:
    kw.setdefault("value", 1.0)
    kw.setdefault("default", 1.0)
    return Parameter(
        param_id=new_parameter_id(), names=NameTriple.from_display(name), **kw
    )


# ===========================================================================
# Formulas
# ===========================================================================


class TestFormulaEvaluates(unittest.TestCase):
    def test_arithmetic(self):
        self.assertEqual(evaluate("2 * a + 1", {"a": 3.0}), 7.0)

    def test_constants_and_functions(self):
        self.assertAlmostEqual(evaluate("2 * pi * r", {"r": 1.0}), 6.283185307)
        self.assertEqual(evaluate("max(a, b)", {"a": 2.0, "b": 5.0}), 5.0)

    def test_comparisons_for_constraints(self):
        self.assertTrue(evaluate("a < b", {"a": 1.0, "b": 2.0}))
        self.assertFalse(evaluate("a > b and b > 0", {"a": 1.0, "b": 2.0}))

    def test_conditional(self):
        self.assertEqual(evaluate("a if a > b else b", {"a": 5.0, "b": 1.0}), 5.0)

    def test_dependencies_are_exact(self):
        """A missed dependency is a parameter evaluated against a stale value."""
        self.assertEqual(dependencies("2 * pi * r + max(h, 1)"), {"r", "h"})

    def test_an_unknown_name_is_an_error_not_a_zero(self):
        """Substituting a default silently is how a dimension becomes wrong
        while nothing looks wrong."""
        with self.assertRaises(FormulaError):
            evaluate("a + b", {"a": 1.0})


class TestFormulaRefusesEverythingElse(unittest.TestCase):
    """The security boundary. Each of these is a real escape, not a typo."""

    def refuses(self, expression, scope=None):
        with self.assertRaises(FormulaError, msg=f"{expression!r} was allowed"):
            evaluate(expression, scope or {"a": 1.0})

    def test_import_is_refused(self):
        self.refuses('__import__("os").system("echo pwned")')

    def test_builtins_are_refused(self):
        self.refuses('open("/etc/passwd")')
        self.refuses("exec('x=1')")
        self.refuses("eval('1')")

    def test_attribute_access_is_refused(self):
        """`().__class__.__bases__[0].__subclasses__()` starts with a dot."""
        self.refuses("a.__class__")

    def test_subscripting_is_refused(self):
        self.refuses("a[0]", {"a": [1]})

    def test_lambdas_and_comprehensions_are_refused(self):
        self.refuses("(lambda: 1)()")
        self.refuses("[x for x in (1, 2)]")

    def test_string_literals_are_refused(self):
        """Nothing in a dimension formula is a string, and a string is the
        first argument every escape needs."""
        self.refuses('"os"')

    def test_a_huge_exponent_is_refused(self):
        """Python integers are unbounded, so 2**10000000 is a hang typed into
        a length field -- not a big number."""
        self.refuses("2 ** 10000000")

    def test_an_overlong_formula_is_refused(self):
        self.refuses("1+" * 600 + "1")

    def test_division_by_zero_is_a_formula_error(self):
        self.refuses("a / 0")

    def test_walrus_is_refused(self):
        self.refuses("(b := 2)")


# ===========================================================================
# The registry
# ===========================================================================


class TestParameterMetadata(unittest.TestCase):
    """§14.2's list, and the rules that make it mean something."""

    def test_an_integer_parameter_refuses_a_fractional_value(self):
        """Rounding silently runs a design point nobody asked for."""
        count = param("Blade count", kind=ParameterType.INTEGER, value=3, default=3)
        with self.assertRaises(ParameterError):
            count.coerce(3.5)
        self.assertEqual(count.coerce(4.0), 4)

    def test_a_boolean_parameter_refuses_a_number(self):
        flag = param("Mirrored", kind=ParameterType.BOOLEAN, value=True, default=True)
        with self.assertRaises(ParameterError):
            flag.coerce(1)

    def test_a_categorical_parameter_refuses_an_unlisted_choice(self):
        mode = param(
            "Profile",
            kind=ParameterType.CATEGORICAL,
            choices=("naca0012", "naca4412"),
            value="naca0012",
            default="naca0012",
        )
        self.assertEqual(mode.coerce("naca4412"), "naca4412")
        with self.assertRaises(ParameterError):
            mode.coerce("naca9999")

    def test_a_discrete_or_categorical_parameter_needs_choices(self):
        with self.assertRaises(ParameterError):
            param("Bad", kind=ParameterType.CATEGORICAL)

    def test_range_is_enforced(self):
        length = param("Length", minimum=1.0, maximum=10.0)
        length.check_range(5.0)
        with self.assertRaises(ParameterError):
            length.check_range(0.5)
        with self.assertRaises(ParameterError):
            length.check_range(50.0)

    def test_an_inverted_range_is_refused_at_construction(self):
        with self.assertRaises(ParameterError):
            param("Bad", minimum=10.0, maximum=1.0)

    def test_a_bad_formula_is_refused_at_construction(self):
        with self.assertRaises(FormulaError):
            param("Bad", formula="__import__('os')")

    def test_the_default_impact_is_everything(self):
        """§3.14: invalidating too much costs time; too little costs
        correctness."""
        self.assertEqual(
            param("X").impact.affected_artifacts(), set(Artifact)
        )


class TestRegistryOrdering(unittest.TestCase):
    def setUp(self):
        self.registry = ParameterRegistry()

    def add(self, name, **kw):
        p = param(name, **kw)
        self.registry.add(p)
        return p

    def test_duplicate_export_names_are_refused(self):
        """Formulas refer to parameters by export name."""
        self.add("Length")
        with self.assertRaises(ParameterError):
            self.add("Length")

    def test_driven_parameters_evaluate_after_their_inputs(self):
        self.add("Radius", value=10.0)
        self.add("Diameter", formula="2 * radius")
        order = [p.export_name for p in self.registry.evaluation_order()]
        self.assertLess(order.index("radius"), order.index("diameter"))

    def test_a_chain_evaluates_in_order(self):
        self.add("A", value=2.0)
        self.add("B", formula="a * 2")
        self.add("C", formula="b + 1")
        values = self.registry.evaluate()
        self.assertEqual(values["c"], 5.0)

    def test_a_formula_cycle_is_refused_at_registration(self):
        """`a = b + 1` and `b = a + 1` is a definition with no value, and
        evaluating it would recurse until the stack ends. Found now, not at 3am
        in the middle of a study."""
        self.add("A", value=1.0)
        with self.assertRaises(ParameterError):
            # Registering B closes the loop.
            self.registry.add(param("B", formula="a"))
            self.registry.parameters[
                next(iter(self.registry.parameters))
            ].formula = "b"
            self.registry.evaluation_order()

    def test_a_direct_cycle_is_refused(self):
        first = self.add("A", formula="b")
        with self.assertRaises(ParameterError):
            self.registry.add(param("B", formula="a"))
        self.assertTrue(first.is_driven)

    def test_evaluation_order_is_deterministic(self):
        """§20.5: repeated processing of the same revision must be identical."""
        for name in ("Zulu", "Alpha", "Mike"):
            self.add(name, value=1.0)
        first = [p.export_name for p in self.registry.evaluation_order()]
        second = [p.export_name for p in self.registry.evaluation_order()]
        self.assertEqual(first, second)

    def test_evaluate_does_not_write_back(self):
        """A caller decides whether to accept; a registry that mutated itself
        mid-evaluation could not be rolled back on a failed constraint."""
        radius = self.add("Radius", value=10.0)
        self.add("Diameter", formula="2 * radius", value=0.0)
        values = self.registry.evaluate()
        self.assertEqual(values["diameter"], 20.0)
        self.assertEqual(self.registry.find_by_export_name("diameter").value, 0.0)
        self.assertEqual(radius.value, 10.0)


class TestConstraints(unittest.TestCase):
    def setUp(self):
        self.registry = ParameterRegistry()

    def test_every_violation_is_reported_not_just_the_first(self):
        """Four failures reported once, not four times in a row as each is
        fixed."""
        self.registry.add(param("A", value=100.0, maximum=10.0))
        self.registry.add(param("B", value=200.0, maximum=10.0))
        self.assertEqual(len(self.registry.violations()), 2)

    def test_a_constraint_expression_is_checked(self):
        self.registry.add(param("Inner", value=10.0))
        self.registry.add(
            param("Outer", value=5.0, constraints=("outer > inner",))
        )
        violations = self.registry.violations()
        self.assertEqual(len(violations), 1)
        self.assertIn("outer > inner", violations[0])

    def test_a_satisfied_constraint_is_silent(self):
        self.registry.add(param("Inner", value=5.0))
        self.registry.add(
            param("Outer", value=10.0, constraints=("outer > inner",))
        )
        self.assertEqual(self.registry.violations(), [])


# ===========================================================================
# Operations
# ===========================================================================


class _FakeSketchConstraint:
    def __init__(self, name):
        self.Name = name
        self.Value = 0.0  # a Sketcher constraint always has one; a bind reads it (BUG-2484)


class _FakeVector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z


class _FakePlacement:
    def __init__(self, base=None):
        self.Base = base or _FakeVector()

    def copy(self):
        return _FakePlacement(_FakeVector(self.Base.x, self.Base.y, self.Base.z))


class _FakePad:
    Name = "Pad"
    State = []

    def __init__(self):
        self.Length = 10.0
        self.Shape = None
        self._placement = _FakePlacement()

    # FoamCAD hands out a copy: writing into it changes nothing until it is assigned back.
    @property
    def Placement(self):
        return self._placement.copy()

    @Placement.setter
    def Placement(self, value):
        self._placement = value.copy()


class _FakeSketch:
    Name = "Sketch"
    State = []
    Shape = None

    def __init__(self):
        self.Constraints = [_FakeSketchConstraint("width"), _FakeSketchConstraint("")]
        self.datums = {}

    def setDatum(self, index, value):
        self.datums[index] = value
        self.Constraints[index].Value = float(value)  # as a real sketch: the value written is read back


class _FakeDocument:
    Name = "doc"

    def __init__(self):
        self.pad = _FakePad()
        self.sketch = _FakeSketch()
        self.Objects = [self.pad, self.sketch]
        self.recomputes = 0

    def getObject(self, name):
        return {"Pad": self.pad, "Sketch": self.sketch}.get(name)

    def recompute(self):
        self.recomputes += 1


class _Param(unittest.TestCase):
    def setUp(self):
        self.document = _FakeDocument()
        self.regions = RegionTable()
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(
            graph=self.graph,
            regions=self.regions,
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
            document=self.document,
        )
        self.bound = register_all(self.facade)
        self._keys = 0

    def run_command(self, command_id, **params):
        self._keys += 1
        return self.facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"pm-{self._keys}",
                params=params,
            )
        )

    def artifact(self, result, kind):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)

    def registry(self):
        return self.regions.__foamcad_parameters__


class TestRegistration(_Param):
    def test_every_v1_parameter_operation_has_a_handler(self):
        registry = CapabilityRegistry.from_csv()
        v1 = {
            c.operation_id
            for c in registry.family("parameters")
            if c.release_class.value == "V1"
        }
        self.assertEqual(sorted(v1 - set(self.bound)), [])

    def test_register_records_the_metadata(self):
        result = self.run_command(
            "PARAM.REGISTER",
            name="Pad length",
            value=Quantity(25.0, "mm"),
            minimum=Quantity(1.0, "mm"),
            maximum=Quantity(100.0, "mm"),
        )
        self.assertTrue(result.succeeded, result.message)
        payload = self.artifact(result, "parameter")
        self.assertEqual(payload["export_name"], "pad_length")
        self.assertEqual(payload["value"], 25.0)
        self.assertTrue(payload["param_id"].startswith("param_"))

    def test_a_topology_changing_parameter_says_so_at_registration(self):
        result = self.run_command(
            "PARAM.REGISTER",
            name="Fillet radius",
            value=Quantity(2.0, "mm"),
            may_change_topology=True,
        )
        self.assertTrue(any("cannot be accepted" in w for w in result.warnings))

    def test_a_value_outside_its_range_is_refused(self):
        result = self.run_command(
            "PARAM.REGISTER",
            name="Length",
            value=Quantity(500.0, "mm"),
            maximum=Quantity(10.0, "mm"),
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)


class TestBinding(_Param):
    def register(self, name="Pad length", **kw):
        kw.setdefault("value", Quantity(10.0, "mm"))
        self.run_command("PARAM.REGISTER", name=name, **kw)

    def test_binding_to_a_property(self):
        self.register()
        result = self.run_command(
            "PARAM.BIND.PROPERTY",
            parameter="pad_length",
            object="Pad",
            property="Length",
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(
            self.artifact(result, "parameter_binding")["binding"]["kind"], "property"
        )

    def test_binding_to_a_property_that_does_not_exist_is_refused(self):
        """A study that dies at design point 1 of 200, hours after setup."""
        self.register()
        result = self.run_command(
            "PARAM.BIND.PROPERTY",
            parameter="pad_length",
            object="Pad",
            property="Lenght",
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_binding_to_a_placement_coordinate(self):
        """A section placed at a station along the span moves with the span."""
        self.register(name="Station")
        result = self.run_command(
            "PARAM.BIND.PROPERTY", parameter="station", object="Pad", property="Placement.Base.y"
        )
        self.assertTrue(result.succeeded, result.message)
        result = self.run_command("PARAM.REGENERATE", values={"station": 42.0})
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.document.pad.Placement.Base.y, 42.0)

    def test_binding_to_a_missing_sub_property_is_refused(self):
        self.register(name="Station")
        result = self.run_command(
            "PARAM.BIND.PROPERTY", parameter="station", object="Pad", property="Placement.Base.w"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_binding_to_a_named_sketch_constraint(self):
        self.register(name="Width")
        result = self.run_command(
            "PARAM.BIND.SKETCH", parameter="width", object="Sketch", constraint="width"
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertIn(0, self.document.getObject("Sketch").datums)  # BUG-2484: the bind writes the value

    def test_binding_to_an_unnamed_sketch_constraint_is_refused(self):
        """A constraint's index moves when someone adds a line above it, and a
        parameter that then drives a different dimension still recomputes."""
        self.register(name="Width")
        result = self.run_command(
            "PARAM.BIND.SKETCH", parameter="width", object="Sketch", constraint="2"
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_a_direct_edit_binding_says_it_is_not_recovered_intent(self):
        """§14.4, verbatim: these are parameters wrapped around direct edits."""
        self.register()
        result = self.run_command(
            "PARAM.BIND.DIRECT_EDIT",
            parameter="pad_length",
            object="Pad",
            property="Length",
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertTrue(
            any("not recovered CAD intent" in w for w in result.warnings),
            result.warnings,
        )


class TestSet(_Param):
    def setUp(self):
        super().setUp()
        self.run_command(
            "PARAM.REGISTER",
            name="Radius",
            value=Quantity(10.0, "mm"),
            maximum=Quantity(50.0, "mm"),
        )
        self.run_command("PARAM.BIND.PROPERTY", parameter="radius", object="Pad",
                         property="Length")

    def test_setting_writes_through_to_the_document_on_regenerate(self):
        result = self.run_command(
            "PARAM.SET", parameter="radius", value=Quantity(20.0, "mm")
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.registry().find_by_export_name("radius").value, 20.0)

    def test_a_driven_parameter_cannot_be_set(self):
        """Setting it would be overwritten by the next evaluation."""
        self.run_command("PARAM.REGISTER", name="Diameter", formula="2 * radius")
        result = self.run_command(
            "PARAM.SET", parameter="diameter", value=Quantity(5.0, "mm")
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)

    def test_setting_updates_driven_parameters(self):
        self.run_command("PARAM.REGISTER", name="Diameter", formula="2 * radius")
        self.run_command("PARAM.SET", parameter="radius", value=Quantity(7.0, "mm"))
        self.assertEqual(self.registry().find_by_export_name("diameter").value, 14.0)

    def test_a_value_that_violates_a_constraint_is_rolled_back(self):
        self.run_command(
            "PARAM.REGISTER",
            name="Limit",
            value=Quantity(100.0, "mm"),
            constraints=("radius < 50 mm",),
        )
        result = self.run_command(
            "PARAM.SET", parameter="radius", value=Quantity(80.0, "mm")
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertEqual(self.registry().find_by_export_name("radius").value, 10.0)


class TestRegenerateIsAtomic(_Param):
    """§14.3 step 2: one transaction.

    A document half-updated with a failed design point recomputes into a shape
    from two design points mixed, and nothing downstream can tell.
    """

    def setUp(self):
        super().setUp()
        self.run_command(
            "PARAM.REGISTER",
            name="Length",
            value=Quantity(10.0, "mm"),
            maximum=Quantity(100.0, "mm"),
        )
        self.run_command(
            "PARAM.REGISTER",
            name="Width",
            value=Quantity(5.0, "mm"),
            maximum=Quantity(100.0, "mm"),
        )
        self.run_command(
            "PARAM.BIND.PROPERTY", parameter="length", object="Pad", property="Length"
        )

    def test_a_valid_design_point_applies_and_recomputes(self):
        result = self.run_command(
            "PARAM.REGENERATE", values={"length": 40.0, "width": 8.0}
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.document.pad.Length, 40.0)
        self.assertGreaterEqual(self.document.recomputes, 1)
        point = self.artifact(result, "design_point")
        self.assertEqual(point["resolved"]["length"], 40.0)

    def test_the_design_point_artifact_is_json_serialisable(self):
        """R6: a Quantity in the point was stored raw, and MCP's json.dumps of
        the success result failed with 'Quantity is not JSON serializable'."""
        import json
        result = self.run_command(
            "PARAM.REGENERATE", values={"length": Quantity(12.0, "mm")}
        )
        self.assertTrue(result.succeeded, result.message)
        payload = self.artifact(result, "design_point")
        json.dumps(payload, allow_nan=False)
        self.assertEqual(payload["requested"]["length"],
                         {"value": 12.0, "unit": "mm"})
        self.assertEqual(payload["resolved"]["length"], 12.0)

    def test_a_point_writes_only_values_that_changed(self):
        """BUG-244: a write touches its object even when the value is the one
        already there, so every point rebuilt every bound object."""
        writes = []

        class _CountingPad(_FakePad):
            def __setattr__(self, name, value):
                if name == "Length":
                    writes.append(value)
                super().__setattr__(name, value)

        self.document.pad = _CountingPad()
        writes.clear()
        result = self.run_command("PARAM.REGENERATE", values={"width": 8.0})
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(writes, [])
        self.assertEqual(self.artifact(result, "design_point")["objects_touched"], [])
        self.assertGreaterEqual(self.document.recomputes, 1)
        result = self.run_command("PARAM.REGENERATE", values={"length": 40.0})
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(writes, [40.0])
        self.assertEqual(self.artifact(result, "design_point")["objects_touched"], ["Pad"])

    def test_an_invalid_design_point_writes_nothing(self):
        """`width` is out of range; `length` sorts first and would otherwise
        already be in the document by the time width is rejected."""
        before = self.document.pad.Length
        result = self.run_command(
            "PARAM.REGENERATE", values={"length": 40.0, "width": 900.0}
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertEqual(self.document.pad.Length, before)
        self.assertEqual(self.registry().find_by_export_name("length").value, 10.0)

    def test_an_unknown_parameter_rejects_the_whole_point(self):
        result = self.run_command(
            "PARAM.REGENERATE", values={"length": 40.0, "nonsense": 1.0}
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertEqual(self.registry().find_by_export_name("length").value, 10.0)

    def test_a_topology_moving_point_warns_that_review_is_coming(self):
        self.run_command(
            "PARAM.REGISTER",
            name="Fillet",
            value=Quantity(1.0, "mm"),
            may_change_topology=True,
        )
        result = self.run_command("PARAM.REGENERATE", values={"fillet": 2.0})
        self.assertTrue(result.succeeded, result.message)
        self.assertTrue(any("review" in w for w in result.warnings), result.warnings)
        self.assertEqual(
            self.artifact(result, "design_point")["topology_movers"], ["fillet"]
        )

    def test_a_multipoint_sweep_regenerates_each_point(self):
        """FC8 exit criterion 1, in miniature: a study moves one parameter and
        every valid point rebuilds."""
        for length in (20.0, 30.0, 60.0):
            result = self.run_command("PARAM.REGENERATE", values={"length": length})
            self.assertTrue(result.succeeded, f"{length}: {result.message}")
            self.assertEqual(self.document.pad.Length, length)


class TestImpactDeclaration(_Param):
    """§14.5: what a study may safely reuse."""

    def test_a_declared_impact_is_recorded(self):
        result = self.run_command(
            "PARAM.REGISTER",
            name="Mesh only",
            value=Quantity(1.0, "mm"),
            impact=ImpactDeclaration(mesh_generation=True),
        )
        payload = self.artifact(result, "parameter")
        self.assertEqual(payload["impact"], ["mesh_revision"])

    def test_an_undeclared_impact_invalidates_everything(self):
        result = self.run_command(
            "PARAM.REGISTER", name="Unknown", value=Quantity(1.0, "mm")
        )
        payload = self.artifact(result, "parameter")
        self.assertEqual(len(payload["impact"]), len(Artifact))


class _LineageShape:
    def __init__(self, faces, mapped=None):
        self.Faces = [object()] * faces
        self._mapped = mapped or {}
        self.ElementMapSize = len(self._mapped)

    def isNull(self):
        return False

    def getElementMappedName(self, reference):
        return self._mapped.get(reference, "")


class _LineageObject:
    def __init__(self, name, type_id, faces, mapped=None):
        self.Name = name
        self.TypeId = type_id
        self.Shape = _LineageShape(faces, mapped)


class _LineageDocument:
    Name = "doc"

    def __init__(self, objects):
        self.Objects = objects
        self._by_name = {o.Name: o for o in objects}

    def getObject(self, name):
        return self._by_name.get(name)


class TestRecomputeLineage(unittest.TestCase):
    """§12.13 rungs 1-2 from the rebuild itself (the FC8 audit's other half).

    The forbidden move -- FaceN->FaceN from a matching face count alone -- must
    stay forbidden: a non-primitive with an unchanged count gets NO lineage.
    """

    def test_a_primitive_rebuild_records_identity_lineage(self):
        from foamcad.param.lineage import derive, snapshot

        doc = _LineageDocument([_LineageObject("Block", "Part::Box", 6)])
        before = snapshot(doc, ["Block"])
        lineage, evidence = derive(doc, before)
        self.assertEqual(lineage["doc#Block.Face1"], ["Face1"])
        self.assertEqual(len(lineage), 6)
        self.assertEqual(evidence["Block"]["source"], "primitive_constructor")

    def test_a_non_primitive_gets_no_lineage_from_a_matching_count(self):
        """The audit's forbidden inference, kept forbidden."""
        from foamcad.param.lineage import derive, snapshot

        doc = _LineageDocument([_LineageObject("Cut", "Part::Cut", 10)])
        before = snapshot(doc, ["Cut"])
        lineage, evidence = derive(doc, before)
        self.assertEqual(lineage, {})
        self.assertEqual(evidence, {})

    def test_a_count_change_refuses_the_constructor_contract(self):
        """A cylinder whose Angle drops below 360 has different topology; the
        guard must refuse to carry FaceN across that."""
        from foamcad.param.lineage import derive, snapshot

        doc = _LineageDocument([_LineageObject("Cyl", "Part::Cylinder", 3)])
        before = snapshot(doc, ["Cyl"])
        doc._by_name["Cyl"].Shape = _LineageShape(5)
        lineage, evidence = derive(doc, before)
        self.assertEqual(lineage, {})

    def test_element_maps_outrank_the_constructor_contract(self):
        """Where the kernel records real history, it wins -- including across
        a reordering a primitive contract could not see."""
        from foamcad.param.lineage import derive, snapshot

        doc = _LineageDocument(
            [_LineageObject("B", "Part::Cut", 2, {"Face1": ";e1", "Face2": ";e2"})]
        )
        before = snapshot(doc, ["B"])
        # After recompute the kernel says the elements swapped indices.
        doc._by_name["B"].Shape = _LineageShape(2, {"Face1": ";e2", "Face2": ";e1"})
        lineage, evidence = derive(doc, before)
        self.assertEqual(lineage["doc#B.Face1"], ["Face2"])
        self.assertEqual(lineage["doc#B.Face2"], ["Face1"])
        self.assertEqual(evidence["B"]["source"], "element_map")

    def test_a_vanished_object_contributes_nothing(self):
        from foamcad.param.lineage import derive, snapshot

        doc = _LineageDocument([_LineageObject("Gone", "Part::Box", 6)])
        before = snapshot(doc, ["Gone"])
        lineage, _ = derive(_LineageDocument([]), before)
        self.assertEqual(lineage, {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
