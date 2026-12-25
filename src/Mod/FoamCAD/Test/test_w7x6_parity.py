# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X6: the MCP default of an operation is what its GUI tool does.

BUG-3409 isolate=false alone is Exit Isolation; BUG-3440 a World datum plane takes an offset; BUG-3441 a hole depth
without an end condition makes a blind hole; BUG-3447 {document, object} naming the bound document keeps the
document; BUG-3345 ellipse and spline geometry carries the Sketcher's internal geometry; BUG-3359..3362 the Draft
array link, path-array count, arc face and label type follow the Draft tools; BUG-3388 a drawing view does not hide
its solid from Make Drawing with nothing selected. Stubbed FoamApp/FoamGui; no FoamCAD process.
"""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp = types.ModuleType("FoamApp")
_foamapp.ActiveDocument = None
_STUBS = ModuleStubs({"FoamApp": _foamapp, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui.commands import datum_create_params, datum_field_visibility  # noqa: E402
    from Gui.drawing_panels import drawable_solids  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

from foamcad.cad import draft_2d  # noqa: E402
from foamcad.cad.hole import default_end_condition  # noqa: E402
from foamcad.cad.sketch_operations import INTERNAL_GEOMETRY_KINDS  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.facade.dispatch import Facade, isolate_hidden, still_isolated  # noqa: E402
from foamcad.facade.param_spec import SPEC as PARAM_SPECS  # noqa: E402
from foamcad.facade.params import resolve_qualified  # noqa: E402


def entry(modified=(), status="COMMITTED", command="CAD.VISIBILITY.SET", **params):
    return types.SimpleNamespace(command_id=command, status=status, params=params, modified=list(modified))


class Doc:
    def __init__(self, **visibility):
        self.objects = {n: types.SimpleNamespace(Name=n, Visibility=v, InList=[]) for n, v in visibility.items()}

    def getObject(self, name):  # noqa: N802 - FoamCAD API
        return self.objects.get(name)


def command(op="CAD.VISIBILITY.SET", **params):
    return Command(command_id=op, actor=Actor.USER, source=Source.GUI, expected_revision="rev", idempotency_key="k",
                   params=params)


class ExitIsolation(unittest.TestCase):
    """BUG-3409: the facade fills isolate=false's objects from the journal, as the Exit Isolation button does."""

    def facade(self, journal, doc):
        return types.SimpleNamespace(_journal=journal, _document=doc)

    def journal(self):
        return [entry(modified=["object:A", "object:B", "object:C"], objects=["A"], isolate=True, visible=True)]

    def test_isolate_false_alone_shows_what_the_isolate_hid(self):
        f = self.facade(self.journal(), Doc(A=True, B=False, C=False))
        out = Facade.exit_isolation(f, command(isolate=False))
        self.assertEqual(out.params["objects"], ["B", "C"])
        self.assertIs(out.params["isolate"], False)

    def test_only_the_ones_still_hidden(self):
        f = self.facade(self.journal(), Doc(A=True, B=True, C=False))
        self.assertEqual(Facade.exit_isolation(f, command(isolate=False)).params["objects"], ["C"])

    def test_nothing_isolated_is_refused_with_the_reason(self):
        f = self.facade([], Doc(A=True))
        with self.assertRaises(ValueError) as caught:
            Facade.exit_isolation(f, command(isolate=False))
        self.assertIn("nothing is isolated", str(caught.exception))

    def test_other_calls_are_unchanged(self):
        f = self.facade(self.journal(), Doc(A=True, B=False, C=False))
        for params in (dict(isolate=False, objects=["B"]), dict(isolate=True, objects=["A"]),
                       dict(isolate=False, visible=False), dict(visible=True, objects=["B"])):
            c = command(**params)
            self.assertIs(Facade.exit_isolation(f, c), c, params)
        other = command("CAD.DISPLAY.SET", isolate=False)
        self.assertIs(Facade.exit_isolation(f, other), other)

    def test_shared_rule_with_the_gui(self):
        self.assertEqual(isolate_hidden(self.journal()), ["B", "C"])
        self.assertEqual(still_isolated(Doc(A=True, B=False, C=True), ["B", "C", "Gone"]), ["B"])

    def test_an_operand_the_isolate_hid_comes_back(self):
        # BUG-5040: it was on the screen before; only what a feature made since the isolate consumed stays hidden
        doc = Doc(A=True, B=False, C=False)
        for name, consumer in (("B", "Old"), ("C", "New")):
            doc.objects[name].InList = [types.SimpleNamespace(Name=consumer, InList=[])]
        made = types.SimpleNamespace(command_id="CAD.BOOLEAN", status="COMMITTED", params={}, modified=[],
                                     created=["object:New"])
        before = types.SimpleNamespace(**dict(vars(made), created=["object:Old"]))
        self.assertEqual(still_isolated(doc, ["B", "C"], [before, *self.journal(), made]), ["B"])

    def test_spec_no_longer_requires_objects(self):
        spec = PARAM_SPECS["CAD.VISIBILITY.SET"]
        self.assertFalse(spec["objects"].required)
        self.assertIn("Exit Isolation", spec["isolate"].description)


