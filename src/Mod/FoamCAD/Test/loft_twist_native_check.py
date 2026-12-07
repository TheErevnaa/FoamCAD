"""Headless native check: CAD.LOFT on twisted and tilted closed sections (BUG-2334, BUG-2311, BUG-2310, BUG-2358).

BUG-2334/2311: Part::Loft forces OCC BRepFill_CompatibleWires, which pairs a section's points with the next
section's by searching around each closed wire. When the sections turn clockwise about the loft direction it
pairs them the wrong way round: the loft fails ("BRep_API: command not done") or, worse, builds a valid solid
that has collapsed (a propeller blade twisted 36 -> 18 deg came out at a fifth of its volume). The same
sections listed in reverse order turn counter-clockwise and loft correctly, so each clockwise case is
compared with its counter-clockwise mirror: the solid must be valid and of the same volume.

BUG-2310: closed spline rings in a tilted plane, with their points rounded to 6 decimals as the codec sends
them, must loft and sweep to valid solids.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.param.handlers import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
deg = lambda v: Quantity(float(v), "deg")  # noqa: E731


def main():
    doc = FoamApp.newDocument("LoftTwist")
    try:
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        register_param(facade)
        counter = [0]

        def run(operation, **params):
            counter[0] += 1
            return facade.execute(Command(
                command_id=operation, actor=Actor.USER, source=Source.API,
                expected_revision=graph.head,
                idempotency_key=f"twist-{counter[0]}", params=params))

        def loft(tag, names, **extra):
            result = run("CAD.LOFT", sections=list(names), name=tag, **extra)
            if not result.succeeded:
                return result, None
            obj = doc.getObject(result.created[0].identifier)
            return result, obj

        def summary(obj):
            if obj is None:
                return "no object"
            return "valid %s, solids %d, volume %.3f" % (obj.Shape.isValid(), len(obj.Shape.Solids),
                                                         obj.Shape.Volume)

        def ok(obj):
            return obj is not None and obj.Shape.isValid() and len(obj.Shape.Solids) == 1

        # ---- BUG-2334: single-edge ellipse sketches along +X, each turned about X
        widths, heights, stations = (40, 32, 26, 16), (6, 5, 4, 3), (0, 30, 60, 100)

        def ellipses(tag, turns):
            names = []
            for k, (w, h, x, turn) in enumerate(zip(widths, heights, stations, turns)):
                name = f"{tag}{k}"
                run("CAD.SKETCH.CREATE", name=name, plane="YZ", position=[mm(x), mm(0), mm(0)])
                run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="ellipse", center=[mm(0), mm(0)],
                    major_radius=mm(w / 2), minor_radius=mm(h / 2), angle=deg(turn))
                names.append(name)
            return names

        for case, turns in (("A", (0, -12, -24, -40)), ("B", (90, 78, 66, 50))):
            for ruled in (False, True):
                tag = f"E{case}{'r' if ruled else 's'}"
                cw = ellipses(tag + "cw", turns)
                ccw = ellipses(tag + "ccw", [-t for t in turns])
                result, cw_obj = loft(tag + "cwLoft", cw, solid=True, ruled=ruled)
                _, ccw_obj = loft(tag + "ccwLoft", ccw, solid=True, ruled=ruled)
                # a mirror image, not the same kernel input: the smooth approximation differs by ~4e-5
                same = ok(cw_obj) and ok(ccw_obj) and math.isclose(
                    cw_obj.Shape.Volume, ccw_obj.Shape.Volume, rel_tol=1e-4)
                check(f"BUG-2334 ellipses turning clockwise {turns} {'ruled' if ruled else 'smooth'} "
                      f"({result.status.value}): {summary(cw_obj)}; counter-clockwise mirror {summary(ccw_obj)}",
                      same)
                if ccw_obj is not None:
                    check(f"BUG-2334 counter-clockwise {tag} keeps the given section order",
                          [s.Name for s in ccw_obj.Sections] == ccw)

        # ---- BUG-2358: a smooth loft of twisted one-edge ellipses has one face per section span plus the two
        # caps (3 faces, 3 edges), not the 6 / 12 OCCT's compatibility step left by restarting every section at
        # a new origin, and the twist keeps the untwisted volume (each section's area is unchanged)
        _, flat = loft("EFlat", ellipses("EFlat", (0, 0, 0, 0)), solid=True)
        for turns in ((0, 12, 24, 40), (0, -12, -24, -40)):
            tag = "ET" + "".join("m" if t < 0 else "p" for t in turns[1:])
            result, obj = loft(tag + "Loft", ellipses(tag, turns), solid=True)
            counts = (len(obj.Shape.Faces), len(obj.Shape.Edges)) if obj is not None else None
            change = obj.Shape.Volume / flat.Shape.Volume - 1 if ok(obj) and ok(flat) else None
            check(f"BUG-2358 smooth loft of ellipses turned {turns} ({result.status.value}): {summary(obj)}, "
                  f"faces/edges {counts}, volume {change if change is None else f'{change:+.4%}'} of untwisted",
                  ok(obj) and counts == (3, 3) and abs(change) < 0.002)

        # ---- BUG-2334 after a parameter change: the FoamScan probe's twisted blade (one-edge ellipse sketches
        # whose angle constraint is bound to tip_twist), lofted once with check_compatibility false, then
        # PARAM.SET + PARAM.REGENERATE to twists of both signs: always valid, the -40 / +40 solids mirror
        # images of one another, and no twist far from the untwisted volume (a collapsed loft was 5x off)
        ratio = lambda v: Quantity(float(v), "ratio")  # noqa: E731
        run("PARAM.REGISTER", name="tip_twist", dimension="scalar", value=ratio(40),
            minimum=ratio(-60), maximum=ratio(60))
        names = []
        for k, (w, h, x, frac) in enumerate(zip(widths, heights, stations, (0.0, 0.3, 0.6, 1.0))):
            name = f"Tw{k}"
            run("CAD.SKETCH.CREATE", name=name, plane="YZ", position=[mm(x), mm(0), mm(0)])
            run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="ellipse", center=[mm(0), mm(0)],
                major_radius=mm(w / 2), minor_radius=mm(h / 2), angle=deg(90 - 40 * frac))
            run("CAD.SKETCH.CONSTRAINT.ADD", sketch=name, constraint="major_radius", geometry=0, value=mm(w / 2))
            run("CAD.SKETCH.CONSTRAINT.ADD", sketch=name, constraint="minor_radius", geometry=0, value=mm(h / 2))
            for axis_ in ("distance_x", "distance_y"):
                run("CAD.SKETCH.CONSTRAINT.ADD", sketch=name, constraint=axis_, geometry=0, point=3, value=mm(0))
            run("CAD.SKETCH.CONSTRAINT.ADD", sketch=name, constraint="angle", geometry=1,
                value=deg(90 - 40 * frac), name="rot")
            if frac:
                run("PARAM.REGISTER", name=f"tw_rot{k}", dimension="scalar",
                    value=ratio(math.radians(90 - 40 * frac)),
                    formula=f"(((-(1) * (tip_twist * {frac})) + 90) * 0.01745329252)")
                bound = run("PARAM.BIND.SKETCH", parameter=f"tw_rot{k}", object=name, constraint="rot")
                check(f"BUG-2334 twist parameter bound to {name}.rot ({bound.status.value}: {bound.message})",
                      bound.succeeded)
            names.append(name)
        result, twisted = loft("TwLoft", names, solid=True, check_compatibility=False)
        check(f"BUG-2334 twisted loft with check_compatibility=false ({result.status.value}: {result.message}): "
              f"{summary(twisted)}",
              ok(twisted) and getattr(twisted, "CheckCompatibility", None) is False and [s.Name for s in twisted.Sections] == names)
        volumes = {}
        for twist in (30, 50, 0, -40, 40):
            set_ = run("PARAM.SET", parameter="tip_twist", value=ratio(twist))
            regen = run("PARAM.REGENERATE")
            turned = doc.getObject("Tw3")
            angle = turned.Constraints[turned.getIndexByName("rot")].Value if turned is not None else None
            fine = set_.succeeded and regen.succeeded and ok(twisted) and angle is not None and math.isclose(
                math.degrees(angle), 90 - twist, abs_tol=1e-6)
            volumes[twist] = twisted.Shape.Volume if fine else None
            check(f"BUG-2334 tip_twist {twist} via PARAM.SET ({set_.message}) + PARAM.REGENERATE ({regen.message}): "
                  f"{summary(twisted)}, tip rot {None if angle is None else round(math.degrees(angle), 3)} deg", fine)
        if None not in volumes.values():
            check(f"BUG-2334 twist -40 and +40 are mirror images ({volumes[-40]:.3f} / {volumes[40]:.3f})",
                  math.isclose(volumes[-40], volumes[40], rel_tol=1e-6))
            check(f"BUG-2334 no twist collapses the blade ({ {t: round(v, 1) for t, v in volumes.items()} })",
                  all(abs(v / volumes[0] - 1) < 0.05 for v in volumes.values()))
        result, _ = loft("TwBad", names, solid=True, check_compatibility=False, seams=[f"{n}.Vertex1" for n in names])
        check(f"BUG-2334 check_compatibility with seams is refused ({result.status.value}: {result.message})",
              not result.succeeded and "check_compatibility" in (result.message or ""))

        # ---- BUG-2311: the FoamScan propeller blade, 6 closed 16-point spline sections
        def blade(tag, p0, p1, order=1):
            fracs, x0, rc, tc, tip = (0.0, 0.1, 0.3, 0.55, 0.8, 1.0), 10.0, 48.0, 22.0, 150.0
            zc = 0.5 * rc * math.sin(math.radians(p0)) + 0.5 * 0.12 * rc + 1.5
            names = []
            for i, f in enumerate(fracs):
                x = x0 + f * (tip - x0)
                c = (rc + (tc - rc) * f) * (1 + 0.3 * math.sin(math.pi * f))
                th = math.radians(p0 + (p1 - p0) * f)
                points = []
                for k in range(16):
                    phi = 2 * math.pi * k / 16
                    u = 0.5 * c * math.cos(phi)
                    v = 0.06 * c * math.sin(phi) + 0.05 * c * math.sin(phi) ** 2
                    points.append([mm(round(q, 6)) for q in (x, u * math.cos(th) - v * math.sin(th),
                                                             zc + u * math.sin(th) + v * math.cos(th))])
                name = f"{tag}{i}"
                run("CAD.CURVE.CREATE", kind="spline", name=name, closed=True, points=points)
                names.append(name)
            return names[::order]

        for p0, p1 in ((36, 14), (36, 18)):
            tag = f"Bl{p0}_{p1}"
            result, obj = loft(tag, blade(tag + "s", p0, p1), solid=True)
            _, mirror = loft(tag + "m", blade(tag + "ms", p0, p1, order=-1), solid=True)
            check(f"BUG-2311 blade twisted {p0} -> {p1} deg ({result.status.value}): {summary(obj)}; "
                  f"same sections listed tip to root {summary(mirror)}",
                  ok(obj) and ok(mirror) and math.isclose(obj.Shape.Volume, mirror.Shape.Volume, rel_tol=1e-6))

        # ---- BUG-2310: 12-point rings normal to a direction 40 deg off X, points rounded to 6 decimals
        axis = FoamApp.Vector(math.cos(math.radians(40)), math.sin(math.radians(40)), 0)
        e1 = FoamApp.Vector(0, 0, 1).cross(axis).normalize()
        e2 = axis.cross(e1).normalize()

        def ring(name, along, a, b):
            centre = axis * along
            points = []
            for k in range(12):
                t = 2 * math.pi * k / 12
                p = centre + e1 * (a * math.cos(t)) + e2 * (b * math.sin(t))
                points.append([mm(round(q, 6)) for q in (p.x, p.y, p.z)])
            run("CAD.CURVE.CREATE", kind="spline", name=name, closed=True, points=points)
            return name

        for count in (2, 3):
            names = [ring(f"T{count}r{i}", 40.0 * i, 12.0 - 2 * i, 8.0 - i) for i in range(count)]
            result, obj = loft(f"T{count}Loft", names, solid=True)
            check(f"BUG-2310 tilted {count}-section loft solid=true ({result.status.value}): {summary(obj)}",
                  ok(obj))
        prof = ring("TSprof", 0.0, 10.0, 6.0)
        path_points = [[mm(q) for q in (axis * s + FoamApp.Vector(0, 0, 0.002 * s * s))] for s in (0, 30, 60, 90)]
        run("CAD.CURVE.CREATE", kind="spline", name="TSpath", closed=False, points=path_points)
        result = run("CAD.SWEEP", profile="TSprof", path="TSpath", solid=True, name="TSweep")
        obj = doc.getObject(result.created[0].identifier) if result.succeeded else None
        check(f"BUG-2310 tilted ring swept solid=true ({result.status.value}): {summary(obj)}", ok(obj))
    finally:
        FoamApp.closeDocument(doc.Name)
    print(f"loft_twist_native_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
