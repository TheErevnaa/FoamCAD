# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wave E3 solid features (headless): each fix held to a closed-form number or a pose.

[1] BUG-1053 helix sweep about an axis anywhere: helix_origin, and a straight edge as the axis (Pappus volume,
    the sweep centred on that axis);
[2] BUG-911 parametric B1 features: a dome / thread / boundary boss is a Part::FeaturePython that rebuilds when
    its input or a Parameters property changes (CAD.FEATURE.SET), and survives save / reopen;
[3] BUG-912 thread run-out, a partial (D-flat) cylinder face, ISO 965 tolerance class;
[4] BUG-872 circular pattern up to a reference at an angle spacing.

Run:  foamcadcmd Test/solid_e3_check.py   (Distribution/run_checks.py --filter solid_e3)
Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import Env, V, check, close, deg, finish, make_sketch, mm, rect2, xy_plane  # noqa: E402
import FoamApp  # noqa: E402
import Part  # noqa: E402


def cyl_face(obj):
    return next(f"{obj.Name}.Face{i}" for i, f in enumerate(obj.Shape.Faces, 1)
                if type(f.Surface).__name__ == "Cylinder")


def section(fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - a crash is a failed section
        import traceback

        traceback.print_exc()
        check(False, f"{fn.__name__} raised {type(exc).__name__}: {exc}")


def helix_axis_anywhere():
    print("[1] BUG-1053: helix sweep about an axis that does not pass through the origin")
    env = Env("E3Helix")
    # A 2 x 2 tooth in the plane x = 40 (normal X) centred at (40, 30, 0): 10 mm from an axis through (30, 30, 0).
    tooth = env.doc.addObject("Part::Feature", "Tooth")
    tooth.Shape = Part.makePolygon([V(39, 30, -1), V(41, 30, -1), V(41, 30, 1), V(39, 30, 1), V(39, 30, -1)])
    env.doc.recompute()
    want = 4 * 2 * math.pi * 10 * 3
    r = env.run("CAD.SWEEP", profile="Tooth", helix_pitch=mm(6), helix_turns=3,
                helix_origin=(mm(30), mm(30), mm(0)), name="AxisOrigin")
    if check(r.succeeded, f"helix_origin commits ({r.message[:140]})"):
        obj = env.doc.getObject("AxisOrigin")
        check(close(obj.Shape.Volume, want, 0.01), f"Pappus about the moved axis: {obj.Shape.Volume:.3f} = {want:.3f}")
        bb = obj.Shape.optimalBoundingBox()
        check(close(bb.Center.x, 30, 0.01) and close(bb.Center.y, 30, 0.01) and close(bb.XLength, 22, 0.02),
              f"centred on (30, 30): centre ({bb.Center.x:.3f}, {bb.Center.y:.3f}), x extent {bb.XLength:.3f} = 22")
    axis = env.doc.addObject("Part::Feature", "AxisLine")
    axis.Shape = Part.Edge(Part.LineSegment(V(30, 30, -5), V(30, 30, 5)))
    env.doc.recompute()
    tooth2 = env.doc.addObject("Part::Feature", "Tooth2")
    tooth2.Shape = tooth.Shape.copy()
    env.doc.recompute()
    r = env.run("CAD.SWEEP", profile="Tooth2", helix_pitch=mm(6), helix_turns=3, helix_axis="AxisLine.Edge1",
                name="AxisEdge")
    if check(r.succeeded, f"a straight edge as helix_axis commits ({r.message[:140]})"):
        obj = env.doc.getObject("AxisEdge")
        bb = obj.Shape.optimalBoundingBox()
        check(close(obj.Shape.Volume, want, 0.01) and close(bb.Center.x, 30, 0.01) and close(bb.Center.y, 30, 0.01),
              f"edge axis: volume {obj.Shape.Volume:.3f}, centre ({bb.Center.x:.3f}, {bb.Center.y:.3f})")
    r = env.run("CAD.SWEEP", profile="Tooth2", helix_pitch=mm(6), helix_axis="Tooth.Edge1", name="Bad", quiet=True)
    check(r.succeeded or "straight" in r.message or "axis" in r.message,
          f"a line of the profile itself is taken or refused with a reason ({r.message[:100]})")
    r = env.run("CAD.SWEEP", profile="Tooth2", helix_pitch=mm(6), helix_axis="Nope.Edge1", name="Bad2", quiet=True)
    check(not r.succeeded and "helix_axis" in r.message, f"an unknown axis object is refused ({r.message[:100]})")


def parametric_features():
    print("[2] BUG-911: B1 features are parametric (rebuild on an input or a parameter change)")
    env = Env("E3Replay")
    rod = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(10), height=mm(20)).created[0].identifier
    rod_obj = env.doc.getObject(rod)
    top = next(f"{rod}.Face{i}" for i, f in enumerate(rod_obj.Shape.Faces, 1)
               if type(f.Surface).__name__ == "Plane" and abs(f.CenterOfMass.z - 20) < 1e-6)
    r = env.run("CAD.DOME", face=top, height=mm(5), name="Domed")
    if not check(r.succeeded, f"dome commits ({r.message[:120]})"):
        return
    dome = env.doc.getObject("Domed")
    check(dome.TypeId == "Part::FeaturePython" and type(dome.Proxy).__name__ == "ReplayFeature",
          f"the dome is a parametric FeaturePython ({dome.TypeId}, {type(getattr(dome, 'Proxy', None)).__name__})")
    check("Height" in dome.PropertiesList and dome.getGroupOfProperty("Height") == "Parameters",
          "its height is a Parameters property")
    check(rod_obj in dome.Inputs, "it links its input (the rod)")
    cap = lambda h, a=10: math.pi * h * (3 * a * a + h * h) / 6  # noqa: E731
    v_rod = rod_obj.Shape.Volume
    check(close(dome.Shape.Volume - v_rod, cap(5), 1e-6), f"first run: cap {dome.Shape.Volume - v_rod:.4f} = {cap(5):.4f}")
    r = env.run("CAD.FEATURE.SET", object="Domed", property="Height", value=mm(8))
    if check(r.succeeded, f"CAD.FEATURE.SET Height = 8 commits ({r.message[:120]})"):
        check(close(dome.Shape.Volume - v_rod, cap(8), 1e-6),
              f"the dome rebuilt at height 8: cap {dome.Shape.Volume - v_rod:.4f} = {cap(8):.4f}")
    r = env.run("CAD.FEATURE.SET", object=rod, property="Height", value=mm(30))
    if check(r.succeeded, f"editing the rod's height commits ({r.message[:120]})"):
        bb = dome.Shape.optimalBoundingBox(False, False)
        check(abs(bb.ZMax - 38) < 1e-6, f"the dome followed its input: apex z {bb.ZMax:.6f} = 38")
    r = env.run("CAD.FEATURE.SET", object="Domed", property="Height", value=mm(-3), quiet=True)
    check(not r.succeeded, f"an invalid parameter is refused and rolled back ({r.message[:100]})")
    check(abs(dome.Height.Value - 8) < 1e-9 and dome.isValid(), "after the refusal the dome is unchanged and valid")
    # thread: a text parameter (hand) and a length
    rod2 = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod2", radius=mm(4), height=mm(30),
                   position=(mm(50), mm(0), mm(0))).created[0].identifier
    r = env.run("CAD.THREAD", face=cyl_face(env.doc.getObject(rod2)), size="M8", length=mm(10), hand="right", name="Thr")
    if check(r.succeeded, f"thread commits ({r.message[:120]})"):
        thr = env.doc.getObject("Thr")
        v10 = thr.Shape.Volume
        r = env.run("CAD.FEATURE.SET", object="Thr", property="Length", value=mm(20))
        removed10 = env.doc.getObject(rod2).Shape.Volume - v10
        removed20 = env.doc.getObject(rod2).Shape.Volume - thr.Shape.Volume
        check(r.succeeded and close(removed20 / removed10, 2.0, 0.05),
              f"Length 10 -> 20 doubles the groove: {removed10:.3f} -> {removed20:.3f} mm3")
        r = env.run("CAD.FEATURE.SET", object="Thr", property="Hand", value="left")
        check(r.succeeded and close(thr.Shape.Volume, env.doc.getObject(rod2).Shape.Volume - removed20, 1e-3),
              f"text parameter Hand = left rebuilds the same volume ({r.message[:80]})")
    # boundary boss from two sketches: moving a section rebuilds it
    a = make_sketch(env, "S0", xy_plane(0), rect2(95, -5, 105, 5))
    b = make_sketch(env, "S1", xy_plane(10), rect2(97, -3, 103, 3))
    r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name, b.Name], name="Boss")
    if check(r.succeeded, f"boundary boss commits ({r.message[:120]})"):
        boss = env.doc.getObject("Boss")
        frustum = lambda h: h / 3.0 * (100 + 36 + 60)  # noqa: E731
        check(close(boss.Shape.Volume, frustum(10), 1e-4), f"frustum h=10: {boss.Shape.Volume:.4f}")
        b.Placement = xy_plane(20)
        env.doc.recompute()
        check(close(boss.Shape.Volume, frustum(20), 1e-4),
              f"the section moved to z=20 and the boss followed: {boss.Shape.Volume:.4f} = {frustum(20):.4f}")
    # save and reopen: the proxy restores and still rebuilds
    path = os.path.join(tempfile.gettempdir(), "e3_replay_check.FCStd")
    env.doc.saveAs(path)
    FoamApp.closeDocument(env.doc.Name)
    doc = FoamApp.openDocument(path)
    dome = doc.getObject("Domed")
    check(type(getattr(dome, "Proxy", None)).__name__ == "ReplayFeature", "after reopen the dome keeps its proxy")
    dome.Height = 4
    doc.recompute()
    rod_obj = doc.getObject(rod)
    check(close(dome.Shape.Volume - rod_obj.Shape.Volume, cap(4), 1e-6),
          f"after reopen a Height edit rebuilds: cap {dome.Shape.Volume - rod_obj.Shape.Volume:.4f} = {cap(4):.4f}")
    FoamApp.closeDocument(doc.Name)


