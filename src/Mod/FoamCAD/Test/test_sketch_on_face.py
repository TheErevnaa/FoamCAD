# SPDX-License-Identifier: LGPL-2.1-or-later
"""P12, sketch-on-face: the pure half.

R5's P12 lets a user click a flat face and sketch on it, the way SpaceClaim
does. That required widening `CAD.SKETCH.CREATE` past the three datum planes,
which is a governed Facade contract change -- see `Plan/decisions` for the
authorization and the plan's section 5.1 for what it does and does not cover.

Two halves need certifying and they live in different places. The geometry
half -- attachment, planarity refusal, the sketch actually landing on the face
-- needs a kernel and is asserted in `Test/workflow_cad_check.py` under
FoamCADCmd. This file is the other half: the GUI's decision about *which* face
the user meant, and how one form control becomes two mutually exclusive
handler parameters.

That half is pure on purpose. `Gui/commands.py` keeps `planar_face_pick`,
`sketch_arguments`, `sketch_fields` and `sketch_instructions` above the runtime
divider precisely so they can be exercised without a running FoamCAD, which is
the house idiom (see `test_minibar.py`, `test_gestures.py`).

Runs without FoamCAD.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins exist while this module runs, not for every module discover runs after it
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


_MODULE_DIR = Path(__file__).resolve().parents[1]


def _load_commands():
    """Import `Gui.commands` with the FoamCAD names it expects at import time.

    The module imports FoamCAD and FoamGui at the top because its command
    classes are registered at import. The functions under test touch neither,
    so a pair of empty stand-ins is enough and keeps this file honest about
    what it is really exercising.
    """
    if str(_MODULE_DIR) not in sys.path:
        sys.path.insert(0, str(_MODULE_DIR))
    from Gui import commands  # noqa: PLC0415

    return commands


class _Surface:
    """Stands in for an OCCT surface; only its class name is ever read."""


class Plane(_Surface):
    pass


class Cylinder(_Surface):
    pass


class _Sub:
    def __init__(self, surface):
        self.Surface = surface


class _Object:
    def __init__(self, name):
        self.Name = name


class _Pick:
    """The shape of one `Selection.getSelectionEx()` entry."""

    def __init__(self, name, sub_names, surfaces):
        self.Object = _Object(name)
        self.SubElementNames = tuple(sub_names)
        self.SubObjects = tuple(_Sub(s) for s in surfaces)


def _face(name="Body", index=3, surface=None):
    return _Pick(name, (f"Face{index}",), (surface or Plane(),))


class TestWhichFaceTheUserMeant(unittest.TestCase):
    """`planar_face_pick` answers with a face only when there is exactly one."""

    def setUp(self):
        self.commands = _load_commands()

    def test_one_planar_face_is_the_answer(self):
        pick = self.commands.planar_face_pick([_face("Box", 3)])
        self.assertEqual(pick, ("Box", 3))

    def test_the_object_name_is_used_not_the_label(self):
        """16.3: a Label is user-editable, so resolving by it breaks on rename."""
        entry = _face("Box", 1)
        entry.Object.Label = "Somebody renamed me"
        self.assertEqual(self.commands.planar_face_pick([entry]), ("Box", 1))

    def test_nothing_picked_is_not_a_face(self):
        self.assertIsNone(self.commands.planar_face_pick([]))

    def test_two_objects_picked_is_not_a_face(self):
        self.assertIsNone(
            self.commands.planar_face_pick([_face("A", 1), _face("B", 1)])
        )

    def test_two_faces_on_one_object_is_not_a_face(self):
        """A sketch lies on one plane; two faces are not a request this honours."""
        entry = _Pick("Box", ("Face1", "Face2"), (Plane(), Plane()))
        self.assertIsNone(self.commands.planar_face_pick([entry]))

    def test_a_whole_object_is_not_a_face(self):
        self.assertIsNone(self.commands.planar_face_pick([_Pick("Box", (), ())]))

    def test_an_edge_is_not_a_face(self):
        entry = _Pick("Box", ("Edge4",), (Plane(),))
        self.assertIsNone(self.commands.planar_face_pick([entry]))

    def test_a_vertex_is_not_a_face(self):
        entry = _Pick("Box", ("Vertex2",), (Plane(),))
        self.assertIsNone(self.commands.planar_face_pick([entry]))

    def test_a_curved_face_is_not_a_face_to_sketch_on(self):
        """The whole point of the guard: a cylinder has no plane to lie in."""
        self.assertIsNone(
            self.commands.planar_face_pick([_face("Cyl", 1, Cylinder())])
        )

    def test_an_unparseable_face_index_is_refused_rather_than_guessed(self):
        entry = _Pick("Box", ("Facexyz",), (Plane(),))
        self.assertIsNone(self.commands.planar_face_pick([entry]))

    def test_hierarchical_subelement_name_resolves(self):
        entry = _Pick("Box", ("Pad.Face3",), (Plane(),))
        self.assertEqual(self.commands.planar_face_pick([entry]), ("Box", 3))

    def test_toponaming_suffix_resolves(self):
        entry = _Pick("Box", ("Face3;:H1234,F",), (Plane(),))
        self.assertEqual(self.commands.planar_face_pick([entry]), ("Box", 3))

    def test_partdesign_plane_resolves(self):
        entry = _Pick("DatumPlane", (), ())
        entry.Object.TypeId = "PartDesign::Plane"
        self.assertEqual(self.commands.planar_face_pick([entry]), ("DatumPlane", 1))

    def test_subobject_isplanar_method_resolves(self):
        class _CustomPlanarSurface(_Surface):
            def isPlanar(self):
                return True
        entry = _Pick("Box", ("Face2",), (_CustomPlanarSurface(),))
        self.assertEqual(self.commands.planar_face_pick([entry]), ("Box", 2))

    def test_full_support_reference_keeps_document_and_face(self):
        entry = _face("Box", 3)
        entry.Object.Document = type("_Document", (), {"Name": "Assembly"})()
        self.assertEqual(
            self.commands.support_reference_pick([entry]),
            {
                "schema": "foamcad.support-reference.v1",
                "document": "Assembly",
                "object": "Box",
                "subelement": "Face3",
            },
        )

    def test_datum_support_reference_is_object_level(self):
        entry = _Pick("DatumPlane", (), ())
        entry.Object.TypeId = "PartDesign::Plane"
        entry.Object.Document = type("_Document", (), {"Name": "Assembly"})()
        self.assertEqual(
            self.commands.support_reference_pick([entry])["subelement"], ""
        )


class TestOneControlBecomesTwoParameters(unittest.TestCase):
    """`sketch_arguments` splits the form's one answer into the handler's two."""

    def setUp(self):
        self.commands = _load_commands()
        self.picked = self.commands.PICKED_FACE_CHOICE

    def test_a_datum_plane_passes_straight_through(self):
        """The original contract is untouched: plane= still means plane=."""
        for plane in ("XY", "XZ", "YZ"):
            with self.subTest(plane=plane):
                self.assertEqual(
                    self.commands.sketch_arguments({"plane": plane}, ("Box", 3)),
                    {"plane": plane},
                )

    def test_the_picked_face_becomes_support_and_support_face(self):
        self.assertEqual(
            self.commands.sketch_arguments({"plane": self.picked}, ("Box", 3)),
            {"support": "Box", "support_face": 3},
        )

    def test_plane_is_removed_rather_than_sent_alongside_support(self):
        """The handler refuses both on purpose; sending both would trip it."""
        arguments = self.commands.sketch_arguments(
            {"plane": self.picked}, ("Box", 3)
        )
        self.assertNotIn("plane", arguments)

    def test_other_form_values_survive_the_split(self):
        arguments = self.commands.sketch_arguments(
            {"plane": self.picked, "name": "Profile"}, ("Box", 3)
        )
        self.assertEqual(arguments["name"], "Profile")

    def test_the_form_values_are_not_mutated(self):
        """The caller's dict is the form's; editing it in place would surprise."""
        values = {"plane": self.picked}
        self.commands.sketch_arguments(values, ("Box", 3))
        self.assertEqual(values, {"plane": self.picked})

    def test_a_vanished_pick_is_refused_rather_than_silently_becoming_XY(self):
        """The failure this function exists to prevent.

        If the selection is cleared between opening the form and pressing
        Apply, the honest answer is a refusal. Falling back to XY would put a
        sketch somewhere the user never asked for and call it success.
        """
        arguments = self.commands.sketch_arguments({"plane": self.picked}, None)
        self.assertNotIn("support", arguments)
        self.assertEqual(arguments["plane"], self.picked)
        self.assertNotIn(arguments["plane"], ("XY", "XZ", "YZ"))


class TestTheFormOffersOnlyWhatWorks(unittest.TestCase):
    """3.10: never open a control that does not do anything."""

    def setUp(self):
        self.commands = _load_commands()

    def test_without_a_pick_only_the_three_datum_planes_are_offered(self):
        self.assertEqual(self.commands.sketch_choices(None), ("XY", "XZ", "YZ"))

    def test_with_a_pick_the_face_leads(self):
        """Leading is defaulting: `Activated` seeds the field from choices[0]."""
        choices = self.commands.sketch_choices(("Box", 3))
        self.assertEqual(choices[0], self.commands.PICKED_FACE_CHOICE)

    def test_the_datum_planes_remain_reachable_with_a_pick(self):
        """Picking a face must not take the datum planes away."""
        choices = self.commands.sketch_choices(("Box", 3))
        for plane in ("XY", "XZ", "YZ"):
            self.assertIn(plane, choices)

    def test_the_face_choice_names_the_face_so_the_user_can_check_it(self):
        self.assertIn("Box.Face3", self.commands.sketch_help(("Box", 3)))

    def test_without_a_pick_there_is_nothing_to_name(self):
        self.assertEqual(self.commands.sketch_help(None), "")

    def test_the_form_seeds_the_control_from_the_first_choice(self):
        """Asserted at the source: a drifting default would offer a dead seed."""
        source = (_MODULE_DIR / "Gui" / "commands.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        owner = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and node.name == "CreateSketch"
        )
        method = next(
            node for node in owner.body
            if isinstance(node, ast.FunctionDef) and node.name == "Activated"
        )
        calls = [
            node for node in ast.walk(method)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "OptionField"
        ]
        # Where the sketch goes (one control) plus how far off it (TI-C-011), and a face picked in the
        # view in place of the plane (PLAN-021 A3-05), the sketch's name and its Advanced position (P24 3-C).
        self.assertEqual(
            sorted(c.args[0].value for c in calls), ["face", "name", "offset", "plane", "position"])
        call = next(c for c in calls if c.args[0].value == "plane")
        self.assertEqual(call.args[0].value, "plane")
        self.assertEqual(call.args[2].value, "choice")  # a stock widget, not a new one
        seed = ast.get_source_segment(source, call.args[3])
        self.assertEqual(seed, "choices[0]")


class TestTheFormSaysWhatWillHappen(unittest.TestCase):
    def setUp(self):
        self.commands = _load_commands()

    def test_with_a_pick_it_names_the_face_and_says_the_sketch_attaches(self):
        text = self.commands.sketch_instructions(("Box", 3))
        self.assertIn("Box.Face3", text)
        self.assertIn("attached", text)

    def test_without_a_pick_it_says_how_to_get_a_face(self):
        text = self.commands.sketch_instructions(None)
        self.assertIn("face", text.lower())

    def test_the_two_readings_are_not_the_same_string(self):
        self.assertNotEqual(
            self.commands.sketch_instructions(None),
            self.commands.sketch_instructions(("Box", 3)),
        )


class TestTheGeometryLayerStaysOutOfTheGui(unittest.TestCase):
    """Contract 7 / 3.5, asserted over the source rather than trusted."""

    def setUp(self):
        self.handlers = (
            _MODULE_DIR / "foamcad" / "cad" / "handlers.py"
        ).read_text(encoding="utf-8")

    def test_the_handler_never_learns_the_forms_label(self):
        """`Gui/commands.py` owns the label; the handler must not recognise it."""
        commands = _load_commands()
        self.assertNotIn(commands.PICKED_FACE_CHOICE, self.handlers)

    def test_the_handler_refuses_both_forms_at_once(self):
        """The guard the GUI relies on when it removes `plane`."""
        tree = ast.parse(self.handlers)
        function = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "create_sketch"
        )
        source = ast.get_source_segment(self.handlers, function) or ""
        self.assertIn("not both", source)

    def test_the_handler_attaches_rather_than_baking_the_placement(self):
        """P12's whole value: the sketch moves when its face moves."""
        self.assertIn("AttachmentSupport", self.handlers)
        self.assertIn("FlatFace", self.handlers)

    def test_the_handler_refuses_a_curved_face(self):
        tree = ast.parse(self.handlers)
        function = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "_sketch_support"
        )
        source = ast.get_source_segment(self.handlers, function) or ""
        self.assertIn("Plane", source)
        self.assertIn("GeometryError", source)

    def test_nothing_is_created_before_the_request_is_validated(self):
        """A refused command must not leave a sketch behind in the tree."""
        tree = ast.parse(self.handlers)
        function = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "create_sketch"
        )
        source = ast.get_source_segment(self.handlers, function) or ""
        creation = source.index("addObject")
        for guard in ("not both", "cannot be combined", "unknown sketch plane"):
            self.assertLess(
                source.index(guard), creation,
                f"{guard!r} is checked after the sketch is created",
            )