class Q:
    def __init__(self, value):
        self.value = value


def datum(**over):
    values = dict(kind="Plane", reference="World", mode="Auto", plane="XY", axis="Z", offset=Q(0.0), angle=Q(0.0),
                  rotation=Q(0.0), flip=False, parameter=0.0, position_x=Q(0.0), position_y=Q(0.0),
                  position_z=Q(0.0), body=False, size=Q(100.0))
    values.update(over)
    return values


class WorldDatumOffset(unittest.TestCase):
    """BUG-3440: the Offset field is shown for a World plane and reaches the facade."""

    def test_offset_field_shown_for_a_world_plane(self):
        self.assertTrue(datum_field_visibility("Plane", True, "Auto")["offset"])
        self.assertFalse(datum_field_visibility("Axis", True, "Auto")["offset"])

    def test_world_plane_sends_a_nonzero_offset(self):
        p = datum_create_params(datum(offset=Q(7.0)))
        self.assertEqual(p["offset"].value, 7.0)
        self.assertEqual(p["plane"], "XY")
        self.assertNotIn("offset", datum_create_params(datum()))

    def test_spec_documents_the_world_offset(self):
        self.assertIn("World plane", PARAM_SPECS["CAD.DATUM.CREATE"]["offset"].description)


class HoleDepthDefault(unittest.TestCase):
    """BUG-3441: a depth without an end condition is a blind hole, as the Hole panel's Depth (shown for Blind)."""

    def test_depth_alone_is_blind(self):
        self.assertEqual(default_end_condition({"depth": 8}), "blind")

    def test_no_depth_stays_through_all(self):
        self.assertEqual(default_end_condition({}), "through_all")

    def test_explicit_keys_win(self):
        self.assertEqual(default_end_condition({"depth": 8, "through": True}), "through_all")
        self.assertEqual(default_end_condition({"through": False}), "blind")
        self.assertEqual(default_end_condition({"depth": 8, "end_condition": "Up_To_Next"}), "up_to_next")

    def test_spec_says_so(self):
        self.assertIn("depth is given", PARAM_SPECS["CAD.HOLE"]["end_condition"].default)


class QualifiedBoundDocument(unittest.TestCase):
    """BUG-3447: {document, object} naming the bound document keeps the document (a name open twice resolves)."""

    def test_bound_document_is_kept_as_the_companion(self):
        out = resolve_qualified("CAD.ASSEMBLY.INSERT", {"assembly": "Asm", "source": {"document": "D1", "object": "B"}},
                                "D1")
        self.assertEqual((out["source"], out["source_document"]), ("B", "D1"))

    def test_other_document_still_works(self):
        out = resolve_qualified("CAD.ASSEMBLY.INSERT", {"assembly": "Asm", "source": {"document": "D2", "object": "B"}},
                                "D1")
        self.assertEqual((out["source"], out["source_document"]), ("B", "D2"))


