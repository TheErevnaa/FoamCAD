# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C: one resolver for edits on linked bodies (plain CPython; fails on e6aba94bbe).

- ADR-DM-001 step b (BUG-3625, BUG-3541/3554): a Pull on a mirrored copy edited nothing or failed; an edit on any
  member of a Symmetry / Pattern group is now made on the source, and every copy follows it.
- Item 2 (BUG-3686 / BUG-3687 / BUG-3882): a direct tool on a component (an App::Link) failed or made a body
  outside the assembly; it now edits the component's source part, every instance updates, and the status says
  "Edited part <name> (N instances)".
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
from foamcad.cad import relation_group as rg  # noqa: E402
from foamcad.facade.envelope import EntityRef  # noqa: E402


class _V:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _Face:
    def __init__(self, centre, area):
        self.CenterOfMass, self.Area = _V(*centre), area


class _Shape:
    def __init__(self, faces):
        self.Faces, self.Edges = [_Face(c, a) for c, a in faces], []


# A 10 x 20 x 30 box at the origin: (centre, area) of its six faces.
_BOX = [((0, 10, 15), 600), ((10, 10, 15), 600), ((5, 0, 15), 300), ((5, 20, 15), 300), ((5, 10, 0), 200),
        ((5, 10, 30), 200)]


class _Doc:
    def __init__(self):
        self.Objects = []

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def add(self, obj):
        self.Objects.append(obj)
        return obj


class _Obj:
    Shape, InListRecursive = None, ()

    def __init__(self, doc, name, type_id="Part::Feature", **attrs):
        self.doc, self.Name, self.Label, self.TypeId, self.Visibility = doc, name, name, type_id, True
        self.__dict__.update(attrs)
        doc.add(self)

    @property
    def InList(self):
        return [o for o in self.doc.Objects if self in list(getattr(o, "Group", ()) or ())
                or getattr(o, "Source", None) is self or getattr(o, "Base", None) is self]

    def isDerivedFrom(self, type_id):
        return self.TypeId == type_id


def _symmetry(doc):
    source = _Obj(doc, "ArmFL", "Part::Box", Shape=_Shape(_BOX))
    # mirrored in the YZ plane through x = 0: every x becomes -x
    copy = _Obj(doc, "ArmFR", "Part::Mirroring", Source=source, Base=_V(0, 0, 0), Normal=_V(1, 0, 0),
                Shape=_Shape([((-c[0], c[1], c[2]), a) for c, a in reversed(_BOX)]))
    group = _Obj(doc, "Symmetry", rg.GROUP_TYPE, Group=[source, copy])
    setattr(group, rg.RELATION_PROPERTY, "mirror")
    return source, copy, group


class PureGeometry(unittest.TestCase):
    def test_mirror_point(self):
        self.assertEqual(le.mirror_point((3, 4, 5), (0, 0, 0), (1, 0, 0)), (-3, 4, 5))
        self.assertEqual(le.mirror_point((3, 4, 5), (10, 0, 0), (2, 0, 0)), (17, 4, 5))

    def test_match_elements(self):
        shift = [lambda p: p, lambda p: (p[0] + 50, p[1], p[2])]
        picked = [((55, 10, 30), 200), ((10, 10, 15), 600), ((99, 0, 0), 1)]
        self.assertEqual(le.match_elements(picked, _BOX, shift), [6, 2, None])

    def test_which_ops_are_edits(self):
        for op in ("DIRECT.PULL.PLANAR", "DIRECT.MOVE.FACE", "DIRECT.PULL.EDGE_ROUND", "CAD.FILLET"):
            self.assertTrue(le.is_edit(op), op)
        for op in ("DIRECT.MOVE.BODY", "CAD.MIRROR", "CAD.PATTERN.LINEAR", "CAD.ASSEMBLY.PATTERN"):
            self.assertFalse(le.is_edit(op), op)

    def test_split_body_is_not_redirected_to_the_source(self):
        # BUG-4180: Split Body on a pattern group copy split only the hidden source; it splits the copy itself
        self.assertFalse(le.is_edit("DIRECT.SPLIT.BODY"))
        self.assertTrue(le.is_edit("DIRECT.SPLIT.FACE"))


