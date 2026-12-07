# SPDX-License-Identifier: LGPL-2.1-or-later
"""ISSUE-31: CAD.LOFT takes `max_degree` (Part::Loft MaxDegree).

The airliner benchmark could not raise the loft degree above Part::Loft's
default of 5. Checked without FoamCAD: the parameter contract, the handler
writing MaxDegree (and refusing what the constraint would clamp), CAD.FEATURE.SET
on an integer-constraint property, and the Feature Browser dispatch.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from foamcad.cad import features, loft_ext  # noqa: E402
    from foamcad.cad.handlers import GeometryError  # noqa: E402
    from foamcad.cad.browser import Parameter  # noqa: E402
    from foamcad.facade import params  # noqa: E402
    from Gui.panel import edit_feature_parameter  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Loft:
    TypeId = "Part::Loft"

    def __init__(self):
        self.MaxDegree = 5
        self.Shape = SimpleNamespace(Solids=[object()])


class _Doc:
    def __init__(self):
        self.created = []

    def addObject(self, type_id, name):
        obj = _Loft()
        obj.Name = name
        self.created.append(obj)
        return obj


def _run_loft(**extra):
    doc = _Doc()
    ctx = SimpleNamespace(command=SimpleNamespace(params={"sections": ["A", "B"], **extra}))
    with mock.patch.object(features, "_doc", return_value=doc), \
         mock.patch.object(features, "_object", side_effect=lambda _c, n: n), \
         mock.patch.object(features, "_recompute"), \
         mock.patch.object(features, "_record"), \
         mock.patch.object(features, "_hide_consumed"),          mock.patch.object(loft_ext, "part_loft_sections", side_effect=lambda _c, _obj, sections: sections):
        features.loft(ctx)
    return doc.created[0]


class LoftMaxDegreeTests(unittest.TestCase):
    def test_declared_so_the_facade_and_mcp_accept_it(self):
        self.assertIn("max_degree", params.DECLARED["CAD.LOFT"])
        params.check("CAD.LOFT", {"sections": ["A", "B"], "max_degree": 8})

    def test_handler_sets_max_degree_and_keeps_the_default_otherwise(self):
        self.assertEqual(_run_loft().MaxDegree, 5)
        loft = _run_loft(max_degree=9, ruled=False, closed=True)
        self.assertEqual(loft.MaxDegree, 9)
        self.assertTrue(loft.Closed)
        self.assertEqual(_run_loft(max_degree=25).MaxDegree, 25)

    def test_handler_refuses_what_part_loft_would_clamp(self):
        for bad in (1, 26, 7.0, True, "8"):
            with self.subTest(bad=bad), self.assertRaisesRegex(GeometryError, "max_degree"):
                _run_loft(max_degree=bad)

    def test_feature_set_edits_an_integer_constraint_and_refuses_a_clamp(self):
        class Target:
            Name = "Loft"
            TypeId = "Part::Loft"
            PropertiesList = ["MaxDegree"]
            ExpressionEngine = []
            InListRecursive = []
            MaxDegree = 5

            def getTypeIdOfProperty(self, _prop):
                return "App::PropertyIntegerConstraint"

            def __setattr__(self, name, value):
                # PropertyIntegerConstraint clamps to {2, 25}.
                object.__setattr__(self, name, max(2, min(25, value)))

        target = Target()

        def run(value):
            ctx = SimpleNamespace(command=SimpleNamespace(
                params={"object": "Loft", "property": "MaxDegree", "value": value}))
            with mock.patch.object(features, "_object", return_value=target), \
                 mock.patch.object(features, "_recompute"), \
                 mock.patch.object(features, "_record"):
                features.feature_set(ctx)

        run(11)
        self.assertEqual(target.MaxDegree, 11)
        with self.assertRaisesRegex(GeometryError, "clamp"):
            run(40)
        with self.assertRaisesRegex(GeometryError, "integer"):
            run(True)

    def test_feature_browser_dispatches_an_integer(self):
        calls = []
        edit_feature_parameter("Loft", Parameter("MaxDegree", 5, "App::PropertyIntegerConstraint"),
                               8.0, lambda *args, **kwargs: calls.append(kwargs))
        self.assertEqual(calls, [{"object": "Loft", "property": "MaxDegree", "value": 8}])


if __name__ == "__main__":
    unittest.main()