class MoveBodyAnchor(unittest.TestCase):
    """BUG-3442 (by design): the panel sends its Pivot; the spec says the body-only pivot is the origin."""

    def test_spec_names_the_panel_pivot(self):
        text = PARAM_SPECS["DIRECT.MOVE.BODY"]["anchor"].description
        self.assertIn("Pivot", text)
        self.assertIn("BUG-3442", text)


class SketchInternalGeometry(unittest.TestCase):
    """BUG-3345: ellipse, arc of ellipse and B-spline carry the Sketcher's internal geometry by default."""

    def test_kinds(self):
        self.assertEqual(INTERNAL_GEOMETRY_KINDS, {"ellipse", "arc_of_ellipse", "bspline"})

    def test_spec_default_on(self):
        p = PARAM_SPECS["CAD.SKETCH.GEOMETRY.CREATE"]["internal_geometry"]
        self.assertFalse(p.required)
        self.assertIn("True", p.default)


class DraftDefaults(unittest.TestCase):
    """BUG-3359..3362: the Draft defaults of DRAFT.DRAW / DRAFT.MODIFY are the Draft tools'."""

    def test_ortho_and_polar_follow_the_link_preference(self):
        saved = draft_2d.draft_preference
        try:
            draft_2d.draft_preference = lambda name, fallback: {"Draft_array_Link": False}.get(name, fallback)
            self.assertFalse(draft_2d.array_link({}))
            draft_2d.draft_preference = lambda name, fallback: fallback
            self.assertTrue(draft_2d.array_link({}))
        finally:
            draft_2d.draft_preference = saved

    def test_path_and_point_default_plain_and_link_key_wins(self):
        self.assertFalse(draft_2d.array_link({}, preference=False))
        self.assertTrue(draft_2d.array_link({"link": True}, preference=False))
        self.assertFalse(draft_2d.array_link({"link": False}))
        with self.assertRaises(draft_2d.GeometryError):
            draft_2d.array_link({"link": "yes"})

    def test_face_left_to_the_draft_setting(self):
        self.assertIsNone(draft_2d.make_face({}))
        self.assertIs(draft_2d.make_face({"face": False}), False)

    def test_label_type(self):
        self.assertEqual(draft_2d.label_type({}, None, None), "Position")
        self.assertEqual(draft_2d.label_type({}, None, "Box"), "Label")
        self.assertEqual(draft_2d.label_type({}, "hi", "Box"), "Custom")
        self.assertEqual(draft_2d.label_type({"label_type": "Area"}, None, "Box"), "Area")
        with self.assertRaises(draft_2d.GeometryError):
            draft_2d.label_type({"label_type": "Colour"}, None, None)

    def test_spec_keys(self):
        draw, modify = PARAM_SPECS["DRAFT.DRAW"], PARAM_SPECS["DRAFT.MODIFY"]
        self.assertIn("face", draw)
        self.assertIn("label_type", draw)
        self.assertIn("link", modify)
        self.assertIn("4 for a path array", modify["count"].default)


def solid(name, type_id="Part::Feature", parents=()):
    return types.SimpleNamespace(Name=name, TypeId=type_id, InList=list(parents),
                                 Shape=types.SimpleNamespace(Solids=[1]))


class MakeDrawingSources(unittest.TestCase):
    """BUG-3388: with nothing picked, a solid already shown in a drawing view still counts as top level."""

    def test_view_parent_ignored(self):
        view = types.SimpleNamespace(Name="View", TypeId="TechDraw::DrawViewPart")
        self.assertEqual(drawable_solids([solid("Box", parents=[view])]), ["Box"])

    def test_model_parent_still_hides_the_operand(self):
        cut = types.SimpleNamespace(Name="Cut", TypeId="Part::Cut")
        self.assertEqual(drawable_solids([solid("Box", parents=[cut]), solid("Cut")]), ["Cut"])

    def test_techdraw_objects_are_not_sources(self):
        self.assertEqual(drawable_solids([solid("V", type_id="TechDraw::DrawViewPart")]), [])


if __name__ == "__main__":
    unittest.main()
