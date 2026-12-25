# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, AS: Mirror / Pattern of an assembly component (plain CPython; fails on e6aba94bbe).

BUG-3883: Mirror of a component ignored its placement (a Part::Mirroring of an App::Link reads the part in its own
coordinates). BUG-3882: the result landed at the top level outside the assembly. Both now make mirrored /
patterned occurrences in the component's assembly through CAD.ASSEMBLY.PATTERN.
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

from foamcad.cad import assembly_operations, assembly_tools, features  # noqa: E402


class OccurrencePattern(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.assembly = types.SimpleNamespace(Name="A1_Assembly")
        for module, name, value in (
                (assembly_tools, "pattern", lambda ctx: self.calls.append(dict(ctx.command.params))),
                (assembly_operations, "_parent_assembly",
                 lambda ctx, obj: self.assembly if obj.Name == "HousingLink" else None)):
            original = getattr(module, name)
            setattr(module, name, value)
            self.addCleanup(setattr, module, name, original)
        command = types.SimpleNamespace(command_id="CAD.MIRROR", params={"base": "HousingLink"})
        self.ctx = types.SimpleNamespace(command=command)

    def _replace(self):
        import dataclasses  # noqa: PLC0415

        original = dataclasses.replace
        dataclasses.replace = lambda command, params: types.SimpleNamespace(command_id=command.command_id,
                                                                            params=params)
        self.addCleanup(setattr, dataclasses, "replace", original)

    def test_a_component_mirrors_in_its_assembly(self):
        self._replace()
        link = types.SimpleNamespace(Name="HousingLink", TypeId="App::Link")
        self.assertTrue(features._occurrence_pattern(self.ctx, link, "mirror", plane="Cover.Face2"))
        self.assertEqual(self.calls, [{"assembly": "A1_Assembly", "target": "HousingLink", "kind": "mirror",
                                       "plane": "Cover.Face2"}])
        self.assertEqual(self.ctx.command.params, {"base": "HousingLink"})  # the command is given back

    def test_a_named_mirror_plane_goes_through_the_point_in_the_assemblys_frame(self):  # BUG-4883
        self._replace()
        local = types.SimpleNamespace(multVec=lambda v: ("point", v),
                                      Rotation=types.SimpleNamespace(multVec=lambda v: ("normal", v)))
        for module, name, value in (
                (assembly_operations, "_world_placement",
                 lambda ctx, obj: types.SimpleNamespace(inverse=lambda: local)),
                (features, "_foamcad", lambda: types.SimpleNamespace(Vector=lambda *v: v))):
            original = getattr(module, name)
            setattr(module, name, value)
            self.addCleanup(setattr, module, name, original)
        link = types.SimpleNamespace(Name="HousingLink", TypeId="App::Link")
        for pivot, point in ((None, (0.0, 0.0, 0.0)),
                             ([features.Quantity(v, "mm") for v in (5, 6, 7)], (5.0, 6.0, 7.0))):
            self.assertTrue(features._occurrence_pattern(self.ctx, link, "mirror", plane="YZ", pivot=pivot))
            self.assertEqual(self.calls[-1]["plane"], (("point", point), ("normal", (1, 0, 0))))

    def test_a_body_or_a_loose_link_is_not_an_occurrence(self):
        body = types.SimpleNamespace(Name="Housing", TypeId="PartDesign::Body")
        loose = types.SimpleNamespace(Name="Loose", TypeId="App::Link")
        self.assertFalse(features._occurrence_pattern(self.ctx, body, "mirror", plane="YZ"))
        self.assertFalse(features._occurrence_pattern(self.ctx, loose, "mirror", plane="YZ"))
        self.assertEqual(self.calls, [])

    def test_a_component_patterns_about_an_axis_of_its_assembly(self):  # D16, BUG-3883
        self._replace()
        moved = types.SimpleNamespace(Rotation=types.SimpleNamespace(multVec=lambda v: ("turned", v)),
                                      multVec=lambda v: ("placed", v))
        world = types.SimpleNamespace(inverse=lambda: moved)
        vector = types.SimpleNamespace(x=0.0, y=0.0, z=1.0)
        for module, name, value in (
                (assembly_operations, "_world_placement", lambda ctx, obj: world),
                (features, "_axis_vector", lambda axis: vector)):
            original = getattr(module, name)
            setattr(module, name, value)
            self.addCleanup(setattr, module, name, original)
        moved.Rotation.multVec = lambda v: vector
        moved.multVec = lambda v: [c + 1.0 for c in v]
        link = types.SimpleNamespace(Name="HousingLink", TypeId="App::Link")
        self.assertTrue(features._occurrence_pattern(self.ctx, link, "circular", count=4, angle=360.0, axis="Z",
                                                     centre=(0.0, 5.0, 0.0)))
        call = self.calls[0]
        self.assertEqual((call["kind"], call["count"], call["axis"]), ("circular", 4, [0.0, 0.0, 1.0]))
        self.assertEqual([q.value for q in call["center"]], [1.0, 6.0, 1.0])

    def test_a_face_pattern_option_is_refused_by_name_on_a_component(self):
        link = types.SimpleNamespace(Name="HousingLink", TypeId="App::Link", Label="Housing")
        self.ctx.command = types.SimpleNamespace(command_id="CAD.PATTERN.CIRCULAR",
                                                 params={"base": "HousingLink", "faces": [1, 2]})
        with self.assertRaisesRegex(Exception, "Housing is an assembly component.*faces does not apply"):
            features._occurrence_pattern(self.ctx, link, "circular", count=4, angle=360.0, axis="Z", centre=(0, 0, 0))

    def test_mirror_and_linear_pattern_ask_first(self):
        text = (_MODULE / "foamcad" / "cad" / "features.py").read_text(encoding="utf-8")
        mirror = text[text.index("def mirror("):text.index("def _occurrence_pattern(")]
        self.assertLess(mirror.index("_occurrence_pattern(ctx, base, \"mirror\""), mirror.index("_body_member("))
        linear = text[text.index("def pattern_linear("):text.index("def pattern_circular(")]
        self.assertLess(linear.index("_occurrence_pattern(ctx, base, \"linear\""), linear.index("_body_member("))
        circular = text[text.index("def pattern_circular("):]
        self.assertLess(circular.index("_occurrence_pattern(ctx, base, \"circular\""), circular.index("_ext_pattern("))


if __name__ == "__main__":
    unittest.main()
