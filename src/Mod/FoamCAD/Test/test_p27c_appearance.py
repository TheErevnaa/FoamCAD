# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, AP: a result keeps the colour of the body it is made from (plain CPython; fails on e6aba94bbe).

BUG-3550 / BUG-3575 / BUG-3770: a colour set with CAD.APPEARANCE.SET was lost through Pull, Fillet, Scale and
Mirror: each makes a new object, the colour stayed on the hidden operand and the result showed default grey.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.cad import assembly_operations as ops  # noqa: E402


class _Obj:
    def __init__(self, name, **attrs):
        self.Name, self.TypeId, self.ViewObject = name, "Part::Feature", None
        self.__dict__.update(attrs)

    def addProperty(self, _type, name, *_args):
        setattr(self, name, None)


def _coloured(name, rgb=(0.17, 0.18, 0.19), transparency=20):
    body = _Obj(name)
    setattr(body, ops.COLOR_PROPERTY, rgb)
    setattr(body, ops.TRANSPARENCY_PROPERTY, transparency)
    return body


class CarryAppearance(unittest.TestCase):
    def test_a_direct_edit_keeps_the_colour(self):
        camera = _coloured("Camera")
        pull = _Obj("Pull007", Base=camera)
        self.assertTrue(ops.carry_appearance(pull))
        self.assertEqual(getattr(pull, ops.COLOR_PROPERTY), (0.17, 0.18, 0.19))
        self.assertEqual(getattr(pull, ops.TRANSPARENCY_PROPERTY), 20)
        fillet = _Obj("Fillet", Base=pull)  # through a chain of edits
        self.assertTrue(ops.carry_appearance(fillet))
        self.assertEqual(getattr(fillet, ops.COLOR_PROPERTY), (0.17, 0.18, 0.19))

    def test_a_mirror_keeps_its_source_colour(self):
        source = _coloured("PropFL", (0.08, 0.08, 0.09), 0)
        mirror = _Obj("PropFR", Base=object(), Source=source)  # Part::Mirroring: Base is the plane's point
        self.assertTrue(ops.carry_appearance(mirror))
        self.assertEqual(getattr(mirror, ops.COLOR_PROPERTY), (0.08, 0.08, 0.09))

    def test_nothing_to_carry(self):
        self.assertFalse(ops.carry_appearance(_Obj("Pull", Base=_Obj("Plain"))))
        own = _coloured("Own", (1.0, 0.0, 0.0))
        own.Base = _coloured("Other")
        self.assertFalse(ops.carry_appearance(own))
        self.assertEqual(getattr(own, ops.COLOR_PROPERTY), (1.0, 0.0, 0.0))
        self.assertFalse(ops.carry_appearance(_Obj("Box")))

    def test_record_carries_it(self):
        text = (_MODULE / "foamcad" / "cad" / "handlers.py").read_text(encoding="utf-8")
        start = text.index("def _record(")
        self.assertIn("carry_appearance(obj)", text[start:text.index("\ndef ", start + 10)])


if __name__ == "__main__":
    unittest.main()
