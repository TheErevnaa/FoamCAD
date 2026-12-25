# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-F: the twelve PLAN-023 L5 "accepted with no effect" keys, on fixtures that can show the effect.

The L5 key sweep (findings-pass2.md) varied each key alone on one shared fixture and compared exported models; the
comparator skipped Group and Shape, and the fixture did not exercise these keys, so 12 were left "accepted, no
effect". Here each key is varied on a fixture where it must change something, read straight from the document:

  CAD.ASSEMBLY.CREATE parent / assembly     the new assembly sits in the parent's Group (a root one does not)
  CAD.ASSEMBLY.INSERT rigid                 the sub-assembly link's Rigid follows the key
  CAD.ASSEMBLY.MATE.CREATE keep_position    True leaves the part where it stands; False snaps it to the mate
  CAD.ASSEMBLY.OCCURRENCE.CONFIGURE refresh  a pinned configuration is a snapshot until refresh re-evaluates it
  CAD.ASSEMBLY.OCCURRENCE.CONFIGURE unmapped suspend / remove / refuse a joint whose face moved away
  CAD.ASSEMBLY.PLACE relative_rotation      30 deg then 30 deg relative is 60 deg; absolute stays 30 deg
  DIRECT.MOVE.COMPONENT relative_rotation   same, through the direct-move path
  DIRECT.MOVE.COMPONENT frame               position (0,0,0) in Local vs World inside a sub-assembly placed at x=100
  CAD.ASSEMBLY.REPLACE tolerance            a side of 0.05 mm more radius is unmapped at 0.01 mm and kept at 0.1 mm
  CAD.ASSEMBLY.REPLACE unmapped             suspend / remove / refuse a joint with no match on the new part
  CAD.CONTEXT.REFERENCE object              picks which shape of a two-shape part the datum is read from

Run (FoamCADCmd does not fire __main__ by itself): python Distribution/run_checks.py --filter l5_keys_effect_p24_check
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    line = "[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else "")
    print(line.encode("ascii", "backslashreplace").decode("ascii"), flush=True)
    return bool(condition)


class Model:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name + uuid4().hex[:6])
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_families(self.facade)

    def run(self, operation, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head, uuid4().hex, params))

    def must(self, operation, **params):
        result = self.run(operation, **params)
        if not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, result.message))
        return result

    def get(self, name):
        return self.doc.getObject(name)

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def payload(result, kind="assembly_operation"):
    return next((a.payload for a in result.artifacts if a.kind == kind), {})


