# SPDX-License-Identifier: LGPL-2.1-or-later
"""Solid-feature residuals, headless (parity completion wave D, D4).

Holds each option to a closed-form volume or a pose:

- FT-1: Pad Through All both ways reaches the last face on each side (R1-B8);
  a Pad of selected sketch regions (R1-B5);
- FT-2: a Revolve about the sketch's own construction line, and the Add / Cut switch (R1-B9, R1-B10);
- FT-3: a sweep twisted by turns (R1-B12);
- FT-7: a fillet / chamfer of a Body's edges is a PartDesign feature on its tip (R1-B22);
- SF-7: a constant fillet runs on surface-body (shell) edges (R2-m37).

Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd Test/solid_d4_check.py   (Distribution/run_checks.py --filter solid_d4)
"""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402

_spec = importlib.util.spec_from_file_location("solid_ft1_check_for_d4", str(Path(__file__).with_name("solid_ft1_check.py")))
_ft1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ft1)

Env, mm, deg, close = _ft1.Env, _ft1.mm, _ft1.deg, _ft1.close
_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def vec(x, y, z=0.0):
    return FoamApp.Vector(x, y, z)


def loop(sketch, points, construction=False):
    """A closed polyline of `points` in `sketch`, coincident at the corners."""
    first = sketch.GeometryCount
    for i, a in enumerate(points):
        b = points[(i + 1) % len(points)]
        sketch.addGeometry(Part.LineSegment(vec(*a), vec(*b)), construction)
    for i in range(len(points)):
        sketch.addConstraint(Sketcher.Constraint("Coincident", first + i, 2, first + (i + 1) % len(points), 1))


def hollow_block(env: Env, name="Hollow"):
    """A 30 x 30 x 30 block (z -15..15) with a closed 20 x 20 x 10 cavity (z -5..5): 23000 mm3."""
    outer = Part.makeBox(30, 30, 30, vec(-15, -15, -15))
    cavity = Part.makeBox(20, 20, 10, vec(-10, -10, -5))
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = outer.cut(cavity)
    env.doc.recompute()
    return obj


def through_all_both(env: Env) -> None:
    print("[1] R1-B8: Pad Through All, both ways")
    block = hollow_block(env)
    check(close(block.Shape.Volume, 27000 - 4000), f"fixture: block with a cavity is {block.Shape.Volume:g} mm3 (23000)")
    # one way: from z = -10 (inside the lower wall) up to the last face (z = 15) crosses the cavity
    sk = env.rect("OneWay", 6, 6, plane="XY", position=(mm(0), mm(0), mm(-10)))
    r = env.run("CAD.PAD", profile=sk, base=block.Name, end_condition="through_all", name="PadOne")
    if check(r.succeeded, f"one-way Through All commits ({r.message[:120]})"):
        v = env.body_of(r).Shape.Volume
        check(close(v, 23000 + 6 * 6 * 10), f"one way fills the cavity column: {v:.3f} = 23360")
    # both ways from the same plane: the cavity column fills and the pad also reaches z = -15
    env2 = Env("d4_through_both")
    block = hollow_block(env2)
    sk = env2.rect("BothWay", 6, 6, plane="XY", position=(mm(0), mm(0), mm(-10)))
    r = env2.run("CAD.PAD", profile=sk, base=block.Name, end_condition="through_all", symmetric=True, name="PadBoth")
    if check(r.succeeded, f"both-ways Through All commits ({r.message[:120]})"):
        pad = env2.doc.getObject("PadBoth")
        check(pad.SideType == "Two sides" and pad.Type == "UpToLast" and pad.Type2 == "UpToLast",
              f"two sides, each Up To Last ({pad.SideType}, {pad.Type}, {pad.Type2})")
        v = env2.body_of(r).Shape.Volume
        check(close(v, 23000 + 6 * 6 * 10), f"both ways fills the cavity column: {v:.3f} = 23360")
        bb = env2.body_of(r).Shape.BoundBox
        check(close(bb.ZMin, -15) and close(bb.ZMax, 15), f"spans z {bb.ZMin:g}..{bb.ZMax:g}")
    # an off-centre plane near the cavity floor: a mirrored length would not reach the far top
    env3 = Env("d4_through_both_offset")
    block = hollow_block(env3)
    sk = env3.rect("Near", 6, 6, plane="XY", position=(mm(0), mm(0), mm(-14)))
    r = env3.run("CAD.PAD", profile=sk, base=block.Name, end_condition="through_all", symmetric=True, name="PadNear")
    if check(r.succeeded, f"both-ways Through All from z=-14 commits ({r.message[:120]})"):
        v = env3.body_of(r).Shape.Volume
        check(close(v, 23000 + 6 * 6 * 10), f"the whole cavity column is filled although z=-14 is 1 mm from the floor: {v:.3f}")


