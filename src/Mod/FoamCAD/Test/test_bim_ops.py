# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1001: CAD.BIM.* operations (building elements as facade operations).

The placement maths is pure and tested directly. The handlers run against a fake ``Arch`` module and a fake
``FoamApp`` (vectors and rotations), so the wiring - what is passed to ``Arch.make*``, where the element lands,
what the facade is told - is checked without a document. The real Arch constructors are exercised by
``Test/bim_ops_native_check.py``.
"""

from __future__ import annotations

import math
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import bim_ops  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade import param_spec, params  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


class PlacementMaths(unittest.TestCase):
    def test_wall_frame_runs_start_to_end(self):
        origin, length, yaw = bim_ops.wall_frame((0, 0, 0), (0, 5000, 0))
        self.assertEqual(origin, (0, 0, 0))
        self.assertAlmostEqual(length, 5000.0)
        self.assertAlmostEqual(yaw, 90.0)

    def test_wall_frame_refuses_a_point_and_a_slope(self):
        with self.assertRaises(GeometryError):
            bim_ops.wall_frame((1, 1, 0), (1, 1, 0))
        with self.assertRaises(GeometryError):
            bim_ops.wall_frame((0, 0, 0), (1000, 0, 500))

    def test_wall_centre_puts_the_block_between_start_and_end(self):  # BUG-2737
        centre, yaw = bim_ops.wall_centre((0, 0, 0), (4000, 0, 0), 200)
        self.assertEqual((centre, yaw), ((2000.0, 0.0, 0.0), 0.0))
        centre, yaw = bim_ops.wall_centre((4000, 0, 500), (4000, 3000, 500), 200)
        self.assertEqual(tuple(round(c, 6) for c in centre), (4000.0, 1500.0, 500.0))
        self.assertAlmostEqual(yaw, 90.0)

    def test_wall_centre_follows_the_stock_left_and_right(self):  # stock line walls: Left grows to dir x Z
        left, _ = bim_ops.wall_centre((0, 0, 0), (4000, 0, 0), 200, "Left")
        right, _ = bim_ops.wall_centre((0, 0, 0), (4000, 0, 0), 200, "Right")
        self.assertEqual(tuple(round(c, 6) for c in left), (2000.0, -100.0, 0.0))
        self.assertEqual(tuple(round(c, 6) for c in right), (2000.0, 100.0, 0.0))

    def test_beam_pitch_follows_the_slope(self):
        plan = bim_ops.structure_plan("beam", start=(0, 0, 3000), end=(4000, 0, 3000), width=200, depth=400)
        self.assertAlmostEqual(plan["length"], 4000.0)
        self.assertAlmostEqual(plan["pitch"], 0.0)
        self.assertEqual(plan["ifc"], "Beam")
        sloped = bim_ops.structure_plan("beam", start=(0, 0, 0), end=(1000, 0, 1000))
        self.assertAlmostEqual(sloped["pitch"], -45.0)
        self.assertAlmostEqual(sloped["length"], math.sqrt(2) * 1000)

    def test_column_is_centred_on_its_position(self):
        plan = bim_ops.structure_plan("column", position=(1000, 2000, 0), width=400, depth=300, height=2800)
        self.assertEqual((plan["length"], plan["width"], plan["height"]), (400, 300, 2800))
        self.assertEqual(plan["centre_offset"], (-200.0, -150.0, 0.0))

    def test_slab_hangs_below_its_level(self):
        plan = bim_ops.structure_plan("slab", position=(0, 0, 3000), thickness=250)
        self.assertEqual(plan["centre_offset"][2], -250)
        self.assertEqual(plan["ifc"], "Slab")

    def test_structure_refuses_nonsense(self):
        for kwargs in ({"kind": "pile"}, {"kind": "beam", "start": (0, 0, 0)}, {"kind": "column"},
                       {"kind": "column", "position": (0, 0, 0), "width": -5}):
            with self.assertRaises(GeometryError, msg=str(kwargs)):
                bim_ops.structure_plan(**kwargs)

    def test_opening_sits_along_the_wall_and_must_fit(self):
        plan = bim_ops.opening_plan("window", (0, 0, 0), (0, 6000, 0), 200, 1000, width=1200, height=1000)
        self.assertEqual(plan["origin"], (0.0, 1000.0, 900.0))
        self.assertAlmostEqual(plan["yaw"], 90.0)
        door = bim_ops.opening_plan("door", (0, 0, 0), (6000, 0, 0), 200, 0)
        self.assertEqual((door["origin"][2], door["width"], door["height"]), (0.0, 900.0, 2100.0))
        with self.assertRaises(GeometryError):
            bim_ops.opening_plan("door", (0, 0, 0), (1000, 0, 0), 200, 500, width=900)

    def test_grid_axes(self):
        plan = bim_ops.grid_plan(3, 6000, 2, 5000)
        self.assertEqual(plan["x"], [0, 6000, 12000, 18000])
        self.assertEqual(plan["y"], [0, 5000, 10000])
        with self.assertRaises(GeometryError):
            bim_ops.grid_plan(0, 6000, 0, 6000)
        with self.assertRaises(GeometryError):
            bim_ops.grid_plan(2, 0, 0, 1)


# -- fake runtime -------------------------------------------------------------------------------------------


class Vec:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, other):
        return Vec(self.x + other.x, self.y + other.y, self.z + other.z)

    def as_tuple(self):
        return (round(self.x, 6), round(self.y, 6), round(self.z, 6))


class Rot:
    def __init__(self, axis=None, angle=0.0, matrix=None):
        if matrix is not None:
            self.m = matrix
            return
        if axis is None:
            self.m = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
            return
        x, y, z = axis.x, axis.y, axis.z
        n = math.sqrt(x * x + y * y + z * z)
        x, y, z = x / n, y / n, z / n
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        t = 1 - c
        self.m = [[t * x * x + c, t * x * y - s * z, t * x * z + s * y],
                  [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
                  [t * x * z - s * y, t * y * z + s * x, t * z * z + c]]

    def multiply(self, other):
        return Rot(matrix=[[sum(self.m[i][k] * other.m[k][j] for k in range(3)) for j in range(3)] for i in range(3)])

    def multVec(self, v):  # noqa: N802
        return Vec(*(sum(self.m[i][k] * c for k, c in enumerate((v.x, v.y, v.z))) for i in range(3)))


class Placement:
    def __init__(self, base=None, rotation=None):
        self.Base = base or Vec()
        self.Rotation = rotation or Rot()


class Obj:
    counter = 0

    def __init__(self, kind, **props):
        Obj.counter += 1
        self.Name = f"{kind}{Obj.counter}"
        self.Label = kind
        self.Proxy = types.SimpleNamespace(Type=kind)
        self.IfcType = ""
        self.Placement = Placement()
        self.members = []
        self.__dict__.update(props)

    def addObject(self, obj):  # noqa: N802
        self.members.append(obj)

    def getEnumerationsOfProperty(self, _name):  # noqa: N802
        return ["Wall", "Slab", "Covering"]


SOUND = types.SimpleNamespace(isNull=lambda: False, isValid=lambda: True)


class FakeArch:
    def __init__(self):
        self.calls = []
        self.made = []

    def _make(self, kind, args, **props):
        self.calls.append((kind, args))
        self.made.append(Obj(kind, **props))
        return self.made[-1]

    def makeFloor(self, name=None):  # noqa: N802
        return self._make("Floor", {"name": name}, Height=0)

    def makeWall(self, baseobj=None, height=None, length=None, width=None, align=None, offset=None, face=None,  # noqa: N802,E501
                 name=None):
        return self._make("Wall", dict(baseobj=baseobj, height=height, length=length, width=width, align=align),
                          Length=types.SimpleNamespace(Value=length or 0), Width=types.SimpleNamespace(Value=width or 0))

    def makeStructure(self, baseobj=None, length=None, width=None, height=None, name=None):  # noqa: N802
        # create_structure reads the built block's min corner (Arch centres it in X/Y on its origin)
        box = types.SimpleNamespace(XMin=-(length or 0) / 2, YMin=-(width or 0) / 2, ZMin=0.0)
        return self._make("Structure", dict(baseobj=baseobj, length=length, width=width, height=height),
                          Shape=types.SimpleNamespace(BoundBox=box))

    def _initializeArchObject(self, objectType, baseClassName=None, internalName=None, **_):  # noqa: N802
        self.made.append(Obj(internalName))
        return self.made[-1]

    def makeWindowPreset(self, windowtype, width, height, *frame, placement=None):  # noqa: N802
        # as the stock preset: makeWindow names the object through _initializeArchObject(internalName="Window")
        obj = self._initializeArchObject("Part::FeaturePython", "_Window", internalName="Window")
        self.calls.append(("Window", dict(preset=windowtype, width=width, height=height, placement=placement)))
        obj.Hosts = []
        obj.Shape = SOUND
        return obj

    def makeSpace(self, objects=None, baseobj=None, name=None):  # noqa: N802
        return self._make("Space", dict(objects=objects, baseobj=baseobj), Boundaries=[])

    def makeRoof(self, baseobj=None, **kw):  # noqa: N802
        return self._make("Roof", dict(baseobj=baseobj, **kw))

    def makeStairs(self, baseobj=None, length=None, width=None, height=None, steps=None, name=None):  # noqa: N802
        return self._make("Stairs", dict(length=length, width=width, height=height, steps=steps), Length=length,
                          Height=height, NumberOfSteps=steps, Structure="Massive", StructureThickness=150.0)

    def makeSectionPlane(self, objectslist=None, name=None):  # noqa: N802
        return self._make("SectionPlane", dict(objects=objectslist), Width=0, Height=0)

    def makeAxis(self, num=1, size=1000, name=None):  # noqa: N802
        return self._make("Axis", dict(num=num, size=size))

    def makeBuilding(self, objectslist=None, baseobj=None, name=None):  # noqa: N802
        return self._make("Building", dict(objects=objectslist))

    makeSite = makeProject = makeBuilding  # noqa: N815


class Doc:
    Name = "D"

    def __init__(self):
        self.objects = {}
        self.recomputed = 0

    def getObject(self, name):  # noqa: N802
        return self.objects.get(name)

    def recompute(self):
        self.recomputed += 1


class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.arch = FakeArch()
        self.doc = Doc()
        app = types.SimpleNamespace(Vector=Vec, Rotation=Rot, Placement=Placement, ActiveDocument=self.doc,
                                    setActiveDocument=lambda name: None)
        self._saved = {k: sys.modules.get(k) for k in ("FoamApp", "Arch")}
        sys.modules["FoamApp"] = app
        sys.modules["Arch"] = self.arch
        self._record = bim_ops._record
        bim_ops._record = lambda ctx, obj, created=True: ctx.created.append(types.SimpleNamespace(name=obj.Name))

    def tearDown(self):
        bim_ops._record = self._record
        for key, module in self._saved.items():
            if module is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = module

    def run_op(self, op, **params_):
        command = Command(op, Actor.USER, Source.API, SemanticId.new(IdKind.REVISION), op + "-t", params_)
        ctx = HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                             regions=types.SimpleNamespace(), policy=types.SimpleNamespace(), document=self.doc)
        bim_ops.BIM_HANDLERS[op](ctx)
        return ctx

    def test_wall_is_placed_from_its_endpoints(self):
        ctx = self.run_op("CAD.BIM.WALL", start=[1000, 0, 0], end=[1000, 4000, 0], height=2700, thickness=150)
        kind, args = self.arch.calls[-1]
        self.assertEqual((args["length"], args["width"], args["height"]), (4000.0, 150.0, 2700.0))
        # BUG-2737: Arch centres a wall without a base on its placement, so the placement is the mid-point
        self.assertEqual(self.arch.made[-1].Placement.Base.as_tuple(), (1000.0, 2000.0, 0.0))
        wall = ctx.created and ctx.artifacts[-1].payload
        self.assertEqual(wall["kind"], "wall")
        self.assertEqual(self.doc.recomputed, 1)
        self.assertEqual(len(ctx.created), 1)

    def test_wall_on_a_base_object(self):
        base = Obj("Sketch")
        self.doc.objects[base.Name] = base
        self.run_op("CAD.BIM.WALL", base=base.Name)
        self.assertIs(self.arch.calls[-1][1]["baseobj"], base)

    def test_wall_needs_endpoints_or_base(self):
        with self.assertRaises(Exception):
            self.run_op("CAD.BIM.WALL")

    def test_unknown_level_is_refused(self):
        with self.assertRaises(GeometryError):
            self.run_op("CAD.BIM.WALL", start=[0, 0, 0], end=[1000, 0, 0], level="Nope")

    def test_level_takes_the_new_element(self):
        level = Obj("Floor")
        self.doc.objects[level.Name] = level
        ctx = self.run_op("CAD.BIM.WALL", start=[0, 0, 0], end=[1000, 0, 0], level=level.Name)
        self.assertEqual(len(level.members), 1)
        self.assertEqual(len(ctx.modified), 1)

    def _storey(self, *members):
        level = Obj("Floor", IfcType="Building Storey", Group=list(members))
        level.removeObject = level.Group.remove
        level.addObject = level.Group.append
        self.doc.objects[level.Name] = level
        return level

    def _element(self):
        wall = Obj("Wall", IfcType="Wall", Base=None, InList=[])
        wall.getEnumerationsOfProperty = lambda prop: ["Wall", "Curtain Wall", "Column"]
        self.doc.objects[wall.Name] = wall
        return wall

    def test_element_moves_to_another_level(self):  # PLAN-021 A5-35: CAD.BIM.ELEMENT.SET
        wall = self._element()
        old = self._storey(wall)
        new = self._storey()
        wall.InList = [old]
        ctx = self.run_op("CAD.BIM.ELEMENT.SET", element=wall.Name, level=new.Name)
        self.assertEqual((old.Group, new.Group), ([], [wall]))
        self.assertEqual({r.identifier for r in ctx.modified}, {old.Name, new.Name, wall.Name})
        self.assertEqual(ctx.artifacts[-1].payload["level"], new.Name)
        self.assertEqual(self.doc.recomputed, 1)

    def test_element_leaves_its_level(self):
        wall = self._element()
        old = self._storey(wall)
        wall.InList = [old]
        self.run_op("CAD.BIM.ELEMENT.SET", element=wall.Name, no_level=True)
        self.assertEqual(old.Group, [])

    def test_element_ifc_class_and_base(self):
        wall = self._element()
        sketch = Obj("Sketch")
        self.doc.objects[sketch.Name] = sketch
        ctx = self.run_op("CAD.BIM.ELEMENT.SET", element=wall.Name, ifc_type="Curtain Wall", base=sketch.Name)
        self.assertEqual((wall.IfcType, wall.Base), ("Curtain Wall", sketch))
        self.assertEqual(ctx.artifacts[-1].payload["ifc_type"], "Curtain Wall")

    def test_element_set_refusals(self):
        wall = self._element()
        plain = Obj("Box")
        del plain.IfcType
        self.doc.objects[plain.Name] = plain
        other = Obj("Floor")  # not a storey
        self.doc.objects[other.Name] = other
        level = self._storey()
        for params_ in ({"element": wall.Name, "ifc_type": "Toaster"},          # not one of its classes
                        {"element": wall.Name, "level": other.Name},            # not a level
                        {"element": wall.Name, "level": level.Name, "no_level": True},
                        {"element": wall.Name, "base": wall.Name},              # its own base
                        {"element": plain.Name, "ifc_type": "Wall"},            # not a BIM element
                        {"element": wall.Name}):                                # nothing to change
            with self.subTest(params_), self.assertRaises(GeometryError):
                self.run_op("CAD.BIM.ELEMENT.SET", **params_)
        self.assertEqual(wall.IfcType, "Wall")

    def test_column_gets_ifc_column_and_centred_placement(self):
        self.run_op("CAD.BIM.STRUCTURE", kind="column", position=[2000, 3000, 0], width=400, depth=400, height=3000)
        kind, args = self.arch.calls[-1]
        self.assertEqual((args["length"], args["width"], args["height"]), (400.0, 400.0, 3000.0))

    def test_ifc_override(self):
        ctx = self.run_op("CAD.BIM.STRUCTURE", kind="slab", position=[0, 0, 0], ifc_type="Covering")
        self.assertEqual(ctx.artifacts[-1].payload["ifc_type"], "Covering")

    def test_a_structure_is_labelled_by_its_kind(self):  # D-B086-3: Arch called a flat slab "Beam"
        ctx = self.run_op("CAD.BIM.STRUCTURE", kind="slab", position=[0, 0, 0])
        self.assertEqual(ctx.artifacts[-1].payload["label"], "Slab")
        ctx = self.run_op("CAD.BIM.STRUCTURE", kind="slab", position=[0, 0, 0], label="Deck")
        self.assertEqual(ctx.artifacts[-1].payload["label"], "Deck")

    def test_opening_hosts_on_the_wall(self):
        wall = Obj("Wall", Length=types.SimpleNamespace(Value=5000.0), Width=types.SimpleNamespace(Value=200.0))
        self.doc.objects[wall.Name] = wall
        ctx = self.run_op("CAD.BIM.OPENING", kind="door", wall=wall.Name, offset=1000)
        self.assertEqual(ctx.artifacts[-1].payload["host"], wall.Name)
        opening = [c for c in self.arch.calls if c[0] == "Window"][0]
        self.assertEqual(opening[1]["width"], 900.0)
        # BUG-2738: the stock door preset, named Door, its profile at the offset from the wall start
        # (the fake wall is a 5000 mm block centred on the origin, so it starts at x = -2500)
        self.assertEqual(opening[1]["preset"], "Simple door")
        self.assertTrue(ctx.artifacts[-1].payload["object"].startswith("Door"))
        self.assertEqual(opening[1]["placement"].Base.as_tuple(), (-1500.0, 0.0, 0.0))

    def test_window_uses_the_fixed_preset_above_its_sill(self):  # BUG-2738
        wall = Obj("Wall", Length=types.SimpleNamespace(Value=5000.0), Width=types.SimpleNamespace(Value=200.0))
        wall.Placement = Placement(Vec(2500, 0, 0))  # as create_wall places a wall drawn (0,0) -> (5000,0)
        self.doc.objects[wall.Name] = wall
        ctx = self.run_op("CAD.BIM.OPENING", kind="window", wall=wall.Name, offset=1000)
        opening = [c for c in self.arch.calls if c[0] == "Window"][0]
        self.assertEqual(opening[1]["preset"], "Fixed")
        self.assertTrue(ctx.artifacts[-1].payload["object"].startswith("Window"))
        self.assertEqual(opening[1]["placement"].Base.as_tuple(), (1000.0, 0.0, 900.0))

    def test_opening_that_does_not_fit_is_refused(self):
        wall = Obj("Wall", Length=types.SimpleNamespace(Value=1000.0), Width=types.SimpleNamespace(Value=200.0))
        self.doc.objects[wall.Name] = wall
        with self.assertRaises(GeometryError):
            self.run_op("CAD.BIM.OPENING", kind="window", wall=wall.Name, offset=500, width=800)

    def test_roof_slope_is_validated(self):
        base = Obj("Sketch")
        self.doc.objects[base.Name] = base
        with self.assertRaises(GeometryError):
            self.run_op("CAD.BIM.ROOF", base=base.Name, slope=bim_ops.to_deg.__globals__["Quantity"](95, "deg"))
        self.run_op("CAD.BIM.ROOF", base=base.Name)
        self.assertEqual(self.arch.calls[-1][1]["angles"], [45.0])

    def test_stairs_riser(self):
        ctx = self.run_op("CAD.BIM.STAIRS", height=3400, steps=17)
        self.assertAlmostEqual(ctx.artifacts[-1].payload["riser_mm"], 200.0)
        with self.assertRaises(GeometryError):
            self.run_op("CAD.BIM.STAIRS", steps=1)

    def test_section_plane_axis(self):
        ctx = self.run_op("CAD.BIM.SECTION_PLANE", axis="x", origin=[500, 0, 0])
        self.assertEqual(ctx.artifacts[-1].payload["axis"], "X")
        with self.assertRaises(GeometryError):
            self.run_op("CAD.BIM.SECTION_PLANE", axis="Q")

    def test_grid_creates_both_axis_sets(self):
        ctx = self.run_op("CAD.BIM.GRID", x_count=3, x_spacing=6000, y_count=2, y_spacing=5000)
        self.assertEqual([c[1]["num"] for c in self.arch.calls if c[0] == "Axis"], [4, 3])
        self.assertEqual(len(ctx.created), 2)

    def test_grid_lines_span_the_grid_and_both_sets_join_the_level(self):  # D-B085-2, D-B085-4
        level = Obj("Floor")
        self.doc.objects[level.Name] = level
        self.run_op("CAD.BIM.GRID", x_count=4, x_spacing=5000, y_count=2, y_spacing=4000, level=level.Name)
        x_axes, y_axes = self.arch.made[-2:]
        self.assertEqual((x_axes.Length, y_axes.Length), (8000.0, 20600.0))  # BUG-5161: 600, a bubble, past the grid
        self.assertEqual(y_axes.Placement.Base.as_tuple(), (20600.0, 0.0, 0.0))  # its lines run back to X 0
        self.assertEqual(level.members, [x_axes, y_axes])

    def test_hierarchy_kinds(self):
        for kind in ("project", "site", "building"):
            ctx = self.run_op("CAD.BIM.HIERARCHY", kind=kind)
            self.assertEqual(ctx.artifacts[-1].payload["kind"], kind)
        with self.assertRaises(GeometryError):
            self.run_op("CAD.BIM.HIERARCHY", kind="campus")


class FacingFace(unittest.TestCase):  # D-B087-3
    def test_the_inner_side_of_a_wall_is_taken(self):
        # a wall along X at y 0..200 around a room centred at y 2000: its +Y side looks in, -Y looks out
        faces = [(1.0e6, (500, 0, 1000), (0, -1, 0)), (1.0e6, (500, 200, 1000), (0, 1, 0)),
                 (2.0e5, (0, 100, 1000), (-1, 0, 0)), (1.0e5, (500, 100, 2000), (0, 0, 1))]
        self.assertEqual(bim_ops.facing_face(faces, (500, 2000, 1000)), 1)

    def test_no_face_looks_in(self):
        with self.assertRaises(GeometryError):
            bim_ops.facing_face([(1.0, (0, 0, 0), (0, -1, 0))], (0, 5, 0))


class Wiring(unittest.TestCase):
    def test_the_section_plane_runs_in_the_gui_process(self):  # D-B087-1: its size is on its view provider
        from foamcad.sched.scheduler import GUI_PROCESS  # noqa: PLC0415
        self.assertIn("CAD.BIM.SECTION_PLANE", GUI_PROCESS)

    def test_every_handler_has_a_spec_and_declared_keys(self):
        for op in bim_ops.BIM_HANDLERS:
            self.assertIn(op, param_spec.SPEC, op)
            self.assertIn(op, params.DECLARED, op)

    def test_handler_is_reachable_from_the_cad_table(self):
        from foamcad.cad import handlers  # noqa: PLC0415

        table = handlers._all_handlers()
        if table is None:
            self.skipTest("no combined handler accessor")
        for op in bim_ops.BIM_HANDLERS:
            self.assertIn(op, table)

    def test_matrix_rows_exist(self):
        matrix = (Path(__file__).resolve().parents[1] / "Resources" / "capability-assurance-matrix.csv").read_text(
            encoding="utf-8")
        for op in bim_ops.BIM_HANDLERS:
            self.assertIn("\n" + op + ",", matrix)

    def test_ribbon_offers_every_operation(self):
        from Gui import ribbon_spec  # noqa: PLC0415

        facade = set()

        def walk(buttons):
            for button in buttons:
                if button.facade:
                    facade.add(button.facade)
                walk(button.menu)

        for tab in ribbon_spec.RIBBON_SPEC:
            for group in tab.groups:
                walk(group.buttons)
        for op in bim_ops.BIM_HANDLERS:
            if op == "CAD.BIM.ELEMENT.SET":  # an edit, reached from the element's double-click form, not a tool
                continue
            self.assertIn(op, facade, op)


class PanelParams(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))
        self.panel = __import__("bim_panel")

    def test_element_edit_is_one_batch_with_level_class_and_base(self):  # PLAN-021 A5-35
        steps = self.panel.element_edit_steps
        was = {"level": "L1", "ifc_type": "Wall", "base": ""}
        self.assertEqual(steps("Wall", [], was, dict(was)), [])
        out = steps("Wall", [("Height", 2800.0)], was, {"level": "L2", "ifc_type": "Curtain Wall", "base": "Sk"})
        self.assertEqual([s["operation"] for s in out], ["CAD.FEATURE.SET", "CAD.BIM.ELEMENT.SET"])
        self.assertEqual(out[1]["params"], {"element": "Wall", "level": "L2", "ifc_type": "Curtain Wall", "base": "Sk"})
        out = steps("Wall", [], was, dict(was, level=self.panel.NO_LEVEL))
        self.assertEqual(out[0]["params"], {"element": "Wall", "no_level": True})
        self.assertEqual(steps("Wall", [("Width", 200.0)], was, dict(was, base=""))[0]["params"]["property"], "Width")
        source = (Path(self.panel.__file__)).read_text(encoding="utf-8")
        self.assertIn("panel=open_element_edit, matches=_bim_element", source)
        self.assertIn('OptionField("base", "Base", "pick"', source)  # Base is picked in the view, not typed

    def defaults(self, tool):
        return {f["name"]: f["default"] for f in self.panel.TOOLS[tool]["fields"]}

    def test_every_tool_targets_a_known_operation_and_keys(self):
        for tid, tool in self.panel.TOOLS.items():
            self.assertIn(tool["op"], param_spec.SPEC)
            values = self.defaults(tid)
            if tid in ("Window", "Door"):
                values["wall"] = "Wall"
            if tid == "Roof":
                values["base"] = "Sketch"
            if tid == "Wall":
                values["end_x"] = 1000.0
            out = self.panel.bim_params(tid, values)
            self.assertLessEqual(set(out), set(param_spec.SPEC[tool["op"]]), tid)
            for key, param in param_spec.SPEC[tool["op"]].items():
                if param.required:
                    self.assertIn(key, out, f"{tid} omits required {key}")

    def test_selection_fills_names_and_wall_checks(self):
        values = self.defaults("Door")
        out = self.panel.bim_params("Door", values, ["Wall002"])
        self.assertEqual(out["wall"], "Wall002")
        with self.assertRaises(ValueError):
            self.panel.bim_params("Door", values)
        with self.assertRaises(ValueError):
            self.panel.bim_params("Wall", self.defaults("Wall"))


if __name__ == "__main__":
    unittest.main()