def two_boxes(name, b_length=10.0, place_b=(40, 0, 0), pin=False):
    """PartA and PartB (10 mm boxes, B's length variable) in Asm, LA grounded, LB placed at place_b. `pin`: PartB is a
    cylinder of 5 mm radius; a mate on its side goes to another radius only within the tolerance, while a plane face
    of the same direction takes the mate at any distance (F-6-26)."""
    m = Model(name)
    m.must("CAD.PRIMITIVE.CREATE", kind="box", name="PartA", length=mm(10), width=mm(10), height=mm(10))
    if pin:
        m.must("CAD.PRIMITIVE.CREATE", kind="cylinder", name="PartB", radius=mm(5), height=mm(10))
    else:
        m.must("CAD.PRIMITIVE.CREATE", kind="box", name="PartB", length=mm(b_length), width=mm(10), height=mm(10))
    m.must("CAD.ASSEMBLY.CREATE", name="Asm")
    m.must("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="PartA", name="LA")
    m.must("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="PartB", name="LB")
    m.must("CAD.ASSEMBLY.GROUND", assembly="Asm", target="LA")
    m.must("CAD.ASSEMBLY.PLACE", target="LB", position=[mm(v) for v in place_b])
    return m


def joints(m):
    return [o for o in m.doc.Objects if "JointType" in o.PropertiesList]


def angle_z(obj):
    rot = obj.Placement.Rotation
    return math.degrees(rot.Angle) * (1 if rot.Axis.z >= 0 else -1)


def section(title, body):
    print("\n-- " + title, flush=True)
    try:
        body()
    except Exception as exc:  # noqa: BLE001 - a crash is a failure of this section, the rest still runs
        import traceback
        traceback.print_exc()
        check(title + ": fixture completes", False, repr(exc)[:300])


def create_parent():
    m = Model("L5Create")
    try:
        m.must("CAD.ASSEMBLY.CREATE", name="Asm")
        m.must("CAD.ASSEMBLY.CREATE", name="ByParent", parent="Asm")
        m.must("CAD.ASSEMBLY.CREATE", name="ByAssembly", assembly="Asm")
        m.must("CAD.ASSEMBLY.CREATE", name="Root")
        group = [o.Name for o in m.get("Asm").Group]
        check("CREATE parent=Asm nests the new assembly in Asm", "ByParent" in group, group)
        check("CREATE assembly=Asm (alias) nests it in Asm", "ByAssembly" in group, group)
        check("CREATE without parent makes a root assembly", "Root" not in group, group)
    finally:
        m.close()


def insert_rigid():
    m = Model("L5Rigid")
    try:
        m.must("CAD.PRIMITIVE.CREATE", kind="box", name="PartA", length=mm(10), width=mm(10), height=mm(10))
        m.must("CAD.ASSEMBLY.CREATE", name="SubDef")
        m.must("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="SubDef", source="PartA", name="SA")
        m.must("CAD.ASSEMBLY.CREATE", name="Asm")
        values = {}
        for name, rigid in (("SR", True), ("SF", False)):
            m.must("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="SubDef", name=name, rigid=rigid)
            link = m.get(name)
            values[name] = getattr(link, "Rigid", None)
        check("INSERT rigid=True / False sets the sub-assembly link's Rigid", values == {"SR": True, "SF": False},
              values)
    finally:
        m.close()


def mate_keep_position():
    xs = {}
    for keep in (True, False):
        m = two_boxes("L5Keep")
        try:
            r = m.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Lock", reference1="Asm.LA.Face2",
                      reference2="Asm.LB.Face1", keep_position=keep)
            check("MATE Lock keep_position=%s commits" % keep, r.succeeded, r.message[:200])
            xs[keep] = round(m.get("LB").Placement.Base.x, 6)
        finally:
            m.close()
    check("keep_position=True leaves LB where it stands (x=40)", xs.get(True) == 40.0, xs)
    check("keep_position=False snaps LB onto LA's +x face (x=10)", xs.get(False) == 10.0, xs)


def configured(m, size="Length"):
    """PartB's length (or radius) is parameter L (10 mm); configuration Long sets 30 mm."""
    m.must("PARAM.REGISTER", name="L", value=mm(10), minimum=mm(1))
    m.must("PARAM.BIND.PROPERTY", parameter="l", object="PartB", property=size)
    m.must("PARAM.REGENERATE", values={})
    m.must("PARAM.CONFIG.ADD", name="Long", values={"l": mm(30)})


def linked_volume(m, name):
    return round(m.get(name).LinkedObject.Shape.Volume, 3)


def configure_refresh():
    m = two_boxes("L5Refresh")
    try:
        configured(m)
        m.must("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly="Asm", targets=["LB"], configuration="Long")
        first = linked_volume(m, "LB")
        m.must("PARAM.CONFIG.UPDATE", name="Long", values={"l": mm(50)})
        m.must("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly="Asm", targets=["LB"], configuration="Long")
        stale = linked_volume(m, "LB")
        m.must("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly="Asm", targets=["LB"], configuration="Long",
               refresh=True)
        fresh = linked_volume(m, "LB")
        check("CONFIGURE Long shows the 30 mm part", first == 3000.0, first)
        check("without refresh the pinned configuration stays a snapshot after the part changed", stale == 3000.0,
              stale)
        check("refresh=True re-evaluates it from the part (50 mm)", fresh == 5000.0, fresh)
    finally:
        m.close()


def configure_unmapped():
    outcome = {}
    for action in ("suspend", "remove", "refuse"):
        m = two_boxes("L5CfgUnmapped", pin=True)
        try:
            configured(m, "Radius")
            # a Lock on the side of the pin; in Long its radius is another one, so the connector has no match
            m.must("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Lock", reference1="Asm.LA.Face1",
                   reference2="Asm.LB.Face1", keep_position=True, name="J")
            joint = joints(m)[0].Name
            r = m.run("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly="Asm", targets=["LB"], configuration="Long",
                      unmapped=action)
            after = m.get(joint)
            outcome[action] = {"ok": r.succeeded, "exists": after is not None,
                               "suppressed": getattr(after, "Suppressed", None),
                               "linked": m.get("LB").LinkedObject.Name, "message": r.message[:160]}
        finally:
            m.close()
    s, rm, rf = outcome.get("suspend", {}), outcome.get("remove", {}), outcome.get("refuse", {})
    check("CONFIGURE unmapped=suspend keeps the joint, suppressed", s.get("ok") and s.get("suppressed") is True, s)
    check("CONFIGURE unmapped=remove deletes the joint", rm.get("ok") and not rm.get("exists"), rm)
    check("CONFIGURE unmapped=refuse refuses, names the joint and leaves LB on its part",
          not rf.get("ok") and rf.get("linked") == "PartB" and "joint" in rf.get("message", "").lower(), rf)


def rotations(op, key):
    out = {}
    for relative in (True, False):
        m = two_boxes("L5Rot")
        try:
            m.must(op, **{key: "LB"}, rotation=deg(30), axis="Z")
            m.must(op, **{key: "LB"}, rotation=deg(30), axis="Z", relative_rotation=relative)
            out[relative] = round(angle_z(m.get("LB")), 6)
        finally:
            m.close()
    check("%s relative_rotation=True turns 30 deg further (60)" % op, out.get(True) == 60.0, out)
    check("%s relative_rotation=False sets 30 deg absolute" % op, out.get(False) == 30.0, out)


def move_frame():
    out = {}
    for frame in ("Local", "World"):
        m = Model("L5Frame")
        try:
            m.must("CAD.PRIMITIVE.CREATE", kind="box", name="PartB", length=mm(10), width=mm(10), height=mm(10))
            m.must("CAD.ASSEMBLY.CREATE", name="Asm")
            m.must("CAD.ASSEMBLY.CREATE", name="Sub", parent="Asm")
            m.must("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Sub", source="PartB", name="LB")
            m.get("Sub").Placement = FoamApp.Placement(FoamApp.Vector(100, 0, 0), FoamApp.Rotation())
            m.doc.recompute()
            m.must("DIRECT.MOVE.COMPONENT", base="LB", position=[mm(0), mm(0), mm(0)], frame=frame)
            world = Part.getShape(m.get("Asm"), "Sub.LB.", needSubElement=False, transform=True).BoundBox.XMin
            out[frame] = round(world, 6)
        finally:
            m.close()
    check("MOVE frame=Local puts the origin at the parent's (x=100 in the world)", out.get("Local") == 100.0, out)
    check("MOVE frame=World puts it at the world origin (x=0)", out.get("World") == 0.0, out)


def replace_tolerance():
    out = {}
    for tolerance in (0.01, 0.1):
        m = two_boxes("L5RepTol", pin=True)
        try:
            m.must("CAD.PRIMITIVE.CREATE", kind="cylinder", name="PartB2", radius=mm(5.05), height=mm(10))
            m.must("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Lock", reference1="Asm.LA.Face1",
                   reference2="Asm.LB.Face1", keep_position=True)
            r = m.run("CAD.ASSEMBLY.REPLACE", assembly="Asm", target="LB", source="PartB2", tolerance=mm(tolerance))
            data = payload(r)
            out[tolerance] = {"ok": r.succeeded, "unmapped": len(data.get("unmapped") or []),
                              "kept": len(data.get("kept") or []) + len(data.get("remapped") or [])}
        finally:
            m.close()
    check("REPLACE tolerance=0.01 mm: the side of 0.05 mm more radius is unmapped", out.get(0.01, {}).get("unmapped") == 1, out)
    check("REPLACE tolerance=0.1 mm: the same face is matched", out.get(0.1, {}).get("unmapped") == 0
          and out.get(0.1, {}).get("kept", 0) >= 1, out)


def replace_unmapped():
    outcome = {}
    for action in ("suspend", "remove", "refuse"):
        m = two_boxes("L5RepUnmapped", pin=True)
        try:
            m.must("CAD.PRIMITIVE.CREATE", kind="cylinder", name="PartB3", radius=mm(20), height=mm(10))
            m.must("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Lock", reference1="Asm.LA.Face1",
                   reference2="Asm.LB.Face1", keep_position=True)
            joint = joints(m)[0].Name
            r = m.run("CAD.ASSEMBLY.REPLACE", assembly="Asm", target="LB", source="PartB3", unmapped=action)
            after = m.get(joint)
            outcome[action] = {"ok": r.succeeded, "exists": after is not None,
                               "suppressed": getattr(after, "Suppressed", None),
                               "linked": m.get("LB").LinkedObject.Name, "message": r.message[:160]}
        finally:
            m.close()
    s, rm, rf = outcome.get("suspend", {}), outcome.get("remove", {}), outcome.get("refuse", {})
    check("REPLACE unmapped=suspend keeps the joint, suppressed", s.get("ok") and s.get("suppressed") is True, s)
    check("REPLACE unmapped=remove deletes the joint", rm.get("ok") and not rm.get("exists"), rm)
    check("REPLACE unmapped=refuse refuses and leaves LB on PartB",
          not rf.get("ok") and rf.get("linked") == "PartB" and "joint" in rf.get("message", "").lower(), rf)


def context_object():
    m = Model("L5Ctx")
    try:
        doc = m.doc
        for name, heights_z in (("PartA", (0,)), ("PartT", (0, 20))):
            part = doc.addObject("App::Part", name)
            for k, z in enumerate(heights_z):
                feature = doc.addObject("Part::Feature", "Shape%s%d" % (name, k))
                shape = Part.makeBox(10, 10, 10)
                shape.translate(FoamApp.Vector(0, 0, z))
                feature.Shape = shape
                part.addObject(feature)
        doc.recompute()
        m.must("CAD.ASSEMBLY.CREATE", name="Asm")
        m.must("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="PartA", name="LA")
        m.must("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="PartT", name="LT")
        bare = m.run("CAD.CONTEXT.REFERENCE", assembly="Asm", host="LA", sibling="LT", kind="face_plane",
                     subelement="Face6", name="Bare")
        check("CONTEXT.REFERENCE without object on a two-shape part is refused, listing them",
              not bare.succeeded and "ShapePartT1" in bare.message, bare.message[:200])
        heights = {}
        for k in (0, 1):
            r = m.run("CAD.CONTEXT.REFERENCE", assembly="Asm", host="LA", sibling="LT", kind="face_plane",
                      subelement="Face6", object="ShapePartT%d" % k, name="Top%d" % k)
            datum = m.get(payload(r, "context_reference").get("object", "Top%d" % k))
            heights[k] = None if datum is None else round(datum.Placement.Base.z, 6)
        check("object picks the shape the datum is read from (top faces at z=10 and z=30)",
              heights == {0: 10.0, 1: 30.0}, heights)
    finally:
        m.close()


section("CAD.ASSEMBLY.CREATE parent / assembly", create_parent)
section("CAD.ASSEMBLY.INSERT rigid", insert_rigid)
section("CAD.ASSEMBLY.MATE.CREATE keep_position", mate_keep_position)
section("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE refresh", configure_refresh)
section("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE unmapped", configure_unmapped)
section("CAD.ASSEMBLY.PLACE relative_rotation", lambda: rotations("CAD.ASSEMBLY.PLACE", "target"))
section("DIRECT.MOVE.COMPONENT relative_rotation", lambda: rotations("DIRECT.MOVE.COMPONENT", "base"))
section("DIRECT.MOVE.COMPONENT frame", move_frame)
section("CAD.ASSEMBLY.REPLACE tolerance", replace_tolerance)
section("CAD.ASSEMBLY.REPLACE unmapped", replace_unmapped)
section("CAD.CONTEXT.REFERENCE object", context_object)

print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
if failed:
    raise SystemExit(1)
