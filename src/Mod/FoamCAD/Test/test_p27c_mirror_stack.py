# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, MP (ADR-DM-001 point 4): no direct tool fails on a mirror because of its `Base` (plain CPython).

BUG-3548 / BUG-3554 / BUG-3541: Part::Mirroring's `Base` is the mirror plane's point (a Base.Vector), not the
feature below. Every Pull on a mirrored body walked into it from `stack_of` (the edit's stack depth) and failed
with "'Base.Vector' object has no attribute 'Name'", reported as INVALID_GEOMETRY. Fails on e6aba94bbe.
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

from foamcad.direct import stack  # noqa: E402


class _Vector:
    """What Part::Mirroring holds in `Base`: a point, no Name."""

    x = y = z = 0.0


def _obj(name, base=None, type_id="Part::FeaturePython"):
    return types.SimpleNamespace(Name=name, TypeId=type_id, Base=base, PropertiesList=[])


class MirrorBase(unittest.TestCase):
    def test_a_pull_on_a_mirror_has_a_stack(self):
        source = _obj("ArmFL", type_id="Part::Box")
        mirror = _obj("ArmFR", base=_Vector(), type_id="Part::Mirroring")
        mirror.Source = source
        pull = _obj("Pull", base=mirror)
        self.assertEqual([o.Name for o in stack.stack_of(pull)], ["Pull", "ArmFR"])

    def test_base_object_takes_only_document_objects(self):
        box = _obj("Box", type_id="Part::Box")
        self.assertIs(stack.base_object(_obj("Pull", base=box)), box)
        self.assertIsNone(stack.base_object(_obj("Mirror", base=_Vector())))
        self.assertIsNone(stack.base_object(types.SimpleNamespace(Name="NoBase")))

    def test_every_walk_uses_it(self):
        text = (_MODULE / "foamcad" / "direct" / "stack.py").read_text(encoding="utf-8")
        self.assertNotIn('current = getattr(current, "Base", None)', text)


if __name__ == "__main__":
    unittest.main()
