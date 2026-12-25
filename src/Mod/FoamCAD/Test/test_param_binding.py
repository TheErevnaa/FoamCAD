# SPDX-License-Identifier: LGPL-2.1-or-later
"""Binding-target verification for every §14.1/§14.4 parameter source.

`PARAM.BIND.*` exists to attach a parameter to something a design point can
drive. `_verify_binding` exists so that "something" is checked *at bind time*,
and its own docstring says why: a binding that names a target which does not
exist is a study that dies at design point 1 of 200, hours after someone set it
up.

That guarantee had a hole. `_verify_binding` branched on PROPERTY, SKETCH and
SPREADSHEET and fell through for `DIRECT_EDIT` -- so `PARAM.BIND.DIRECT_EDIT`
to a property the object does not carry committed, and the failure surfaced at
the first `PARAM.REGENERATE` as `'FeaturePython' object has no attribute ...`.
The design point was correctly rolled back and the geometry was correctly
untouched, so nothing was corrupted; what was lost was the hours between the
bind and the sweep, which is the entire value the check was written to deliver.

ADR-RG1-001 settles what the right behaviour is rather than leaving it to
taste: the §14.4 binding target is a Direct Edit Stack node's `Distance`, "an
ordinary document property", and the binding "is a property binding, not new
machinery". So `DIRECT_EDIT` is verified by the rule that verifies `PROPERTY`,
because it *is* that rule.

Three groups here, and the third is the one that keeps the fix:

  * `TestBindTimeRefusal`    -- every kind refuses a target that is not there,
                               and the refusal names the object and the target.
  * `TestBindTimeAcceptance` -- and none of them refuses a target that is.
  * `TestNoKindEscapesTheCheck` -- the enumeration itself is asserted. The
                               defect was a *missing branch*, not a wrong one,
                               so a test that only exercised the kinds it knew
                               about would have passed throughout. This group
                               fails if a new `BindingKind` is added without a
                               target check, which is the shape of the bug.

Plus `TestRegenerateRemainsTheSafetyNet`: bind-time refusal is the improvement,
not the replacement. A binding can go stale after it is made -- someone deletes
the property, renames the constraint, reopens an older document -- so
regeneration has to name it and pass it over (PLAN-038 F-12-3).

Runs without FoamCAD: the document is faked, because what is under test is the
handler's decision, not the kernel's.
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
from foamcad.param import register_all  # noqa: E402
from foamcad.param.registry import BindingKind  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


# ===========================================================================
# A document with one object per §14.1 binding source
# ===========================================================================


class _FakeConstraint:
    def __init__(self, name):
        self.Name = name
        self.Value = 0.0  # a real constraint carries its datum; a bind now writes the parameter into it (BUG-2484)


class _FakePad:
    """A native feature: the PROPERTY source."""

    Name = "Pad"
    State = []
    PropertiesList = ("Length", "Placement", "Label")

    def __init__(self):
        self.Length = 10.0
        self.Shape = None


class _FakeSketch:
    """The SKETCH source. One named constraint, one deliberately unnamed."""

    Name = "Sketch"
    State = []
    Shape = None

    def __init__(self):
        self.Constraints = [_FakeConstraint("width"), _FakeConstraint("")]
        self.datums = {}

    def setDatum(self, index, value):
        self.datums[index] = value
        self.Constraints[index].Value = float(value)  # as a real sketch: the value written is read back


class _FakeSheet:
    """The SPREADSHEET source. `get` raises for an alias it does not carry,
    which is how a real Spreadsheet::Sheet reports a missing alias."""

    Name = "Params"
    State = []
    Shape = None

    def __init__(self):
        self.cells = {"plate_len": "50.0"}

    def get(self, alias):
        return self.cells[alias]

    def set(self, alias, value):
        self.cells[alias] = value


class _FakeDirectEdit:
    """A Direct Edit Stack node (ADR-RG1-001), as `foamcad.direct.stack` builds
    one: an ordinary document object whose dimension is an ordinary property.

    Two behaviours are copied from a real `App::DocumentObject` because the
    handler depends on both:

    * `PropertiesList` names what the node carries. The bind-time refusal reads
      it to say what the node *does* have -- the difference between "you typed
      it wrong" and "you named the wrong object".
    * assigning to a name that is not a property **raises**. A plain Python
      object would happily grow the attribute, which would make the
      regeneration-time safety net look like it worked when it had in fact
      written a value nowhere. That is the whole failure mode under test, so
      the fake has to refuse the way FoamCAD refuses.
    """

    Name = "Pulled"
    State = []
    Shape = None

    _FIXED = frozenset({"Name", "State", "Shape", "PropertiesList"})

    def __init__(self):
        object.__setattr__(self, "PropertiesList", [
            "Base", "EditKind", "Targets", "TargetSignatures",
            "Distance", "Suppressed",
        ])
        self.Base = None
        self.EditKind = "pull_planar"
        self.Targets = ["Face6"]
        self.TargetSignatures = []
        self.Distance = 5.0
        self.Suppressed = False

    def __setattr__(self, name, value):
        if name not in self.PropertiesList and name not in self._FIXED:
            raise AttributeError(
                f"'FeaturePython' object has no attribute '{name}'"
            )
        object.__setattr__(self, name, value)

    def remove_property(self, name):
        """What an upstream edit, a downgrade, or a reopened older document
        does to a binding that was verified when the property was there."""
        self.PropertiesList.remove(name)
        object.__delattr__(self, name)


class _FakeDocument:
    Name = "doc"

    def __init__(self):
        self.pad = _FakePad()
        self.sketch = _FakeSketch()
        self.sheet = _FakeSheet()
        self.edit = _FakeDirectEdit()
        self.Objects = [self.pad, self.sketch, self.sheet, self.edit]
        self.recomputes = 0

    def getObject(self, name):
        return {
            "Pad": self.pad,
            "Sketch": self.sketch,
            "Params": self.sheet,
            "Pulled": self.edit,
        }.get(name)

    def recompute(self):
        self.recomputes += 1


class _Binding(unittest.TestCase):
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
                idempotency_key=f"pb-{self._keys}",
                params=params,
            )
        )

    def registry(self):
        return self.regions.__foamcad_parameters__

    def register(self, name="Pull distance", value=5.0):
        result = self.run_command(
            "PARAM.REGISTER", name=name, value=Quantity(value, "mm")
        )
        self.assertTrue(result.succeeded, result.message)
        return result

    def artifact(self, result, kind):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)

    def assertRefused(self, result, *fragments):
        self.assertIsNot(
            result.status,
            LifecycleState.COMMITTED,
            f"expected a refusal, got {result.status.value}: {result.message}",
        )
        for fragment in fragments:
            self.assertIn(fragment, result.message)


#: Every binding operation, with the keyword its target arrives under, an
#: object that can carry it, a target that exists and one that does not.
#:
#: Written as data rather than four near-identical test methods so that the
#: *set* is the thing under test. The defect was one member of this set having
#: no verification at all, and a table makes the omission visible.
BINDINGS = {
    BindingKind.PROPERTY: {
        "operation": "PARAM.BIND.PROPERTY",
        "keyword": "property",
        "object": "Pad",
        "valid": "Length",
        "invalid": "Lenght",
    },
    BindingKind.SKETCH: {
        "operation": "PARAM.BIND.SKETCH",
        "keyword": "constraint",
        "object": "Sketch",
        "valid": "width",
        "invalid": "widht",
    },
    BindingKind.SPREADSHEET: {
        "operation": "PARAM.BIND.SPREADSHEET",
        "keyword": "alias",
        "object": "Params",
        "valid": "plate_len",
        "invalid": "plate_length",
    },
    BindingKind.DIRECT_EDIT: {
        "operation": "PARAM.BIND.DIRECT_EDIT",
        "keyword": "property",
        "object": "Pulled",
        "valid": "Distance",
        "invalid": "NoSuchProperty",
    },
}


# ===========================================================================
# The check, on every kind
# ===========================================================================


class TestNoKindEscapesTheCheck(_Binding):
    """The enumeration is the assertion.

    A test suite that names the kinds it knows about cannot catch a kind that
    was never given a check -- which is exactly what happened. These read
    `BindingKind` itself, so adding a member without adding a target check
    fails here rather than in a user's overnight sweep.
    """

    def test_every_bindable_kind_has_a_bind_operation_and_a_table_entry(self):
        bindable = set(BindingKind) - {BindingKind.NONE}
        self.assertEqual(
            sorted(k.value for k in bindable - set(BINDINGS)),
            [],
            "a BindingKind with no entry in BINDINGS has no coverage here",
        )
        for kind, spec in BINDINGS.items():
            self.assertIn(spec["operation"], self.bound, kind.value)

    def test_every_bindable_kind_refuses_a_target_that_is_not_there(self):
        """The defect, stated once for the whole family.

        Before the fix this passed for three kinds and failed for DIRECT_EDIT.
        """
        for kind, spec in BINDINGS.items():
            with self.subTest(kind=kind.value):
                self.register(name=f"P {kind.value}")
                result = self.run_command(
                    spec["operation"],
                    parameter=f"p_{kind.value}",
                    object=spec["object"],
                    **{spec["keyword"]: spec["invalid"]},
                )
                self.assertRefused(result, spec["operation"], spec["invalid"])

    def test_every_bindable_kind_accepts_a_target_that_is(self):
        """The other half: a check that refuses everything is not a check."""
        for kind, spec in BINDINGS.items():
            with self.subTest(kind=kind.value):
                self.register(name=f"Q {kind.value}")
                result = self.run_command(
                    spec["operation"],
                    parameter=f"q_{kind.value}",
                    object=spec["object"],
                    **{spec["keyword"]: spec["valid"]},
                )
                self.assertTrue(result.succeeded, result.message)
                payload = self.artifact(result, "parameter_binding")
                self.assertEqual(payload["binding"]["kind"], kind.value)
                self.assertEqual(payload["binding"]["target"], spec["valid"])

    def test_a_refused_binding_leaves_the_parameter_unbound(self):
        """A rolled-back bind that still recorded itself would be driven at the
        next regeneration by a target nothing verified."""
        for kind, spec in BINDINGS.items():
            with self.subTest(kind=kind.value):
                self.register(name=f"R {kind.value}")
                self.run_command(
                    spec["operation"],
                    parameter=f"r_{kind.value}",
                    object=spec["object"],
                    **{spec["keyword"]: spec["invalid"]},
                )
                parameter = self.registry().find_by_export_name(f"r_{kind.value}")
                self.assertIs(parameter.binding.kind, BindingKind.NONE)
                self.assertEqual(parameter.binding.target, "")


# ===========================================================================
# PARAM.BIND.DIRECT_EDIT specifically (§14.4, ADR-RG1-001)
# ===========================================================================


class TestDirectEditBinding(_Binding):
    def test_binding_to_a_property_the_node_does_not_carry_is_refused(self):
        """The reported defect, at its own name.

        `property="NoSuchProperty"` on a Direct Edit Stack node returned
        COMMITTED and only failed at the first PARAM.REGENERATE.
        """
        self.register()
        result = self.run_command(
            "PARAM.BIND.DIRECT_EDIT",
            parameter="pull_distance",
            object="Pulled",
            property="NoSuchProperty",
        )
        self.assertRefused(result, "Pulled", "NoSuchProperty")

    def test_the_refusal_names_the_properties_the_node_does_carry(self):
        """A message that says only "no" costs a round trip to find out what
        the node is actually called."""
        self.register()
        result = self.run_command(
            "PARAM.BIND.DIRECT_EDIT",
            parameter="pull_distance",
            object="Pulled",
            property="Dist",
        )
        self.assertRefused(result, "Distance")

    def test_binding_to_the_nodes_distance_is_accepted(self):
        """ADR-RG1-001's criterion: `Distance` is an ordinary property and the
        §14.4 binding drives it."""
        self.register()
        result = self.run_command(
            "PARAM.BIND.DIRECT_EDIT",
            parameter="pull_distance",
            object="Pulled",
            property="Distance",
        )
        self.assertTrue(result.succeeded, result.message)

    def test_an_accepted_binding_still_says_it_is_not_recovered_intent(self):
        """§14.4's warning is the point of the operation and must survive the
        fix: a user who believes they recovered the designer's intent will
        trust this parameter further than it can carry."""
        self.register()
        result = self.run_command(
            "PARAM.BIND.DIRECT_EDIT",
            parameter="pull_distance",
            object="Pulled",
            property="Distance",
        )
        self.assertTrue(
            any("not recovered CAD intent" in w for w in result.warnings),
            result.warnings,
        )

    def test_a_refused_binding_does_not_attach_the_warning(self):
        """Nothing was wrapped around a direct edit, so there is nothing to
        warn about -- and a warning on a refusal reads as a partial success."""
        self.register()
        result = self.run_command(
            "PARAM.BIND.DIRECT_EDIT",
            parameter="pull_distance",
            object="Pulled",
            property="NoSuchProperty",
        )
        self.assertRefused(result)
        self.assertFalse(
            [w for w in result.warnings if "not recovered CAD intent" in w],
            result.warnings,
        )

    def test_the_refusal_matches_the_property_bindings_refusal(self):
        """ADR-RG1-001: "a property binding, not new machinery". Two different
        answers to the same question would be the machinery it says is not
        there."""
        self.register(name="A")
        self.register(name="B")
        direct = self.run_command(
            "PARAM.BIND.DIRECT_EDIT", parameter="a", object="Pulled",
            property="NoSuchProperty",
        )
        plain = self.run_command(
            "PARAM.BIND.PROPERTY", parameter="b", object="Pulled",
            property="NoSuchProperty",
        )
        self.assertRefused(direct)
        self.assertRefused(plain)
        # Same verdict and same reason; only the operation id and the
        # node-property hint differ.
        self.assertIn("has no property 'NoSuchProperty'", direct.message)
        self.assertIn("has no property 'NoSuchProperty'", plain.message)

    def test_binding_to_an_object_that_is_not_in_the_document_is_refused(self):
        self.register()
        result = self.run_command(
            "PARAM.BIND.DIRECT_EDIT",
            parameter="pull_distance",
            object="NotAnObject",
            property="Distance",
        )
        self.assertRefused(result, "NotAnObject")


# ===========================================================================
# Regeneration remains the safety net
# ===========================================================================


class TestRegenerateRemainsTheSafetyNet(_Binding):
    """Bind-time refusal narrows the window; it does not close it.

    A binding is verified once, against the document as it was. Properties get
    deleted, constraints get renamed, older documents get reopened. So the
    regeneration path must still refuse, and must still leave the geometry
    where it was -- checking at bind time is not a licence to write blind.
    """

    def _bound_direct_edit(self):
        self.register()
        result = self.run_command(
            "PARAM.BIND.DIRECT_EDIT",
            parameter="pull_distance",
            object="Pulled",
            property="Distance",
        )
        self.assertTrue(result.succeeded, result.message)

    def test_a_valid_binding_regenerates_and_writes_the_value_through(self):
        self._bound_direct_edit()
        result = self.run_command(
            "PARAM.REGENERATE", values={"pull_distance": Quantity(12.0, "mm")}
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.document.edit.Distance, 12.0)

    def test_a_design_point_accepts_the_registered_name(self):
        """BUG-008: "Pull distance" binds, so it must regenerate too."""
        self._bound_direct_edit()
        result = self.run_command(
            "PARAM.REGENERATE", values={"Pull distance": Quantity(12.0, "mm")}
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.document.edit.Distance, 12.0)

    def test_a_binding_that_goes_stale_after_the_bind_is_passed_over_with_a_warning(self):
        """The window bind-time verification cannot cover, exercised.

        The bind is made and verified while `Distance` exists; the property is
        then removed, as a reopened older document or an upstream edit would
        remove it. PLAN-038 F-12-3: the binding is named and passed over, so it
        does not stop every other parameter.
        """
        self._bound_direct_edit()
        self.document.edit.remove_property("Distance")
        result = self.run_command(
            "PARAM.REGENERATE", values={"pull_distance": Quantity(12.0, "mm")}
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertTrue(any("no longer drives Pulled.Distance" in w for w in result.warnings), result.warnings)
        self.assertNotIn("Distance", self.document.edit.PropertiesList)

    def test_a_stale_direct_edit_binding_does_not_stop_the_others(self):
        """PLAN-038 F-12-3: one dead binding must not make the whole model unchangeable."""
        self._bound_direct_edit()
        self.register(name="Pad length", value=10.0)
        self.run_command(
            "PARAM.BIND.PROPERTY", parameter="pad_length", object="Pad",
            property="Length",
        )
        self.document.edit.remove_property("Distance")
        result = self.run_command(
            "PARAM.REGENERATE",
            values={
                "pull_distance": Quantity(12.0, "mm"),
                "pad_length": Quantity(33.0, "mm"),
            },
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.document.pad.Length, 33.0)
        self.assertTrue(any("no longer drives Pulled.Distance" in w for w in result.warnings), result.warnings)

    def test_a_stale_sketch_binding_is_passed_over_with_a_warning(self):
        """`_apply` carries its own message for this: the index a datum lives
        at moves, so the name is resolved again on every design point."""
        self.register(name="Width")
        bind = self.run_command(
            "PARAM.BIND.SKETCH", parameter="width", object="Sketch",
            constraint="width",
        )
        self.assertTrue(bind.succeeded, bind.message)
        written = dict(self.document.sketch.datums)  # BUG-2484: the bind itself wrote the value
        self.document.sketch.Constraints = [_FakeConstraint("renamed")]
        result = self.run_command(
            "PARAM.REGENERATE", values={"width": Quantity(12.0, "mm")}
        )
        self.assertTrue(result.succeeded, result.message)
        self.assertTrue(any("no longer drives Sketch.width" in w for w in result.warnings), result.warnings)
        self.assertEqual(self.document.sketch.datums, written)

    def test_a_refused_design_point_does_not_write_any_bound_value(self):
        """§14.3 applies a design point in one transaction. A point that is
        refused must not leave half of itself in the document."""
        self._bound_direct_edit()
        self.register(name="Pad length", value=10.0)
        self.run_command(
            "PARAM.BIND.PROPERTY", parameter="pad_length", object="Pad",
            property="Length",
        )
        result = self.run_command(
            "PARAM.REGENERATE",
            values={
                "pull_distance": Quantity(12.0, "mm"),
                "no_such_parameter": Quantity(1.0, "mm"),
            },
        )
        self.assertIsNot(result.status, LifecycleState.COMMITTED)
        self.assertEqual(self.document.edit.Distance, 5.0)
        self.assertEqual(self.document.pad.Length, 10.0)


# ===========================================================================
# The bind-time check against the registry's own record
# ===========================================================================


class TestSketchBindingAppliesOnSet(_Binding):
    """BUG-2281: PARAM.SET rebuild:true writes a PARAM.BIND.SKETCH value, as PARAM.REGENERATE does."""

    class _Valued(_FakeConstraint):
        def __init__(self, name, value):
            super().__init__(name)
            self.Value = value

    def setUp(self):
        super().setUp()
        sketch = self.document.sketch
        sketch.Constraints = [self._Valued("floor", 3.0), self._Valued("", 1.0)]

        def set_datum(index, value):
            sketch.Constraints[index].Value = value
            sketch.datums[index] = value

        sketch.setDatum = set_datum
        self.register(name="Floor", value=3.0)
        bind = self.run_command("PARAM.BIND.SKETCH", parameter="floor", object="Sketch", constraint="floor")
        self.assertTrue(bind.succeeded, bind.message)

    def test_set_with_rebuild_writes_the_bound_constraint(self):
        result = self.run_command("PARAM.SET", parameter="floor", value=Quantity(4.5, "mm"), rebuild=True)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.document.sketch.datums.get(0), 4.5)

    def test_set_without_rebuild_leaves_it_for_regenerate(self):
        self.run_command("PARAM.SET", parameter="floor", value=Quantity(4.5, "mm"))
        self.assertEqual(self.document.sketch.datums, {})
        self.assertTrue(self.run_command("PARAM.REGENERATE", values={}).succeeded)
        self.assertEqual(self.document.sketch.datums.get(0), 4.5)


class TestBindingRecord(_Binding):
    def test_an_accepted_binding_records_the_kind_it_was_made_with(self):
        """§14.4's distinction "has to survive into the data or a user will
        read a recovered feature tree that does not exist". A DIRECT_EDIT
        binding that recorded itself as PROPERTY would erase exactly that."""
        self.register()
        self.run_command(
            "PARAM.BIND.DIRECT_EDIT", parameter="pull_distance", object="Pulled",
            property="Distance",
        )
        binding = self.registry().find_by_export_name("pull_distance").binding
        self.assertIs(binding.kind, BindingKind.DIRECT_EDIT)
        self.assertEqual(binding.object_name, "Pulled")
        self.assertEqual(binding.target, "Distance")

    def test_the_registered_display_name_finds_the_parameter(self):
        """BUG-008: register "PullDistance", then bind by that same name."""
        self.register(name="PullDistance")
        result = self.run_command(
            "PARAM.BIND.PROPERTY", parameter="PullDistance", object="Pad",
            property="Length",
        )
        self.assertTrue(result.succeeded, result.message)
        binding = self.registry().find_by_export_name("pull_distance").binding
        self.assertEqual(binding.object_name, "Pad")

    def test_rebinding_over_a_refused_bind_still_works(self):
        """A typo must not poison the parameter: the user fixes the name and
        binds again."""
        self.register()
        self.assertRefused(
            self.run_command(
                "PARAM.BIND.DIRECT_EDIT", parameter="pull_distance",
                object="Pulled", property="Distanc",
            )
        )
        good = self.run_command(
            "PARAM.BIND.DIRECT_EDIT", parameter="pull_distance", object="Pulled",
            property="Distance",
        )
        self.assertTrue(good.succeeded, good.message)

    def test_binding_a_second_target_adds_it(self):
        """BUG-2277 (was BUG-015): the second bind keeps the first; both are driven."""
        self.register()
        self.run_command(
            "PARAM.BIND.PROPERTY", parameter="pull_distance", object="Pad",
            property="Length",
        )
        moved = self.run_command(
            "PARAM.BIND.DIRECT_EDIT", parameter="pull_distance", object="Pulled",
            property="Distance",
        )
        self.assertTrue(moved.succeeded, moved.message)
        self.assertFalse(any("replaced" in w for w in moved.warnings), moved.warnings)
        point = self.run_command("PARAM.REGENERATE", values={"pull_distance": Quantity(7.0, "mm")})
        self.assertTrue(point.succeeded, point.message)
        self.assertEqual(self.document.edit.Distance, 7.0)
        self.assertEqual(self.document.pad.Length, 7.0)

    def test_replace_true_drops_the_earlier_targets(self):
        self.register()
        self.run_command("PARAM.BIND.PROPERTY", parameter="pull_distance", object="Pad", property="Length")
        moved = self.run_command(
            "PARAM.BIND.DIRECT_EDIT", parameter="pull_distance", object="Pulled",
            property="Distance", replace=True,
        )
        self.assertTrue(any("Pad.Length" in w and "replace" in w for w in moved.warnings), moved.warnings)
        before = self.document.pad.Length
        self.run_command("PARAM.REGENERATE", values={"pull_distance": Quantity(7.0, "mm")})
        self.assertEqual(self.document.edit.Distance, 7.0)
        self.assertEqual(self.document.pad.Length, before)

    def test_a_formula_parameter_drives_a_second_target(self):
        """The way to drive two properties from one value (BUG-015)."""
        self.register(name="Lead", value=5.0)
        self.run_command(
            "PARAM.BIND.PROPERTY", parameter="lead", object="Pad", property="Length",
        )
        follow = self.run_command(
            "PARAM.REGISTER", name="Follow", value=Quantity(5.0, "mm"), formula="lead",
        )
        self.assertTrue(follow.succeeded, follow.message)
        self.run_command(
            "PARAM.BIND.DIRECT_EDIT", parameter="follow", object="Pulled",
            property="Distance",
        )
        point = self.run_command("PARAM.REGENERATE", values={"lead": Quantity(9.0, "mm")})
        self.assertTrue(point.succeeded, point.message)
        self.assertEqual(self.document.edit.Distance, 9.0)

    def test_a_refused_bind_does_not_poison_later_design_points(self):
        """The measured consequence of the defect, and the reason it was worth
        fixing rather than documenting.

        PARAM.REGENERATE applies *every* bound parameter. One binding that
        committed against a target that does not exist therefore killed every
        subsequent design point in the project, not only its own -- an
        unrelated, correctly-bound parameter could no longer be swept.
        """
        self.register(name="Bogus", value=5.0)
        self.assertRefused(
            self.run_command(
                "PARAM.BIND.DIRECT_EDIT", parameter="bogus", object="Pulled",
                property="NoSuchProperty",
            )
        )
        self.register(name="Good", value=5.0)
        self.assertTrue(
            self.run_command(
                "PARAM.BIND.DIRECT_EDIT", parameter="good", object="Pulled",
                property="Distance",
            ).succeeded
        )
        point = self.run_command(
            "PARAM.REGENERATE", values={"good": Quantity(12.0, "mm")}
        )
        self.assertTrue(point.succeeded, point.message)
        self.assertEqual(self.document.edit.Distance, 12.0)


class _NoShape:
    """A stand-in shape the reconciler skips (null), told apart by identity."""

    def isNull(self):
        return True


class _FakeFluid:
    """A CFD.EXTRACT_INTERNAL result: a static copy that remembers its inputs."""

    Name = "Fluid"
    State = []

    def __init__(self, walls):
        import json
        from foamcad.agent.codec import encode
        from foamcad.cfd.handlers import EXTRACTION_PROPERTY

        self.Shape = _NoShape()
        setattr(self, EXTRACTION_PROPERTY, json.dumps(
            {"params": encode({"walls": walls, "name": "Fluid"}), "index": 1}))

    def getGlobalPlacement(self):  # a top-level object
        return type("Placement", (), {"isIdentity": staticmethod(lambda _tolerance: True)})()


class TestRegenerateReExtractsFluid(_Binding):
    """BUG-009: a design point moved the wall and left the fluid at the old size."""

    def setUp(self):
        super().setUp()
        self.fluid = _FakeFluid(["Wall"])
        self.document.Objects.append(self.fluid)
        # The wall is built from the Pad, so it is in the Pad's InListRecursive.
        self.document.pad.InListRecursive = [type("Wall", (), {"Name": "Wall"})()]
        self.register(name="Pad length", value=10.0)
        result = self.run_command(
            "PARAM.BIND.PROPERTY", parameter="pad_length", object="Pad", property="Length")
        self.assertTrue(result.succeeded, result.message)

    def regenerate(self, extract):
        from unittest import mock
        import foamcad.cfd.handlers as cfd

        with mock.patch.object(cfd, "_extract", extract),                 mock.patch.object(cfd, "_require_cavities", lambda ctx, result: None):
            return self.run_command(
                "PARAM.REGENERATE", values={"pad_length": Quantity(12.0, "mm")})

    def test_a_fluid_downstream_of_the_change_is_extracted_again(self):
        from types import SimpleNamespace

        new_shape = _NoShape()
        seen = {}

        def extract(ctx):
            seen["walls"] = ctx.command.params["walls"]
            return SimpleNamespace(cavities=[SimpleNamespace(shape=new_shape)])

        result = self.regenerate(extract)
        self.assertTrue(result.succeeded, result.message)
        self.assertIs(self.fluid.Shape, new_shape)
        self.assertEqual(seen["walls"], ["Wall"])
        self.assertTrue(any("re-extracted Fluid" in w for w in result.warnings), result.warnings)

    def test_a_fluid_that_no_longer_extracts_is_reported_stale(self):
        from foamcad.cad.handlers import GeometryError

        old_shape = self.fluid.Shape

        def extract(ctx):
            raise GeometryError("no enclosed cavity")

        result = self.regenerate(extract)
        self.assertTrue(result.succeeded, result.message)
        self.assertIs(self.fluid.Shape, old_shape)
        self.assertTrue(any("out-of-date" in w and "Fluid" in w for w in result.warnings),
                        result.warnings)

    def test_a_fluid_of_unrelated_walls_is_left_alone(self):
        self.fluid.FoamCADExtraction = self.fluid.FoamCADExtraction.replace("Wall", "Other")

        def extract(ctx):
            raise AssertionError("must not re-extract")

        result = self.regenerate(extract)
        self.assertTrue(result.succeeded, result.message)
        self.assertFalse(any("Fluid" in w for w in result.warnings), result.warnings)


class TestABindWritesNothingTheTargetAlreadyHolds(_Binding):
    """BUG-2500: a step list stores numbers to 6 decimals. A bind to a target that holds the value to that precision
    writes nothing (one corner of a planar loft section moved by 3e-7 mm made the loft invalid); the regenerate after
    it writes the exact value, and a value that really differs is still written at the bind (BUG-2484)."""

    def bind_pad_length(self, stored):
        self.document.pad.Length = stored
        self.register(name="Pad length", value=10.0)
        result = self.run_command("PARAM.BIND.PROPERTY", parameter="pad_length", object="Pad", property="Length")
        self.assertTrue(result.succeeded, result.message)

    def test_a_value_held_to_six_decimals_is_not_written_at_the_bind(self):
        self.bind_pad_length(10.0000004)
        self.assertEqual(self.document.pad.Length, 10.0000004)

    def test_the_regenerate_after_the_bind_writes_the_exact_value(self):
        self.bind_pad_length(10.0000004)
        result = self.run_command("PARAM.REGENERATE")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.document.pad.Length, 10.0)

    def test_a_value_that_differs_is_written_at_the_bind(self):
        self.bind_pad_length(10.00001)
        self.assertEqual(self.document.pad.Length, 10.0)


class TestRotationAngleIsWrittenInRadians(unittest.TestCase):
    """BUG-059: a degree parameter bound to Placement.Rotation.Angle wrote degrees as radians."""

    def test_angle_is_converted_and_other_leaves_are_not(self):
        import math
        from types import SimpleNamespace
        from foamcad.param.handlers import _set_path

        rotation = SimpleNamespace(Axis=(0, 0, 1), Q=(0, 0, 0, 1), Angle=0.0)
        owner = SimpleNamespace(Placement=SimpleNamespace(Rotation=rotation,
                                                          Base=SimpleNamespace(x=0.0)))
        _set_path(owner, ["Placement", "Rotation", "Angle"], 90.0)
        self.assertAlmostEqual(owner.Placement.Rotation.Angle, math.pi / 2)
        _set_path(owner, ["Placement", "Base", "x"], 15.0)
        self.assertEqual(owner.Placement.Base.x, 15.0)


class TestWholeNumberTarget(_Binding):
    """A whole-number property (a pattern's count) is driven only by an integer parameter: a length bound to it
    committed and then failed at the write with a raw "TypeError: type must be int, not float"."""

    def setUp(self):
        super().setUp()
        self.document.pad.Occurrences = 2

    def test_a_continuous_parameter_is_refused_in_words(self):
        self.register(name="Count", value=3.0)
        result = self.run_command("PARAM.BIND.PROPERTY", parameter="count", object="Pad", property="Occurrences")
        self.assertRefused(result, "Pad.Occurrences holds a whole number", "type 'integer'")
        self.assertEqual(self.document.pad.Occurrences, 2)
        self.assertEqual([b for p in self.registry().parameters.values() for b in p.all_bindings
                          if b.target == "Occurrences"], [])

    def test_an_integer_parameter_drives_it(self):
        made = self.run_command("PARAM.REGISTER", name="Count", type="integer", value=3)
        self.assertTrue(made.succeeded, made.message)
        result = self.run_command("PARAM.BIND.PROPERTY", parameter="count", object="Pad", property="Occurrences")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.document.pad.Occurrences, 3)


if __name__ == "__main__":
    unittest.main()