class ResolveGroupCopy(unittest.TestCase):
    def test_a_pull_on_the_copy_is_made_on_the_source(self):
        doc = _Doc()
        source, copy, _group = _symmetry(doc)
        # the copy's faces are the source's mirrored, in reverse order
        self.assertEqual(copy.Shape.Faces[5].CenterOfMass.x, 0)
        found = le.resolve(doc, "DIRECT.PULL.PLANAR", {"base": "ArmFR", "faces": [1], "distance": "5 mm"})
        self.assertEqual(found.kind, "mirror")
        self.assertIs(found.source, source)
        self.assertEqual(found.params, {"base": "ArmFL", "faces": [6], "distance": "5 mm"})
        found = le.resolve(doc, "DIRECT.PULL.PLANAR", {"base": "ArmFR", "seed": 5})
        self.assertEqual(found.params["seed"], 2)

    def test_a_source_a_plain_body_or_a_copy_moved_out_are_not_redirected(self):
        doc = _Doc()
        source, copy, group = _symmetry(doc)
        self.assertIsNone(le.resolve(doc, "DIRECT.PULL.PLANAR", {"base": "ArmFL", "faces": [1]}))
        self.assertIsNone(le.resolve(doc, "DIRECT.MOVE.BODY", {"base": "ArmFR"}))
        group.Group = [source]  # dragged out of the Symmetry group: independent
        self.assertIsNone(le.resolve(doc, "DIRECT.PULL.PLANAR", {"base": "ArmFR", "faces": [1]}))

    def test_faces_of_ops_the_recorder_table_leaves_out_are_mapped_too(self):
        doc = _Doc()
        _symmetry(doc)
        for op in ("DIRECT.SHELL", "DIRECT.OFFSET.FACE"):
            found = le.resolve(doc, op, {"base": "ArmFR", "faces": [1], "thickness": "2 mm"})
            self.assertEqual(found.params["faces"], [6], op)

    def test_a_face_not_on_the_source_is_refused_with_the_reason(self):
        doc = _Doc()
        _symmetry(doc)
        doc.getObject("ArmFR").Shape.Faces[0].Area = 999
        with self.assertRaisesRegex(ValueError, "no match for the picked faces"):
            le.resolve(doc, "DIRECT.PULL.PLANAR", {"base": "ArmFR", "faces": [1]})


class BodyFrame(unittest.TestCase):
    """BUG-3680 / BUG-3919: a face edit picked on a Body's tip feature is made on the Body, in its placement."""

    def _body(self, doc):
        body = _Obj(doc, "Body", "PartDesign::Body")
        pad = _Obj(doc, "Pad", "PartDesign::Pad")
        first = _Obj(doc, "Pocket", "PartDesign::Pocket")
        body.Tip = pad
        pad.getParentGeoFeatureGroup = first.getParentGeoFeatureGroup = lambda: body
        return body, pad, first

    def test_the_tip_feature_resolves_to_its_body(self):
        doc = _Doc()
        body, _pad, _first = self._body(doc)
        for op in ("DIRECT.MOVE.FACE", "DIRECT.OFFSET.FACE", "DIRECT.PULL.PLANAR"):
            found = le.resolve(doc, op, {"base": "Pad", "faces": [3], "distance": "3 mm"})
            self.assertEqual((found.kind, found.params["base"], found.params["faces"]), ("body", "Body", [3]), op)
        self.assertIs(found.source, body)

    def test_other_features_and_in_body_pulls_keep_their_path(self):
        doc = _Doc()
        self._body(doc)
        self.assertIsNone(le.resolve(doc, "DIRECT.MOVE.FACE", {"base": "Pocket", "faces": [1]}))
        self.assertIsNone(le.resolve(doc, "DIRECT.PULL.PLANAR",
                                     {"base": "Pad", "faces": [1], "result_policy": "join"}))
        self.assertIsNone(le.resolve(doc, "CAD.FILLET", {"base": "Pad", "edges": [1]}))
        self.assertIsNone(le.resolve(doc, "DIRECT.SPLIT.BODY", {"base": "Pad"}))