def _load_handlers():
    if str(_MODULE_DIR) not in sys.path:
        sys.path.insert(0, str(_MODULE_DIR))
    from foamcad.cad import handlers  # noqa: PLC0415

    return handlers


class _Doc:
    Name = "Doc"
    Objects = ()  # _recompute follows derived objects through doc.Objects

    def __init__(self, *objects):
        self.objects = {obj.Name: obj for obj in objects}

    def getObject(self, name):
        return self.objects.get(name)


def _ctx(document, command_id="CAD.SKETCH.CREATE", **params):
    command = types.SimpleNamespace(command_id=command_id, params=params)
    return types.SimpleNamespace(
        command=command, document=document, created=[], modified=[],
        revision=types.SimpleNamespace(body_inventory={}),
        add_time=lambda key, seconds: None,
    )


def _datum(name, type_id, faces=()):
    obj = _Object(name)
    obj.TypeId = type_id
    obj.Shape = types.SimpleNamespace(Faces=list(faces))
    return obj


class TestEveryDatumPlaneCanCarryASketch(unittest.TestCase):
    """TI-C-007/008/009: a datum plane is a sketch support however it is picked."""

    def setUp(self):
        self.commands = _load_commands()
        self.handlers = _load_handlers()

    def test_origin_plane_pick_is_object_level(self):
        entry = _Pick("XY_Plane", (), ())
        entry.Object.TypeId = "App::Plane"
        entry.Object.Document = type("_Document", (), {"Name": "Doc"})()
        self.assertEqual(self.commands.planar_face_pick([entry]), ("XY_Plane", 1))
        self.assertEqual(self.commands.support_reference_pick([entry])["subelement"], "")

    def test_whole_datum_planes_attach_at_object_level(self):
        for type_id in ("PartDesign::Plane", "App::Plane", "Part::Plane"):
            with self.subTest(type_id=type_id):
                base = _datum("Datum", type_id)
                ctx = _ctx(_Doc(base), support="Datum")
                self.assertEqual(self.handlers._sketch_support(ctx), (base, None))

    def test_part_plane_picked_by_its_face_takes_the_face_route(self):
        face = types.SimpleNamespace(Surface=Plane())
        base = _datum("RefPlane", "Part::Plane", faces=(face,))
        ctx = _ctx(_Doc(base), support="RefPlane", support_face=1)
        self.assertEqual(self.handlers._sketch_support(ctx), (base, 1))

    def test_a_solid_without_a_face_is_still_refused(self):
        base = _datum("Box", "Part::Box")
        ctx = _ctx(_Doc(base), support="Box")
        with self.assertRaises(self.handlers.GeometryError):
            self.handlers._sketch_support(ctx)


