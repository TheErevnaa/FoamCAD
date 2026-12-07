# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C2, owner decision D23 (lane C question Q2): CAD.SCALE on a Symmetry / Pattern member (plain CPython).

Scale on a copy made an independent scaled body and the group was not touched; on the source it hid the source and
the copies kept showing the old one. Now the group's source is scaled (about the chosen centre) and every copy
re-derives from the result (ADR-DM-001 point 2). With Keep original (``copy``) it is an independent body, as before.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.cad import linked_edit as le  # noqa: E402
from foamcad.facade.envelope import EntityRef  # noqa: E402
from test_p27c_linked_edit import _Doc, _Obj, _symmetry  # noqa: E402


def _ctx(doc, params):
    command = types.SimpleNamespace(command_id="CAD.SCALE", params=params)
    return types.SimpleNamespace(document=doc, command=command, created=[], modified=[], warnings=[], artifacts=[])


def _scale_handler(doc, seen):
    """What CAD.SCALE does: a new body per target, the target hidden, a scale_report naming both."""
    def handler(ctx):
        seen.append(dict(ctx.command.params))
        raw = ctx.command.params["target"]
        rows = []
        for name in [raw] if isinstance(raw, str) else raw:
            made = _Obj(doc, f"{name}_Scaled", "Part::Feature")
            if not ctx.command.params.get("copy"):
                doc.getObject(name).Visibility = False
            ctx.created.append(EntityRef("object", made.Name))
            rows.append({"source": name, "result": made.Name})
        ctx.artifacts.append(types.SimpleNamespace(kind="scale_report", payload={"targets": rows}))
    return handler


class ScaleOnAGroupMember(unittest.TestCase):
    def setUp(self):
        original = le.replace
        le.replace = lambda command, params: types.SimpleNamespace(command_id=command.command_id, params=params)
        self.addCleanup(setattr, le, "replace", original)
        from foamcad.cad import handlers  # noqa: PLC0415

        recompute = handlers._recompute
        handlers._recompute = lambda ctx, obj, unchanged=None: None
        self.addCleanup(setattr, handlers, "_recompute", recompute)

    def test_targets_go_to_the_group_source_once(self):
        doc = _Doc()
        source, copy, _group = _symmetry(doc)
        plain = _Obj(doc, "Plate", "Part::Box")
        params, sources = le.scale_targets(doc, {"target": ["ArmFR", "ArmFL", "Plate"], "factor": 2})
        self.assertEqual(params["target"], ["ArmFL", "Plate"])
        self.assertEqual(sources, [source])
        params, _ = le.scale_targets(doc, {"target": "ArmFR", "factor": 2})
        self.assertEqual(params["target"], "ArmFL")
        self.assertIsNone(le.scale_targets(doc, {"target": ["ArmFR"], "factor": 2, "copy": True}))
        self.assertIsNone(le.scale_targets(doc, {"target": [plain.Name], "factor": 2}))
        self.assertIs(copy.Source, source)

    def test_scale_on_a_mirror_copy_scales_the_source_and_the_copy_follows(self):
        doc = _Doc()
        source, copy, group = _symmetry(doc)
        seen = []
        ctx = _ctx(doc, {"target": ["ArmFR"], "factor": 2, "about": "centre_of_mass"})
        le.run(ctx, _scale_handler(doc, seen))
        tip = doc.getObject("ArmFL_Scaled")
        self.assertEqual(seen[0]["target"], ["ArmFL"])
        self.assertEqual(seen[0]["about"], "centre_of_mass")  # the about handling is CAD.SCALE's, unchanged
        self.assertIs(copy.Source, tip)
        self.assertEqual(group.Group, [tip, copy])
        self.assertTrue(tip.Visibility)
        self.assertFalse(source.Visibility)
        self.assertIn(EntityRef("object", "ArmFR"), ctx.modified)
        self.assertIn("Applied to the 2 linked members of Symmetry", ctx.warnings)

    def test_scale_on_the_source_carries_the_pattern_copies(self):
        doc = _Doc()
        source, copy, group = _symmetry(doc)
        pattern = _Obj(doc, "Array", "Part::FeaturePython", Base=source)
        group.Group = group.Group + [pattern]
        le.run(_ctx(doc, {"target": "ArmFL", "factor": 0.5}), _scale_handler(doc, []))
        tip = doc.getObject("ArmFL_Scaled")
        self.assertIs(pattern.Base, tip)
        self.assertIs(copy.Source, tip)
        self.assertEqual(group.Group, [tip, copy, pattern])

    def test_keep_original_makes_an_independent_body(self):
        doc = _Doc()
        source, copy, group = _symmetry(doc)
        seen = []
        ctx = _ctx(doc, {"target": ["ArmFR"], "factor": 2, "copy": True})
        le.run(ctx, _scale_handler(doc, seen))
        self.assertEqual(seen[0]["target"], ["ArmFR"])
        self.assertIs(copy.Source, source)
        self.assertEqual(group.Group, [source, copy])
        self.assertEqual(ctx.warnings, [])


if __name__ == "__main__":
    unittest.main()