def thread_options():
    print("[3] BUG-912: thread run-out, a partial cylinder face, tolerance class")
    env = Env("E3Thread")
    rod = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(4), height=mm(30)).created[0].identifier
    face = cyl_face(env.doc.getObject(rod))
    v0 = env.doc.getObject(rod).Shape.Volume
    r = env.run("CAD.THREAD", face=face, size="M8", length=mm(15), name="Square")
    sq = v0 - env.doc.getObject("Square").Shape.Volume if r.succeeded else None
    r = env.run("CAD.THREAD", face=face, size="M8", length=mm(15), runout=mm(5), name="RunOut")
    if check(r.succeeded and sq, f"run-out 5 mm commits ({r.message[:120]})"):
        ro = v0 - env.doc.getObject("RunOut").Shape.Volume
        # Full depth over 10 mm, then a linear taper over 5 mm that keeps the outer part of the groove's trapezoid
        # (outer width w_o = 7P/8, root width w_i = w_o - 2h tan30): averaged over the taper that keeps
        # (2 w_o + w_i) / (3 (w_o + w_i)) of the full section, so 10/15 + 5/15 * that of the square cut.
        P, h = 1.25, 0.6134 * 1.25
        w_o = 7 * P / 8
        w_i = w_o - 2 * h * math.tan(math.radians(30))
        expect = 10 / 15 + 5 / 15 * (2 * w_o + w_i) / (3 * (w_o + w_i))
        ratio = ro / sq
        check(abs(ratio - expect) < 0.03, f"run-out removes {ratio:.3f} of the square-cut groove (expected {expect:.3f})")
        out = env.doc.getObject("RunOut").Shape
        check(out.isValid() and len(out.Solids) == 1, "the run-out thread is one valid solid")
        pl = [a for a in r.artifacts if a.kind == "thread_report"][0].payload
        check(abs(pl["runout_mm"] - 5) < 1e-9, f"report records run-out {pl['runout_mm']}")
    r = env.run("CAD.THREAD", face=face, size="M8", length=mm(15), runout=mm(15), name="TooLong", quiet=True)
    check(not r.succeeded and "runout" in r.message, f"a run-out longer than the length less a pitch is refused ({r.message[:100]})")
    r = env.run("CAD.THREAD", face=face, size="M8", length=mm(15), tolerance_class="6g", name="Cls")
    if check(r.succeeded, f"tolerance_class 6g commits ({r.message[:100]})"):
        check(env.doc.getObject("Cls").ThreadDesignation == "M8x1.25-6g",
              f"designation carries the class: {env.doc.getObject('Cls').ThreadDesignation}")
    r = env.run("CAD.THREAD", face=face, size="M8", tolerance_class="6H", name="ClsBad", quiet=True)
    check(not r.succeeded and "6H" in r.message, f"an internal class on an external thread is refused ({r.message[:100]})")
    # D-flat shaft: the cylinder face is partial
    shaft = env.doc.addObject("Part::Feature", "DShaft")
    shaft.Shape = Part.makeCylinder(4, 30).cut(Part.makeBox(10, 10, 30, V(3.5, -5, 0)))
    env.doc.recompute()
    dface = cyl_face(shaft)
    v_d = shaft.Shape.Volume
    r = env.run("CAD.THREAD", face=dface, size="M8", length=mm(15), name="DThread")
    if check(r.succeeded, f"a partial (D-flat) cylinder face threads ({r.message[:140]})"):
        out = env.doc.getObject("DThread").Shape
        removed = v_d - out.Volume
        check(out.isValid() and len(out.Solids) == 1 and 0.5 * sq < removed < sq,
              f"one valid solid; the flat removes part of the groove: {removed:.3f} < {sq:.3f} mm3")
        pl = [a for a in r.artifacts if a.kind == "thread_report"][0].payload
        check(pl["partial_face"] is True, "report marks the face partial")