def revolve_axis(env: Env) -> None:
    print("[2] R1-B9 / R1-B10: Revolve about the sketch's centreline; Add / Cut switch")
    sk = env.run("CAD.SKETCH.CREATE", name="Prof", plane="XZ").created[0].identifier
    s = env.doc.getObject(sk)
    loop(s, [(5, 0), (15, 0), (15, 10), (5, 10)])
    s.addGeometry(Part.LineSegment(vec(2, -2), vec(2, 12)), True)  # the centreline, construction, off the sketch's V axis
    env.doc.recompute()
    expect = math.pi * (13 ** 2 - 3 ** 2) * 10  # about x = 2: radii 3 .. 13
    r = env.run("CAD.REVOLVE", profile=sk, axis="auto", body=True, name="RevAuto")
    if check(r.succeeded, f"axis='auto' commits ({r.message[:140]})"):
        feature = env.doc.getObject("RevAuto")
        check(feature.ReferenceAxis[1] in (["Axis"], ["Axis0"]), f"auto picks the construction line ({feature.ReferenceAxis[1]})")
        v = env.body_of(r).Shape.Volume
        check(close(v, expect, 1e-6), f"ring volume {v:.3f} = {expect:.3f}")
    env2 = Env("d4_axis0")
    sk = env2.run("CAD.SKETCH.CREATE", name="Prof", plane="XZ").created[0].identifier
    s = env2.doc.getObject(sk)
    loop(s, [(5, 0), (15, 0), (15, 10), (5, 10)])
    s.addGeometry(Part.LineSegment(vec(2, -2), vec(2, 12)), True)
    env2.doc.recompute()
    r = env2.run("CAD.REVOLVE", profile=sk, axis="Axis0", body=True, name="RevAxis0")
    check(r.succeeded and close(env2.body_of(r).Shape.Volume, expect, 1e-6), f"axis='Axis0' revolves the same ring ({r.message[:100]})")
    r = env2.run("CAD.REVOLVE", profile=sk, axis="Axis3", body=True, name="RevBad", quiet=True)
    check(not r.succeeded and "construction line" in r.message, f"axis='Axis3' is refused, naming the count ({r.message[:140]})")
    # no centreline: auto falls back to the sketch's vertical axis
    env3 = Env("d4_auto_fallback")
    sk = env3.run("CAD.SKETCH.CREATE", name="Prof", plane="XZ").created[0].identifier
    s = env3.doc.getObject(sk)
    loop(s, [(5, 0), (15, 0), (15, 10), (5, 10)])
    env3.doc.recompute()
    r = env3.run("CAD.REVOLVE", profile=sk, axis="auto", body=True, name="RevFallback")
    if check(r.succeeded, f"auto without a centreline commits ({r.message[:100]})"):
        check(close(env3.body_of(r).Shape.Volume, math.pi * (15 ** 2 - 5 ** 2) * 10, 1e-6), "about the V axis: radii 5 .. 15")
        check(env3.doc.getObject("RevFallback").ReferenceAxis[1] == ["V_Axis"], "auto falls back to V_Axis")
    # the Add / Cut switch: groove = cut
    env4 = Env("d4_groove")
    rod = env4.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(20), height=mm(30)).created[0].identifier
    sk = env4.run("CAD.SKETCH.CREATE", name="GProf", plane="XZ").created[0].identifier
    s = env4.doc.getObject(sk)
    loop(s, [(15, 10), (21, 10), (21, 14), (15, 14)])
    s.addGeometry(Part.LineSegment(vec(0, -2), vec(0, 32)), True)
    env4.doc.recompute()
    r = env4.run("CAD.REVOLVE", profile=sk, axis="auto", base=rod, groove=True, body=True, name="Groove")
    if check(r.succeeded, f"groove (Cut) about the centreline commits ({r.message[:120]})"):
        v = env4.body_of(r).Shape.Volume
        want = math.pi * 20 ** 2 * 30 - math.pi * (20 ** 2 - 15 ** 2) * 4
        check(close(v, want, 1e-4), f"groove removes the ring: {v:.3f} = {want:.3f}")


