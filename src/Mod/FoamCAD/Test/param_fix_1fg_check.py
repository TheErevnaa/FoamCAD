# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 lane 1FG native check (FoamCADCmd): the parameter fixes on real sketches and placements.

[1] BUG-2333  an angle parameter bound to a sketch Angle constraint turns the line by that many degrees
              (30, 50, 0, -40 from the line's own direction), through PARAM.SET rebuild:true;
[2] BUG-2325  a bare-number formula on a length parameter (-14 - 4) is -18 mm and drives a placement;
[3] BUG-2331  PARAM.RENAME rewrites the formulas and configurations that read the name, in one revision;
[4] BUG-2332  an object renamed by CAD.OBJECT.RENAME is addressed by its new label (unique label), also as
              "Label.Face1" / "Label.Edge2", and inside mapping values (fill boundaries, a loft end face, guide tangents);
[5] BUG-2329  PARAM.REGISTER.BATCH registers the scaling case (a, d0..d9, z0..z9) in one revision;
[6] BUG-2336  a parameter bound to one number of a float list (`Twist[1]`) drives it;
[7] BUG-2335  a placement rotation bound by axis components and angle is right after ONE regeneration (and with
              only x / y bound, the axis is the same whatever came before)
              (alpha 30 / phi 90: x extent 34.64, y extent 40.0), and yaw / pitch / roll are bindable;
[8] BUG-2344  an ellipse whose bound sizes cross turns a quarter turn instead of refusing the point;
[9] BUG-2354  the register row's recipe B: major = max(w, h)/2, minor = min(w, h)/2, angle bound, w 30,
              h 20 -> 40 -> 20 and on: the step back no longer leaves the sketch conflicting;
[10] BUG-2353 the register row's recipe A (150 x 100 at 0 deg): an ellipse axis line runs from the + vertex to
              the - vertex (major: the ellipse's angle + 180, minor: - 90); geometry kept, the tool says so.
Run:  FoamCADCmd Test/param_fix_1fg_check.py
"""
import math

from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

import FoamApp  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402

from foamcad.facade import Actor, Command, Quantity, Source  # noqa: E402

V = FoamApp.Vector


def deg(value):
    return Quantity(float(value), "deg")


def ratio(value):
    return Quantity(float(value), "")


def line_direction(sk, line):
    g = sk.Geometry[line]
    d = g.EndPoint - g.StartPoint
    return math.degrees(math.atan2(d.y, d.x))


def same_angle(a, b, period=360.0, tol=1e-6):
    return abs(math.remainder(a - b, period)) < tol


def ellipse_sketch(doc, name, major, minor, orient="Horizontal"):
    """A centred ellipse with exposed axis lines: `ma` / `mi` Distance on the major / minor line (2 x radius)."""
    sk = doc.addObject("Sketcher::SketchObject", name)
    e = sk.addGeometry(Part.Ellipse(V(major, 0, 0), V(0, minor, 0), V(0, 0, 0)), False)
    sk.exposeInternalGeometry(e)
    lines = [c.First for c in sk.Constraints if c.Type == "InternalAlignment" and c.Second == e
             and sk.Geometry[c.First].TypeId == "Part::GeomLineSegment"]
    lines.sort(key=lambda i: -(sk.Geometry[i].EndPoint - sk.Geometry[i].StartPoint).Length)
    major_line, minor_line = lines
    sk.renameConstraint(sk.addConstraint(Sketcher.Constraint("Distance", major_line, 2 * major)), "ma")
    sk.renameConstraint(sk.addConstraint(Sketcher.Constraint("Distance", minor_line, 2 * minor)), "mi")
    sk.addConstraint(Sketcher.Constraint("DistanceX", -1, 1, e, 3, 0.0))
    sk.addConstraint(Sketcher.Constraint("DistanceY", -1, 1, e, 3, 0.0))
    if orient == "Horizontal":
        sk.addConstraint(Sketcher.Constraint("Horizontal", major_line))
    else:
        index = sk.addConstraint(Sketcher.Constraint("Angle", major_line, math.radians(line_direction(sk, major_line))))
        sk.renameConstraint(index, orient)
    doc.recompute()
    return sk, e, major_line


def run_agent(env, command_id, **params):
    env.count += 1
    return env.facade.execute(Command(
        command_id=command_id, actor=Actor.AGENT, source=Source.FOAMAGENT, expected_revision=env.graph.head,
        idempotency_key=f"1fg-agent-{env.count}", params=params))


def registry(env):
    return env.regions.__foamcad_parameters__


def main():
    env = Env("param1fg")
    doc = env.doc

    print("[1] BUG-2333: a degree parameter on a sketch Angle constraint")
    sk, _e, major_line = ellipse_sketch(doc, "Rot", 20.0, 4.0, orient="rot")
    start = line_direction(sk, major_line)
    check(env.run("PARAM.REGISTER", name="rot", value=deg(start)).succeeded, f"register rot = {start:.4f} deg")
    r = env.run("PARAM.BIND.SKETCH", parameter="rot", object="Rot", constraint="rot")
    check(r.succeeded, f"bind rot -> Rot.rot: {r.message}")
    for turn in (30.0, 50.0, 0.0, -40.0):
        r = env.run("PARAM.SET", parameter="rot", value=deg(start + turn), rebuild=True)
        got = line_direction(sk, major_line) - start
        check(r.succeeded and same_angle(got, turn), f"turn {turn:+.0f} deg: the line turned {got:+.4f} deg")
        stored = sk.Constraints[sk.getIndexByName("rot")].Value
        check(abs(math.remainder(stored - math.radians(start + turn), 2 * math.pi)) < 1e-9,
              f"  the constraint stores radians ({stored:.6f})")

    print("[2] BUG-2325: a bare-number formula takes the declared dimension")
    base = doc.addObject("Sketcher::SketchObject", "Floor")
    doc.recompute()
    r = env.run("PARAM.REGISTER", name="floor_z", dimension="length", formula="-14 - 4")
    check(r.succeeded, f"register floor_z = -14 - 4 as a length: {r.message}")
    check(env.run("PARAM.BIND.PROPERTY", parameter="floor_z", object="Floor", property="Placement.Base.z").succeeded,
          "bind floor_z -> Floor.Placement.Base.z")
    check(env.run("PARAM.REGENERATE", values={}).succeeded, "regenerate")
    check(abs(base.Placement.Base.z + 18.0) < 1e-9, f"Floor sits at z = -18 mm ({base.Placement.Base.z})")

    print("[3] BUG-2331: PARAM.RENAME")
    check(env.run("PARAM.REGISTER", name="fsab_dia", dimension="length", value=mm(40), unit="mm").succeeded,
          "register fsab_dia")
    check(env.run("PARAM.REGISTER", name="fsab_r", formula="fsab_dia / 2").succeeded, "register fsab_r = fsab_dia / 2")
    check(env.run("PARAM.CONFIG.ADD", name="Big", values={"fsab_dia": mm(60)}).succeeded, "configuration Big")
    head = env.graph.head
    r = env.run("PARAM.RENAME", parameter="fsab_dia", new_name="dia")
    check(r.succeeded, f"PARAM.RENAME fsab_dia -> dia: {r.message}")
    check(env.graph.get(env.graph.head).parent == head, "one revision")
    reg = registry(env)
    check(reg.find_by_export_name("fsab_r").formula == "dia / 2", f"formula rewritten ({reg.find_by_export_name('fsab_r').formula})")
    check(any("dia" in row["values"] and "fsab_dia" not in row["values"] for row in reg.configurations),
          "the configuration value moved to the new name")
    env.run("PARAM.SET", parameter="dia", value=mm(50))
    check(abs(reg.find_by_export_name("fsab_r").value - 25.0) < 1e-9, "fsab_r follows dia (25)")
    check(not env.run("PARAM.RENAME", parameter="dia", new_name="fsab_r", quiet=True).succeeded,
          "renaming onto a taken name is refused")

    print("[4] BUG-2332: an object addressed by its label")
    env.run("CAD.SKETCH.CREATE", name="fsab_sk", plane="XY")
    r = env.run("CAD.OBJECT.RENAME", object="fsab_sk", label="sk")
    check(r.succeeded, f"CAD.OBJECT.RENAME fsab_sk -> label sk: {r.message}")
    r = env.run("CAD.DELETE", objects=["sk"])
    check(r.succeeded and doc.getObject("fsab_sk") is None, f"CAD.DELETE objects=['sk'] deletes fsab_sk: {r.message}")
    one, two = doc.addObject("App::FeaturePython", "TwinA"), doc.addObject("App::FeaturePython", "TwinB")
    one.Label, two.Label = "twin", "twin"
    if one.Label == two.Label:
        r = env.run("CAD.DELETE", objects=["twin"], quiet=True)
        check(not r.succeeded and "TwinA" in r.message and "TwinB" in r.message,
              f"a shared label is refused with the candidates: {r.message}")
    else:
        print(f"    (skipped: this document keeps labels unique: {one.Label!r}, {two.Label!r})")
    # Lead follow-up: element references "Label.Face3" / "Label.Edge2" resolve their object part too.
    from foamcad.facade.params import resolve_qualified  # noqa: PLC0415

    lid = doc.addObject("Part::Box", "LidBox")
    lid.Label = "Lid"
    doc.recompute()
    got = resolve_qualified("CAD.CURVE.INTERSECT", {"a": "Lid.Face1", "b": "Lid"}, doc.Name)
    check(got == {"a": "LidBox.Face1", "b": "LidBox"}, f"AnyOf(object, 'Object.FaceN'): {got}")
    got = resolve_qualified("CAD.LOFT", {"seams": ["Lid.Edge2", "Lid.Vertex4"]}, doc.Name)
    check(got == {"seams": ["LidBox.Edge2", "LidBox.Vertex4"]}, f"a list of 'Object.EdgeN' references: {got}")
    got = resolve_qualified("CAD.CURVE.CREATE", {"face": "LidBox.Face1"}, doc.Name)
    check(got == {"face": "LidBox.Face1"}, f"an internal name is kept: {got}")
    # Lead follow-up: references inside mapping values, by label and by internal name.
    for ref in ("Lid", "LidBox"):
        got = resolve_qualified("CAD.SURFACE.FILL", {"boundaries": [
            f"{ref}.Edge1", {"edge": f"{ref}.Edge2", "support": f"{ref}.Face1"}]}, doc.Name)
        check(got == {"boundaries": ["LidBox.Edge1", {"edge": "LidBox.Edge2", "support": "LidBox.Face1"}]},
              f"CAD.SURFACE.FILL boundaries given as {ref}: {got}")
        got = resolve_qualified("CAD.LOFT", {"end": {"condition": "tangent", "face": f"{ref}.Face3"},
                                             "guide_tangents": [{"guide": f"{ref}.Edge4", "face": f"{ref}.Face2"}]},
                                doc.Name)
        check(got == {"end": {"condition": "tangent", "face": "LidBox.Face3"},
                      "guide_tangents": [{"guide": "LidBox.Edge4", "face": "LidBox.Face2"}]},
              f"CAD.LOFT end face and guide tangents given as {ref}: {got}")

    print("[5] BUG-2329: PARAM.REGISTER.BATCH, the scaling case")
    entries = [{"name": "a", "dimension": "length", "unit": "mm", "value": mm(10), "minimum": mm(1), "maximum": mm(100)}]
    for i in range(10):
        entries.append({"name": f"d{i}", "dimension": "length", "unit": "mm", "value": mm(10 + i * 0.01),
                        "formula": f"(a + {i * 0.01:g} mm)"})
        entries.append({"name": f"z{i}", "dimension": "length", "unit": "mm", "value": mm(i),
                        "formula": f"(a * 0 + {i} mm)"})
    head = env.graph.head
    r = run_agent(env, "PARAM.REGISTER.BATCH", parameters=entries)
    check(r.succeeded, f"21 parameters in one command: {r.message}")
    check(env.graph.get(env.graph.head).parent == head, "one revision")
    d9, z9 = (registry(env).find_by_export_name(n) for n in ("d9", "z9"))
    check(d9 is not None and z9 is not None and abs(d9.value - 10.09) < 1e-9 and z9.value == 9.0, "d9 = 10.09, z9 = 9")
    bad = run_agent(env, "PARAM.REGISTER.BATCH", parameters=[{"name": "e1", "value": mm(1)}, {"name": "e2", "formula": "nope"}])
    check(not bad.succeeded and "parameters[1]" in bad.message and registry(env).find_by_export_name("e1") is None,
          f"a bad entry registers none: {bad.message}")

    print("[6] BUG-2336: Twist[1], one number of a float list")
    law = doc.addObject("App::FeaturePython", "Law")
    law.addProperty("App::PropertyFloatList", "Twist", "Law", "Twist (deg) at each station")
    law.Twist = [0.0, 0.0, 0.0]
    check(env.run("PARAM.REGISTER", name="mid_twist", value=deg(15)).succeeded, "register mid_twist")
    r = env.run("PARAM.BIND.PROPERTY", parameter="mid_twist", object="Law", property="Twist[1]")
    check(r.succeeded, f"bind mid_twist -> Law.Twist[1]: {r.message}")
    check(env.run("PARAM.SET", parameter="mid_twist", value=deg(25), rebuild=True).succeeded, "set 25 deg")
    check(list(law.Twist) == [0.0, 25.0, 0.0], f"Twist = {list(law.Twist)}")

    print("[7] BUG-2335: a live tilt, right after one regeneration")
    tilt = doc.addObject("Sketcher::SketchObject", "Tilt")
    tilt.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 20.0), False)
    tilt.Placement = FoamApp.Placement(V(0, 0, 20), FoamApp.Rotation())
    doc.recompute()
    env.run("PARAM.REGISTER", name="az_alpha", value=deg(10), minimum=deg(-45), maximum=deg(45))
    env.run("PARAM.REGISTER", name="az_phi", value=deg(0), minimum=deg(-180), maximum=deg(180))
    env.run("PARAM.REGISTER", name="az_ax", dimension="scalar", value=ratio(1), formula="cos(az_phi)")
    env.run("PARAM.REGISTER", name="az_ay", dimension="scalar", value=ratio(0), formula="sin(az_phi)")
    env.run("PARAM.REGISTER", name="az_az", dimension="scalar", value=ratio(0), formula="0 * az_ax")
    for parameter, target in (("az_ax", "Axis.x"), ("az_ay", "Axis.y"), ("az_az", "Axis.z"), ("az_alpha", "Angle")):
        check(env.run("PARAM.BIND.PROPERTY", parameter=parameter, object="Tilt",
                      property=f"Placement.Rotation.{target}").succeeded, f"bind {parameter} -> Rotation.{target}")
    for alpha, phi in ((10, 0), (30, 0), (30, 90), (30, 45), (30, 0), (0, 0), (30, 135)):
        env.run("PARAM.SET", parameter="az_alpha", value=deg(alpha))
        env.run("PARAM.SET", parameter="az_phi", value=deg(phi))
        check(env.run("PARAM.REGENERATE", values={}).succeeded, f"alpha {alpha} phi {phi}: one regeneration")
        doc.recompute()
        normal = FoamApp.Rotation(V(math.cos(math.radians(phi)), math.sin(math.radians(phi)), 0), alpha).multVec(V(0, 0, 1))
        want = [40.0 * math.sqrt(max(0.0, 1.0 - c * c)) for c in (normal.x, normal.y, normal.z)]
        box = tilt.Shape.BoundBox
        got = [box.XLength, box.YLength, box.ZLength]
        check(max(abs(g - w) for g, w in zip(got, want)) < 1e-3,
              f"  extents {[round(g, 3) for g in got]} (expected {[round(w, 3) for w in want]})")
    yaw = doc.addObject("Sketcher::SketchObject", "Ypr")
    doc.recompute()
    env.run("PARAM.REGISTER", name="pitch", value=deg(0))
    r = env.run("PARAM.BIND.PROPERTY", parameter="pitch", object="Ypr", property="Placement.Rotation.Pitch")
    check(r.succeeded, f"bind pitch -> Placement.Rotation.Pitch: {r.message}")
    for value in (30.0, -20.0):
        env.run("PARAM.SET", parameter="pitch", value=deg(value), rebuild=True)
        got = yaw.Placement.Rotation.getYawPitchRoll()
        check(abs(got[1] - value) < 1e-9 and abs(got[0]) < 1e-9 and abs(got[2]) < 1e-9, f"pitch {value}: ypr {got}")
    # Lead follow-up: only Axis.x / Axis.y bound (FoamScan tilt_xy); an unbound z counts as 0, whatever came before.
    part = doc.addObject("Sketcher::SketchObject", "TiltXY")
    part.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(0, 0, 1), 30))  # Angle unbound: kept
    doc.recompute()
    env.run("PARAM.REGISTER", name="txy_phi", value=deg(0), minimum=deg(-180), maximum=deg(180))
    env.run("PARAM.REGISTER", name="txy_ax", dimension="scalar", value=ratio(1), formula="cos(txy_phi)")
    env.run("PARAM.REGISTER", name="txy_ay", dimension="scalar", value=ratio(0), formula="sin(txy_phi)")
    for parameter, target in (("txy_ax", "Axis.x"), ("txy_ay", "Axis.y")):
        env.run("PARAM.BIND.PROPERTY", parameter=parameter, object="TiltXY", property=f"Placement.Rotation.{target}")
    for phi in (90, 0, 135, 45):
        env.run("PARAM.SET", parameter="txy_phi", value=deg(phi))
        env.run("PARAM.REGENERATE", values={})
    axis = part.Placement.Rotation.Axis
    check(abs(axis.x - math.sqrt(0.5)) < 1e-9 and abs(axis.y - math.sqrt(0.5)) < 1e-9 and abs(axis.z) < 1e-9,
          f"x / y bound, phi 90 -> 0 -> 135 -> 45: axis ({axis.x:.6f}, {axis.y:.6f}, {axis.z:.6f}) is (0.707107, 0.707107, 0)")

    print("[8] BUG-2344: an ellipse whose bound sizes cross")
    for orient in ("Horizontal", "turn"):
        name = f"Oval{orient[0]}"
        oval, ellipse, _major = ellipse_sketch(doc, name, 30.0, 20.0, orient=orient)
        w, h = f"w_{name.lower()}", f"h_{name.lower()}"
        env.run("PARAM.REGISTER", name=w, value=mm(30))
        env.run("PARAM.REGISTER", name=h, value=mm(20))
        env.run("PARAM.BIND.SKETCH", parameter=w, object=name, constraint="ma")
        env.run("PARAM.BIND.SKETCH", parameter=h, object=name, constraint="mi")
        if orient != "Horizontal":
            env.run("PARAM.REGISTER", name=f"t_{name.lower()}", value=deg(math.degrees(oval.Constraints[oval.getIndexByName(orient)].Value)))
            env.run("PARAM.BIND.SKETCH", parameter=f"t_{name.lower()}", object=name, constraint=orient)
        for width, height in ((20.0, 35.0), (30.0, 20.0), (15.0, 15.5)):
            r = env.run("PARAM.REGENERATE", values={w: mm(width), h: mm(height)})
            doc.recompute()
            g = oval.Geometry[ellipse]
            ma = oval.Constraints[oval.getIndexByName("ma")]
            along = line_direction(oval, ma.First)
            check(r.succeeded and abs(g.MajorRadius - max(width, height)) < 1e-6
                  and abs(g.MinorRadius - min(width, height)) < 1e-6,
                  f"{name} w {width} h {height}: {r.message}; radii {g.MajorRadius:.4f} / {g.MinorRadius:.4f}")
            check(abs(ma.Value - 2 * width) < 1e-6 and same_angle(along, 0.0, 180.0, 1e-6),
                  f"  'ma' is {ma.Value:.4f} and still lies along x ({along:.4f} deg)")
            if any("swapped" in x for x in r.warnings):
                print(f"    {[x for x in r.warnings if 'swapped' in x]}")
    print("[9] BUG-2354: an ellipse's new major radius equal to its old minor")
    oval, ellipse, major_line = ellipse_sketch(doc, "Mirror", 15.0, 10.0, orient="turn")
    env.run("PARAM.REGISTER", name="mw", value=mm(30))
    env.run("PARAM.REGISTER", name="mh", value=mm(20))
    env.run("PARAM.REGISTER", name="m_major", formula="max(mw, mh) / 2")
    env.run("PARAM.REGISTER", name="m_minor", formula="min(mw, mh) / 2")
    # as FoamScan emits it: the turn is a scalar parameter in radians (BUG-2333 workaround)
    env.run("PARAM.REGISTER", name="m_turn", dimension="scalar", formula="radians(270) if mh > mw else radians(180)")
    for parameter, constraint in (("m_major", "ma"), ("m_minor", "mi"), ("m_turn", "turn")):
        r = env.run("PARAM.BIND.SKETCH", parameter=parameter, object="Mirror", constraint=constraint)
        check(r.succeeded, f"bind {parameter} -> Mirror.{constraint}: {r.message}")
    for height in (40.0, 20.0, 40.0, 20.0, 30.0, 20.0, 25.0):
        env.run("PARAM.SET", parameter="mh", value=mm(height))
        r = env.run("PARAM.REGENERATE", values={}, quiet=height == 30.0)
        doc.recompute()
        g = oval.Geometry[ellipse]
        if height == 30.0:  # w == h: a circle is not an ellipse; refused, and the sketch stays usable
            check(not r.succeeded and abs(g.MajorRadius - 15.0) < 1e-6 and abs(g.MinorRadius - 10.0) < 1e-6,
                  f"w 30 h 30 (equal axes) is refused and the sketch is unchanged: {r.message}")
            continue
        want = (max(30.0, height) / 2, min(30.0, height) / 2)
        check(r.succeeded and abs(g.MajorRadius - want[0]) < 1e-6 and abs(g.MinorRadius - want[1]) < 1e-6,
              f"w 30 h {height}: {r.message}; radii {g.MajorRadius:.4f} / {g.MinorRadius:.4f} (want {want})")

    print("[10] BUG-2353: which way an ellipse's axis lines run")
    env.run("CAD.SKETCH.CREATE", name="Dir", plane="XY")
    env.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="Dir", geometry="ellipse", center=[mm(0), mm(0)],
            major_radius=mm(150), minor_radius=mm(100), angle=deg(0))
    for kind, value in (("major_radius", 150), ("minor_radius", 100)):
        env.run("CAD.SKETCH.CONSTRAINT.ADD", sketch="Dir", constraint=kind, geometry=0, value=mm(value))
    for kind in ("distance_x", "distance_y"):
        env.run("CAD.SKETCH.CONSTRAINT.ADD", sketch="Dir", constraint=kind, geometry=0, point=3, value=mm(0))
    sk = doc.getObject("Dir")
    lines = {c.First for c in sk.Constraints if c.Type == "InternalAlignment" and c.Second == 0
             and sk.Geometry[c.First].TypeId == "Part::GeomLineSegment"}
    directions = sorted(round(math.remainder(line_direction(sk, i), 360), 6) for i in lines)
    check(directions == [-90.0, 180.0] or directions == [-180.0, -90.0],
          f"the axis lines of a 0 deg ellipse point at {directions} (major 180, minor -90)")
    r = env.run("CAD.SKETCH.CONSTRAINT.ADD", sketch="Dir", constraint="angle", geometry=1, value=deg(180), quiet=True)
    check(r.succeeded, f"angle 180 deg on the major axis line keeps the drawn ellipse: {r.message}")
    from foamcad.facade.param_spec import SPEC  # noqa: PLC0415
    text = SPEC["CAD.SKETCH.CONSTRAINT.ADD"]["value"].description
    check("+ vertex to the - vertex" in text and "+ 180 deg" in text, "the tool description states the line's direction")

    print("[11] BUG-2356: a parameter named like a formula function or constant")
    check(env.run("PARAM.REGISTER", name="floor", dimension="length", value=mm(5), unit="mm").succeeded,
          "register floor = 5 mm")
    r = env.run("PARAM.REGISTER", name="body_floor_z", dimension="length", formula="((0 * 1 mm) + floor)")
    check(r.succeeded and abs(registry(env).find_by_export_name("body_floor_z").value - 5.0) < 1e-9,
          f"body_floor_z = ((0 * 1 mm) + floor) reads the parameter: {r.message}")
    r = env.run("PARAM.REGISTER", name="whole_floor", dimension="length", formula="floor(floor / 1 mm + 0.7) * 1 mm")
    check(r.succeeded and abs(registry(env).find_by_export_name("whole_floor").value - 5.0) < 1e-9,
          f"floor(floor / 1 mm + 0.7) * 1 mm: called it is the function, bare the parameter: {r.message}")
    check(env.run("PARAM.SET", parameter="floor", value=mm(7.5)).succeeded
          and abs(registry(env).find_by_export_name("body_floor_z").value - 7.5) < 1e-9
          and abs(registry(env).find_by_export_name("whole_floor").value - 8.0) < 1e-9,
          "PARAM.SET floor = 7.5 mm drives both (7.5 and 8.0)")
    r = env.run("PARAM.REGISTER", name="pi", dimension="length", value=mm(5), quiet=True)
    check(not r.succeeded and "reserved" in r.message, f"a parameter named pi is refused as reserved: {r.message}")
    finish("PARAM_1FG")


main()
