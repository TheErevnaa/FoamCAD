"""Unit coverage for the native Assembly facade adapters."""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.assembly_operations import (  # noqa: E402
    assign_group,
    create_assembly,
    create_component,
    ground_component,
    insert_component,
    rename_occurrence,
    repair_joint_views,
    set_appearance,
    set_part_metadata,
    set_visibility,
    solve_assembly,
)
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


class Obj:
    def __init__(self, name, type_id="Part::Feature"):
        self.Name = name
        self.Label = name
        self.TypeId = type_id
        self.Group = []
        self.InList = []
        self.InListRecursive = []
        self.State = []
        self.LinkedObject = None
        self.Shape = None

    def isDerivedFrom(self, kind):
        return kind == self.TypeId

    def getParentGeoFeatureGroup(self):  # every document object answers it (BUG-2487 join_container)
        return None

    def newObject(self, type_id, name):
        child = Obj(name, type_id)
        child.InList.append(self)
        self.Group.append(child)
        return child

    def addObjects(self, children):
        self.add_objects_calls = getattr(self, "add_objects_calls", 0) + 1
        for child in children:
            child.InList.append(self)
            self.Group.append(child)
        return list(children)


class Doc:
    Name = "Test"

    def __init__(self):
        self.Objects = []

    def addObject(self, type_id, name):
        obj = Obj(name, type_id)
        self.Objects.append(obj)
        return obj

    def getObject(self, name):
        for obj in [*self.Objects, *[child for obj in self.Objects for child in obj.Group]]:
            if obj.Name == name:
                return obj
        return None

    def recompute(self):
        return None


def context(doc, operation, **params):
    command = Command(operation, Actor.USER, Source.API, SemanticId.new(IdKind.REVISION),
                      operation + "-test", params)
    return HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                          regions=types.SimpleNamespace(), policy=types.SimpleNamespace(),
                          document=doc)


class AssemblyOperationTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc()
        # Source lookup lists the open documents; other tests may leave a bare
        # FoamCAD stub in sys.modules, so provide the one call it makes.
        foamcad = types.ModuleType("FoamApp")
        foamcad.listDocuments = lambda: {self.doc.Name: self.doc}
        foamcad.getActiveTransaction = lambda: None  # read by the merge observer, when an earlier test started it
        modules = patch_modules({"FoamApp": foamcad})
        modules.start()
        self.addCleanup(modules.stop)

    def test_create_and_insert_preserve_native_link(self):
        ctx = context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly")
        create_assembly(ctx)
        assembly = self.doc.getObject("Assembly")
        source = self.doc.addObject("Part::Feature", "Bracket")
        source.Shape = types.SimpleNamespace(isNull=lambda: False, isValid=lambda: True)
        # OD-10: fix_first is on by default; this test grounds by hand or not at all
        insert = context(self.doc, "CAD.ASSEMBLY.INSERT", assembly="Assembly", source="Bracket", fix_first=False)
        insert_component(insert)
        link = next(obj for obj in assembly.Group if obj.TypeId == "App::Link")
        self.assertIs(link.LinkedObject, source)
        self.assertEqual(insert.created[0].identifier, link.Name)

    def test_several_inserts_are_added_to_the_group_in_one_call(self):
        # BUG-2188: one Group update per batch, not one per link
        create_assembly(context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly"))
        assembly = self.doc.getObject("Assembly")
        names = []
        for index in range(5):
            part = self.doc.addObject("Part::Feature", "Part%d" % index)
            part.Shape = types.SimpleNamespace(isNull=lambda: False, isValid=lambda: True)
            names.append(part.Name)
        insert = context(self.doc, "CAD.ASSEMBLY.INSERT", assembly="Assembly",
                         sources=[{"object": n} for n in names], fix_first=False)
        insert_component(insert)
        links = [o for o in assembly.Group if o.TypeId == "App::Link"]
        self.assertEqual(len(links), 5)
        self.assertEqual(assembly.add_objects_calls, 1)
        self.assertEqual([l.LinkedObject.Name for l in links], names)
        self.assertEqual(len(insert.created), 5)

    def test_ground_uses_native_proxy(self):
        ctx = context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly")
        create_assembly(ctx)
        assembly = self.doc.getObject("Assembly")
        source = self.doc.addObject("Part::Feature", "Bracket")
        source.Shape = types.SimpleNamespace(isNull=lambda: False, isValid=lambda: True)
        # OD-10: fix_first is on by default; this test grounds by hand or not at all
        insert = context(self.doc, "CAD.ASSEMBLY.INSERT", assembly="Assembly", source="Bracket", fix_first=False)
        insert_component(insert)
        link = next(obj for obj in assembly.Group if obj.TypeId == "App::Link")

        class GroundedJoint:
            def __init__(self, joint, target):
                joint.ObjectToGround = target

        fake = types.SimpleNamespace(GroundedJoint=GroundedJoint)
        ground = context(self.doc, "CAD.ASSEMBLY.GROUND", assembly="Assembly", target=link.Name)
        with patch_modules({"JointObject": fake}):
            ground_component(ground)
        joint = next(obj for obj in assembly.Group if obj.Name == "Joints").Group[0]
        self.assertIs(joint.ObjectToGround, link)

    def _fake_ground(self):
        class GroundedJoint:
            def __init__(self, joint, target):
                joint.ObjectToGround = target

        return patch_modules({"JointObject": types.SimpleNamespace(GroundedJoint=GroundedJoint)})

    def test_fix_first_grounds_the_first_component_in_the_same_command(self):
        """PLAN-021 A5-04: the GUI's first insert into an empty top-level assembly fixes that component."""
        create_assembly(context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly"))
        assembly = self.doc.getObject("Assembly")
        for name in ("Bracket", "Pin"):
            self.doc.addObject("Part::Feature", name).Shape = types.SimpleNamespace(
                isNull=lambda: False, isValid=lambda: True)
        # OD-10: fix_first is on by default, as the Insert picker opens
        first = context(self.doc, "CAD.ASSEMBLY.INSERT", assembly="Assembly", source="Bracket")
        with self._fake_ground():
            insert_component(first)
        link = next(obj for obj in assembly.Group if obj.TypeId == "App::Link")
        joints = next(obj for obj in assembly.Group if obj.Name == "Joints").Group
        self.assertEqual([j.ObjectToGround for j in joints], [link])
        self.assertEqual(first.created[0].identifier, link.Name)  # the link stays the first created entity
        self.assertTrue(any(a.payload.get("operation") == "ground" and a.payload.get("grounded")
                            for a in first.artifacts))
        second = context(self.doc, "CAD.ASSEMBLY.INSERT", assembly="Assembly", source="Pin", fix_first=True)
        with self._fake_ground():
            insert_component(second)
        self.assertEqual(len(joints), 1)  # not empty any more: the second part floats

    def test_insert_with_fix_first_false_grounds_nothing(self):
        create_assembly(context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly"))
        assembly = self.doc.getObject("Assembly")
        self.doc.addObject("Part::Feature", "Bracket").Shape = types.SimpleNamespace(
            isNull=lambda: False, isValid=lambda: True)
        with self._fake_ground():
            insert_component(context(self.doc, "CAD.ASSEMBLY.INSERT", assembly="Assembly", source="Bracket",
                                     fix_first=False))
        joints = [j for obj in assembly.Group if obj.Name == "Joints" for j in obj.Group]
        self.assertFalse([j for j in joints if getattr(j, "ObjectToGround", None) is not None])

    def test_solver_advice_names_the_ribbon_button(self):
        """PLAN-021 A5-04: the -6 advice names 'Fix / Float', the ribbon label, not a 'Ground' button."""
        import inspect
        from foamcad.cad import assembly_mates, assembly_operations
        for module in (assembly_mates, assembly_operations):
            text = inspect.getsource(module)
            self.assertNotIn("Assembly > Ground", text)
            self.assertIn("Assembly > Fix / Float", text)

    def _grounding_setup(self):
        create_assembly(context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly"))
        assembly = self.doc.getObject("Assembly")
        source = self.doc.addObject("Part::Feature", "Bracket")
        source.Shape = types.SimpleNamespace(isNull=lambda: False, isValid=lambda: True)
        # OD-10: fix_first is on by default; this test grounds by hand or not at all
        insert_component(context(self.doc, "CAD.ASSEMBLY.INSERT", assembly="Assembly", source="Bracket",
                                 fix_first=False))
        link = next(obj for obj in assembly.Group if obj.TypeId == "App::Link")
        views = []

        class GroundedJoint:
            def __init__(self, joint, target):
                joint.ObjectToGround = target

        class ViewProviderGroundedJoint:
            def __init__(self, vobj):
                views.append(vobj)

        fake = types.SimpleNamespace(GroundedJoint=GroundedJoint,
                                     ViewProviderGroundedJoint=ViewProviderGroundedJoint)
        return assembly, link, fake, views

    def test_ground_twice_is_a_noop_note(self):
        # OD-10: Insert grounds the first part, so grounding it again is a D20 no-op, not a refusal
        assembly, link, fake, _views = self._grounding_setup()
        with patch_modules({"JointObject": fake}):
            ground_component(context(self.doc, "CAD.ASSEMBLY.GROUND", assembly="Assembly", target=link.Name))
            again = context(self.doc, "CAD.ASSEMBLY.GROUND", assembly="Assembly", target=link.Name)
            ground_component(again)
        self.assertIn("already grounded by GroundedJoint", again.no_change)
        self.assertEqual(again.created, [])
        joints = next(obj for obj in assembly.Group if obj.Name == "Joints").Group
        self.assertEqual(len(joints), 1)

    def test_ground_attaches_native_view_provider_when_gui_is_up(self):
        _assembly, link, fake, views = self._grounding_setup()
        sys.modules["FoamApp"].GuiUp = True
        with patch_modules({"JointObject": fake}),                 patch.object(Obj, "ViewObject", types.SimpleNamespace(Proxy=None), create=True):
            ground_component(context(self.doc, "CAD.ASSEMBLY.GROUND", assembly="Assembly", target=link.Name))
        self.assertEqual(len(views), 1)

    def test_ground_headless_leaves_view_provider_alone(self):
        _assembly, link, fake, views = self._grounding_setup()
        sys.modules["FoamApp"].GuiUp = False
        with patch_modules({"JointObject": fake}):
            ground_component(context(self.doc, "CAD.ASSEMBLY.GROUND", assembly="Assembly", target=link.Name))
        self.assertEqual(views, [])

    def test_repair_rebinds_restored_int_view_proxy(self):
        attached = []

        class Joint:
            pass

        class ViewProviderJoint:
            def __init__(self, vobj):
                raise AssertionError("__init__ re-adds the view extension")

            def attach(self, vobj):
                attached.append(vobj)
                for field in ("app_obj", "switch_JCS1", "switch_JCS2", "switch_JCS_preview", "display_mode"):
                    setattr(self, field, object())

            def redrawJointPlacements(self, joint):
                attached.append(joint)

        fake = types.SimpleNamespace(ViewProviderJoint=ViewProviderJoint,
                                     ViewProviderGroundedJoint=object)
        joint = Obj("Joint", "App::FeaturePython")
        joint.Proxy = Joint()
        joint.ViewObject = types.SimpleNamespace(Proxy=1, DisplayMode="Flat")
        plain = Obj("Box")
        sys.modules["FoamApp"].GuiUp = True
        with patch_modules({"JointObject": fake}):
            self.assertEqual(repair_joint_views([joint, plain]), ["Joint"])
            self.assertEqual(repair_joint_views([joint]), [])  # already bound
            provider = joint.ViewObject.Proxy
            del provider.switch_JCS2  # same class, incomplete restored state
            self.assertEqual(repair_joint_views([joint]), ["Joint"])
            self.assertIs(joint.ViewObject.Proxy, provider)
            self.assertEqual(repair_joint_views([joint]), [])
        self.assertIsInstance(joint.ViewObject.Proxy, ViewProviderJoint)
        self.assertEqual(joint.ViewObject.DisplayMode, "Wireframe")
        self.assertEqual(attached, [joint.ViewObject, joint] * 2)

    def test_repair_attaches_before_replacing_a_restored_proxy(self):
        # G-M4PD: like ViewProviderFeaturePython, a view whose old Proxy was not None does not attach the new one on
        # assignment, it only updates it (updateData); a None Proxy attaches on assignment
        class Joint:
            pass

        class ViewProviderJoint:
            def attach(self, vobj):
                for field in ("app_obj", "switch_JCS1", "switch_JCS2", "switch_JCS_preview", "display_mode"):
                    setattr(self, field, object())

            def updateData(self, joint, prop):
                self.switch_JCS1  # noqa: B018 - AttributeError on an unattached provider, as the stock one

            def redrawJointPlacements(self, joint):
                pass

        class View:
            def __init__(self, proxy):
                self.__dict__["Proxy"], self.DisplayMode = proxy, "Flat"

            def __setattr__(self, name, value):
                if name == "Proxy":
                    if self.__dict__["Proxy"] is None:
                        value.attach(self)
                    value.updateData(joint, "Placement1")
                self.__dict__[name] = value

        fake = types.SimpleNamespace(ViewProviderJoint=ViewProviderJoint, ViewProviderGroundedJoint=object)
        sys.modules["FoamApp"].GuiUp = True
        for restored in (1, None):
            joint = Obj("Joint", "App::FeaturePython")
            joint.Proxy = Joint()
            joint.ViewObject = View(restored)
            with patch_modules({"JointObject": fake}):
                self.assertEqual(repair_joint_views([joint]), ["Joint"], restored)
            self.assertIsInstance(joint.ViewObject.Proxy, ViewProviderJoint)

    def test_repair_does_not_access_restoring_view(self):
        class RestoringJoint:
            Document = types.SimpleNamespace(Restoring=True)
            @property
            def ViewObject(self):
                raise AssertionError("native view accessed while restoring")
        sys.modules["FoamApp"].GuiUp = True
        with patch_modules({"JointObject": types.SimpleNamespace()}):
            self.assertEqual(repair_joint_views([RestoringJoint()]), [])

    def test_solve_propagates_native_solver_code(self):
        ctx = context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly")
        create_assembly(ctx)
        assembly = self.doc.getObject("Assembly")
        calls = []
        assembly.Document = self.doc
        assembly.solve = lambda enable_redo=False: calls.append(enable_redo) or 0
        solve = context(self.doc, "CAD.ASSEMBLY.SOLVE", assembly="Assembly")
        solve_assembly(solve)
        self.assertEqual(calls, [False])
        self.assertEqual(solve.artifacts[0].payload["code"], 0)

    def _solve_with(self, codes, explained):
        """Run CAD.ASSEMBLY.SOLVE against a fake solver; returns (solver calls, solve context, error or None)."""
        from foamcad.cad import assembly_operations as ops
        create_assembly(context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly"))
        assembly = self.doc.getObject("Assembly")
        calls = []
        assembly.Document = self.doc
        assembly.solve = lambda enable_redo=False: calls.append(1) or codes[min(len(calls), len(codes)) - 1]
        report = {"conflicting_joints": ["J1"]} if explained else {}
        solve = context(self.doc, "CAD.ASSEMBLY.SOLVE", assembly="Assembly")
        error = None
        with patch.object(ops.diagnostics, "analyze_assembly", lambda *a, **k: report),                 patch.object(ops.diagnostics, "violated_relations", lambda *a, **k: []):
            try:
                solve_assembly(solve)
            except Exception as exc:  # noqa: BLE001
                error = exc
        return calls, solve, error

    def test_unexplained_solver_error_is_retried_then_commits(self):
        # BUG-1671: one transient -1 on a consistent assembly must not roll the solve back
        calls, solve, error = self._solve_with([-1, 0], explained=False)
        self.assertIsNone(error)
        self.assertEqual(len(calls), 2)
        self.assertEqual(solve.artifacts[0].payload["code"], 0)
        self.assertEqual(solve.artifacts[0].payload["retries"], 1)

    def test_unexplained_solver_error_retry_is_bounded(self):
        from foamcad.cad import assembly_operations as ops
        calls, _solve, error = self._solve_with([-1], explained=False)
        self.assertIsNotNone(error)
        self.assertEqual(len(calls), 1 + ops.UNEXPLAINED_SOLVE_RETRIES)

    def test_a_real_over_constraint_is_not_retried(self):
        calls, _solve, error = self._solve_with([-1], explained=True)
        self.assertIsNotNone(error)
        self.assertEqual(len(calls), 1)

    def test_a_solve_does_not_revalidate_the_compound(self):
        # BUG-751: the solver only moves components; BRepCheck of the whole compound was the solve's largest cost
        # and memory peak at 10k occurrences (more so with 6-face lightweight boxes). A followed part is checked.
        from foamcad.cad import assembly_operations as ops
        from foamcad.cad import handlers

        for followed, expected in ((False, handlers.RIGID), (True, None)):
            seen = []
            with patch.object(handlers, "_recompute", lambda ctx, obj, unchanged=None: seen.append(unchanged)), \
                    patch.object(ops.linked_edit, "follow_files", lambda ctx, links: followed):
                _calls, _solve, error = self._solve_with([0], explained=False)
            self.assertIsNone(error)
            self.assertEqual(seen[-1], expected, followed)   # the last: the solve's own (create recomputes first)


class Folder(Obj):
    def addObject(self, obj):
        self.Group.append(obj)
        obj.InList.append(self)

    def removeObject(self, obj):
        self.Group.remove(obj)
        obj.InList.remove(self)


class FolderDoc(Doc):
    def addObject(self, type_id, name):
        taken = {obj.Name for obj in self.Objects}
        unique = name + ("%03d" % len(self.Objects) if name in taken else "")
        container = type_id in ("App::DocumentObjectGroup", "App::Part")
        obj = (Folder if container else Obj)(unique, type_id)
        self.Objects.append(obj)
        return obj


class GroupAssignTests(unittest.TestCase):
    def setUp(self):
        self.doc = FolderDoc()
        self.box = self.doc.addObject("Part::Box", "Box")
        self.cyl = self.doc.addObject("Part::Cylinder", "Cylinder")

    def assign(self, **params):
        ctx = context(self.doc, "CAD.GROUP.ASSIGN", **params)
        assign_group(ctx)
        return ctx

    def test_creates_named_group_and_reports_it_first(self):
        ctx = self.assign(group="Walls", objects=["Box"])
        walls = self.doc.getObject(ctx.created[0].identifier)
        self.assertEqual((walls.TypeId, walls.Label, walls.Group), ("App::DocumentObjectGroup", "Walls", [self.box]))
        self.assertEqual([ref.identifier for ref in ctx.modified], ["Box"])

    def test_reuses_group_by_label_and_moves_between_groups(self):
        walls = self.doc.getObject(self.assign(group="Walls", objects=["Box", "Cylinder"]).created[0].identifier)
        duct = self.doc.getObject(self.assign(group="Duct").created[0].identifier)
        ctx = self.assign(group="Duct", objects=["Cylinder"])
        self.assertEqual(ctx.created, [])
        self.assertEqual((walls.Group, duct.Group, self.cyl.InList), ([self.box], [self.cyl], [duct]))

    def test_nests_and_renames(self):
        fluid = self.doc.getObject(self.assign(group="Fluid").created[0].identifier)
        duct = self.doc.getObject(self.assign(group="Duct", parent="Fluid", label="Inlet duct").created[0].identifier)
        self.assertEqual((fluid.Group, duct.Label), ([duct], "Inlet duct"))

    def test_files_container_members_into_a_folder_inside_that_container(self):
        from foamcad.cad.handlers import GeometryError
        comp = self.doc.addObject("App::Part", "Comp")
        owned = comp.addObject
        comp.addObject = lambda obj: (owned(obj), setattr(obj, "getParentGeoFeatureGroup", lambda: comp))
        link = self.doc.addObject("App::Link", "Link")
        comp.addObject(link)
        ctx = self.assign(group="M1_Rotating", objects=["Link"])
        folder = self.doc.getObject(ctx.created[0].identifier)
        self.assertEqual((folder.Group, folder in comp.Group), ([link], True))
        # BUG-076: the label now resolves inside the objects' own container, so
        # a root body gets its own root folder; naming the component's folder
        # explicitly still refuses the cross-container move.
        with self.assertRaisesRegex(GeometryError, "within one container"):
            self.assign(group=folder.Name, objects=["Box"])
        root = self.doc.getObject(self.assign(group="M1_Rotating", objects=["Box"]).created[0].identifier)
        self.assertEqual((root.Group, root in comp.Group), ([self.box], False))

    def test_refusals(self):
        from foamcad.cad.handlers import GeometryError
        outer = self.assign(group="Outer").created[0].identifier
        self.assign(group="Inner", parent="Outer")
        body = self.doc.addObject("PartDesign::Body", "Body")
        feature = self.doc.addObject("PartDesign::Pad", "Pad")
        feature.getParentGeoFeatureGroup = lambda: body
        for params, text in (
            ({"group": "Outer", "parent": "Inner"}, "cyclic"),
            ({"group": "Inner", "objects": [outer]}, "cyclic"),
            ({"group": "Box"}, "not a group"),
            ({"group": "Walls", "objects": ["Nope"]}, "no object named 'Nope'"),
            ({"group": "Walls", "parent": "Missing"}, "no parent group"),
            ({"group": "Walls", "objects": ["Pad"]}, "belongs to Body"),
        ):
            with self.subTest(params=params), self.assertRaisesRegex(GeometryError, text):
                self.assign(**params)


class VisibilityAndComponentTests(unittest.TestCase):
    """BUG-003: show/hide/isolate and components through the facade."""

    def setUp(self):
        self.doc = FolderDoc()
        self.outer = self.doc.addObject("Part::Cylinder", "Outer")
        self.inner = self.doc.addObject("Part::Cylinder", "Inner")
        self.wall = self.doc.addObject("Part::Cut", "Wall")
        self.fluid = self.doc.addObject("Part::Cylinder", "Fluid")
        for obj in (self.outer, self.inner, self.wall, self.fluid):
            obj.Shape, obj.OutList, obj.Visibility = object(), [], True
        self.wall.OutList = [self.outer, self.inner]
        self.outer.InList.append(self.wall)
        self.inner.InList.append(self.wall)
        self.folder = self.doc.addObject("App::DocumentObjectGroup", "Walls")
        self.folder.OutList, self.folder.Visibility = [self.wall], False
        self.folder.addObject(self.wall)

    def run_op(self, handler, op, **params):
        ctx = context(self.doc, op, **params)
        handler(ctx)
        return ctx

    def test_showing_a_folder_keeps_consumed_operands_hidden(self):
        # BUG-002: the Cut is filed with its Base and Tool, which the folder show turns on with the rest. BUG-4586:
        # an operand outside the shown tree that the user showed on its own is left shown.
        for operand in (self.outer, self.inner):
            operand.Visibility = False
            self.folder.addObject(operand)
        self.run_op(set_visibility, "CAD.VISIBILITY.SET", objects=["Walls"], visible=True)
        self.assertEqual([o.Visibility for o in (self.folder, self.wall, self.outer, self.inner)],
                         [True, True, False, False])

    def test_a_named_operand_stays_shown_beside_its_result(self):
        # BUG-045: showing [Fuselage, Window_Patches] hid the Fuselage again as
        # an operand below the window cut, so the airliner lost its fuselage.
        self.inner.Visibility = self.outer.Visibility = False  # the Cut hid its operands
        self.run_op(set_visibility, "CAD.VISIBILITY.SET", objects=["Inner", "Wall"], visible=True)
        self.assertEqual([o.Visibility for o in (self.wall, self.inner, self.outer)], [True, True, False])

    def test_hiding_a_layer_hides_its_members(self):
        # BUG-2964: a drafting layer files its members in Group; headless they stayed shown.
        layer = self.doc.addObject("App::FeaturePython", "LayerV")
        layer.Proxy, layer.Visibility, layer.OutList = types.SimpleNamespace(Type="Layer"), True, []
        layer.Group = [self.fluid]
        self.run_op(set_visibility, "CAD.VISIBILITY.SET", objects=["LayerV"], visible=False)
        self.assertEqual((layer.Visibility, self.fluid.Visibility, self.outer.Visibility), (False, False, True))
        self.run_op(set_visibility, "CAD.VISIBILITY.SET", objects=["LayerV"], visible=True)
        self.assertEqual((layer.Visibility, self.fluid.Visibility), (True, True))

    def test_isolate_hides_every_other_body(self):
        ctx = self.run_op(set_visibility, "CAD.VISIBILITY.SET", objects=["Wall"], isolate=True)
        self.assertEqual((self.wall.Visibility, self.fluid.Visibility, self.folder.Visibility),
                         (True, False, True))
        self.assertIn("Fluid", ctx.artifacts[0].payload["hidden"])

    def test_isolate_hides_and_records_an_operand_the_user_showed(self):
        # BUG-5040: a shown operand filled the hole of the isolated Cut. Recorded, so Exit Isolation brings it back;
        # an operand that was hidden is not named, so it stays hidden.
        self.inner.Visibility = False
        other = self.doc.addObject("Part::Cut", "Wall2")
        plug = self.doc.addObject("Part::Cylinder", "Plug")
        for obj in (other, plug):
            obj.Shape, obj.OutList, obj.Visibility = object(), [], True
        other.OutList = [plug]
        plug.InList.append(other)
        ctx = self.run_op(set_visibility, "CAD.VISIBILITY.SET", objects=["Wall"], isolate=True)
        self.assertEqual([o.Visibility for o in (self.wall, self.outer, self.inner, other, plug)],
                         [True, False, False, False, False])
        hidden = ctx.artifacts[0].payload["hidden"]
        self.assertTrue({"Outer", "Wall2", "Plug"} <= set(hidden), hidden)
        self.assertNotIn("Inner", hidden)
        self.assertIn("object:Outer", [str(ref) for ref in ctx.modified])

    def test_isolate_hides_joint_markers_of_hidden_occurrences(self):
        # BUG-034: grounded-joint locks drew over an isolated fluid.
        joints = self.doc.addObject("Assembly::JointGroup", "Joints")
        joints.Visibility = True
        self.run_op(set_visibility, "CAD.VISIBILITY.SET", objects=["Fluid"], isolate=True)
        self.assertFalse(joints.Visibility)

    def test_visibility_is_written_with_no_modify_lifted(self):
        # BUG-2507: Visibility carries NoModify, so a write with it set opened no undo step for the command.
        log = []
        self.wall.setPropertyStatus = lambda name, status: log.append((name, status, self.wall.Visibility))
        self.run_op(set_visibility, "CAD.VISIBILITY.SET", objects=["Wall"], visible=False)
        self.assertEqual(log, [("Visibility", "-NoModify", True), ("Visibility", "NoModify", False)])

    def test_hiding_a_folder_hides_its_members(self):
        self.run_op(set_visibility, "CAD.VISIBILITY.SET", objects=["Walls"], visible=False)
        self.assertEqual((self.folder.Visibility, self.wall.Visibility, self.fluid.Visibility),
                         (False, False, True))

    def test_component_takes_the_body_and_its_operands(self):
        ctx = self.run_op(create_component, "CAD.COMPONENT.CREATE", label="Duct wall", objects=["Wall"])
        part = self.doc.getObject(ctx.created[0].identifier)
        self.assertEqual((part.TypeId, part.Label), ("App::Part", "Duct wall"))
        self.assertEqual(part.Group, [self.wall, self.outer, self.inner])
        self.assertEqual(self.folder.Group, [part])

    def test_component_is_not_a_body(self):
        # BUG-005: a Part's Shape compounds its members, so counting it named every face twice.
        from foamcad.facade.dispatch import top_level_objects
        part = self.doc.getObject(self.run_op(create_component, "CAD.COMPONENT.CREATE",
                                              label="Duct wall", objects=["Wall"]).created[0].identifier)
        part.Shape = object()
        names = [obj.Name for obj in top_level_objects(self.doc)]
        self.assertIn("Wall", names)
        self.assertNotIn(part.Name, names)

    def test_refusals(self):
        from foamcad.cad.handlers import GeometryError
        for handler, op, params, text in (
            (set_visibility, "CAD.VISIBILITY.SET", {"objects": ["Wall"], "visible": False, "isolate": True}, "cannot hide"),
            (set_visibility, "CAD.VISIBILITY.SET", {"objects": []}, "at least one"),
            (set_visibility, "CAD.VISIBILITY.SET", {"objects": ["Wall"], "visible": "yes"}, "true or false"),
            (create_component, "CAD.COMPONENT.CREATE", {"label": "Walls", "objects": ["Fluid"]}, "is taken"),
            (create_component, "CAD.COMPONENT.CREATE", {"label": "C", "objects": ["Walls"]}, "is a container"),
        ):
            with self.subTest(op=op, params=params), self.assertRaisesRegex(GeometryError, text):
                self.run_op(handler, op, **params)


class AppearanceTests(unittest.TestCase):
    """BUG-043: colour and transparency through the facade, headless and in the GUI."""

    def setUp(self):
        self.doc = FolderDoc()
        self.wing = self.doc.addObject("Part::Loft", "Wing")
        self.tail = self.doc.addObject("Part::Loft", "Tail")
        self.folder = self.doc.addObject("App::DocumentObjectGroup", "Airframe")
        self.folder.addObject(self.tail)
        for obj in (self.wing, self.tail):
            obj.Shape = object()
            obj.addProperty = self._add_property(obj)

    @staticmethod
    def _add_property(obj):
        def add(type_id, name, group, doc, attr):
            obj.added = getattr(obj, "added", []) + [(type_id, name, attr)]
            setattr(obj, name, None)
        return add

    def run_op(self, **params):
        ctx = context(self.doc, "CAD.APPEARANCE.SET", **params)
        set_appearance(ctx)
        return ctx

    def test_hex_colour_is_stored_on_the_body_without_touching_it(self):
        ctx = self.run_op(objects=["Wing"], color="#FFFFFF")
        self.assertEqual(self.wing.FoamCADColor, (1.0, 1.0, 1.0))
        self.assertEqual(self.wing.FoamCADTransparency, 0)
        self.assertEqual({attr for _, _, attr in self.wing.added}, {8 | 16})
        self.assertEqual([ref.identifier for ref in ctx.modified], ["Wing"])

    def test_folder_colours_its_bodies_and_mirrors_to_the_view(self):
        self.tail.ViewObject = types.SimpleNamespace(ShapeColor=(0.8, 0.8, 0.8, 0.0), Transparency=0)
        ctx = self.run_op(objects=["Airframe"], color=[0, 90, 200], transparency=20)
        self.assertEqual(ctx.artifacts[0].payload["bodies"], ["Tail"])
        self.assertEqual(self.tail.ViewObject.ShapeColor, (0.0, 90 / 255, 200 / 255))
        self.assertEqual(self.tail.ViewObject.Transparency, 20)
        self.assertFalse(hasattr(self.wing, "FoamCADColor"))

    def test_transparency_alone_keeps_the_shown_colour(self):
        self.wing.ViewObject = types.SimpleNamespace(ShapeColor=(0.2, 0.4, 0.6, 0.0), Transparency=0)
        self.run_op(objects=["Wing"], transparency=50)
        self.assertEqual((self.wing.FoamCADColor, self.wing.FoamCADTransparency), ((0.2, 0.4, 0.6), 50))

    def test_inspection_reports_the_stored_colour(self):
        from foamcad.agent.inspection import inspect_document
        self.run_op(objects=["Wing"], color="#0000FF", transparency=10)
        objects = {o["id"]: o for o in inspect_document(self.doc)["objects"]}
        self.assertEqual(objects["Wing"]["appearance"], {"color": [0.0, 0.0, 1.0], "transparency": 10})
        self.assertNotIn("appearance", objects["Tail"])

    @staticmethod
    def _view(color=(0.8, 0.8, 0.8)):
        view = types.SimpleNamespace(ShapeColor=color, Transparency=0)
        view.addProperty = lambda type_id, name, group, doc, attr: setattr(view, name, None)
        return view

    def test_a_shown_colour_is_not_reapplied_over_a_native_change(self):
        """BUG-051: the open/activation re-apply must not undo a later native colour."""
        from foamcad.cad.assembly_operations import apply_appearance
        self.wing.ViewObject = view = self._view()
        self.run_op(objects=["Wing"], color="#00FF00")
        self.assertEqual((view.FoamCADShownColor, view.FoamCADShownTransparency),
                         ((0.0, 1.0, 0.0), 0))
        view.ShapeColor = (0.0, 0.0, 1.0)  # native Set Appearance
        self.assertEqual(apply_appearance([self.wing]), [])
        self.assertEqual(view.ShapeColor, (0.0, 0.0, 1.0))

    def test_a_stored_colour_not_yet_shown_is_applied(self):
        from foamcad.cad.assembly_operations import apply_appearance
        self.run_op(objects=["Wing"], color="#FF0000")  # headless: no view provider
        self.wing.ViewObject = view = self._view()
        self.assertEqual(apply_appearance([self.wing]), ["Wing"])
        self.assertEqual((view.ShapeColor, view.FoamCADShownColor), ((1.0, 0.0, 0.0),) * 2)
        self.wing.FoamCADColor = (0.0, 0.0, 1.0)  # stored again headless since
        self.assertEqual(apply_appearance([self.wing]), ["Wing"])
        self.assertEqual(view.ShapeColor, (0.0, 0.0, 1.0))

    def test_inspection_reports_a_native_colour_change(self):
        """ISSUE-37: after a native Set Appearance the report follows the screen."""
        from foamcad.agent.inspection import inspect_document
        self.wing.ViewObject = view = self._view()
        self.run_op(objects=["Wing"], color="#00FF00", transparency=10)
        view.Transparency = 10
        objects = {o["id"]: o for o in inspect_document(self.doc)["objects"]}
        self.assertEqual(objects["Wing"]["appearance"], {"color": [0.0, 1.0, 0.0], "transparency": 10})
        view.ShapeColor, view.Transparency = (0.0, 0.0, 1.0), 30  # native Set Appearance
        objects = {o["id"]: o for o in inspect_document(self.doc)["objects"]}
        self.assertEqual(objects["Wing"]["appearance"], {
            "color": [0.0, 0.0, 1.0], "transparency": 30, "source": "view",
            "stored": {"color": [0.0, 1.0, 0.0], "transparency": 10}})
        self.assertEqual(self.wing.FoamCADColor, (0.0, 1.0, 0.0))  # the model is not changed

    def test_transparency_alone_after_a_native_colour_keeps_that_colour(self):
        self.wing.ViewObject = view = self._view()
        self.run_op(objects=["Wing"], color="#00FF00")
        view.ShapeColor = (0.0, 0.0, 1.0)  # native Set Appearance
        self.run_op(objects=["Wing"], transparency=40)
        self.assertEqual((self.wing.FoamCADColor, view.ShapeColor), ((0.0, 0.0, 1.0),) * 2)
        self.assertEqual(view.Transparency, 40)

    def test_setting_the_same_colour_again_beats_a_native_change(self):
        self.wing.ViewObject = view = self._view()
        self.run_op(objects=["Wing"], color="#00FF00")
        view.ShapeColor = (0.0, 0.0, 1.0)
        self.run_op(objects=["Wing"], color="#00FF00")
        self.assertEqual(view.ShapeColor, (0.0, 1.0, 0.0))

    def test_repeat_reports_no_change(self):
        self.run_op(objects=["Wing"], color=[0.5, 0.5, 0.5])
        ctx = self.run_op(objects=["Wing"], color=[0.5, 0.5, 0.5])
        self.assertEqual((ctx.modified, ctx.artifacts[0].payload["changed"]), ([], []))

    def test_refusals(self):
        from foamcad.cad.handlers import GeometryError
        empty = self.doc.addObject("App::DocumentObjectGroup", "Empty")
        for params, text in (
            ({"objects": ["Wing"]}, "color, transparency or both"),
            ({"objects": ["Wing"], "color": "white"}, "is not '#RRGGBB'"),
            ({"objects": ["Wing"], "color": [300, 0, 0]}, "is not '#RRGGBB'"),
            ({"objects": ["Wing"], "color": [True, 0, 0]}, "is not '#RRGGBB'"),
            ({"objects": ["Wing"], "transparency": 101}, "0-100"),
            ({"objects": ["Wing"], "transparency": 0.5}, "0-100"),
            ({"objects": [empty.Name], "color": "#000000"}, "no bodies to colour"),
        ):
            with self.subTest(params=params), self.assertRaisesRegex(GeometryError, text):
                self.run_op(**params)


class PartMetadataTests(unittest.TestCase):
    """BUG-048: part number, revision, material and fidelity for the BOM."""

    def setUp(self):
        self.doc = Doc()
        self.arm = self.doc.addObject("Part::Feature", "Arm")
        self.arm.addProperty = self._add_property(self.arm)
        self.link = self.doc.addObject("App::Link", "Arm001")
        self.link.LinkedObject = self.arm

    @staticmethod
    def _add_property(obj):
        def add(type_id, name, group, doc, attr):
            obj.added = getattr(obj, "added", []) + [(type_id, name, group)]
            setattr(obj, name, "")
        return add

    def run_op(self, **params):
        ctx = context(self.doc, "CAD.PART.METADATA.SET", **params)
        set_part_metadata(ctx)
        return ctx

    def test_occurrence_writes_the_linked_part_and_only_given_fields(self):
        ctx = self.run_op(objects=["Arm001"], part_number="QC-ARM-001", fidelity="DESIGNED_REFERENCE")
        self.assertEqual(self.arm.FoamCADPartNumber, "QC-ARM-001")
        self.assertEqual(self.arm.FoamCADFidelity, "DESIGNED_REFERENCE")
        self.assertFalse(hasattr(self.arm, "FoamCADMaterial"))
        self.assertEqual({group for *_, group in self.arm.added}, {"FoamCAD BOM"})
        self.assertEqual([ref.identifier for ref in ctx.modified], ["Arm"])
        again = self.run_op(objects=["Arm", "Arm001"], part_number="QC-ARM-001")
        self.assertEqual(again.modified, [])

    def test_refusals(self):
        from foamcad.cad.handlers import GeometryError
        for params, text in (({"objects": ["Arm"]}, "at least one"),
                             ({"objects": ["Arm"], "fidelity": "GUESS"}, "not one of"),
                             ({"objects": [], "revision": "A"}, "at least one object")):
            with self.subTest(params=params), self.assertRaisesRegex(GeometryError, text):
                self.run_op(**params)


class RenameTests(unittest.TestCase):
    """BUG-089: CAD.ASSEMBLY.RENAME relabels joints as well as occurrences."""

    def setUp(self):
        self.doc = Doc()
        self.assembly = self.doc.addObject("Assembly::AssemblyObject", "Assembly")
        self.joints = self.doc.addObject("Assembly::JointGroup", "Joints")
        self.joint = self.doc.addObject("App::FeaturePython", "Joint")
        self.joint.Label = "J_M1_MOT_BearingFixed_01"
        self.link = self.doc.addObject("App::Link", "Link")
        self.loose = self.doc.addObject("Part::Feature", "Loose")
        self.joints.Group.append(self.joint)
        self.assembly.Group += [self.joints, self.link]

    def rename(self, **params):
        ctx = context(self.doc, "CAD.ASSEMBLY.RENAME", assembly="Assembly", **params)
        rename_occurrence(ctx)
        return ctx

    def test_renames_a_joint_keeping_its_name(self):
        ctx = self.rename(target="Joint", label=" J_M1_MOT_BearingBall_01 ")
        self.assertEqual((self.joint.Name, self.joint.Label), ("Joint", "J_M1_MOT_BearingBall_01"))
        self.assertEqual([ref.identifier for ref in ctx.modified], ["Joint"])

    def test_renames_an_occurrence(self):
        self.rename(target="Link", label="Motor_M1")
        self.assertEqual(self.link.Label, "Motor_M1")

    def test_same_label_is_a_no_op_not_a_clash(self):
        self.rename(target="Joint", label="J_M1_MOT_BearingFixed_01")
        self.assertEqual(self.joint.Label, "J_M1_MOT_BearingFixed_01")

    def test_refusals(self):
        from foamcad.cad.handlers import GeometryError
        for params, text in (({"target": "Joint", "label": "  "}, "cannot be empty"),
                             ({"target": "Joint", "label": "Link"}, "taken by another object"),
                             ({"target": "Loose", "label": "X"}, "not a direct occurrence"),
                             ({"target": "Nope", "label": "X"}, "no object named 'Nope'")):
            with self.subTest(params=params), self.assertRaisesRegex(GeometryError, text):
                self.rename(**params)
        self.assertEqual(self.joint.Label, "J_M1_MOT_BearingFixed_01")



class IndependentCopyNameTests(unittest.TestCase):
    """BUG-2796: COPY.INDEPENDENT `name` names the new occurrence (Name and Label), not the copied part."""

    def setUp(self):
        from foamcad.cad import assembly_operations as AO

        self.AO = AO
        self.doc = Doc()
        foamcad = types.ModuleType("FoamApp")
        foamcad.listDocuments = lambda: {self.doc.Name: self.doc}
        foamcad.getActiveTransaction = lambda: None  # read by the merge observer, when an earlier test started it
        modules = patch_modules({"FoamApp": foamcad})
        modules.start()
        self.addCleanup(modules.stop)
        create_assembly(context(self.doc, "CAD.ASSEMBLY.CREATE", name="Asm"))
        self.assembly = self.doc.getObject("Asm")
        self.source = self.doc.addObject("Part::Box", "PartD")
        self.source.Document = self.doc
        self.source.Shape = types.SimpleNamespace(isNull=lambda: False, isValid=lambda: True)
        self.original = self.assembly.newObject("App::Link", "LD")
        self.original.Document = self.doc
        self.original.LinkedObject = self.source
        self.original.Placement = "placement"

        def clone(ctx, source):
            copy = self.doc.addObject("Part::Box", "PartD001")
            copy.Label = "PartD001"
            return copy, [copy]

        for name, value in (("_clone_definition", clone), ("_copyable_definition_closure", lambda ctx, s: None),
                            ("_linked_definition", lambda occ: occ.LinkedObject)):
            stub = patch.object(AO, name, value)
            stub.start()
            self.addCleanup(stub.stop)

    def copy(self, **params):
        ctx = context(self.doc, "CAD.ASSEMBLY.COPY.INDEPENDENT", assembly="Asm", target="LD", **params)
        self.AO.independent_copy(ctx)
        return ctx

    def test_name_names_the_occurrence_and_the_definition_keeps_its_source_label(self):
        self.copy(name="LDcopy")
        link = next(o for o in self.assembly.Group if o.Name == "LDcopy")
        self.assertEqual(link.Label, "LDcopy")
        self.assertEqual(link.LinkedObject.Label, "PartD independent")

    def test_without_a_name_the_occurrence_is_auto_named(self):
        self.copy()
        link = next(o for o in self.assembly.Group if o.Name == "LDIndependent")
        self.assertEqual(link.Label, "LD independent")

    def test_a_taken_name_is_refused(self):
        with self.assertRaisesRegex(Exception, "taken"):
            self.copy(name="PartD")

if __name__ == "__main__":
    unittest.main()