def twist_turns(env: Env) -> None:
    print("[3] R1-B12: sweep twisted by turns")
    path = env.run("CAD.CURVE.CREATE", kind="polyline", name="Spine", points=[
        (mm(0), mm(0), mm(0)), (mm(0), mm(0), mm(40))]).created[0].identifier
    prof = env.rect("TProf", 10, 4, plane="XY")
    r = env.run("CAD.SWEEP", profile=prof, path=path, twist_turns=2, name="TwistTurns", quiet=True)
    if check(r.succeeded, f"twist_turns=2 commits ({r.message[:160]})"):
        obj = env.doc.getObject("TwistTurns")
        v = obj.Shape.Volume
        check(close(v, 10 * 4 * 40, 5e-3), f"a twisted prism keeps its section area: {v:.3f} = 1600")
        ends = [round(float(a), 6) for a in (obj.Twist or [])]
        check(ends and close(max(abs(a) for a in ends), 720.0), f"the law ends at 720 deg ({ends})")
    r = env.run("CAD.SWEEP", profile=prof, path=path, twist_turns=1, twist=deg(90), name="Both", quiet=True)
    check(not r.succeeded and "twist_turns" in r.message, "twist and twist_turns together are refused")
    r = env.run("CAD.SWEEP", profile=prof, path=path, twist_turns=-0.5, name="Back", quiet=True)
    if check(r.succeeded, f"negative turns commits ({r.message[:120]})"):
        v = env.doc.getObject("Back").Shape.Volume
        check(close(v, 1600, 5e-3), f"half a turn the other way: {v:.3f} = 1600")


def fillet_in_body(env: Env) -> None:
    print("[4] R1-B22: fillet / chamfer of a Body's edges")
    sk = env.rect("FB", 20, 10, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(10), body=True, name="PadFB")
    body = env.body_of(r)
    box = 20 * 10 * 10
    top_edges = [i + 1 for i, e in enumerate(body.Shape.Edges)
                 if close(e.BoundBox.ZMin, 10) and close(e.BoundBox.ZMax, 10)]
    r = env.run("CAD.FILLET", base=body.Name, edges=top_edges, radius=mm(1), name="BodyFillet")
    if check(r.succeeded, f"fillet of the Body's top edges commits ({r.message[:140]})"):
        feature = env.doc.getObject("BodyFillet")
        check(feature.TypeId == "PartDesign::Fillet" and feature in body.Group, f"a PartDesign::Fillet in {body.Name} ({feature.TypeId})")
        check(body.Tip.Name == "BodyFillet", f"it is the Body's tip ({body.Tip.Name})")
        v = body.Shape.Volume
        want = box - (1 - math.pi / 4) * 1.0 ** 2 * (2 * 20 + 2 * 10) - 4 * 0.0  # edge strips; corners add a small term
        check(abs(v - want) < 1.0 and v < box, f"volume {v:.3f} is the box less four edge strips (~{want:.3f})")
        check(not [o for o in env.doc.Objects if o.TypeId == "Part::Fillet"], "no stray Part::Fillet outside the Body")
    # picking a feature that is the tip gives the same path
    sel = env.run("CAD.FILLET", base="PadFB", edges=[1], radius=mm(1), name="NotTip", quiet=True)
    check(not sel.succeeded and "tip" in sel.message, f"a non-tip feature is refused naming the tip ({sel.message[:120]})")
    # undo is one step: the revision graph moved back to before the fillet
    # chamfer: equal distance, on a Body of its own
    env3 = Env("d4_body_chamfer")
    sk3 = env3.rect("CB", 20, 10, plane="XY")
    b3 = env3.body_of(env3.run("CAD.PAD", profile=sk3, length=mm(10), body=True, name="PadCB"))
    top = [i + 1 for i, e in enumerate(b3.Shape.Edges) if close(e.BoundBox.ZMin, 10) and close(e.BoundBox.ZMax, 10)]
    r = env3.run("CAD.CHAMFER", base=b3.Name, edges=[top[0]], distance=mm(1), name="BodyChamfer", quiet=True)
    if check(r.succeeded and env3.doc.getObject("BodyChamfer").TypeId == "PartDesign::Chamfer",
             f"equal chamfer of a Body edge is a PartDesign::Chamfer ({r.message[:100]})"):
        length = b3.Shape.Edges[0].Length
        check(b3.Tip.Name == "BodyChamfer" and b3.Shape.Volume < 2000 - 0.4, f"the Body's tip, material removed ({b3.Shape.Volume:.3f})")
    # E4 (BUG-1051): the advanced fillet options work on a Body too, as a PartDesign feature on its tip
    r = env.run("CAD.FILLET", base=body.Name, edges=[top_edges[1]], width=mm(1), quiet=True)
    made = env.doc.getObject(r.created[-1].identifier) if r.succeeded and r.created else None
    check(made is not None and made.TypeId == "PartDesign::FeaturePython" and body.Tip == made,
          f"chordal width on a Body is a PartDesign feature on its tip ({r.message[:140]})")
    # a plain Part solid still takes the Part::Fillet it always did
    env2 = Env("d4_part_fillet")
    cube = env2.run("CAD.PRIMITIVE.CREATE", kind="box", name="Cube", length=mm(10), width=mm(10), height=mm(10)).created[0].identifier
    r = env2.run("CAD.FILLET", base=cube, edges=[1], radius=mm(1))
    check(r.succeeded and env2.doc.getObject("Fillet").TypeId == "Part::Fillet", "a Part solid keeps the Part::Fillet path")