class TestRevolveRefusesAnEmptyResult(unittest.TestCase):
    """TI-C-004: a revolve that yields no solid must roll back, not commit."""

    def _run(self, solids):
        handlers = _load_handlers()
        created = []

        class _Revolution:
            Name = "Revolution"
            TypeId = "Part::Revolution"
            Label = "Revolution"
            State = []
            Shape = types.SimpleNamespace(
                Solids=solids, isNull=lambda: False, isValid=lambda: True,
            )

            def getParentGeoFeatureGroup(self):  # every document object answers it (BUG-2487 join_container)
                return None

            def isDerivedFrom(self, kind):
                return kind == self.TypeId

        sketch = _Object("Sketch")
        sketch.Shape = types.SimpleNamespace(Faces=[], Wires=[])  # a real profile has a Shape (BUG-2480 crossing test)
        document = _Doc(sketch)
        document.recompute = lambda: None
        document.addObject = lambda _type, _name: created.append(_Revolution()) or created[-1]
        fake = types.ModuleType("FoamApp")
        fake.Vector = lambda *xyz: xyz
        fake.getActiveTransaction = lambda: None  # read by the merge observer once an earlier module started it
        ctx = _ctx(document, "CAD.REVOLVE", profile="Sketch", axis="Z")
        # the kernel module the BUG-2480 crossing test imports; this profile has no region, so none of it is read
        with patch_modules({"FoamApp": fake, "Part": types.ModuleType("Part")}):
            handlers.revolve(ctx)
        return ctx

    def test_no_solid_raises_geometry_error(self):
        handlers = _load_handlers()
        with self.assertRaises(handlers.GeometryError):
            self._run([])

    def test_a_solid_is_recorded(self):
        ctx = self._run([object()])
        self.assertEqual([ref.identifier for ref in ctx.created], ["Revolution"])


