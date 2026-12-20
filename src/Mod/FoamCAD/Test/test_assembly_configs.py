"""Unit coverage for CAD.ASSEMBLY.CONFIG.* and CAD.ASSEMBLY.EXPLODE (plain CPython)."""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import json
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import assembly_configs as configs  # noqa: E402
from foamcad.facade import params as declared  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


class Vector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, other):
        return Vector(self.x + other.x, self.y + other.y, self.z + other.z)

    def __sub__(self, other):
        return Vector(self.x - other.x, self.y - other.y, self.z - other.z)

    def __mul__(self, k):
        return Vector(self.x * k, self.y * k, self.z * k)

    def __iter__(self):
        return iter((self.x, self.y, self.z))


class Rotation:
    def __init__(self, *q):
        self.Q = tuple(float(v) for v in q) if q else (0.0, 0.0, 0.0, 1.0)


class Placement:
    def __init__(self, base=None, rotation=None):
        self.Base = base or Vector()
        self.Rotation = rotation or Rotation()


def foamcad_stub(doc):
    module = types.ModuleType("FoamApp")
    module.Vector, module.Rotation, module.Placement = Vector, Rotation, Placement
    module.listDocuments = lambda: {doc.Name: doc}
    return module


class Obj:
    def __init__(self, name, type_id="Part::Feature", placement=True):
        self.Name = self.Label = name
        self.TypeId = type_id
        self.Group = []
        self.InList = []
        self.Visibility = True
        self.Shape = None
        self.purged = 0
        if placement:
            self.Placement = Placement()

    def isDerivedFrom(self, kind):
        return kind == self.TypeId

    def addProperty(self, _type, name, _group, _doc, _flags):
        setattr(self, name, "")

    def purgeTouched(self):
        self.purged += 1


class Doc:
    Name = "Test"

    def __init__(self, *objects):
        self.Objects = list(objects)

    def getObject(self, name):
        return next((obj for obj in self.Objects if obj.Name == name), None)


def context(doc, operation, **params):
    command = Command(operation, Actor.USER, Source.API, SemanticId.new(IdKind.REVISION),
                      operation + "-test", params)
    return HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                          regions=types.SimpleNamespace(), policy=types.SimpleNamespace(),
                          document=doc)


# Resolved at call time: the handlers import these lazily, and other suites in a
# full discover run may re-import foamcad modules, so class identity must match
# whatever sys.modules holds when the handler runs.
def Quantity(value, unit):  # noqa: N802
    from foamcad.facade.envelope import Quantity as current
    return current(value, unit)


def geometry_error():
    from foamcad.cad.handlers import GeometryError
    return GeometryError


def mm(*values):
    return [Quantity(float(v), "mm") for v in values]