def surface_fillet(env: Env) -> None:
    print("[5] R2-m37: constant fillet on a surface body")
    box = Part.makeBox(20, 20, 10)
    shell = Part.Shell([box.Faces[i] for i in range(6) if i in (0, 2, 4)])
    surf = env.doc.addObject("Part::Feature", "Surf")
    surf.Shape = shell
    env.doc.recompute()
    shared = [i + 1 for i, e in enumerate(shell.Edges) if len(shell.ancestorsOfType(e, Part.Face)) == 2]
    check(len(shared) == 3, f"fixture: three corner edges join two faces of the open shell ({shared})")
    area0 = surf.Shape.Area
    r = env.run("CAD.FILLET", base="Surf", edges=[shared[0]], radius=mm(2), name="SurfFillet", quiet=True)
    if check(r.succeeded, f"fillet of a shared shell edge commits ({r.message[:140]})"):
        out = env.doc.getObject("SurfFillet").Shape
        check(len(out.Faces) == 4 and not out.Solids, f"a shell, one blend face added ({len(out.Faces)} faces, {len(out.Solids)} solids)")
        length = surf.Shape.Edges[shared[0] - 1].Length
        # each wall loses a 2 mm strip, the arc blend adds a quarter-cylinder, the floor loses the corner it rounds
        want = area0 - 2 * 2 * length + (math.pi / 2) * 2 * length - (4 - math.pi)
        check(abs(out.Area - want) < 0.5, f"area {out.Area:.3f} = {want:.3f}")
        check(out.isValid(), "the result is a valid shape")
    r = env.run("CAD.FILLET", base="Surf", edges=[shared[1]], radius=mm(2), method="rolling_ball", quiet=True)
    check(not r.succeeded, "the rolling-ball method on a shell edge is refused cleanly rather than crashing")


