# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 E1-A: BUG-4708 (mate on bodies the assembly does not hold), BUG-4709 (mate reference fields show
"<Body label> / Face 6") and BUG-4706 (font and letter height of a drawing note or symbol).

Plain CPython: the operations run against stand-in documents. The live proof is
Test/p34_e1a_assembly_note_gui_check.py.
"""

from __future__ import annotations

try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.cad import assembly_operations as AO  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Quantity, Source  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402

ASSEMBLY = "Assembly::AssemblyObject"


class Obj:
    def __init__(self, name, type_id="Part::Feature", document=None):
        self.Name = self.Label = name
        self.TypeId = type_id
        self.Group, self.InList, self.InListRecursive, self.State, self.OutList = [], [], [], [], []
        self.LinkedObject = None
        self.Shape = types.SimpleNamespace(isNull=lambda: False, isValid=lambda: True,
                                           isPartner=lambda other: True)
        self.Visibility = True
        self.Document = document
        self.parent = None

    def isDerivedFrom(self, kind):
        return kind == self.TypeId

    def getParentGeoFeatureGroup(self):
        return self.parent

    def newObject(self, type_id, name):
        child = Obj(name, type_id, self.Document)
        child.InList.append(self)
        child.parent = self
        self.Group.append(child)
        return child

    def addObject(self, child):
        self.addObjects([child])

    def addObjects(self, children):
        for child in children:
            child.InList.append(self)
            child.parent = self
            self.Group.append(child)
        return list(children)


class Doc:
    Name = "Test"

    def __init__(self):
        self.Objects = []

    def addObject(self, type_id, name):
        obj = Obj(name, type_id, self)
        self.Objects.append(obj)
        return obj

    def getObject(self, name):
        pending = list(self.Objects)
        while pending:
            obj = pending.pop()
            if obj.Name == name:
                return obj
            pending.extend(obj.Group)
        return None

    def recompute(self, *_a):
        return None


def context(doc, operation, **params):
    command = Command(operation, Actor.USER, Source.API, SemanticId.new(IdKind.REVISION), operation + "-test", params)
    return HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                          regions=types.SimpleNamespace(), policy=types.SimpleNamespace(), document=doc)


class _FoamAppCase(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()
        app = types.ModuleType("FoamApp")
        app.listDocuments = lambda: {self.doc.Name: self.doc}
        app.getActiveTransaction = lambda: None  # read by the merge observer, when an earlier test started it
        modules = patch_modules({"FoamApp": app})
        modules.start()
        self.addCleanup(modules.stop)


class InsertHidesItsSourceTests(_FoamAppCase):
    """BUG-4708 part 1: the body an occurrence was made of does not stay shown over it."""

    def insert(self, **params):
        params.setdefault("fix_first", False)  # OD-10: grounding is not what these tests look at
        ctx = context(self.doc, "CAD.ASSEMBLY.INSERT", assembly="Assembly", **params)
        AO.insert_component(ctx)
        return ctx

    def setUp(self):
        super().setUp()
        AO.create_assembly(context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly"))
        self.assembly = self.doc.getObject("Assembly")
        self.body = self.doc.addObject("Part::Feature", "Body")

    def test_a_shown_loose_source_is_hidden_and_reported(self):
        ctx = self.insert(source="Body")
        self.assertFalse(self.body.Visibility)
        self.assertIn("Body", [ref.identifier for ref in ctx.modified])
        payload = next(a.payload for a in ctx.artifacts if a.payload.get("operation") == "insert")
        self.assertTrue(payload["source_hidden"])

    def test_hide_source_false_leaves_it_shown(self):
        ctx = self.insert(source="Body", hide_source=False)
        self.assertTrue(self.body.Visibility)
        self.assertFalse(next(a.payload for a in ctx.artifacts if a.payload.get("operation") == "insert")["source_hidden"])

    def test_what_is_never_hidden(self):
        other = Obj("Far", document=types.SimpleNamespace(Name="Other"))
        nested = Obj("Sub", ASSEMBLY, self.doc)
        member = Obj("Member", document=self.doc)
        member.parent = self.assembly
        hidden = Obj("Hidden", document=self.doc)
        hidden.Visibility = False
        for obj in (other, nested, member, hidden, Obj("NoDoc")):
            with self.subTest(obj=obj.Name):
                self.assertFalse(AO.source_to_hide(obj, self.doc))
        inside = Obj("Pad", document=self.doc)
        inside.parent = Obj("Comp", "App::Part", self.doc)
        self.assertTrue(AO.source_to_hide(inside, self.doc))

    def test_the_scheduler_knows_insert_edits_its_source(self):
        from foamcad.facade import footprint  # noqa: PLC0415
        self.assertIn("source", footprint.OP_TARGET_KEYS["CAD.ASSEMBLY.INSERT"])
        self.assertIn("CAD.ASSEMBLY.INSERT", footprint.CREATE_AND_MODIFY)

    def test_parameters_are_described(self):
        from foamcad.facade.param_spec import SPEC  # noqa: PLC0415
        self.assertIn("hide_source", SPEC["CAD.ASSEMBLY.INSERT"])
        self.assertIn("assembly", SPEC["CAD.COMPONENT.CREATE"])
        self.assertLessEqual({"font", "text_height"}, set(SPEC["DRAWING.ANNOTATE"]))


class ComponentJoinsTheAssemblyTests(_FoamAppCase):
    """BUG-4708 part 2: Make Component with an assembly in use makes an occurrence of the component in it."""

    def setUp(self):
        super().setUp()
        AO.create_assembly(context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly"))
        self.assembly = self.doc.getObject("Assembly")
        self.body = self.doc.addObject("Part::Feature", "Body")

    def _ground(self):
        class GroundedJoint:
            def __init__(self, joint, target):
                joint.ObjectToGround = target
        return patch_modules({"JointObject": types.SimpleNamespace(GroundedJoint=GroundedJoint)})

    def test_component_gets_an_occurrence(self):
        ctx = context(self.doc, "CAD.COMPONENT.CREATE", label="Bracket", objects=["Body"], assembly="Assembly")
        with self._ground():
            AO.create_component(ctx)
        part = self.doc.getObject(ctx.created[0].identifier)
        self.assertEqual(part.TypeId, "App::Part")
        link = next(obj for obj in self.assembly.Group if obj.TypeId == "App::Link")
        self.assertIs(link.LinkedObject, part)
        self.assertFalse(part.Visibility)  # the occurrence stands in its place
        payload = next(a.payload for a in ctx.artifacts if a.payload.get("operation") == "component_create")
        self.assertEqual((payload["assembly"], payload["occurrence"]), ("Assembly", link.Name))
        self.assertIn(link.Name, [ref.identifier for ref in ctx.created])

    def test_without_an_assembly_nothing_changes(self):
        ctx = context(self.doc, "CAD.COMPONENT.CREATE", label="Bracket", objects=["Body"])
        AO.create_component(ctx)
        self.assertFalse([obj for obj in self.assembly.Group if obj.TypeId == "App::Link"])
        payload = next(a.payload for a in ctx.artifacts if a.payload.get("operation") == "component_create")
        self.assertEqual((payload["assembly"], payload["occurrence"]), (None, None))
        self.assertTrue(self.doc.getObject(ctx.created[0].identifier).Visibility)


def _gui_module(name):
    """Import Gui.<name> against stand-in application modules; the caller pops it again."""
    commands = types.ModuleType("Gui.commands")
    commands._FoamCADCommand, commands.invoke = object, lambda *_a, **_k: None
    stubs = {"FoamApp": types.SimpleNamespace(ActiveDocument=None), "FoamGui": types.SimpleNamespace(),
             "Gui.commands": commands}
    dropped = ("Gui.commands_assembly", "Gui.commands_assembly_mates", "Gui.open_part")
    with patch_modules(stubs):
        for mod in dropped:
            sys.modules.pop(mod, None)
        try:
            return importlib.import_module("Gui." + name)
        finally:
            for mod in dropped:
                sys.modules.pop(mod, None)


class MateReferenceTests(unittest.TestCase):
    """BUG-4709 and BUG-4708 part 4: what the Mate card shows for a reference, and a part no assembly holds."""

    @classmethod
    def setUpClass(cls):
        cls.M = _gui_module("commands_assembly_mates")

    def setUp(self):
        self.doc = Doc()
        self.assembly = self.doc.addObject(ASSEMBLY, "Assembly")
        self.link = self.assembly.newObject("App::Link", "Link")
        self.link.Label = "Bracket"
        self.body = self.doc.addObject("PartDesign::Body", "Body")
        self.body.Label = "Base plate"
        self.pad = self.body.newObject("PartDesign::Pad", "Pad")

    def test_label_of_a_mapped_view_pick(self):
        label = self.M.reference_label("Body.Pad.;#14:1;:G0;XTR;:Hf89:8,F.Face6", self.doc)
        self.assertEqual(label, "Base plate / Face 6")

    def test_label_names_the_occurrence_not_the_assembly(self):
        self.assertEqual(self.M.reference_label("Assembly.Link.Face2", self.doc), "Bracket / Face 2")
        self.assertEqual(self.M.reference_label("Link.Edge11", self.doc), "Bracket / Edge 11")
        self.assertEqual(self.M.reference_label("Assembly.Link", self.doc), "Bracket")

    def test_text_that_names_no_object_is_kept(self):
        self.assertEqual(self.M.reference_label(" Nope.Face1 ", self.doc), "Nope.Face1")
        self.assertEqual(self.M.reference_label("", self.doc), "")

    def test_the_stored_reference_is_what_the_operation_gets(self):
        stored = "Body.Pad.;#14:1;:G0;XTR;:Hf89:8,F.Face6"
        self.assertEqual(self.M.held_reference("Base plate / Face 6", stored, "Base plate / Face 6"), stored)
        self.assertEqual(self.M.held_reference("Link.Face3", stored, "Base plate / Face 6"), "Link.Face3")
        self.assertEqual(self.M.held_reference("", stored, "Base plate / Face 6"), "")
        self.assertEqual(self.M.held_reference(" typed ", "", ""), "typed")

    def test_a_body_outside_the_assembly_is_loose(self):
        self.assertIs(self.M.loose_reference("Body.Pad.Face6", self.doc, self.assembly), self.body)
        self.assertIs(self.M.loose_reference("Pad.Face6", self.doc, self.assembly), self.body)
        self.assertIsNone(self.M.loose_reference("Assembly.Link.Face2", self.doc, self.assembly))
        self.assertIsNone(self.M.loose_reference("Link.Face2", self.doc, self.assembly))
        self.assertIsNone(self.M.loose_reference("Nope.Face2", self.doc, self.assembly))
        self.assertIsNone(self.M.loose_reference("", self.doc, self.assembly))

    def test_reference_follows_the_new_occurrence(self):
        self.assertEqual(self.M.occurrence_reference("Body.Pad.;#14:1;:G0,F.Face6", "Body", "Link001"),
                         "Link001.Pad.;#14:1;:G0,F.Face6")
        self.assertEqual(self.M.occurrence_reference("Body.Face6", "Body", "Link001"), "Link001.Face6")

    def test_the_card_never_shows_the_operation_text(self):
        source = (ROOT / "Gui" / "commands_assembly_mates.py").read_text(encoding="utf-8")
        self.assertIn('tr("{label} is not in the assembly: insert it first.")', source)
        self.assertIn('"FoamCADMateInsertLoose"', source)
        self.assertNotIn("is not inside assembly", source)


class LooseRootTests(unittest.TestCase):
    def setUp(self):
        with patch_modules({"FoamApp": types.SimpleNamespace(), "FoamGui": types.SimpleNamespace()}):
            from Gui import assembly_context  # noqa: PLC0415
        self.C = assembly_context
        self.doc = Doc()

    def test_outermost_container_of_a_loose_feature(self):
        part = self.doc.addObject("App::Part", "Comp")
        body = part.newObject("PartDesign::Body", "Body")
        pad = body.newObject("PartDesign::Pad", "Pad")
        self.assertIs(self.C.loose_root(pad), part)
        self.assertIs(self.C.loose_root(part), part)

    def test_nothing_inside_an_assembly_is_loose(self):
        assembly = self.doc.addObject(ASSEMBLY, "Assembly")
        link = assembly.newObject("App::Link", "Link")
        joint = Obj("Joint", "App::FeaturePython")
        joint.JointType = "Fixed"
        for obj in (assembly, link, joint, None):
            self.assertIsNone(self.C.loose_root(obj))

    def test_an_object_with_no_shape_is_not_a_part(self):
        sheet = Obj("Sheet", "Spreadsheet::Sheet")
        del sheet.Shape
        self.assertIsNone(self.C.loose_root(sheet))


class AssemblyCommandHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.A = _gui_module("commands_assembly")

    def test_inserted_link(self):
        art = lambda **payload: types.SimpleNamespace(payload=payload)  # noqa: E731
        result = types.SimpleNamespace(artifacts=[art(operation="ground"), art(operation="insert", link="Link002")])
        self.assertEqual(self.A.inserted_link(result), "Link002")
        self.assertEqual(self.A.inserted_link(types.SimpleNamespace(artifacts=[])), "")
        self.assertEqual(self.A.inserted_link(None), "")

    def test_loose_position_is_in_the_assembly_frame(self):
        class Placement:
            def __init__(self, x):
                self.Base = (x, 0.0, 0.0)

            def inverse(self):
                return Placement(-self.Base[0])

            def __mul__(self, other):
                return Placement(self.Base[0] + other.Base[0])

        self.assertEqual(self.A.loose_position(Placement(10.0), Placement(25.0)), (15.0, 0.0, 0.0))

    def test_insert_loose_sends_the_part_where_it_stands(self):
        sent = {}
        place = types.SimpleNamespace(Base=(1.0, 2.0, 3.0), inverse=lambda: types.SimpleNamespace(
            __mul__=None))
        with mock.patch.object(self.A, "_execute", lambda op, **params: sent.update(op=op, **params)), \
                mock.patch.object(self.A, "loose_position", lambda *_a: (1.0, 2.0, 3.0)):
            self.A.insert_loose(types.SimpleNamespace(Name="Assembly", Placement=place),
                                types.SimpleNamespace(Name="Body", Placement=place))
        self.assertEqual((sent["op"], sent["assembly"], sent["source"], sent["fix_first"]),
                         ("CAD.ASSEMBLY.INSERT", "Assembly", "Body", True))
        self.assertEqual([(q.value, q.unit) for q in sent["position"]], [(1.0, "mm"), (2.0, "mm"), (3.0, "mm")])

    def test_move_to_assembly_takes_a_loose_part(self):
        source = (ROOT / "Gui" / "commands_assembly.py").read_text(encoding="utf-8")
        body = source[source.index("class AssemblyReparent("):]
        self.assertIn("loose_root(selected[0])", body[:body.index("\nclass ", 10)])


class MakeComponentAssemblyTests(unittest.TestCase):
    """BUG-4708 part 2 (GUI side): which assembly a new component joins. The functions are read from the source,
    so the test needs none of the display module's imports."""

    @classmethod
    def setUpClass(cls):
        import ast  # noqa: PLC0415
        tree = ast.parse((ROOT / "Gui" / "commands_display.py").read_text(encoding="utf-8"))
        wanted = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name in ("component_assembly", "component_params")]
        cls.ns = {"tr": lambda text: text}
        exec(compile(ast.Module(body=wanted, type_ignores=[]), "commands_display", "exec"), cls.ns)  # noqa: S102

    def test_the_active_assembly_else_the_only_one(self):
        pick = self.ns["component_assembly"]
        a, b = types.SimpleNamespace(Name="A"), types.SimpleNamespace(Name="B")
        self.assertEqual(pick(b, [a, b]), "B")
        self.assertEqual(pick(None, [a]), "A")
        self.assertIsNone(pick(None, [a, b]))
        self.assertIsNone(pick(None, []))

    def test_params_carry_the_assembly(self):
        params = self.ns["component_params"]
        self.assertEqual(params({"label": "Bracket"}, ["Body"], "Assembly")["assembly"], "Assembly")
        self.assertNotIn("assembly", params({"label": "Bracket"}, ["Body"]))