class AssemblyConfigTests(unittest.TestCase):
    def setUp(self):
        self.assembly = Obj("Assembly", "Assembly::AssemblyObject")
        self.joints = Obj("Joints", "Assembly::JointGroup", placement=False)
        self.frame = Obj("Frame", "App::Link")
        self.rotor = Obj("Rotor", "App::Link")
        self.rotor.Placement = Placement(Vector(10, 0, 5))
        self.origin = Obj("Origin", "App::Origin")
        self.assembly.Group = [self.origin, self.frame, self.rotor, self.joints]
        self.doc = Doc(self.assembly, self.joints, self.frame, self.rotor, self.origin)
        # Only the FoamCAD key: patch.dict(sys.modules) would drop every module
        # first imported during the test when it restores.
        missing = object()
        previous = sys.modules.get("FoamApp", missing)
        sys.modules["FoamApp"] = foamcad_stub(self.doc)
        self.addCleanup(lambda: sys.modules.pop("FoamApp", None) if previous is missing
                        else sys.modules.__setitem__("FoamApp", previous))

    def run_op(self, operation, **params):
        ctx = context(self.doc, operation, assembly="Assembly", **params)
        configs.HANDLERS[operation](ctx)
        return ctx

    def test_scope_skips_origin_and_placement_scope_skips_groups(self):
        self.assertEqual([o.Name for o in configs.scope(self.assembly)],
                         ["Frame", "Rotor", "Joints"])
        self.assertEqual([o.Name for o in configs.movable(self.assembly)], ["Frame", "Rotor"])

    def test_save_captures_current_visibility_and_apply_restores_it(self):
        self.rotor.Visibility = False
        self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="Frame only", description="d",
                    metadata={"rotor": {"axis": [0, 0, 1], "sign": -1}})
        self.rotor.Visibility = True
        self.frame.Visibility = False
        ctx = self.run_op("CAD.ASSEMBLY.CONFIG.APPLY", name="Frame only")
        self.assertTrue(self.frame.Visibility)
        self.assertFalse(self.rotor.Visibility)
        payload = ctx.artifacts[-1].payload
        self.assertEqual(payload["metadata"], {"rotor": {"axis": [0, 0, 1], "sign": -1}})
        stored = json.loads(getattr(self.assembly, configs.PROPERTY))
        self.assertEqual(stored["active"], "Frame only")

    def test_explicit_visible_list_hides_everything_else(self):
        self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="Rotor", visible=["Rotor"])
        row = configs.stored(self.assembly)["configurations"][0]
        self.assertEqual(row["visible"], ["Rotor"])
        self.assertEqual(sorted(row["hidden"]), ["Frame", "Joints"])
        self.run_op("CAD.ASSEMBLY.CONFIG.APPLY", name="Rotor")
        self.assertEqual((self.frame.Visibility, self.rotor.Visibility, self.joints.Visibility),
                         (False, True, False))

    def test_refusals(self):
        with self.assertRaisesRegex(geometry_error(), "no configuration 'Nope'.*stored: none"):
            self.run_op("CAD.ASSEMBLY.CONFIG.APPLY", name="Nope")
        with self.assertRaisesRegex(geometry_error(), "not a member"):
            self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="A", visible=["Ghost"])
        with self.assertRaisesRegex(geometry_error(), "JSON"):
            self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="A", metadata={"x": object()})
        with self.assertRaisesRegex(geometry_error(), "non-empty"):
            self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="  ")
        self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="A")
        with self.assertRaisesRegex(geometry_error(), "overwrite=true"):
            self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="A")
        self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="A", overwrite=True, description="new")
        self.assertEqual(configs.stored(self.assembly)["configurations"][0]["description"], "new")
        with self.assertRaisesRegex(geometry_error(), "already assembled"):
            self.run_op("CAD.ASSEMBLY.CONFIG.APPLY")
        with self.assertRaisesRegex(geometry_error(), "moves"):
            self.run_op("CAD.ASSEMBLY.EXPLODE", name="E")

    def test_explode_stores_without_moving_then_apply_and_restore_exactly(self):
        before = configs.pack(self.rotor.Placement)
        ctx = self.run_op("CAD.ASSEMBLY.EXPLODE", name="Exploded",
                          moves=[{"object": "Rotor", "offset": mm(0, 0, 40)}])
        self.assertEqual(configs.pack(self.rotor.Placement), before)  # left assembled
        self.assertEqual(ctx.artifacts[-1].payload["moved"], ["Rotor"])
        self.run_op("CAD.ASSEMBLY.CONFIG.APPLY", name="Exploded")
        self.assertEqual(configs.pack(self.rotor.Placement)[:3], [10.0, 0.0, 45.0])
        self.assertGreater(self.rotor.purged, 0)
        self.assertEqual(configs.stored(self.assembly)["assembled"]["Rotor"], before)
        # A second explode while exploded starts from the assembled pose.
        self.run_op("CAD.ASSEMBLY.EXPLODE", name="Exploded", overwrite=True,
                    moves=[{"objects": ["Rotor"], "offset": mm(5, 0, 0)}])
        row = configs.stored(self.assembly)["configurations"][0]
        self.assertEqual(row["placements"]["Rotor"][:3], [15.0, 0.0, 5.0])
        self.run_op("CAD.ASSEMBLY.CONFIG.APPLY")  # name-less: back to assembled
        self.assertEqual(configs.pack(self.rotor.Placement), before)
        self.assertIsNone(configs.stored(self.assembly)["assembled"])

    def test_display_config_after_explode_restores_assembled_placements(self):
        self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="All")
        before = configs.pack(self.rotor.Placement)
        self.run_op("CAD.ASSEMBLY.EXPLODE", name="E", apply=True,
                    moves=[{"object": "Rotor", "offset": mm(0, 0, 40)}])
        self.assertNotEqual(configs.pack(self.rotor.Placement), before)
        self.run_op("CAD.ASSEMBLY.CONFIG.APPLY", name="All")
        self.assertEqual(configs.pack(self.rotor.Placement), before)

    def test_exploded_state_is_reasserted_after_a_resolve_until_collapsed(self):
        """BUG-067: the observer re-applies it; a pose edit collapses first."""
        before = configs.pack(self.rotor.Placement)
        self.run_op("CAD.ASSEMBLY.EXPLODE", name="E", apply=True,
                    moves=[{"object": "Rotor", "offset": mm(0, 0, 40)}])
        exploded = configs.pack(self.rotor.Placement)
        self.run_op("CAD.ASSEMBLY.CONFIG.DELETE", name="E")  # the state outlives its row
        self.assembly.Document = self.doc
        observer = configs.ExplodedStateObserver()
        self.rotor.Placement = configs.unpack(before)  # what Assembly execute() does
        observer.slotRecomputedObject(self.rotor)  # not an assembly: ignored
        self.assertEqual(configs.pack(self.rotor.Placement), before)
        observer.slotRecomputedObject(self.assembly)
        self.assertEqual(configs.pack(self.rotor.Placement), exploded)
        self.doc.Transacting = True  # undo/redo restore members themselves
        self.rotor.Placement = configs.unpack(before)
        observer.slotRecomputedObject(self.assembly)
        self.assertEqual(configs.pack(self.rotor.Placement), before)
        self.doc.Transacting = False
        observer.slotRecomputedObject(self.assembly)

        calls = []
        place = configs.guard({"CAD.ASSEMBLY.PLACE": lambda ctx: calls.append(
            configs.pack(self.rotor.Placement)), "CAD.MEASURE": len})
        self.assertIs(place["CAD.MEASURE"], len)  # only pose edits are wrapped
        self.rotor.InListRecursive = [self.assembly]
        ctx = context(self.doc, "CAD.ASSEMBLY.PLACE", target="Rotor")
        place["CAD.ASSEMBLY.PLACE"](ctx)
        self.assertEqual(calls, [before])  # the handler saw the assembled pose
        self.assertIsNone(configs.exploded_target(self.assembly))
        self.assertEqual(ctx.artifacts[-1].payload["operation"], "collapse")
        observer.slotRecomputedObject(self.assembly)  # collapsed: nothing to re-apply
        self.assertEqual(configs.pack(self.rotor.Placement), before)

    def test_a_place_to_the_assembled_pose_while_exploded_is_a_change(self):
        """BUG-067 vs BUG-4232: PLACE to where the part sits once collapsed sets the D20 no-change note, but the
        collapse moved the parts, so the guard drops the note and the collapse commits (was rolled back, the
        assembly stayed exploded: assembly_config_native_check 33/8)."""
        before = configs.pack(self.rotor.Placement)
        self.run_op("CAD.ASSEMBLY.EXPLODE", name="E", apply=True,
                    moves=[{"object": "Rotor", "offset": mm(0, 0, 40)}])
        self.rotor.InListRecursive = [self.assembly]

        def already_there(ctx):
            ctx.no_change = "CAD.ASSEMBLY.PLACE: No change: Rotor is already at these values"

        place = configs.guard({"CAD.ASSEMBLY.PLACE": already_there})
        ctx = context(self.doc, "CAD.ASSEMBLY.PLACE", target="Rotor")
        place["CAD.ASSEMBLY.PLACE"](ctx)
        self.assertEqual(ctx.no_change, "")
        self.assertEqual(configs.pack(self.rotor.Placement), before)
        self.assertIsNone(configs.exploded_target(self.assembly))
        ctx = context(self.doc, "CAD.ASSEMBLY.PLACE", target="Rotor")  # assembled now: the note stands
        place["CAD.ASSEMBLY.PLACE"](ctx)
        self.assertIn("No change", ctx.no_change)

    def test_stock_edit_mode_collapses_only_part_moving_tools(self):
        """ISSUE-33: activating the assembly or transforming a member collapses it."""
        self.assertEqual(configs.exploded_for_edit(self.assembly), [])  # assembled: nothing
        self.run_op("CAD.ASSEMBLY.EXPLODE", name="E", apply=True,
                    moves=[{"object": "Rotor", "offset": mm(0, 0, 40)}])
        sketch = Obj("Sketch", "Sketcher::SketchObject")
        for obj in (self.rotor, sketch, self.joints):
            obj.InListRecursive = [self.assembly]
        self.assertEqual(configs.exploded_for_edit(self.assembly), [self.assembly])  # drag / joints
        self.assertEqual(configs.exploded_for_edit(self.rotor), [self.assembly])  # Std_TransformManip
        self.assertEqual(configs.exploded_for_edit(sketch), [])  # a sketch edit moves no part
        self.assertEqual(configs.exploded_for_edit(self.joints), [])
        self.assertEqual(configs.exploded_for_edit(None), [])
        self.run_op("CAD.ASSEMBLY.CONFIG.APPLY")  # what the GUI guard invokes: collapse
        self.assertEqual(configs.exploded_for_edit(self.assembly), [])

    def test_list_and_delete(self):
        self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="A")
        self.run_op("CAD.ASSEMBLY.CONFIG.SAVE", name="B", placements=True)
        ctx = self.run_op("CAD.ASSEMBLY.CONFIG.LIST")
        payload = ctx.artifacts[-1].payload
        self.assertEqual(ctx.artifacts[-1].kind, "assembly_configurations")
        self.assertEqual([row["name"] for row in payload["configurations"]], ["A", "B"])
        self.assertEqual(payload["configurations"][1]["placements"], ["Frame", "Rotor"])
        self.run_op("CAD.ASSEMBLY.CONFIG.DELETE", name="A")
        self.assertEqual(configs.configuration_names(self.assembly), ["B"])
        with self.assertRaisesRegex(geometry_error(), "stored: 'B'"):
            self.run_op("CAD.ASSEMBLY.CONFIG.DELETE", name="A")

    def test_every_operation_is_declared(self):
        for operation in configs.HANDLERS:
            self.assertIn(operation, declared.DECLARED)
            self.assertEqual(declared.REFERENCES[operation]["assembly"], "object")


