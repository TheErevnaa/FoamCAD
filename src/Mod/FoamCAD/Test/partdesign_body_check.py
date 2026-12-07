# SPDX-License-Identifier: LGPL-2.1-or-later
"""IA-A-04 / IA-A-05 / IA-A-11 / IA-A-19: Body features and CAD options, headless.

Drives the facade the way a toolbar button does and checks each result against
a closed-form or raw-OCC truth:

- pad / pocket / revolve / groove in a PartDesign Body with end conditions
  (two sides, symmetric, through all, up to face), on a placed base with a
  sketch attached to one of its faces (ADR-IA-001);
- the legacy Part path still answers a body=False request (BUG-3023);
- live patterns and mirror about a face;
- mass properties from a density;
- chamfer modes (equal, two distances, distance-angle).

Run:  foamcadcmd Test/partdesign_body_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.facade import params as facade_params  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
_failures: list[str] = []
_counter = [0]

# Keys these ops read that facade/params.py DECLARED does not list yet. Only
# added when missing, so this is a no-op once the table carries them.
_NEW_KEYS = {
    "CAD.PAD": ("base", "body", "end_condition", "length2", "up_to_face", "reversed"),
    "CAD.POCKET": ("body", "end_condition", "depth2", "up_to_face", "symmetric"),
    "CAD.REVOLVE": ("base", "body", "groove", "end_condition", "angle2", "up_to_face",
                    "symmetric", "reversed"),
    "CAD.CHAMFER": ("mode", "distance2", "angle", "flip", "faces"),
    "CAD.FILLET": ("faces",),
}


def _declare_pending() -> list[str]:
    added = []
    for op, keys in _NEW_KEYS.items():
        missing = set(keys) - facade_params.DECLARED.get(op, frozenset(keys))
        if missing:
            facade_params.DECLARED[op] = facade_params.DECLARED[op] | missing
            added.append(f"{op}: {sorted(missing)}")
    return added


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def close(a: float, b: float, rel: float = 1e-6) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(b))


def mm(v):
    return Quantity(float(v), "mm")


class _Env:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)

    def run(self, command_id, **params):
        _counter[0] += 1
        result = self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head,
            idempotency_key=f"pd-{_counter[0]}", params=params))
        if not result.succeeded:
            print(f"    -> {command_id}: {result.message}")
        return result

    def obj(self, result, index=0):
        return self.doc.getObject(result.created[index].identifier)

    def rect(self, name, width, height, **where):
        r = self.run("CAD.SKETCH.CONSTRAIN", name=name, width=mm(width), height=mm(height), **where)
        return r.created[0].identifier

    def ring_sketch(self, name, x0, x1, z0, z1):
        """An XZ sketch holding one rectangle away from the V axis (fixture)."""
        r = self.run("CAD.SKETCH.CREATE", name=name, plane="XZ")
        sketch = self.doc.getObject(r.created[0].identifier)
        pts = [V(x0, z0, 0), V(x1, z0, 0), V(x1, z1, 0), V(x0, z1, 0)]
        for i in range(4):
            sketch.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
        self.doc.recompute()
        return sketch.Name

    def box(self, name, l, w, h, at=(0, 0, 0)):
        r = self.run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(l), width=mm(w),
                     height=mm(h), position=tuple(mm(c) for c in at))
        return r.created[0].identifier


def certify_body_features(env: _Env) -> None:
    doc = env.doc
    print("[1] Pad / Pocket / Revolve / Groove in a PartDesign Body (IA-A-04)")

    sk = env.rect("Legacy", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(5), body=False)  # BUG-3023: body left out builds a Body
    check(r.succeeded and env.obj(r).TypeId == "Part::Extrusion",
          "CAD.PAD with body=False keeps the legacy Part::Extrusion path")

    sk = env.rect("TwoSides", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, end_condition="two_sides", length=mm(5), length2=mm(3))
    if check(r.succeeded, "pad two_sides commits"):
        pad, body = env.obj(r), env.obj(r, 1)
        check(pad.TypeId == "PartDesign::Pad" and body.TypeId == "PartDesign::Body",
              f"pad two_sides builds {pad.TypeId} in {body.TypeId}")
        bb = body.Shape.BoundBox
        check(close(body.Shape.Volume, 20 * 10 * 8) and close(bb.ZMin, -3) and close(bb.ZMax, 5),
              f"two_sides 5 + 3 mm: V {body.Shape.Volume:.3f} == 1600, Z {bb.ZMin:.3f}..{bb.ZMax:.3f}")

    sk = env.rect("Sym", 20, 10, plane="XY", offset=mm(50))
    r = env.run("CAD.PAD", profile=sk, end_condition="symmetric", length=mm(10))
    if check(r.succeeded, "pad symmetric commits"):
        bb = env.obj(r).Shape.BoundBox
        check(close(bb.ZMin, 45) and close(bb.ZMax, 55), f"symmetric 10 mm about z=50: Z {bb.ZMin:.3f}..{bb.ZMax:.3f}")

    roof = env.box("Roof", 40, 40, 5, at=(-20, -20, 130))
    sk = env.rect("UpTo", 8, 8, plane="XY", offset=mm(100))
    r = env.run("CAD.PAD", profile=sk, end_condition="up_to_face", up_to_face=f"{roof}.Face5")
    if check(r.succeeded, "pad up_to_face commits"):
        body = env.obj(r, 1)
        check(close(body.Shape.BoundBox.ZMax, 130) and close(body.Shape.Volume, 8 * 8 * 30),
              f"pad stops at the roof's underside: ZMax {body.Shape.BoundBox.ZMax:.3f} == 130, "
              f"V {body.Shape.Volume:.3f} == 1920")

    # A placed base with a sketch on its top face: the Body must carry the
    # base's placement and the sketch must follow the adopted face.
    base = env.box("Plate", 40, 30, 10, at=(100, 0, 0))
    sk = env.rect("Slot", 10, 6, support=base, support_face=6)
    plate = doc.getObject(base)
    prism = Part.Face(doc.getObject(sk).Shape.Wires[0]).translated(V(0, 0, -50)).extrude(V(0, 0, 100))
    truth = plate.Shape.Volume - plate.Shape.cut(prism).Volume
    r = env.run("CAD.POCKET", base=base, profile=sk, end_condition="through_all")
    if check(r.succeeded, "pocket through_all on a placed, face-sketched base commits"):
        pocket, body = env.obj(r), env.obj(r, 1)
        check(pocket.TypeId == "PartDesign::Pocket" and body.BaseFeature == plate,
              "the base is adopted as the Body's BaseFeature")
        check(body.Placement.isSame(plate.Placement, 1e-9), "the Body carries the base's placement")
        removed = plate.Shape.Volume - body.Shape.Volume
        check(truth > 0 and close(removed, truth),
              f"through-all pocket removes {removed:.3f} mm3 == OCC truth {truth:.3f}")
        check(not plate.Visibility, "the adopted base is hidden")

        # A second pocket named by the ORIGINAL base lands in the same Body.
        # 16 x 12 around the 10 x 6 slot, 2 mm deep. Both rectangles are centred
        # on the face's corner, so a quarter lies on the plate: (192 - 60) / 4 * 2.
        sk2 = env.rect("Slot2", 16, 12, support=base, support_face=6)
        before = body.Shape.Volume
        r2 = env.run("CAD.POCKET", base=base, profile=sk2, depth=mm(2))
        check(r2.succeeded and env.obj(r2).getParentGeoFeatureGroup() == body
              and len(r2.created) == 1,
              "a second pocket on the adopted base joins the same Body (no second Body)")
        check(close(before - body.Shape.Volume, 66), f"second pocket removes {before - body.Shape.Volume:.3f} == 66")

    print("[1b] Revolve and groove")
    ring = env.ring_sketch("RingProfile", 10, 20, 0, 10)
    r = env.run("CAD.REVOLVE", profile=ring, axis="V_Axis")
    if check(r.succeeded, "revolve about the sketch V_Axis commits"):
        rev, body = env.obj(r), env.obj(r, 1)
        truth = math.pi * (20 ** 2 - 10 ** 2) * 10
        check(rev.TypeId == "PartDesign::Revolution" and close(body.Shape.Volume, truth),
              f"ring V {body.Shape.Volume:.3f} == pi(20^2-10^2)10 = {truth:.3f}")
        cut = env.ring_sketch("GrooveProfile", 18, 20, 4, 6)
        r = env.run("CAD.REVOLVE", profile=cut, base=rev.Name, axis="V_Axis", groove=True)
        if check(r.succeeded, "groove commits"):
            removed = truth - body.Shape.Volume
            want = math.pi * (20 ** 2 - 18 ** 2) * 2
            check(env.obj(r).TypeId == "PartDesign::Groove" and close(removed, want, 1e-5),
                  f"groove removes {removed:.3f} == {want:.3f}")

    part = env.ring_sketch("Wedge", 10, 20, 0, 10)
    r = env.run("CAD.REVOLVE", profile=part, axis="V_Axis", end_condition="two_sides",
                angle=Quantity(90, "deg"), angle2=Quantity(45, "deg"))
    if check(r.succeeded, "revolve two_sides commits"):
        want = math.pi * (20 ** 2 - 10 ** 2) * 10 * 135 / 360
        check(close(env.obj(r, 1).Shape.Volume, want, 1e-5),
              f"90 + 45 degree revolve V {env.obj(r, 1).Shape.Volume:.3f} == {want:.3f}")

    r = env.run("CAD.PAD", profile=env.rect("Bad", 5, 5, plane="XY"), end_condition="sideways")
    check(not r.succeeded and "end_condition" in r.message, "an unknown end_condition is refused")


def _edge_along(shape, axis) -> int:
    """1-based index of the first straight edge parallel to `axis`."""
    for i, edge in enumerate(shape.Edges, 1):
        d = edge.Vertexes[-1].Point - edge.Vertexes[0].Point
        if d.Length > 0 and abs(abs(d.normalize().dot(axis)) - 1) < 1e-9:
            return i
    raise AssertionError("no such edge")


def certify_patterns_mirror(env: _Env) -> None:
    doc = env.doc
    print("[2] Live patterns and mirror (IA-A-05)")

    box = env.box("PatBox", 10, 10, 10)
    r = env.run("CAD.PATTERN.LINEAR", base=box, count=4, spacing=mm(20), axis="X")
    if check(r.succeeded, "linear pattern of a Part solid commits"):
        arr = env.obj(r)
        check(close(arr.Shape.Volume, 4000) and getattr(arr, "NumberX", None) == 4,
              f"linear pattern V {arr.Shape.Volume:.3f} == 4000 and count is a live NumberX")
        arr.NumberX = 5
        doc.recompute()
        check(close(arr.Shape.Volume, 5000), f"editing the count to 5 recomputes: V {arr.Shape.Volume:.3f} == 5000")
        check(not any("shape-based" in w for w in r.warnings), "no shape-based fallback warning")

    box = env.box("EdgeBox", 10, 10, 10, at=(0, 100, 0))
    edge = _edge_along(doc.getObject(box).Shape, V(0, 1, 0))
    r = env.run("CAD.PATTERN.LINEAR", base=box, count=3, spacing=mm(15), axis=f"{box}.Edge{edge}")
    if check(r.succeeded, "linear pattern along a picked edge commits"):
        bb = env.obj(r).Shape.BoundBox
        check(close(bb.YLength, 40) and close(env.obj(r).Shape.Volume, 3000),
              f"3 copies 15 mm apart along a Y edge: Y span {bb.YLength:.3f} == 40")

    r0 = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Spoke", radius=mm(2), height=mm(10),
                 position=(mm(20), mm(0), mm(0)))
    spoke = r0.created[0].identifier
    r = env.run("CAD.PATTERN.CIRCULAR", base=spoke, count=6, angle=Quantity(360, "deg"), axis="Z")
    if check(r.succeeded, "circular pattern commits"):
        arr = env.obj(r)
        want = 6 * math.pi * 4 * 10
        check(close(arr.Shape.Volume, want, 1e-6) and getattr(arr, "NumberPolar", None) == 6,
              f"6 spokes V {arr.Shape.Volume:.3f} == {want:.3f}, live NumberPolar")
    spoke2 = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Spoke2", radius=mm(2), height=mm(10),
                     position=(mm(20), mm(0), mm(50))).created[0].identifier
    r = env.run("CAD.PATTERN.CIRCULAR", base=spoke2, count=3, angle=Quantity(90, "deg"), axis="Z")
    if check(r.succeeded, "a 90 degree circular pattern commits"):
        bb = env.obj(r).Shape.BoundBox
        check(close(bb.YMax, 22, 1e-6) and close(env.obj(r).Shape.Volume, 3 * math.pi * 40, 1e-6),
              f"3 copies over 90 degrees end at +Y: YMax {bb.YMax:.3f} == 22")

    src = env.box("MirSrc", 10, 10, 10, at=(0, 300, 0))
    r = env.run("CAD.MIRROR", base=src, plane=f"{src}.Face2")
    if check(r.succeeded, "mirror about a face of the source commits"):
        bb = env.obj(r).Shape.BoundBox
        check(close(bb.XMin, 10) and close(bb.XMax, 20), f"mirror about Face2 (x=10): X {bb.XMin:.3f}..{bb.XMax:.3f}")
    wall = env.box("Wall", 2, 10, 10, at=(30, 300, 0))
    r = env.run("CAD.MIRROR", base=src, plane=f"{wall}.Face1", fuse=True)
    if check(r.succeeded, "mirror about another body's face, fused, commits"):
        mir, fused = env.obj(r), env.obj(r, 1)
        check(close(mir.Shape.BoundBox.XMin, 50) and fused.TypeId == "Part::MultiFuse"
              and close(fused.Shape.Volume, 2000),
              f"mirror lands at x 50..60 and fuses with a MultiFuse (V {fused.Shape.Volume:.3f} == 2000)")
        doc.getObject(wall).Placement = FoamApp.Placement(V(40, 300, 0), FoamApp.Rotation())
        doc.recompute()
        check(close(mir.Shape.BoundBox.XMin, 70),
              f"moving the wall to x=40 moves the mirror: XMin {mir.Shape.BoundBox.XMin:.3f} == 70")
    r0 = env.run("CAD.DATUM.CREATE", kind="plane", name="MirDatum", plane="YZ", offset=mm(-30))
    datum = r0.created[0].identifier if r0.succeeded else None
    if check(datum is not None, "a datum plane is created"):
        # A datum plane is a Part::DatumPlane (infinite face): read its origin, not a face centre.
        dx = doc.getObject(datum).Placement.Base.x
        r = env.run("CAD.MIRROR", base=src, plane=datum)
        if check(r.succeeded, "mirror about a datum plane commits"):
            bb = env.obj(r).Shape.BoundBox
            check(close(bb.XMin, 2 * dx - 10) and close(bb.XMax, 2 * dx),
                  f"mirror about the datum at x={dx:.3f}: X {bb.XMin:.3f}..{bb.XMax:.3f}")

    print("[2b] Patterns and mirror inside a Body")
    pdbox = env.box("PdBox", 10, 10, 10, at=(200, 0, 0))
    sk = env.rect("Boss", 4, 4, support=pdbox, support_face=6)
    r = env.run("CAD.PAD", base=pdbox, profile=sk, length=mm(5))
    if not check(r.succeeded, "a boss padded onto an adopted box commits"):
        return
    boss, body = env.obj(r), env.obj(r, 1)
    check(close(body.Shape.Volume, 1080), f"box + 4x4x5 boss V {body.Shape.Volume:.3f} == 1080")
    r = env.run("CAD.PATTERN.LINEAR", base=boss.Name, count=3, spacing=mm(3), axis="X")
    if check(r.succeeded, "a LinearPattern of the boss commits"):
        check(env.obj(r).TypeId == "PartDesign::LinearPattern" and env.obj(r).getParentGeoFeatureGroup() == body
              and close(body.Shape.Volume, 1200),
              f"PartDesign LinearPattern in the Body: V {body.Shape.Volume:.3f} == 1000 + 10x4x5")
    # BUG-3624 (ADR-DM-001): a whole Body mirrors to a separate body unless "Fuse with original" (fuse=True),
    # which keeps PartDesign's Mirrored inside the Body.
    r = env.run("CAD.MIRROR", base=body.Name, plane="YZ", fuse=True)
    if check(r.succeeded, "a Mirrored of the whole Body commits"):
        bb = body.Shape.BoundBox
        check(env.obj(r).TypeId == "PartDesign::Mirrored" and close(bb.XMin, 190)
              and close(body.Shape.Volume, 2320),
              f"mirrored about the Body's YZ (x=200): XMin {bb.XMin:.3f} == 190, "
              f"V {body.Shape.Volume:.3f} == 2320")
    # BUG-3974/3975 (D6): a Body polar pattern turns about the world axis through centre= (a hidden datum line),
    # as for a loose solid; only a straight-edge axis with a centre is refused.
    r = env.run("CAD.PATTERN.CIRCULAR", base=body.Name, count=4, axis="Z", centre=(mm(5), mm(0), mm(0)))
    axis_obj = env.obj(r).Axis[0] if r.succeeded else None
    check(r.succeeded and env.obj(r).TypeId == "PartDesign::PolarPattern" and axis_obj is not None
          and close(axis_obj.getGlobalPlacement().Base.x, 5.0),
          f"a Body polar pattern honours centre= about world Z through x=5 ({r.message[:80]})")


def certify_mass(env: _Env) -> None:
    print("[3] Mass properties from a density (IA-A-11)")
    box = env.box("Steel", 10, 20, 30)
    r = env.run("CAD.MEASURE", target=box, density=Quantity(7850, "kg/m3"))
    props = r.artifacts[0].payload if r.succeeded and r.artifacts else {}
    m = 6000 * 7850e-9
    ixx, iyy, izz = m / 12 * (20 ** 2 + 30 ** 2), m / 12 * (10 ** 2 + 30 ** 2), m / 12 * (10 ** 2 + 20 ** 2)
    check(close(props.get("mass_kg", 0), m, 1e-9), f"mass {props.get('mass_kg')} kg == {m:.6f}")
    inertia = props.get("inertia_kg_mm2") or [[0] * 3] * 3
    check(close(inertia[0][0], ixx, 1e-6) and close(inertia[1][1], iyy, 1e-6) and close(inertia[2][2], izz, 1e-6)
          and abs(inertia[0][1]) < 1e-9,
          f"inertia about the centre of mass diag {[round(inertia[i][i], 4) for i in range(3)]} == "
          f"{[round(v, 4) for v in (ixx, iyy, izz)]} kg mm2")
    principal = sorted(props.get("principal_moments_kg_mm2", [0, 0, 0]))
    check(close(principal[0], izz, 1e-6) and close(principal[2], ixx, 1e-6), f"principal moments {principal}")
    r = env.run("CAD.MEASURE", target=box, density=Quantity(7.85, "g/cm3"))
    check(r.succeeded and close(r.artifacts[0].payload.get("mass_kg", 0), m, 1e-9), "g/cm3 gives the same mass")
    r = env.run("CAD.MEASURE", target=box)
    check(r.succeeded and "mass_kg" not in r.artifacts[0].payload,
          "no density and the placeholder Default material: no mass is invented")
    r = env.run("CAD.MEASURE", target=box, density=Quantity(1, "furlong"))
    check(not r.succeeded and "density" in r.message, "an unknown density unit is refused")

    # Two disjoint cubes: parallel-axis sum about the joint centre of mass.
    a, b = env.box("CubeA", 10, 10, 10), env.box("CubeB", 10, 10, 10, at=(20, 0, 0))
    r = env.run("CAD.BOOLEAN.FUSE", base=a, tools=[b])
    pair = r.created[0].identifier
    props = env.run("CAD.MEASURE", target=pair, density=1000).artifacts[0].payload
    mc = 1000 * 1000e-9  # 1000 mm3 at 1000 kg/m3
    iyy = 2 * (mc / 12 * 200 + mc * 100)
    check(close(props["inertia_kg_mm2"][1][1], iyy, 1e-6),
          f"two cubes 20 mm apart: Iyy {props['inertia_kg_mm2'][1][1]:.6f} == {iyy:.6f}")


def certify_chamfer_modes(env: _Env) -> None:
    doc = env.doc
    print("[4] Chamfer modes (IA-A-19) and blend face selection")
    for mode, extra, removed, label in (
        ("equal", {}, 1 * 1 / 2 * 10, "equal 1 mm"),
        ("two_distances", {"distance2": mm(2)}, 1 * 2 / 2 * 10, "1 x 2 mm"),
        ("distance_angle", {"angle": Quantity(30, "deg")}, 1 * math.tan(math.radians(30)) / 2 * 10,
         "1 mm x 30 deg"),
    ):
        box = env.box(f"Ch_{mode}", 10, 10, 10, at=(0, 0, 500))
        edge = _edge_along(doc.getObject(box).Shape, V(0, 0, 1))
        r = env.run("CAD.CHAMFER", base=box, edges=[edge], distance=mm(1), mode=mode, **extra)
        if check(r.succeeded, f"chamfer {mode} commits"):
            vol = (env.obj(r, 1) if len(r.created) > 1 else env.obj(r)).Shape.Volume
            check(close(1000 - vol, removed, 1e-6), f"chamfer {label} removes {1000 - vol:.4f} == {removed:.4f}")
    r = env.run("CAD.CHAMFER", base=env.box("ChBad", 10, 10, 10), edges=[1], distance=mm(1), mode="wavy")
    check(not r.succeeded and "mode" in r.message, "an unknown chamfer mode is refused")

    box = env.box("FaceRound", 10, 10, 10, at=(0, 0, 600))
    r = env.run("CAD.FILLET", base=box, faces=[6], radius=mm(1))
    check(r.succeeded and len(env.obj(r).Edges) == 4, "a fillet given faces=[6] rounds only that face's 4 edges")

    print("[5] Cosmetic thread and a draft on a placed base")
    plate = env.box("TapPlate", 20, 20, 10, at=(0, 0, 700))
    r = env.run("CAD.HOLE", base=plate, face="Face6", diameter=mm(6.8), hole_type="tapped", thread="M8",
                body=False)  # OD-A2: the Part tapped hole (a tapped hole with its thread defaults to a Body)
    if check(r.succeeded, "a tapped M8 hole commits"):
        hole = env.obj(r)
        check(close(hole.ThreadDiameter.Value, 8) and close(hole.ThreadPitch.Value, 1.25)
              and any("cosmetic" in w for w in r.warnings),
              "M8 records a cosmetic 8 mm x 1.25 thread and says it is cosmetic")
    placed = env.box("DraftBase", 10, 10, 10, at=(50, 0, 800))
    r = env.run("CAD.DRAFT", base=placed, faces=[1], neutral_face=5, angle=Quantity(5, "deg"))
    if check(r.succeeded, "a draft on a placed base commits"):
        bb = env.obj(r).Shape.BoundBox  # BUG-870: a Part-level feature, no Body
        check(close(bb.ZMin, 800, 1e-9) and close(bb.XMax, 60, 1e-9),
              f"the drafted solid stays where the base was: Z {bb.ZMin:.3f}, XMax {bb.XMax:.3f}")


def main() -> int:
    added = _declare_pending()
    if added:
        print("INFO: facade/params.py DECLARED lacks keys, added for this run: " + "; ".join(added))
    env = _Env("pd_body")
    certify_body_features(env)
    certify_patterns_mirror(env)
    certify_mass(env)
    certify_chamfer_modes(env)
    FoamApp.closeDocument(env.doc.Name)

    print("")
    print("PARTDESIGN BODY CHECK: %s" % ("ALL CHECKS PASSED" if not _failures else
                                          "FAILED (%d checks)" % len(_failures)))
    for failure in _failures:
        print("  - " + failure)
    return 0 if not _failures else 1


# foamcadcmd runs a script as a module named after the file, not "__main__".
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