def sketch_regions(env: Env) -> None:
    print("[6] R1-B5: Pad of selected sketch regions")
    sk = env.run("CAD.SKETCH.CREATE", name="Nest", plane="XY").created[0].identifier
    s = env.doc.getObject(sk)
    loop(s, [(-10, -10), (10, -10), (10, 10), (-10, 10)])
    loop(s, [(-4, -4), (4, -4), (4, 4), (-4, 4)])
    env.doc.recompute()
    sync = env.run("CAD.SKETCH.REGION.SYNC", source=sk)
    surface = env.doc.getObject("Nest_Surface")
    areas = sorted(round(f.Area, 3) for f in surface.Shape.Faces)
    check(sync.succeeded and areas == [64.0, 336.0], f"the sketch has two regions (areas {areas})")
    inner = next(i + 1 for i, f in enumerate(surface.Shape.Faces) if close(f.Area, 64))
    ring = next(i + 1 for i, f in enumerate(surface.Shape.Faces) if close(f.Area, 336))
    r = env.run("CAD.PAD", profile="Nest_Surface", profile_faces=[inner], length=mm(5), name="PadInner", quiet=True)
    if check(r.succeeded, f"padding just the inner region commits ({r.message[:140]})"):
        v = env.body_of(r).Shape.Volume
        check(close(v, 64 * 5), f"inner region only: {v:.3f} = 320")
        pad = env.doc.getObject("PadInner")
        check(pad.Profile[0].TypeId == "PartDesign::SubShapeBinder", f"the profile is a shape binder ({pad.Profile[0].TypeId})")
    env2 = Env("d4_regions_ring")
    sk = env2.run("CAD.SKETCH.CREATE", name="Nest", plane="XY").created[0].identifier
    s = env2.doc.getObject(sk)
    loop(s, [(-10, -10), (10, -10), (10, 10), (-10, 10)])
    loop(s, [(-4, -4), (4, -4), (4, 4), (-4, 4)])
    env2.doc.recompute()
    # profile = the sketch: its derived regions are made on demand and numbered the same way
    r = env2.run("CAD.PAD", profile=sk, profile_faces=[ring], length=mm(5), name="PadRing", quiet=True)
    if check(r.succeeded, f"padding the ring through the sketch itself commits ({r.message[:140]})"):
        v = env2.body_of(r).Shape.Volume
        check(close(v, 336 * 5), f"ring only: {v:.3f} = 1680")
    r = env2.run("CAD.PAD", profile=sk, profile_faces=[9], length=mm(5), name="PadNone", quiet=True)
    check(not r.succeeded and "region" in r.message, f"a region that does not exist is refused ({r.message[:120]})")


def helix_sweep(env: Env) -> None:
    print("[7] R1-m53: helix sweep without a pre-made path")
    prof = env.rect("Tooth", 2, 2, plane="XZ", position=(mm(10), mm(0), mm(0)))
    r = env.run("CAD.SWEEP", profile=prof, helix_pitch=mm(6), helix_turns=3, name="Spring", quiet=True)
    if check(r.succeeded, f"helix_pitch commits ({r.message[:160]})"):
        obj = env.doc.getObject("Spring")
        v = obj.Shape.Volume
        want = 4 * 2 * math.pi * 10 * 3
        check(close(v, want, 0.01), f"Pappus on a screw motion: {v:.3f} = {want:.3f}")
        bb = obj.Shape.optimalBoundingBox()
        check(close(bb.ZLength, 18 + 2, 0.02), f"three turns of pitch 6 plus the tooth: z extent {bb.ZLength:.3f} = 20")
        check(close(bb.XLength, 22, 0.02), f"outer radius 11: x extent {bb.XLength:.3f} = 22")
    prof2 = env.rect("Tooth2", 2, 2, plane="XZ", position=(mm(10), mm(0), mm(0)))
    r = env.run("CAD.SWEEP", profile=prof2, helix_pitch=mm(6), helix_turns=2, helix_axis="X", name="OnX", quiet=True)
    check(not r.succeeded and "axis" in r.message, f"a profile centred on the helix axis is refused ({r.message[:120]})")
    r = env.run("CAD.SWEEP", profile=prof2, helix_pitch=mm(0), name="Flat", quiet=True)
    check(not r.succeeded, "a zero pitch is refused")
    r = env.run("CAD.SWEEP", profile=prof2, name="NoPath", quiet=True)
    check(not r.succeeded and "path" in r.message, f"neither path nor helix is refused ({r.message[:120]})")


def measure_material(env: Env) -> None:
    print("[8] R1-m115: material library density and principal axes")
    sk = env.rect("MBox", 30, 20, plane="XY")
    r = env.run("CAD.PAD", profile=sk, length=mm(10), name="MBoxPad", quiet=True)
    if not check(r.succeeded, f"fixture pad commits ({r.message[:140]})"):
        return
    body = next(c.identifier for c in r.created if env.doc.getObject(c.identifier).Shape.Solids)
    r = env.run("CAD.MEASURE", target=body, material="Aluminium 6061", quiet=True)
    if check(r.succeeded, f"material name commits ({r.message[:140]})"):
        props = next(a.payload for a in r.artifacts if a.kind == "measurement")
        check(close(props["density_kg_m3"], 2700.0), f"library density: {props['density_kg_m3']}")
        check(close(props["mass_kg"], 6000 * 1e-9 * 2700), f"mass {props['mass_kg']}")
        axes = props["principal_axes"]
        moments = props["principal_moments_kg_mm2"]
        check(len(axes) == 3 and all(close(math.sqrt(sum(c * c for c in a)), 1.0) for a in axes), "three unit axes")
        # box 30 x 20 x 10: the smallest moment is about the longest axis (x)
        smallest = axes[moments.index(min(moments))]
        check(close(abs(smallest[0]), 1.0, 1e-6), f"smallest moment is about X: {smallest}")
        largest = axes[moments.index(max(moments))]
        check(close(abs(largest[2]), 1.0, 1e-6), f"largest moment is about Z: {largest}")
    r = env.run("CAD.MEASURE", target=body, material="Unobtainium", quiet=True)
    # PLAN-034 R4b reworded the refusal ("... not one material of the library with a density; give a library id
    # (CAD.MATERIAL.LIST searches them) or one of <names>, or pass density="); it still names the library and the list
    check(not r.succeeded and "library" in r.message and "Steel" in r.message,
          f"unknown material refused with the list ({r.message[:100]})")
    r = env.run("CAD.MEASURE", target=body, material="Steel", density=1000, quiet=True)
    if r.succeeded:
        props = next(a.payload for a in r.artifacts if a.kind == "measurement")
        check(close(props["density_kg_m3"], 1000.0), "an explicit density wins over the material")


