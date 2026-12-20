# SPDX-License-Identifier: LGPL-2.1-or-later
"""X6: every options dock that offers a preview can actually preview.

TI-E-012: a dock that passes ``preview=`` for an operation outside the
previewable set shows "Preview is not available for this tool." on every value
change. TI-B-012: Sweep, Loft, Fill, Sew and the booleans ran immediately with
no options at all. Both are checked here from source, so no FoamCAD or Qt is
needed: each command class's ``show_options`` call is found with ``ast`` and
compared against ``foamcad.facade.preview``'s admission lists.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

from foamcad.cad.features import SWEEP_TRANSITIONS  # noqa: E402
from foamcad.facade.preview import GEOMETRY_COMMANDS, PLAN_COMMANDS  # noqa: E402

_PREVIEWABLE = GEOMETRY_COMMANDS | PLAN_COMMANDS


def _classes(name):
    tree = ast.parse((_MODULE / "Gui" / name).read_text(encoding="utf-8"))
    return {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}


def _operation_id(cls):
    for node in cls.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and getattr(node.targets[0], "id", "") == "operation_id"):
            return node.value.value
    return None


def _show_options_calls(cls):
    return [node for node in ast.walk(cls)
            if isinstance(node, ast.Call)
            and getattr(node.func, "id", "") == "show_options"]


def _previews(cls):
    return any(keyword.arg == "preview"
               for call in _show_options_calls(cls) for keyword in call.keywords)


def _field_names(cls):
    return {node.args[0].value for node in ast.walk(cls)
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "OptionField"
            and node.args and isinstance(node.args[0], ast.Constant)}


class PreviewAdmissionTests(unittest.TestCase):
    def test_repair_and_region_ops_are_previewable(self):
        for op in ("PREP.SEW", "PREP.REMOVE_DUPLICATES", "PREP.REMOVE_EXTRA_EDGES",
                   "PREP.SIMPLIFY", "PREP.MERGE_FACES", "PREP.FIX_INEXACT_EDGES",
                   "CFD.ROTATING_REGION", "CFD.POROUS_REGION", "CFD.OVERSET_REGION",
                   "CFD.REFINEMENT_VOLUME"):
            self.assertIn(op, GEOMETRY_COMMANDS, op)

    def test_refinement_volume_previews_and_so_gets_a_margin_handle(self):
        # ISSUE-26: handles attach only to a previewing dock.
        self.assertTrue(_previews(_classes("commands.py")["RefinementVolume"]))

    def test_naming_ops_stay_unpreviewable_and_their_docks_offer_none(self):
        for module, name in (("commands.py", "NameSurface"), ("commands.py", "NameVolume"),
                             ("commands_gp7.py", "_IntentCommand")):
            cls = _classes(module)[name]
            self.assertTrue(_show_options_calls(cls), name)
            self.assertFalse(_previews(cls), name)
        for op in ("SEM.SURFACE.CREATE", "SEM.VOLUME.CREATE",
                   "SEM.BOUNDARY_GROUP.CREATE", "SEM.CELL_ZONE_INTENT.CREATE",
                   "SEM.FACE_ZONE_INTENT.CREATE"):
            self.assertNotIn(op, _PREVIEWABLE, op)

    def test_every_direct_previewing_command_is_admitted(self):
        # Classes whose own operation_id is what the preview dispatches.
        for module in ("commands.py", "commands_direct.py", "commands_gp7.py", "commands_repair.py"):  # D-B049-1
            classes = _classes(module)
            for name, cls in classes.items():
                op = _operation_id(cls)
                # ExtractInternal previews CFD.EXTRACT_PREPARED, not its own id;
                # CreateSketch's dock is owned by the sketch work (TI-C-011);
                # SurfaceQuality's live colours run read-only PREP.ANALYZE as a
                # DRY_RUN, not through the geometry preview (IA-A-12).
                if op and _previews(cls) and op not in ("CFD.EXTRACT_INTERNAL",
                                                        "CAD.SKETCH.CREATE",
                                                        "PREP.ANALYZE"):
                    self.assertIn(op, _PREVIEWABLE, "%s.%s previews %s" % (module, name, op))


class OptionDockTests(unittest.TestCase):
    def test_immediate_tools_now_open_a_previewing_dock(self):
        classes = _classes("commands.py")
        surface = _classes("commands_surface.py")
        for name in ("_Boolean", "SurfaceSew"):
            self.assertTrue(_previews(classes[name]), name)
        # SM-41: Sweep, Loft and Fill are armed list tools; their base previews.
        self.assertTrue(_previews(surface["_ListTool"]))
        for name in ("Sweep", "Loft", "SurfaceFill"):
            self.assertEqual(surface[name].bases[0].id, "_ListTool", name)
            classes[name] = surface[name]
        for name, op in (("Sweep", "CAD.SWEEP"), ("Loft", "CAD.LOFT"),
                         ("SurfaceFill", "CAD.SURFACE.FILL"), ("SurfaceSew", "CAD.SURFACE.SEW"),
                         ("Fuse", "CAD.BOOLEAN.FUSE"), ("Cut", "CAD.BOOLEAN.CUT"),
                         ("Common", "CAD.BOOLEAN.COMMON")):
            self.assertEqual(_operation_id(classes[name]), op)
            self.assertIn(op, GEOMETRY_COMMANDS, op)

    def test_docks_expose_every_handler_option(self):
        classes = dict(_classes("commands.py"), **_classes("commands_surface.py"))
        expected = {
            "Sweep": {"solid", "mode", "binormal", "transition", "scale", "twist", "tolerance"},
            "Loft": {"solid", "ruled", "closed", "max_degree", "normalize", "start", "end",
                     "start_weight", "end_weight", "samples", "fit_tolerance"},
            "SurfaceFill": {"wire", "degree", "points_on_curve", "iterations", "max_degree",
                            "max_segments", "anisotropy", "tolerance_3d", "tolerance_g1", "tolerance_g2"},
            "SurfaceSew": {"tolerance", "solid", "heal"},
            "_Boolean": {"refine", "swap"},
            "Pull": {"draft", "symmetric", "through_all", "thickness", "direction", "direction_ref",
                     "no_merge"},
            "MoveFace": {"frame", "reference"},
        }
        for name, fields in expected.items():
            self.assertLessEqual(fields, _field_names(classes[name]), name)
        placement = _classes("commands_direct.py")["_PlacementCommand"]
        self.assertLessEqual({"frame", "reference"}, _field_names(placement))
        # Frame and pivot are no longer reserved for Move Component.
        self.assertNotIn("isinstance(self, MoveComponent)", ast.unparse(placement))

    def test_sweep_transition_matches_part_sweep_enumeration(self):
        self.assertEqual(SWEEP_TRANSITIONS, ("Transformed", "Right corner", "Round corner"))


# ---------------------------------------------------------------- N9-11a: shared panel vocabulary

#: OptionFields that mean a shared state but do not spell it the canonical way, with the owner and why.
#: A new entry needs a reason; a fixed one may be dropped. A field not listed here and non-canonical fails.
_KNOWN_NONCANONICAL = {
    ("commands_direct.py", "PullRevolve", "symmetric"): "N9-14a: label 'Symmetric (both sides)'",
    ("commands_solid_features.py", "Dome", "reverse"): "N9-14a: 'Dent' is the dome's own word for it",
    ("commands_surface.py", "SurfaceBlend", "reverse"): "N9-14d: a tri-state Auto/Yes/No for the second edge, not a direction flip",
    ("commands_surface.py", "SurfaceThicken", "reverse"): "N9-14d: label capital D",
    ("commands_surface_b3.py", "SurfaceProfile", "symmetric"): "N9-14d: label 'Both sides'",
    ("dxf_import_dialog.py", "", "symmetric"): "N9-14b/c: label 'Both sides'",
    ("sketch_tools.py", "", "both"): "N9-14b: label 'Both sides'",
}


def _literal_option_fields():
    """(file, class, name, label, kind) of every OptionField in Gui/ whose name and label are literals."""
    from Gui import panel_contract  # noqa: F401 - import check only
    found = []
    for path in sorted((_MODULE / "Gui").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        stack = []

        class Visitor(ast.NodeVisitor):
            def visit_ClassDef(self, node):
                stack.append(node.name)
                self.generic_visit(node)
                stack.pop()

            def visit_Call(self, node):
                if (getattr(node.func, "id", "") == "OptionField" and len(node.args) >= 2
                        and isinstance(node.args[0], ast.Constant) and isinstance(node.args[1], ast.Constant)):
                    kind = "length"
                    if len(node.args) > 2 and isinstance(node.args[2], ast.Constant):
                        kind = node.args[2].value
                    for keyword in node.keywords:
                        if keyword.arg == "kind" and isinstance(keyword.value, ast.Constant):
                            kind = keyword.value.value
                    found.append((path.name, stack[-1] if stack else "", node.args[0].value,
                                  node.args[1].value, kind))
                self.generic_visit(node)

        Visitor().visit(tree)
    return found


def _tuple_constant(module, name):
    tree = ast.parse((_MODULE / "Gui" / module).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name:
            return ast.literal_eval(node.value)
    raise AssertionError("%s has no %s" % (module, name))


class SharedStateVocabularyTests(unittest.TestCase):
    def test_shared_state_fields_use_the_canonical_label_and_kind(self):
        from Gui import panel_contract as contract
        bad = {}
        for file, cls, name, label, kind in _literal_option_fields():
            problems = contract.audit_field(name, label, kind)
            if problems:
                bad[(file, cls, name)] = problems
        fresh = {key: why for key, why in bad.items() if key not in _KNOWN_NONCANONICAL}
        self.assertEqual(fresh, {}, "non-canonical shared-state field (fix it or list it with a reason)")

    def test_audit_rejects_a_deviating_label_and_accepts_the_canonical_one(self):
        from Gui import panel_contract as contract
        self.assertTrue(contract.audit_field("symmetric", "Both sides", "bool"))
        self.assertEqual(contract.audit_field("symmetric", "Both sides (symmetric)", "bool"), [])

    def test_end_condition_lists_use_the_shared_words_in_the_shared_order(self):
        from Gui import panel_contract as contract
        for module in ("solid_options.py", "commands.py"):
            choices = _tuple_constant(module, "END_CONDITIONS")
            self.assertEqual(contract.audit_end_choices(choices), [], module)
        self.assertEqual(_tuple_constant("solid_options.py", "END_CONDITIONS"), contract.END_CONDITIONS)

    def test_unit_lists_match_the_options_host(self):
        from Gui import panel_contract as contract
        self.assertEqual(contract.LENGTH_UNITS, _tuple_constant("options_host.py", "LENGTH_UNITS"))
        self.assertEqual(contract.ANGLE_UNITS, _tuple_constant("options_host.py", "ANGLE_UNITS"))
        self.assertEqual(contract.unit_choices("length"), contract.LENGTH_UNITS)
        self.assertEqual(contract.unit_choices("number"), ())

    def test_result_words_have_one_meaning(self):
        from Gui import panel_contract as contract
        for word, meaning in (("Add", "add"), ("Add to body", "add"), ("Join", "add"), ("Merge", "add"),
                              ("Cut", "cut"), ("Cut from body", "cut"), ("Subtract", "cut"),
                              ("New body", "new_body"), ("New solid", "new_body"), ("New component", "new_body")):
            self.assertEqual(contract.result_meaning(word), meaning, word)
        for word in ("Modify", "Intersect", "Copy face", ""):
            self.assertIsNone(contract.result_meaning(word), word)
        self.assertEqual(set(contract.RESULT_LABELS), {"add", "cut", "new_body"})

    def test_no_preview_state_is_colour_only(self):
        from Gui import panel_contract as contract
        words = set()
        for key, info in contract.PREVIEW_STATES.items():
            self.assertTrue(info.word and info.icon.startswith("SP_") and info.tip, key)
            self.assertTrue(contract.preview_line(key, "x").startswith(info.word), key)
            words.add(info.word)
        self.assertEqual(len(words), len(contract.PREVIEW_STATES))

    def test_only_a_ready_or_approximate_preview_may_commit(self):
        from Gui import panel_contract as contract
        self.assertEqual({k for k in contract.PREVIEW_STATES if contract.can_commit(k)}, {"ready", "approximate"})
        for status, want in (("PLANNED", "ready"), ("PREVIEWED", "ready"), ("RUNNING", "pending"),
                             ("FAILED", "invalid"), ("ROLLED_BACK", "invalid"), ("", "invalid"),
                             ("CANCELLED", "stale")):
            self.assertEqual(contract.preview_state_for(status), want, status)
        self.assertEqual(contract.preview_state_for("PLANNED", stale=True), "stale")
        self.assertEqual(contract.preview_state_for("PLANNED", approximate=True), "approximate")

    def test_remembered_state_is_per_document(self):
        from Gui import panel_contract as contract

        class Doc:
            def __init__(self, name, uid=None):
                self.Name, self.Uid = name, uid

        a, b = Doc("A", "u1"), Doc("B", "u2")
        same_name_other_file = Doc("A", "u3")
        store = contract.DocumentScoped()
        store.set(a, "selected", "Pad")
        self.assertEqual(store.get(a, "selected"), "Pad")
        self.assertIsNone(store.get(b, "selected"))
        self.assertIsNone(store.get(same_name_other_file, "selected"), "same Name, different document")
        self.assertIsNone(store.get(None, "selected"))
        store.forget(a)
        self.assertIsNone(store.get(a, "selected"))


if __name__ == "__main__":
    unittest.main()
