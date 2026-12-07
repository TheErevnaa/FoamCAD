# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4198 (PLAN-027 audit-8 W1d), lead ruling Q-A3 (a): a Linear or Circular Pattern of a whole PartDesign Body
stays a whole-shape pattern, and the status line says so and how to pattern only one feature. A feature picked
(the Hole) and Mirror of a whole body get no such line.
"""
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from foamcad.cad import features  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Doc:
    def addObject(self, type_id, name):
        return SimpleNamespace(TypeId=type_id, Name=name, TransformMode="Features", Originals=[])


def _run(type_id, original=None):
    ctx = SimpleNamespace(warnings=[], command=SimpleNamespace(params={}))
    body = SimpleNamespace(Label="Body", Shape=SimpleNamespace(Solids=[1], Volume=100.0), Tip=None,
                           addObject=lambda obj: None)
    with mock.patch.object(features, "_doc", lambda ctx: _Doc()):
        obj, _ = features._transform_feature(ctx, body, original, type_id, "X")
    return obj, ctx.warnings


class WholeBodyPatternNote(unittest.TestCase):
    def test_whole_body_pattern_says_so(self):
        for type_id in ("PartDesign::LinearPattern", "PartDesign::PolarPattern"):
            obj, warnings = _run(type_id)
            self.assertEqual(obj.TransformMode, "Whole shape")
            self.assertEqual(warnings, [features.whole_body_note("Body")])
            self.assertIn("whole body Body", warnings[0])
            self.assertIn("pick that feature in the tree or its faces", warnings[0])

    def test_feature_pattern_and_mirror_have_no_note(self):
        self.assertEqual(_run("PartDesign::LinearPattern", original=SimpleNamespace(Name="Hole"))[1], [])
        self.assertEqual(_run("PartDesign::Mirrored")[1], [])


if __name__ == "__main__":
    unittest.main()