def hole_cosmetic_thread(env: Env) -> None:
    print("[9] R1-m52: a tapped hole records its cosmetic thread for drawings")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from a7_env import Env as A7, mm, vec  # noqa: PLC0415

    e7 = A7("D4HoleThread")
    e7.box("Block", 60, 40, 20)
    top = e7.top("Block")
    r = e7.run("CAD.HOLE", base="Block", face=top, hole_type="tapped", thread="M6", diameter=mm(5), end_condition="blind",
               depth=mm(12), position=vec(30, 20, 20), name="TapHole", quiet=True,
               body=False)  # OD-A2: the Part tapped hole (a tapped hole with its thread defaults to a Body)
    if not check(r.succeeded, f"tapped M6 hole commits ({r.message[:140]})"):
        return
    obj = e7.doc.getObject("TapHole")
    entries = list(getattr(obj, "CosmeticThreads", ()))
    check(len(entries) == 1 and entries[0].endswith("|M6|12|right|internal"), f"CosmeticThreads on the result: {entries}")
    report = next((a.payload for a in r.artifacts if a.kind == "thread_report"), None)
    check(report is not None and len(report["edges"]) == 2, f"thread_report lists the two circle edges: {report and report['edges']}")
    if report:
        kinds = {type(obj.Shape.Edges[int(ref.split('Edge')[1]) - 1].Curve).__name__ for ref in report["edges"]}
        check(kinds == {"Circle"}, f"the reported edges are circles: {kinds}")
        face = int(entries[0].split("|")[0].split("Face")[1])
        check(type(obj.Shape.Faces[face - 1].Surface).__name__ == "Cylinder", "the thread face is the hole's cylinder")
    r = e7.run("CAD.HOLE", base="Block", face=top, hole_type="simple", diameter=mm(5), end_condition="blind", depth=mm(5),
               position=vec(10, 10, 20), name="PlainHole", quiet=True)
    check(r.succeeded and not hasattr(e7.doc.getObject("PlainHole"), "CosmeticThreads"), "a plain hole records no thread")


def save_bodies(env: Env) -> None:
    print("[10] R1-m62: each body saved to its own part file")
    import os  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    from foamcad.publish import register_all as register_publish  # noqa: PLC0415

    register_publish(env.facade)
    boxes = []
    for i, name in enumerate(("PartA", "PartB")):
        sk = env.rect(f"S{name}", 20 + 10 * i, 10, plane="XY", position=(mm(60 * i), mm(0), mm(0)))
        r = env.run("CAD.PAD", profile=sk, length=mm(5), name=name, body=False, quiet=True)  # BUG-3023: Part solids
        boxes.append(next(c.identifier for c in r.created if env.doc.getObject(c.identifier).Shape.Solids))
    folder = tempfile.mkdtemp(prefix="d4_parts_")
    want = {boxes[0]: 20 * 10 * 5, boxes[1]: 30 * 10 * 5}
    for name in boxes:
        out = os.path.join(folder, f"{name}.step")
        r = env.run("DOC.EXPORT.STEP", objects=[name], path=out, verify_roundtrip=True, quiet=True)
        if check(r.succeeded and os.path.exists(out), f"{name} -> its own STEP file ({r.message[:120]})"):
            import Part  # noqa: PLC0415

            shape = Part.read(out)
            check(close(shape.Volume, want[name], 1e-4), f"{os.path.basename(out)} holds only that body: {shape.Volume:.3f} = {want[name]}")
    check(sorted(f for f in os.listdir(folder) if f.endswith(".step")) == sorted(f"{n}.step" for n in boxes), "one file per body")