class ExplodeParamsTests(unittest.TestCase):
    def test_gui_values_map_to_facade_params(self):
        stubs = {"FoamApp": foamcad_stub(Doc()), "FoamGui": types.ModuleType("FoamGui")}
        try:
            with patch_modules(stubs):
                from Gui import commands_assembly_config as gui  # noqa: PLC0415
        except Exception as exc:  # noqa: BLE001 - GUI module needs FoamCAD's Qt stack
            self.skipTest(f"GUI module not importable here: {exc}")
        values = {"name": "E", "mode": gui.OFFSET, "factor": 0.5, "position_x": 0.0, "position_y": 0.0,
                  "position_z": 20.0, "show": True}
        params = gui.explode_params(values, ["Rotor"])
        self.assertEqual(params["moves"][0]["objects"], ["Rotor"])
        with self.assertRaises(ValueError):
            gui.explode_params(values, [])
        params = gui.explode_params({**values, "mode": gui.RADIAL}, [])
        self.assertEqual(params, {"name": "E", "factor": Quantity(0.5, "ratio")})
        # BUG-2866: EXPLODE's metadata key is the form's Notes (key=value; ...)
        params = gui.explode_params({**values, "mode": gui.RADIAL, "metadata": "revision=B; sheet = 3"}, [])
        self.assertEqual(params["metadata"], {"revision": "B", "sheet": "3"})
        self.assertIn("metadata", [f.name for f in gui.explode_fields(False)])
        with self.assertRaises(ValueError):
            gui.explode_params({**values, "metadata": "revision B"}, ["Rotor"])



class PositionedNamesTests(unittest.TestCase):  # M7 D-B055-3: Explode lines lists only what can draw
    def test_only_configurations_with_positions(self):
        data = {"configurations": [{"name": "Plate only", "placements": None},
                                   {"name": "Exploded", "placements": {"Rotor": [0, 0, 5]}}]}
        assembly = types.SimpleNamespace(**{configs.PROPERTY: json.dumps(data)})
        self.assertEqual(configs.configuration_names(assembly), ["Plate only", "Exploded"])
        self.assertEqual(configs.positioned_names(assembly), ["Exploded"])


if __name__ == "__main__":
    unittest.main()
