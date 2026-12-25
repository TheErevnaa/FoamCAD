# SPDX-License-Identifier: LGPL-2.1-or-later
"""The parameter spec table (MCP plan P1, decision D3).

`foamcad/facade/param_spec.py` types every (operation, key) the Facade
accepts; `params.DECLARED` is a view of it and the MCP ``input_schema`` is
generated from it. This holds the table to that job:

- no published property is an empty schema ``{}`` (an agent learns nothing
  from it), and every one has a description;
- the untyped (``Opaque``) keys are a short, reviewed list, and so are the
  declared-but-never-read (``Refused``) ones (BUG-264 NEW-9);
- every enum resolves from the handler's own table;
- a key the handler ``_require``s is required in the table too, unless the
  handler only needs it on some paths (listed with the reason);
- a wrong-typed value for any typed key is refused INVALID_INPUT before the
  handler runs, naming the key;
- every published example recipe step passes the check (no valid call the
  examples teach is refused);
- every conditional requirement the spec can decide from the parameters is a
  rule (``param_spec.RULES``), checked by ``params.check`` and published as
  the ``input_schema``'s ``allOf`` (BUG-265);
- the inline enums read from a handler table, except the one whose table is
  stock FoamCAD's (BUG-265).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.agent.discovery import declared_parameters, handler_parameters, register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Quantity, Source  # noqa: E402
from foamcad.facade import params  # noqa: E402
from foamcad.facade.param_spec import RULES  # noqa: E402
from foamcad.facade.value_types import Enum, ListOf, AnyOf, Mapping, Refused, String, ValueType  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

#: Keys typed by their target, so no value type applies. BUG-265 typed the
#: PARAM.* values (by the forms param.handlers takes) and CFD.REFINEMENT_VOLUME
#: level (1..20, NEW-5); the CFD.OVERSET_REGION keys are Refused now.
OPAQUE = {
    ("CAD.FEATURE.SET", "value"): "typed by the target property (Length, Angle, Bool, Enumeration...)",
    ("CAD.FEATURE.EDIT", "value"): "typed by the property being repaired (a Length, an edge list, ...)",
}

#: How many declared keys an operation never reads (BUG-264 NEW-9): CUT/COMMON
#: tools, a move's name, the PartDesign keys a PAD/POCKET/REVOLVE/sketch-region
#: pull does not use, the per-format import/export keys, the 8 overset keys
#: the mesher and solver decide, DIRECT.SPLIT.FACE faces.
REFUSED_COUNT = 154  # PLAN-029 lane E (b5801f3262): +3, project_axis on CAD.PAD / CAD.POCKET / DIRECT.PULL.SKETCH_REGION (the shared PartDesign path reads it for a revolve only). BUG-3752 (PLAN-027 D5): +3, DOC.IMPORT.MESH refuses name/sew/structure as the other mesh imports do. BUG-2870 (lane 4-F, PR-4F-01, 8e8e037cfb): -2, CAD.ASSEMBLY.PLACE and DIRECT.MOVE.COMPONENT no longer advertise a `name` key they always refused (reviewed: the schema stops listing it; a stray `name` is now an unknown key). BUG-2494: +1, frame on CAD.SURFACE.BOUNDARY (a fill key the shared handler reads for CAD.SURFACE.FILL). BUG-2480: +3, axis_base on CAD.PAD / CAD.POCKET / DIRECT.PULL.SKETCH_REGION (the shared PartDesign path reads it for a revolve). unit-suite repair: +19 keys (SEM.* lock_after_review on the 5 non-locking region creators, +5; and +14:  a shared/delegated handler reads for a sibling op: CAD.LOFT guide_scale (sweep_ext), CAD.SURFACE.BOUNDARY 11 fill keys (n-sided loop builds a CAD.SURFACE.FILL), CAD.SURFACE.NETWORK boundary + wire; 127 before).
# E5 BUG-926: CAD.LOFT twist and twist_turns are honoured (-2); E12 (wave E integration): 104 + 8 scale/up_axis on the exact exports BREP/GLTF/IGES/STEP
#   (waves B-D, uncounted) - 1 CIRCULAR up_to (now a real key) - 1 GLTF up_axis (E8, real) = 110, then +17 keys the
#   shared handlers read for a sibling op: regions on CUT/FUSE/COMBINE.MERGE/SUBTRACT (4), unit on 3MF/OBJ/PLY/STL/
#   BREP/GLTF (6), frame on 3MF/OBJ/PLY/STL (4), LOFT twist/twist_turns (2), PATTERN.LINEAR angle_spacing (1),
#   POCKET/REVOLVE profile_faces (2) = 129. Was 104: +9 CAD.PATTERN.CIRCULAR/LINEAR keys the shared pattern handler reads for the other kind (7 + 2); was 95: +7 for verify_roundtrip on the other export ops (fix-B, BUG-443); was 88: 68 + 20 for the FT-1 keys (w2-solid): PAD scope, POCKET merge, 9 each on REVOLVE and the sketch-region pull

#: CONDITIONAL entries the parameters alone cannot decide, left to the handler.
NOT_A_RULE = {
    ("CAD.PAD", "length"): "the Part path depends on the document (a sketch outside a Body)",
    ("CAD.POCKET", "depth"): "the Part path depends on the document",
    ("CAD.HISTORY.ROLLBACK", "to"): "required unless roll_forward moves the bar to the end",
    ("DIRECT.SPLIT.BODY", "tool"): "optional: without one the body splits into its solids",
    ("CAD.VISIBILITY.SET", "objects"): "isolate=false alone gets them from the journal before validation (BUG-3409)",
    ("CAD.SKETCH.CONSTRAINT.ADD", "other_point"): "for a two-point distance, only with other_geometry",
    ("CAD.PATTERN.LINEAR", "count2"): "needed only once a second direction is asked for; no single-key rule states it",
    ("CAD.PATTERN.LINEAR", "spacing2"): "needed only once a second direction is asked for; no single-key rule states it",
    ("CAD.SWEEP", "path"): "unless helix_pitch builds the helical path",
}

#: Keys a handler `_require`s on one path only: the spec leaves them optional.
CONDITIONAL = {
    ("CAD.CURVE.PROJECT", "targets"): "unless mode=curve (then target)",
    ("CAD.SKETCH.CONSTRAINT.ADD", "about_geometry"): "only for the symmetric constraint",
    ("CAD.ASSEMBLY.INSERT", "source"): "unless sources is given",
    ("CAD.BIM.WALL", "start"): "unless base gives the wall's path",
    ("CAD.BIM.WALL", "end"): "unless base gives the wall's path",
    ("CAD.BODY.FEATURE_FOLDER", "body"): "required to rename a folder (rename_to); optional check when filing features",
    ("CAD.SKETCH3D.EDIT", "element"): "when action=move_point, delete or add",
    ("CAD.SKETCH3D.EDIT", "point"): "when action=move_point",
    ("CAD.SKETCH3D.EDIT", "to"): "when action=move_point",
    ("CAD.SKETCH3D.EDIT", "constraint"): "when action=constrain or unconstrain",
    ("CAD.SKETCH.TEXT", "text"): "unless edit rewrites a text already in the sketch",
    ("CAD.SKETCH.TEXT", "height"): "unless edit rewrites a text already in the sketch",
    ("DRAFT.MODIFY", "at"): "when action=split",
    ("CAD.VISIBILITY.SET", "objects"): "unless isolate=false alone (Exit Isolation, BUG-3409)",
    ("DRAFT.MODIFY", "region"): "when action=stretch",
    ("DRAFT.MODIFY", "path"): "when action=array_path",
    ("DRAFT.MODIFY", "point_object"): "when action=array_point",
    ("CAD.BOOLEAN.FUSE", "tool"): "unless tools is non-empty",
    ("CAD.SWEEP", "path"): "unless helix_pitch builds the helical path",
    ("CAD.CHAMFER", "angle"): "when mode=distance_angle",
    ("CAD.HOLE", "diameter"): "unless size gives a standard size",
    ("CAD.DRAFT", "neutral_face"): "when draft_mode=neutral",
    ("DRAFT.DRAW", "sides"): "when kind=polygon",
    ("DRAFT.DRAW", "text"): "when kind=text",
    ("DRAFT.LAYER", "layer"): "when action=add",
    ("DRAFT.MODIFY", "angle"): "when action=rotate",
    ("DRAFT.MODIFY", "count"): "when action=array_polar",
    ("DRAFT.MODIFY", "delta"): "when action=move or array_ortho",
    ("DRAFT.MODIFY", "distance"): "when action=offset",
    ("DRAFT.MODIFY", "factor"): "when action=scale",
    ("DRAFT.MODIFY", "mirror_line"): "when action=mirror",
    ("CAD.PATTERN.DRIVEN", "count"): "when driver=curve",
    ("CAD.PATTERN.DRIVEN", "reference"): "when driver=curve or fill",
    ("CAD.PATTERN.DRIVEN", "spacing"): "when driver=fill",
    ("CAD.PATTERN.LINEAR", "count"): "unless spacings or up_to is given",
    ("CAD.PATTERN.CIRCULAR", "count"): "unless up_to is given (BUG-872)",
    ("CAD.PATTERN.LINEAR", "count2"): "with a second direction, unless spacings2 is given",
    ("CAD.PATTERN.LINEAR", "spacing2"): "with a second direction (axis2, count2 or spacings2)",
    ("CAD.LOFT", "sections"): "unless target is given",
    ("CAD.HISTORY.ROLLBACK", "to"): "unless roll_forward is true",
    ("CAD.MEASURE", "target"): "unless entities is non-empty",
    ("CAD.PAD", "length"): "on the Part::Extrusion path only",
    ("CAD.POCKET", "depth"): "on the Part path only",
    ("CAD.SKETCH.CONSTRAINT.ADD", "other_geometry"): "for two-geometry constraint types",
    ("CAD.SKETCH.CONSTRAINT.ADD", "other_point"): "for coincident and two-point distances",
    ("CAD.SKETCH.CONSTRAINT.ADD", "point"): "for coincident, distance_x, distance_y",
    ("CAD.SKETCH.CONSTRAINT.ADD", "value"): "for dimensional constraint types",
    ("CAD.SKETCH.FILLET", "points"): "with edges",
    ("CFD.POROUS_REGION", "height"): "when zone='cylinder'",
    ("CFD.POROUS_REGION", "lengths"): "when zone='box'",
    ("CFD.POROUS_REGION", "radius"): "when zone='cylinder'",
    ("CFD.ROTATING_REGION", "height"): "when zone='cylinder'",
    ("CFD.ROTATING_REGION", "lengths"): "when zone='box'",
    ("CFD.ROTATING_REGION", "radius"): "when zone='cylinder'",
    ("CFD.SUBTRACT_OBSTACLE", "obstacle"): "exactly one of obstacle / obstacles",
    ("DIRECT.MOVE.BODY", "target"): "one of base / target",
    ("DIRECT.MOVE.COMPONENT", "target"): "one of base / target",
    ("DIRECT.MOVE.FACE", "distance"): "for a plain move (no feature, no rotation)",
    ("DIRECT.REPLACE_FACE.ANALYTIC", "offset"): "when target is absent",
    ("DIRECT.SPLIT.BODY", "tool"): "without one the body splits into its solids",
    ("PREP.ANALYZE", "pull_direction"): "when surface_quality includes 'draft'",
    ("PREP.ANALYZE", "reference"): "when surface_quality includes 'deviation'",
    ("SEM.BULK_RENAME", "find"): "when operation='find_replace'",
    ("SEM.BULK_RENAME", "pairs"): "when operation='interface_pairs'",
    ("SEM.BULK_RENAME", "template"): "when operation='apply_template'",
}

#: Values no typed key accepts in full; the first one a type refuses is used.
_WRONG = ({"zz": {"zz": [1]}}, Quantity(1, "furlong"), [[{"zz": 1}]], "☃" * 300, object())


class _Collector:
    def __init__(self):
        self.handlers = {}

    def register(self, command_id, handler):
        self.handlers[command_id] = handler


def _enums(kind: ValueType):
    if isinstance(kind, Enum):
        yield kind
    for child in getattr(kind, "types", ()):
        yield from _enums(child)
    if isinstance(kind, ListOf):
        yield from _enums(kind.item)
    if isinstance(kind, Mapping):
        for child in kind.properties.values():
            yield from _enums(child)


class TestSpecTable(unittest.TestCase):
    def test_declared_is_the_spec_key_set(self):
        self.assertEqual(set(params.DECLARED), set(params.SPEC))
        for op, keys in params.SPEC.items():
            self.assertEqual(params.DECLARED[op], frozenset(keys), op)

    def test_no_published_property_is_an_empty_schema(self):
        empty, undescribed, typed, total = [], [], 0, 0
        for op in sorted(params.SPEC):
            properties = declared_parameters(op)["input_schema"]["properties"]
            for key, schema in properties.items():
                total += 1
                if not set(schema) - {"description"}:
                    if (op, key) not in OPAQUE:
                        empty.append((op, key))
                else:
                    typed += 1
                if not schema.get("description"):
                    undescribed.append((op, key))
        self.assertEqual(empty, [])
        self.assertEqual(undescribed, [])
        print(f"\nP1 spec: {typed} of {total} published properties typed; "
              f"{total - typed} opaque (reviewed list of {len(OPAQUE)})")

    def test_opaque_keys_are_the_reviewed_list(self):
        opaque = {(op, key) for op, keys in params.SPEC.items() for key, p in keys.items() if p.type.opaque}
        self.assertEqual(opaque, set(OPAQUE))

    def test_refused_keys_are_the_reviewed_count(self):
        refused = {(op, key) for op, keys in params.SPEC.items() for key, p in keys.items()
                   if isinstance(p.type, Refused)}
        self.assertEqual(len(refused), REFUSED_COUNT, sorted(refused))
        for op, key in refused:
            param = params.SPEC[op][key]
            self.assertFalse(param.required or param.default, (op, key))
            self.assertTrue(param.description.startswith(f"Not accepted by {op}: "), (op, key))

    def test_inline_enums_are_only_the_stock_foamcad_one(self):
        # BUG-265: 38 enums were literals in the handler; each reads its handler's
        # table now, except the joint types (stock src/Mod/Assembly/JointObject.py,
        # which needs FoamCAD to import).
        inline = sorted((op, key) for op, keys in params.SPEC.items() for key, p in keys.items()
                        for enum in _enums(p.type) if not enum.sources)
        self.assertEqual(inline, [("CAD.ASSEMBLY.JOINT.CREATE", "joint_type"), ("CAD.ASSEMBLY.JOINT.EDIT", "joint_type"),
                                  ("CAD.POCKET", "scope")])  # the one word "all" beside body names

    def test_the_free_strings_that_were_unbounded_have_a_bound(self):
        # BUG-265: the name-like strings a 10k-character value used to pass
        # (free-text descriptions stay unbounded on purpose).
        for op, key in (("CAD.HOLE", "fit"), ("CAD.HOLE", "thread"), ("CAD.PART.METADATA.SET", "mass_source"),
                        ("PARAM.REGISTER", "unit"), ("CAD.DATUM.CREATE", "mode"), ("CAD.GROUP.ASSIGN", "group")):
            kind = params.SPEC[op][key].type
            with self.subTest(op=op, key=key):
                self.assertIsInstance(kind, String)
                self.assertIsNotNone(kind.max_length)
                self.assertFalse(kind.accepts("x" * 10_000))

    def test_every_decidable_conditional_is_a_rule(self):
        uncovered = [(op, key) for op, key in CONDITIONAL
                     if (op, key) not in NOT_A_RULE
                     and not any(key in rule.keys for rule in RULES.get(op, ()))]
        self.assertEqual(uncovered, [])
        for op, rules in RULES.items():
            for rule in rules:
                self.assertLessEqual(rule.keys, set(params.SPEC[op]), (op, rule))

    def test_rules_are_published_in_the_input_schema(self):
        for op, rules in sorted(RULES.items()):
            declared = declared_parameters(op)
            with self.subTest(op=op):
                self.assertEqual(declared["input_schema"]["allOf"], [rule.schema() for rule in rules])
                self.assertEqual(declared["conditional"], [rule.text for rule in rules])
        self.assertNotIn("allOf", declared_parameters("CAD.PAD")["input_schema"])

    def test_every_enum_resolves_from_its_table(self):
        for op, keys in sorted(params.SPEC.items()):
            for key, param in keys.items():
                for enum in _enums(param.type):
                    with self.subTest(op=op, key=key):
                        self.assertTrue(enum.values, enum.sources)
                        for source in enum.sources:
                            self.assertTrue(Enum.table(source), source)

    def test_handler_required_keys_are_required_or_conditional(self):
        collector = _Collector()
        register_families(collector)
        missing = []
        for op, handler in sorted(collector.handlers.items()):
            if op not in params.SPEC:
                continue
            required = {k for k, p in params.SPEC[op].items() if p.required}
            for key in handler_parameters(handler)["required"]:
                if (key in params.SPEC[op] and key not in required and (op, key) not in CONDITIONAL
                        # a shared handler `_require`s it on the other kind's path; this op refuses it
                        and not isinstance(params.SPEC[op][key].type, Refused)):
                    missing.append((op, key))
        self.assertEqual(missing, [])
        stale = [k for k in CONDITIONAL if k[1] not in params.SPEC.get(k[0], {})
                 or params.SPEC[k[0]][k[1]].required]
        self.assertEqual(stale, [])


class TestRegionAxisForm(unittest.TestCase):
    def test_tool_list_says_how_the_panel_axis_is_written(self):
        """M7 D-B030-5: the panel offers +z; the op refused "+z" and the tool list did not say the form."""
        for op in ("CFD.ROTATING_REGION", "CFD.POROUS_REGION"):
            text = declared_parameters(op)["input_schema"]["properties"]["axis"]["description"]
            self.assertIn("[0, 0, 1]", text, op)
            self.assertIn("+z", text, op)


class TestOversetMarginsEntry(unittest.TestCase):
    def test_entry_says_the_default_differs_from_the_panel_and_names_the_keys(self):
        """M7 D-B030-4: no margins made 20 x 10 x 10 (the panel's 1 mm cushion 22 x 12 x 12); x/y/z refused."""
        text = declared_parameters("CFD.OVERSET_REGION")["input_schema"]["properties"]["margins"]["description"]
        for part in ("Envelope cushion", "1 mm", "upstream", "x, y and z are not keys"):
            self.assertIn(part, text)


class TestSpecEnforced(unittest.TestCase):
    """Every typed key refuses a wrong-typed value before the handler runs."""

    def setUp(self):
        self.graph = RevisionGraph(root_actor="user")
        self.journal = OperationJournal()
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=self.journal)
        self.calls = []
        for op in params.SPEC:
            self.facade.register(op, lambda ctx: self.calls.append(ctx.command.command_id))

    def run_op(self, command_id, values):
        return self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head, idempotency_key=f"k{len(self.journal)}",
            params=values))

    def test_wrong_typed_values_refused_before_the_handler(self):
        checked = 0
        for op, keys in sorted(params.SPEC.items()):
            for key, param in sorted(keys.items()):
                if param.type.opaque:
                    continue
                wrong = next((v for v in _WRONG if not param.type.accepts(v)), None)
                with self.subTest(op=op, key=key):
                    self.assertIsNotNone(wrong, "the type accepts every probe value")
                    result = self.run_op(op, {key: wrong})
                    self.assertIs(result.status, LifecycleState.FAILED, result.message)
                    self.assertEqual(result.error_code, "INVALID_INPUT", result.message)
                    self.assertIn(f"{key} must be", result.message)
                    checked += 1
        self.assertEqual(self.calls, [])
        self.assertGreater(checked, 1000)

    def test_published_example_steps_pass_the_check(self):
        from foamcad.agent.codec import FaceQuery, OutputRef
        from foamcad.agent.mcp import _examples
        from foamcad.cad.support_reference import SupportReference

        def bound(value):
            # What the workflow runner substitutes before the Facade sees it.
            if isinstance(value, OutputRef):
                return value.step  # the step's output object, by name
            if isinstance(value, FaceQuery):
                return {"index": 1, "dotted": "Obj.Face1",
                        "support": SupportReference("Doc", "Obj", "Face1")}.get(value.form, "Face1")
            if isinstance(value, dict):
                return {k: bound(v) for k, v in value.items()}
            if isinstance(value, (list, tuple)):
                return type(value)(bound(v) for v in value)
            return value

        checked = 0
        for name, steps in sorted(_examples().items()):
            for step in steps:
                if step.command_id not in params.SPEC:
                    continue
                with self.subTest(recipe=name, step=step.step_id, op=step.command_id):
                    if step.command_id == "CAD.BATCH":
                        values = {**step.params, "steps": [{**child, "params": bound(child.get("params", {}))}
                                                           for child in step.params.get("steps", ())]}
                    else:
                        values = bound(step.params)
                    params.check(step.command_id, values)
                    checked += 1
        self.assertGreater(checked, 50)