class Repoint(unittest.TestCase):
    def test_every_copy_follows_the_new_tip(self):
        doc = _Doc()
        source, copy, group = _symmetry(doc)
        pattern = _Obj(doc, "Pattern", "Part::FeaturePython", Base=source)
        group.Group = group.Group + [pattern]
        tip = _Obj(doc, "Pull", "Part::FeaturePython", Base=source)
        copies, links = le.repoint(source, tip, doc)
        self.assertEqual(group.Group, [tip, copy, pattern])
        self.assertIs(copy.Source, tip)
        self.assertIs(pattern.Base, tip)
        self.assertEqual(copies, [copy, pattern])
        self.assertEqual(links, [])

    def test_component_links_follow_the_new_tip(self):
        doc = _Doc()
        part = _Obj(doc, "Bracket", "Part::Feature")
        a = _Obj(doc, "BracketLink", "App::Link", LinkedObject=part)
        b = _Obj(doc, "BracketLink001", "App::Link", LinkedObject=part)
        tip = _Obj(doc, "Pull", "Part::FeaturePython", Base=part)
        copies, links = le.repoint(part, tip, doc)
        self.assertEqual((copies, links), ([], [a, b]))
        self.assertIs(a.LinkedObject, tip)


class RunOnTheFacadePath(unittest.TestCase):
    def _ctx(self, doc, params, command_id="DIRECT.PULL.PLANAR"):
        command = types.SimpleNamespace(command_id=command_id, params=params)
        ctx = types.SimpleNamespace(document=doc, command=command, created=[], modified=[], warnings=[])
        return ctx

    def _patch_dataclass_replace(self):
        original = le.replace
        le.replace = lambda command, params: types.SimpleNamespace(command_id=command.command_id, params=params)
        self.addCleanup(setattr, le, "replace", original)

    def _patch_recompute(self):
        from foamcad.cad import handlers  # noqa: PLC0415

        original = handlers._recompute
        handlers._recompute = lambda ctx, obj, unchanged=None: None
        self.addCleanup(setattr, handlers, "_recompute", original)

    def test_a_pull_on_a_copy_edits_the_group(self):
        self._patch_dataclass_replace()
        self._patch_recompute()
        doc = _Doc()
        source, copy, group = _symmetry(doc)
        seen = {}

        def handler(ctx):
            seen.update(ctx.command.params)
            base = doc.getObject(ctx.command.params["base"])
            tip = _Obj(doc, "Pull", "Part::FeaturePython", Base=base)
            base.Visibility = False
            ctx.created.append(EntityRef("object", tip.Name))

        ctx = self._ctx(doc, {"base": "ArmFR", "faces": [1], "distance": "5 mm"})
        le.run(ctx, handler)
        tip = doc.getObject("Pull")
        self.assertEqual(seen["base"], "ArmFL")
        self.assertEqual(seen["faces"], [6])
        self.assertIs(copy.Source, tip)
        self.assertEqual(group.Group, [tip, copy])
        self.assertTrue(tip.Visibility)
        self.assertFalse(source.Visibility)
        self.assertIn("Applied to the 2 linked members of Symmetry", ctx.warnings)
        self.assertIn(EntityRef("object", "ArmFR"), ctx.modified)

    def test_a_shell_on_a_copy_after_a_pull_moves_the_group_to_the_shell(self):
        """BUG-3549 (R507): Part::Thickness links its body in `Faces`, not `Base`, so no tip was found: the source
        was shelled and the copy kept showing the solid Pull."""
        self._patch_dataclass_replace()
        self._patch_recompute()
        doc = _Doc()
        source, copy, group = _symmetry(doc)
        pull = _Obj(doc, "Pull", "Part::FeaturePython", Base=source, Shape=source.Shape)
        le.repoint(source, pull, doc)
        self.assertEqual(group.Group, [pull, copy])

        def handler(ctx):
            base = doc.getObject(ctx.command.params["base"])
            shape = types.SimpleNamespace(Faces=[], Edges=[], Solids=[object()])
            shell = _Obj(doc, "Shell", "Part::Thickness", Faces=(base, ["Face6"]), Shape=shape,
                         OutListRecursive=[base, source])
            ctx.created.append(EntityRef("object", shell.Name))

        ctx = self._ctx(doc, {"base": "ArmFR", "faces": [1], "thickness": "2 mm"}, "DIRECT.SHELL")
        le.run(ctx, handler)
        shell = doc.getObject("Shell")
        self.assertIs(shell.Faces[0], pull)
        self.assertIs(copy.Source, shell)
        self.assertEqual(group.Group, [shell, copy])
        self.assertFalse(pull.Visibility)
        self.assertIn("Applied to the 2 linked members of Symmetry", ctx.warnings)

    def test_a_component_edit_names_the_part_and_its_instances(self):
        self._patch_dataclass_replace()
        self._patch_recompute()
        doc = _Doc()
        part = _Obj(doc, "Bracket", "Part::Feature", Visibility=False, Shape=_Shape(_BOX))
        part.Visibility = False
        part.Document = doc
        links = [_Obj(doc, f"BracketLink{i}", "App::Link", LinkedObject=part) for i in range(3)]
        for link in links:
            link.getLinkedObject = lambda _recursive=True, p=part: p

        def handler(ctx):
            base = doc.getObject(ctx.command.params["base"])
            tip = _Obj(doc, "Pull", "Part::FeaturePython", Base=base)
            ctx.created.append(EntityRef("object", tip.Name))

        ctx = self._ctx(doc, {"base": "BracketLink1", "faces": [2], "distance": "5 mm"})
        le.run(ctx, handler)
        tip = doc.getObject("Pull")
        self.assertTrue(all(link.LinkedObject is tip for link in links))
        self.assertFalse(tip.Visibility)  # the part stays where it was: hidden, not a new top-level body
        self.assertIn("Edited part Bracket (3 instances)", ctx.warnings)

    def test_a_body_of_a_component_definition_stays_in_it(self):
        """BUG-3882 / BUG-3687: the GUI pick names the body inside the part; the edit stays in the part."""
        self._patch_recompute()
        doc = _Doc()
        part = _Obj(doc, "Housing", "App::Part", Group=[])
        body = _Obj(doc, "Body", "PartDesign::Body", Group=[])
        feature = _Obj(doc, "PolarPattern001", "PartDesign::PolarPattern")
        part.Group, body.Group = [body], [feature]
        for obj, owner in ((body, part), (feature, body), (part, None)):
            obj.getParentGeoFeatureGroup = lambda o=owner: o
        links = [_Obj(doc, f"HousingLink{i}", "App::Link", LinkedObject=part) for i in range(2)]
        for link in links:
            link.getLinkedObject = lambda _recursive=True: part

        def handler(ctx):
            tip = _Obj(doc, "Pull", "Part::FeaturePython", Base=feature)
            tip.getParentGeoFeatureGroup = lambda: part if tip in part.Group else None
            feature.Visibility = False
            ctx.created.append(EntityRef("object", tip.Name))

        ctx = self._ctx(doc, {"base": "PolarPattern001", "faces": [1], "distance": "5 mm"})
        le.run(ctx, handler)
        tip = doc.getObject("Pull")
        self.assertIn(tip, part.Group)
        self.assertTrue(tip.Visibility)
        self.assertFalse(body.Visibility)
        self.assertIn("Edited part Housing (2 instances)", ctx.warnings)

    def test_a_component_of_another_document_says_where_the_part_is(self):
        doc, other = _Doc(), _Doc()
        other.Name = "M6_bracket"
        part = _Obj(other, "Hole001", "Part::Feature")
        part.Document = other
        link = _Obj(doc, "M6Link", "App::Link", LinkedObject=part)
        link.getLinkedObject = lambda _recursive=True: part
        with self.assertRaisesRegex(ValueError, "nothing was changed.*Open Part"):
            le.resolve(doc, "DIRECT.PULL.PLANAR", {"base": "M6Link", "faces": [1]})

    def test_the_facade_runs_every_handler_through_it(self):
        text = (_MODULE / "foamcad" / "facade" / "dispatch.py").read_text(encoding="utf-8")
        self.assertIn("linked_edit.run(ctx, self._handlers[command.command_id])", text)
        self.assertNotIn("                self._handlers[command.command_id](ctx)\n", text)
        self.assertIn("foamcad/cad/linked_edit.py", (_MODULE / "CMakeLists.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