class TestSketchFormNameAndPosition(unittest.TestCase):
    """P24 lane 3-C (BUG-2769): the form's name and position keys reach CAD.SKETCH.CREATE."""

    def setUp(self):
        self.commands = _load_commands()
        from Gui.drafting_panels import FieldRefusal  # noqa: PLC0415

        self.refusal = FieldRefusal

    def test_name_goes_through_and_an_empty_one_is_left_out(self):
        params = self.commands.sketch_form_params({"plane": "XY", "name": " Base "})
        self.assertEqual(params, {"plane": "XY", "name": "Base"})
        self.assertNotIn("name", self.commands.sketch_form_params({"plane": "XY", "name": ""}))

    def test_a_name_the_document_would_change_is_refused_beside_its_field(self):
        with self.assertRaises(self.refusal) as caught:
            self.commands.sketch_form_params({"plane": "XY", "name": "1 bad"})
        self.assertEqual(caught.exception.field, "name")

    def test_position_goes_on_a_plane_as_mm_and_not_at_the_origin(self):
        params = self.commands.sketch_form_params({"plane": "XZ", "position": (1.0, 0.0, 2.5)})
        self.assertEqual([(q.value, q.unit) for q in params["position"]], [(1.0, "mm"), (0.0, "mm"), (2.5, "mm")])
        self.assertNotIn("position", self.commands.sketch_form_params({"plane": "XZ", "position": (0, 0, 0)}))

    def test_a_face_drops_position_and_names_its_document(self):
        params = self.commands.sketch_form_params(
            {"support": "Box", "support_face": 6, "position": (5.0, 0.0, 0.0)}, "Doc")
        self.assertNotIn("position", params)
        self.assertEqual(params["support_ref"], {"schema": "foamcad.support-reference.v1", "document": "Doc",
                                                 "object": "Box", "subelement": "Face6"})


if __name__ == "__main__":
    unittest.main()