class NoteTextStyleTests(unittest.TestCase):
    """BUG-4706: font and letter height of an annotation's text."""

    @classmethod
    def setUpClass(cls):
        from foamcad.drawing import dims_ext  # noqa: PLC0415
        cls.D = dims_ext

    def ctx(self, **params):
        return types.SimpleNamespace(command=types.SimpleNamespace(command_id="DRAWING.ANNOTATE", params=params),
                                     artifacts=[])

    def test_default_html_is_unchanged(self):
        self.assertEqual(self.D.rich_html("A & B"), '<p style="font-size:%dpt;">A &amp; B</p>' % self.D.label_points(None))

    def test_html_with_font_and_size(self):
        html = self.D.rich_html("Deburr", 7.0, "Courier New")
        self.assertEqual(html, "<p style=\"font-family:'Courier New';font-size:%dpt;\">Deburr</p>"
                         % self.D.label_points(7.0))
        self.assertGreater(self.D.label_points(7.0), self.D.label_points(None))

    def test_text_style_reads_and_refuses(self):
        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415
        self.assertEqual(self.D.text_style(self.ctx(kind="note")), ("", None))
        self.assertEqual(self.D.text_style(self.ctx(kind="note", font=" Arial ", text_height=Quantity(0.5, "cm"))),
                         ("Arial", 5.0))
        for params, text in (({"kind": "note", "font": "A';x"}, "font family name"),
                             ({"kind": "note", "text_height": Quantity(0.0, "mm")}, "positive length"),
                             ({"kind": "weld", "font": "Arial"}, "apply to the kinds"),
                             ({"kind": "revision", "text_height": Quantity(3.0, "mm")}, "apply to the kinds")):
            with self.subTest(params=params), self.assertRaisesRegex(GeometryError, text):
                self.D.text_style(self.ctx(**params))

    def _symbol(self, **props):
        sym = types.SimpleNamespace(
            Symbol='<svg width="30.0mm" height="8mm"><text font-family="Arial, sans-serif" font-size="3.6">x</text></svg>',
            Scale=1.0, ScaleType="Page", X=100.0, Y=60.0, FcRefs="", FcOffset="0.000000,0.000000", FcLeader="",
            FcView="", **props)
        sym.PropertiesList = list(vars(sym))
        return sym

    def test_symbol_font_and_scale(self):
        sym = self._symbol()
        self.D.style_symbol(None, sym, "gdt_frame", "Verdana", 7.2, False)
        self.assertIn('font-family="Verdana"', sym.Symbol)
        self.assertEqual((sym.ScaleType, sym.Scale), ("Custom", 2.0))
        self.assertEqual((sym.X, sym.Y), (100.0, 60.0))  # tied to no edge: it stays where it is

    def test_symbol_on_an_edge_keeps_touching_it(self):
        sym = self._symbol()
        sym.FcRefs, sym.FcOffset = "[{}]", "0.000000,9.000000"
        self.D.style_symbol(types.SimpleNamespace(getObject=lambda _n: None), sym, "surface_finish", "", 7.0, False)
        self.assertEqual((sym.Scale, sym.X, sym.Y), (2.0, 100.0, 69.0))
        self.assertEqual(sym.FcOffset, "0.000000,18.000000")
        placed = self._symbol()
        placed.FcRefs, placed.FcOffset = "[{}]", "5.000000,9.000000"
        self.D.style_symbol(types.SimpleNamespace(getObject=lambda _n: None), placed, "datum", "", 8.0, True)
        self.assertEqual((placed.Scale, placed.X, placed.Y, placed.FcOffset), (2.0, 100.0, 60.0, "5.000000,9.000000"))

    def test_frame_leader_ends_on_the_scaled_edge(self):
        sym = self._symbol()
        sym.FcRefs, sym.FcOffset, sym.FcLeader, sym.FcView = "[{}]", "26.000000,12.000000", "L", "V"
        doc = types.SimpleNamespace(getObject=lambda name: name)
        with mock.patch.object(self.D, "set_leader") as aim:
            self.D.style_symbol(doc, sym, "gdt_frame", "", 7.2, False)
        self.assertEqual(aim.call_args.args, ("L", "V", (74.0, 48.0), (70.0, 60.0)))

    def _run(self, payload, obj, **params):
        ctx = self.ctx(**params)
        made = []

        def annotate(c):
            made.append(True)
            c.artifacts.append(types.SimpleNamespace(payload=dict(payload)))

        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415
        H = types.SimpleNamespace(GeometryError=GeometryError, _doc=lambda _c: types.SimpleNamespace(getObject=lambda _n: obj),
                                  _recompute=lambda _c, o: made.append(o))
        with mock.patch.object(self.D.HD, "_h", lambda: H):
            self.D.styled(annotate)(ctx)
        return ctx, made

    def test_note_gets_font_and_size_and_keeps_them(self):
        note = types.SimpleNamespace(AnnoText="", PropertiesList=["FcFont", "FcTextSize"], FcFont="", FcTextSize="",
                                     FcLeader="")
        ctx, made = self._run({"object": "Note", "kind": "note", "text": "Deburr"}, note,
                              kind="note", text="Deburr", font="Arial", text_height=Quantity(7.0, "mm"))
        self.assertEqual(note.AnnoText, self.D.rich_html("Deburr", 7.0, "Arial"))
        self.assertEqual((note.FcFont, note.FcTextSize), ("Arial", "7"))
        self.assertEqual(made, [True, note])
        self.assertEqual((ctx.artifacts[-1].payload["font"], ctx.artifacts[-1].payload["text_height_mm"]), ("Arial", 7.0))

    def test_without_either_parameter_the_annotation_is_as_before(self):
        note = types.SimpleNamespace(AnnoText="as made", PropertiesList=[])
        ctx, made = self._run({"object": "Note", "kind": "note", "text": "Deburr"}, note, kind="note", text="Deburr")
        self.assertEqual((note.AnnoText, made), ("as made", [True]))
        self.assertNotIn("font", ctx.artifacts[-1].payload)

    def test_a_bad_style_is_refused_before_anything_is_made(self):
        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415
        with self.assertRaises(GeometryError):
            self._run({}, None, kind="note", text="x", text_height=Quantity(-1.0, "mm"))

    def test_the_handler_table_runs_the_styled_annotate(self):
        source = (ROOT / "foamcad" / "drawing" / "ext_handlers.py").read_text(encoding="utf-8")
        self.assertIn("EXT_DRAWING_HANDLERS[notes.OP_ANNOTATE] = HD._observed(dims_ext.styled(notes.annotate))", source)