class TestNestedOpaqueTyped(unittest.TestCase):
    """BUG-265: list items that were Opaque (accepted anything) are typed."""

    def _opaque_items(self):
        found = []

        def walk(op, key, value_type):
            if getattr(value_type, "opaque", False):
                found.append((op, key))
            for child in (getattr(value_type, "item", None), *getattr(value_type, "types", ())):
                if child is not None:
                    walk(op, key, child)

        for op, keys in params.SPEC.items():
            for key, p in keys.items():
                walk(op, key, p.type)
        return sorted(set(found))

    def test_only_the_reviewed_keys_are_opaque_at_any_depth(self):
        reviewed = {("CAD.FEATURE.SET", "value"), ("CAD.FEATURE.EDIT", "value")}
        self.assertEqual([k for k in self._opaque_items() if k not in reviewed], [])

    def test_table_rows_and_choices_are_checked(self):
        mm, deg = Quantity(1, "mm"), Quantity(45, "deg")
        table = params.spec_of("CAD.PATTERN.DRIVEN", "table").type
        self.assertTrue(table.accepts([[mm, mm, mm], [mm, mm, mm, deg]]))
        self.assertFalse(table.accepts([["a", "b", "c"]]))
        self.assertFalse(table.accepts([[mm, mm, mm, deg, deg]]))
        choices = params.spec_of("PARAM.REGISTER", "choices").type
        self.assertTrue(choices.accepts([1, 2.5, "red", True]))
        self.assertFalse(choices.accepts([{"a": 1}]))

    def test_iges_structure_says_it_names_the_bodies(self):
        """D-B025-1: the agent route named the body after the file, the panel after the file's product."""
        text = params.spec_of("DOC.IMPORT.IGES", "structure").description
        self.assertIn("body names", text)

    def test_a_revision_mark_needs_a_label(self):
        """D-B027-9: DOC.REVISION.CREATE with label "" committed; Mark Revision refuses it."""
        for bad in ({"label": ""}, {"label": "   "}, {}):
            with self.assertRaises(ValueError):
                params.check("DOC.REVISION.CREATE", bad)
        params.check("DOC.REVISION.CREATE", {"label": "baseline"})


if __name__ == "__main__":
    unittest.main()
