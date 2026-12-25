# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 guard G5 (BUG-4779, BUG-4812): every instant operation has a size limit or a stated reason to need none.

`Resources/instant-ops.json` is measured on small fixtures, so an operation on it that works on shapes ran on the
window's thread whatever the model size. Plain CPython with fakes; the times behind the limits are in
`INSTANT_RULES`' comment.
"""
from __future__ import annotations

import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from foamcad.sched import scheduler as S  # noqa: E402
from test_sched_preview import _Executor, _Journal, _command  # noqa: E402


class _Object:
    def __init__(self, name, faces=None, uses=(), used_by=()):
        self.Name, self.OutListRecursive, self.InListRecursive = name, list(uses), list(used_by)
        if faces is not None:
            self.Shape = types.SimpleNamespace(countSubElements=lambda kind: faces)


class _Document:
    Name = "D"

    def __init__(self, *objects):
        self.Objects = list(objects)

    def getObject(self, name):
        return next((obj for obj in self.Objects if obj.Name == name), None)


def _route(document, operation, **params):
    facade = types.SimpleNamespace(journal=_Journal(), head="r1", document=document, scheduler=None)
    return S.Scheduler(facade, _Executor()).classify(_command(operation, **params))


class InstantRulesTests(unittest.TestCase):
    def test_every_instant_operation_has_a_rule(self):
        self.assertTrue(S.instant_ops())
        self.assertEqual(sorted(S.instant_ops() - set(S.INSTANT_RULES)), [],
                         "instant operations without a size limit or a reason in scheduler.INSTANT_RULES")
        self.assertEqual(sorted(set(S.INSTANT_RULES) - S.instant_ops()), [], "rules of operations that are not instant")

    def test_a_rule_is_a_reason_or_a_scope_with_a_limit(self):
        for operation, rule in S.INSTANT_RULES.items():
            if isinstance(rule, str):
                self.assertGreater(len(rule), 10, operation)
            else:
                scope, limit = rule
                self.assertIn(scope, ("named", "dependents", "members", "model"), operation)
                self.assertGreater(limit, 0, operation)

    def test_a_sketch_edit_counts_what_is_built_on_the_sketch(self):
        for faces, route in ((40, "instant"), (400, "routed")):
            pad = _Object("Pad", faces)
            document = _Document(_Object("Sketch", 0, used_by=[pad]), pad, _Object("Other", 5000))
            self.assertEqual(_route(document, "CAD.SKETCH.CONSTRAINT.SET", sketch="Sketch", constraint=0, value=5), route)

    def test_a_curve_through_points_stays_instant(self):
        self.assertEqual(_route(_Document(_Object("Big", 5000)), "CAD.CURVE.CREATE", points=[[0, 0, 0], [1, 0, 0]]),
                         "instant")

    def test_reports_on_large_shapes_are_routed(self):
        document = _Document(_Object("A", 6), _Object("B", 6), _Object("Big", 2000))
        self.assertEqual(_route(document, "CAD.CLEARANCE", targets=["A", "B"]), "instant")
        self.assertEqual(_route(document, "CAD.CLEARANCE", targets=["A", "Big"]), "routed")
        self.assertEqual(_route(document, "CAD.SURFACE.TOLERANCE", target="Big"), "routed")

    def test_assembly_mass_counts_its_members(self):
        for faces, route in ((6, "instant"), (2000, "routed")):
            assembly = _Object("Asm", uses=[_Object("Part", faces)])
            self.assertEqual(_route(_Document(assembly), "CAD.ASSEMBLY.MASS", assembly="Asm"), route)

    def test_an_enclosure_that_subtracts_its_obstacles_is_routed(self):
        document = _Document(_Object("A", 6))
        self.assertEqual(_route(document, "CFD.ENCLOSURE.SPHERE", around=["A"]), "instant")
        self.assertEqual(_route(document, "CFD.ENCLOSURE.SPHERE", around=["A"], subtract_obstacles=True), "routed")

    def test_what_cannot_be_sized_is_routed(self):
        self.assertEqual(_route(_Document(_Object("A", 6)), "CAD.CLEARANCE", targets=["Gone", "Lost"]), "routed")


if __name__ == "__main__":
    unittest.main()