class NotePanelTests(unittest.TestCase):
    """BUG-4706: the Note panel has Font and Text size, and sends them only when they are set."""

    @classmethod
    def setUpClass(cls):
        from Gui import drawing_panels_ext as E  # noqa: PLC0415
        cls.E = E

    def test_fields(self):
        for kind in ("note", "surface_finish", "gdt_frame", "datum"):
            names = [f["name"] for f in self.E.annotate_fields(kind)]
            with self.subTest(kind=kind):
                self.assertLess(names.index("font"), names.index("text_height"))
        fields = {f["name"]: f for f in self.E.annotate_fields("note")}
        self.assertEqual((fields["font"]["default"], fields["text_height"]["default"]), (self.E.NO_PICK, 0.0))
        for kind in ("weld", "revision"):
            self.assertNotIn("font", [f["name"] for f in self.E.annotate_fields(kind)])

    def test_params(self):
        values = {"kind": "note", "text": "Deburr", "font": self.E.NO_PICK, "text_height": 0.0}
        params = self.E.build_params("annotate", values)
        self.assertNotIn("font", params)
        self.assertNotIn("text_height", params)
        params = self.E.build_params("annotate", dict(values, font="Arial", text_height=7.0))
        self.assertEqual(params["font"], "Arial")
        self.assertEqual((params["text_height"].value, params["text_height"].unit), (7.0, "mm"))


if __name__ == "__main__":
    unittest.main()
