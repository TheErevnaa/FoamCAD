# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, BUG-3673: Circular Pattern of a hole wall made a separate overlapping body (plain CPython).

A face picked on a Body can name its tip feature. The lookup of the feature that cut the picked faces (BUG-1800) ran
for the Body's own name only, so a tip name fell to the live ShapePattern: a second body over the first. Headless on
w3-M7/c2.foamcad: base=Fillet002 (the tip), faces=[15] made CircularPattern 61109.04 beside Body 61357.93; now it
makes a PolarPattern of Hole in the Body, 61109.04. Fails on e6aba94bbe.
"""

from __future__ import annotations

import dataclasses
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_MODULE = Path(__file__).resolve().parents[1]
if str(_MODULE) not in sys.path:
    sys.path.insert(0, str(_MODULE))

from foamcad.cad import features  # noqa: E402


@dataclasses.dataclass
class _Command:
    params: dict


@dataclasses.dataclass
class _Ctx:
    command: _Command
    warnings: list


class _Face:
    def distToShape(self, _tool):
        return (0.0,)


class TipNamesTheBody(unittest.TestCase):
    def _run(self, base):
        tool = types.SimpleNamespace(isNull=lambda: False)
        hole = types.SimpleNamespace(Name="Hole", TypeId="PartDesign::Hole", AddSubShape=tool)
        shape = types.SimpleNamespace(Faces=[_Face()], Solids=[object()])
        body = types.SimpleNamespace(Name="Body", TypeId="PartDesign::Body", Shape=shape, Group=[hole])
        for name in ("Fillet", "Chamfer"):
            feature = types.SimpleNamespace(Name=name, TypeId="PartDesign::" + name, Shape=shape)
            feature.getParentGeoFeatureGroup = lambda: body
            setattr(body, name, feature)
        body.Tip = body.Fillet
        objects = {"Body": body, "Fillet": body.Fillet, "Chamfer": body.Chamfer}
        ctx = _Ctx(_Command({"base": base, "faces": [1], "count": 4}), [])
        with patch.object(features, "_object", lambda _ctx, name: objects[name]), \
                patch.object(features, "_body_member", lambda _ctx, o: (body, None if o is body else o)), \
                patch.object(features, "_in_world", lambda _body, s: s), \
                patch.object(features, "_face_inside", lambda *_a: True), \
                patch.object(features, "_is_subtractive", lambda f: f is hole):
            return features._hole_feature_for_faces(ctx, "circular")

    def test_the_tip_resolves_like_its_body(self):
        for base in ("Body", "Fillet"):
            self.assertEqual(self._run(base).command.params, {"base": "Hole", "count": 4}, base)

    def test_an_earlier_feature_does_not(self):
        self.assertIsNone(self._run("Chamfer"))


if __name__ == "__main__":
    unittest.main()