def circular_up_to():
    print("[4] BUG-872: circular pattern up to a reference")
    env = Env("E3Pattern")
    seed = env.box("Seed", 4, 4, 4, at=(18, -2, 0))  # centre at (20, 0): angle 0 about Z
    marker = env.box("Marker", 2, 2, 2, at=(-1, 19, 0))  # centre at (0, 20): 90 deg about Z
    r = env.run("CAD.PATTERN.CIRCULAR", base=seed, up_to=marker, angle_spacing=deg(20), name="UpTo")
    if check(r.succeeded, f"up_to + angle_spacing commits ({r.message[:140]})"):
        obj = env.doc.getObject("UpTo")
        n = len(obj.Shape.Solids)
        check(n == 5 and close(obj.Shape.Volume, 5 * 64, 1e-6),
              f"0, 20, 40, 60, 80 deg fit before 90: {n} solids, volume {obj.Shape.Volume:.3f} = 320")
        env.doc.getObject(marker).Placement.Base = V(-1, 19, 0)
        m = env.doc.getObject(marker)
        m.Placement = FoamApp.Placement(V(-21, -1, 0), FoamApp.Rotation())  # now at 180 deg
        env.doc.recompute()
        check(len(obj.Shape.Solids) == 10, f"moving the reference to 180 deg gives 10 instances: {len(obj.Shape.Solids)}")
    r = env.run("CAD.PATTERN.CIRCULAR", base=seed, up_to=marker, name="NoStep", quiet=True)
    check(not r.succeeded and "angle_spacing" in r.message, f"up_to without angle_spacing is refused ({r.message[:100]})")
    r = env.run("CAD.PATTERN.CIRCULAR", base=seed, count=4, name="Plain")
    check(r.succeeded and len(env.doc.getObject("Plain").Shape.Solids) == 4, "a plain count pattern is unchanged")


for fn in (helix_axis_anywhere, parametric_features, thread_options, circular_up_to):
    section(fn)
finish("solid_e3_check")