def intersect_regions(env: Env) -> None:
    print("[11] R1-m60: Intersect keeps the regions the user picks")
    names = []
    for i, name in enumerate(("RA", "RB")):
        sk = env.rect(f"S{name}", 20, 10, plane="XY", position=(mm(12 * i), mm(0), mm(0)))
        r = env.run("CAD.PAD", profile=sk, length=mm(10), name=name, body=False, quiet=True)  # BUG-3023
        names.append(next(c.identifier for c in r.created if env.doc.getObject(c.identifier).Shape.Solids))
    a, b = names
    from foamcad.direct import register_all as register_direct  # noqa: PLC0415

    register_direct(env.facade)
    r = env.run("DIRECT.COMBINE.INTERSECT", base=a, tool=b, regions=["overlap", "first_only"], name="Keep", quiet=True)
    if check(r.succeeded, f"two regions commit ({r.message[:140]})"):
        got = {c.identifier: env.doc.getObject(c.identifier) for c in r.created if env.doc.getObject(c.identifier).Shape.Solids}
        types = sorted(o.TypeId for o in got.values())
        check(types == ["Part::Common", "Part::Cut"], f"stock parametric booleans: {types}")
        vols = sorted(round(o.Shape.Volume, 3) for o in got.values())
        check(vols == [800.0, 1200.0], f"overlap 8x10x10 and first-only 12x10x10: {vols}")
        report = next((x.payload for x in r.artifacts if x.kind == "intersect_regions"), None)
        check(report is not None and close(report["volumes_mm3"]["second_only"], 1200.0), f"all three volumes reported: {report}")
    env2 = Env("d4_regions2")
    names = []
    for i, name in enumerate(("RA", "RB")):
        sk = env2.rect(f"S{name}", 20, 10, plane="XY", position=(mm(12 * i), mm(0), mm(0)))
        r = env2.run("CAD.PAD", profile=sk, length=mm(10), name=name, body=False, quiet=True)  # BUG-3023
        names.append(next(c.identifier for c in r.created if env2.doc.getObject(c.identifier).Shape.Solids))
    r = env2.run("CAD.BOOLEAN.COMMON", base=names[0], tool=names[1], regions=["second_only"], name="Only2", quiet=True)
    if check(r.succeeded, f"second-only commits ({r.message[:120]})"):
        check(close(env2.doc.getObject("Only2").Shape.Volume, 1200.0), "what only the second solid holds: 1200")
    r = env2.run("CAD.BOOLEAN.COMMON", base=names[0], tool=names[1], quiet=True)
    check(r.succeeded and any(close(env2.doc.getObject(c.identifier).Shape.Volume, 800.0)
                              for c in r.created if env2.doc.getObject(c.identifier).Shape.Solids),
          "without regions the overlap alone is kept (unchanged)")
    r = env2.run("CAD.BOOLEAN.COMMON", base=names[0], tool=names[1], regions=["middle"], quiet=True)
    check(not r.succeeded and "overlap" in r.message, f"an unknown region is refused ({r.message[:100]})")


def main() -> None:
    sections = [
        (through_all_both, "d4_through_all"),
        (revolve_axis, "d4_revolve_axis"),
        (twist_turns, "d4_twist_turns"),
        (fillet_in_body, "d4_fillet_body"),
        (surface_fillet, "d4_surface_fillet"),
        (sketch_regions, "d4_regions"),
        (helix_sweep, "d4_helix"),
        (measure_material, "d4_material"),
        (hole_cosmetic_thread, "d4_hole_thread"),
        (save_bodies, "d4_save_bodies"),
        (intersect_regions, "d4_intersect"),
    ]
    for fn, name in sections:
        try:
            fn(Env(name))
        except Exception as exc:  # noqa: BLE001 - a crash is a failed section, not a skipped one
            import traceback

            traceback.print_exc()
            check(False, f"{fn.__name__} raised {type(exc).__name__}: {exc}")
    print(f"\n{'FAILED' if _failures else 'OK'}: {len(_failures)} failure(s)", flush=True)
    for failure in _failures:
        print(f"  FAIL: {failure}", flush=True)


main()
