# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q05 / CR-05 check: intent-preserving direct edits on an imported STEP flange.

A flange (disc R60 x 20, central bore r10, counterbore r15 x 4 from the top,
six r4 bolt holes on a 80 mm pitch circle) is generated, exported to STEP and
imported as a dumb solid. Then, through the facade:

  * move the bore: the counterbore stays coaxial with it (and the bolt circle
    stays concentric with it); every position is compared with a closed form;
  * resize the bolt circle: six holes, equal spacing, equal radius, on the new
    pitch circle;
  * the same edits with a relation unticked report it broken instead;
  * a protected relation that cannot be kept refuses the edit and changes
    nothing;
  * pull a hole radius, pull a face, replace a face: the relations are kept
    and reported, or the edit is refused;
  * the node recomputes and survives save/reopen to the same geometry.

The geometry is measured here directly from OCC faces, independently of
`foamcad.direct.relations`, which is the code under test.

Run:  foamcadcmd Test/direct_relations_q05_check.py
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.direct import relations as R  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
_failures: list = []
_counter = [0]

DISC_R, HEIGHT = 60.0, 20.0
BORE_R, CBORE_R, CBORE_DEPTH = 10.0, 15.0, 4.0
BOLT_R, PITCH_R, BOLTS = 4.0, 40.0, 6
TOL = 1e-6


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def mm(value):
    return Quantity(float(value), "mm")


def run(facade, graph, command_id, **params):
    _counter[0] += 1
    return facade.execute(Command(
        command_id=command_id, actor=Actor.USER, source=Source.GUI,
        expected_revision=graph.head, idempotency_key=f"q05-{_counter[0]}", params=params))


def make_flange():
    body = Part.makeCylinder(DISC_R, HEIGHT)
    tools = [Part.makeCylinder(BORE_R, HEIGHT + 2.0, FoamApp.Vector(0, 0, -1)),
             Part.makeCylinder(CBORE_R, CBORE_DEPTH + 1.0, FoamApp.Vector(0, 0, HEIGHT - CBORE_DEPTH))]
    for k in range(BOLTS):
        a = 2.0 * math.pi * k / BOLTS
        tools.append(Part.makeCylinder(BOLT_R, HEIGHT + 2.0,
                                       FoamApp.Vector(PITCH_R * math.cos(a), PITCH_R * math.sin(a), -1)))
    for tool in tools:
        body = body.cut(tool)
    return body.removeSplitter()


def cylinders(shape):
    """[(radius, x, y, is_bore)] of every Z-axis cylindrical wall, from OCC directly."""
    out = []
    for face in shape.Faces:
        surface = face.Surface
        if type(surface).__name__ != "Cylinder":
            continue
        c, axis = surface.Center, surface.Axis
        u0, u1, v0, v1 = face.ParameterRange
        um, vm = (u0 + u1) / 2.0, (v0 + v1) / 2.0
        point, normal = face.valueAt(um, vm), face.normalAt(um, vm)
        on_axis = FoamApp.Vector(c.x, c.y, c.z) + axis * (point - c).dot(axis)
        bore = (point - on_axis).dot(normal) < 0  # a bore's outward normal points at its axis
        out.append((round(float(surface.Radius), 9), c.x, c.y, bore))
    return out


def at(shape, radius, x, y, tol=TOL):
    return any(abs(r - radius) < tol and abs(cx - x) < tol and abs(cy - y) < tol
               for r, cx, cy, _b in cylinders(shape))


def bolt_holes(shape, radius=BOLT_R):
    return sorted((cx, cy) for r, cx, cy, bore in cylinders(shape) if abs(r - radius) < 1e-6 and bore)


def spacing_error(points, centre):
    """Largest deviation of the holes from an equal-spaced circle about `centre`, mm."""
    angles = sorted(math.atan2(y - centre[1], x - centre[0]) for x, y in points)
    n = len(angles)
    rho = sum(math.hypot(x - centre[0], y - centre[1]) for x, y in points) / n
    gaps = [(angles[(i + 1) % n] - angles[i]) % (2 * math.pi) for i in range(n)]
    radial = max(abs(math.hypot(x - centre[0], y - centre[1]) - rho) for x, y in points)
    return max(max(abs(g - 2 * math.pi / n) * rho for g in gaps), radial)


def wall(shape, radius, x, y):
    for i, face in enumerate(shape.Faces, start=1):
        s = face.Surface
        if type(s).__name__ == "Cylinder" and abs(s.Radius - radius) < 1e-6 \
                and abs(s.Center.x - x) < 1e-6 and abs(s.Center.y - y) < 1e-6:
            return i
    raise AssertionError(f"no cylinder r={radius} at ({x}, {y})")


def facade_for(doc):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_direct(facade)
    return facade, graph


def relations_payload(result):
    for artifact in result.artifacts:
        if artifact.kind == "direct_relations":
            return artifact.payload
    return None


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="foamcad_q05_"))
    print("=" * 72)
    print("FoamCAD Q05 / CR-05 intent-preserving direct edits")
    print("=" * 72)

    print("\n[1] Generate the flange, export STEP, import as a dumb solid")
    source = FoamApp.newDocument("q05src")
    feature = source.addObject("Part::Feature", "Flange")
    feature.Shape = make_flange()
    source.recompute()
    step = workdir / "flange.step"
    Part.export([feature], str(step))
    FoamApp.closeDocument(source.Name)
    doc = FoamApp.newDocument("q05")
    Part.insert(str(step), doc.Name)
    doc.recompute()
    solids = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids]
    check(len(solids) == 1 and not solids[0].OutList, "imported one dumb solid (no feature tree)")
    flange = solids[0]
    base = flange.Name
    volume = abs(flange.Shape.Volume)
    check(abs(volume - abs(make_flange().Volume)) < 1e-6, f"STEP round trip keeps the volume ({volume:.6f} mm^3)")
    facade, graph = facade_for(doc)

    print("\n[2] Inferred relations (from the faces alone)")
    model = R.model_of_shape(flange.Shape)
    by_kind = {}
    for rel in model.relations:
        by_kind.setdefault(rel.kind, []).append(rel)
    print(f"{INFO} {[(k, len(v)) for k, v in sorted(by_kind.items())]}")
    check(len(by_kind.get("coaxial", [])) == 1, "bore and counterbore are coaxial")
    check(len(by_kind.get("bolt_circle", [])) == 1 and len(model.patterns) == 1, "one bolt circle")
    pattern = next(iter(model.patterns.values()))
    check(pattern.count == BOLTS and abs(pattern.pitch_diameter - 2 * PITCH_R) < TOL,
          f"{BOLTS} holes on pitch diameter {pattern.pitch_diameter:.9f} (closed form {2 * PITCH_R})")
    check(len(by_kind.get("equal_radius", [])) == 1, "the bolt holes have equal radius")
    check(len(by_kind.get("concentric", [])) == 3, "bore/bolt circle/outline concentricity (3 pairs)")
    bore_wall = wall(flange.Shape, BORE_R, 0, 0)
    bolt_wall = wall(flange.Shape, BOLT_R, PITCH_R, 0)
    ids = [r.id for r in model.relations]
    outline = [r.id for r in model.relations if r.data.get("mixed")]
    check(len(outline) == 2, "two relations tie the holes to the outer wall (off by default)")

    print("\n[3] Move the bore 2 mm in X: the counterbore and bolt circle keep their relation")
    before = len(doc.Objects)
    result = run(facade, graph, "DIRECT.MOVE.FACE", base=base, faces=[bore_wall], feature=True,
                 translation=[mm(2), mm(0), mm(0)])
    if not check(result.succeeded, f"move bore: {result.status.value} {result.message or ''}"):
        return report()
    node = doc.getObject(result.created[0].identifier)
    shape = node.Shape
    check(at(shape, BORE_R, 2, 0), "bore is at (2, 0)")
    check(at(shape, CBORE_R, 2, 0), "counterbore followed: coaxial with the bore at (2, 0)")
    exact = all(any(abs(x - (PITCH_R * math.cos(2 * math.pi * k / BOLTS) + 2)) < TOL
                    and abs(y - PITCH_R * math.sin(2 * math.pi * k / BOLTS)) < TOL
                    for x, y in bolt_holes(shape)) for k in range(BOLTS))
    check(exact and len(bolt_holes(shape)) == BOLTS, "six bolt holes at the closed-form positions (slid with the bore)")
    check(spacing_error(bolt_holes(shape), (2.0, 0.0)) < TOL, "bolt circle still equally spaced, equal radius, centred on the bore")
    check(at(shape, DISC_R, 0, 0), "the outer wall did not move")
    check(abs(abs(shape.Volume) - volume) < 1e-6 * volume, "material volume unchanged by a pure move")
    payload = relations_payload(result)
    if check(payload is not None, "the operation reports its relations"):
        kept = {k["kind"] for k in payload["kept"]}
        check({"coaxial", "bolt_circle", "equal_radius", "concentric"} <= kept, f"kept: {sorted(kept)}")
        check(not payload["conflicts"], "no kept relation broken")
        check(sorted(b["kind"] for b in payload["broken"]) == ["concentric", "concentric"]
              and all("outer wall" in b["label"] for b in payload["broken"]),
              "reported as released: only the two ties to the outer wall")
        check(len(payload["moved"]) == 2 + BOLTS, f"moved set listed: {len(payload['moved'])} walls")

    print("\n[4] Same move with the bolt circle's link to the bore unticked")
    keep = [i for i in ids if not i.startswith("concentric") and i not in outline]
    result = run(facade, graph, "DIRECT.MOVE.FACE", base=base, faces=[bore_wall], feature=True,
                 translation=[mm(2), mm(0), mm(0)], relations=keep)
    if check(result.succeeded, f"override accepted: {result.status.value}"):
        shape = doc.getObject(result.created[0].identifier).Shape
        check(at(shape, BORE_R, 2, 0) and at(shape, CBORE_R, 2, 0), "bore and counterbore moved together")
        check(spacing_error(bolt_holes(shape), (0.0, 0.0)) < TOL, "bolt holes stayed on their circle")
        payload = relations_payload(result)
        check(payload is not None and any(b["kind"] == "concentric" for b in payload["broken"]),
              "the broken concentricity is reported, not silent")
        check(any("broken" in w.lower() or "override" in w.lower() for w in result.warnings), "a warning names it")

    print("\n[5] A ticked relation that cannot be kept refuses the edit")
    objects = len(doc.Objects)
    result = run(facade, graph, "DIRECT.MOVE.FACE", base=base, faces=[bore_wall], feature=True,
                 translation=[mm(2), mm(0), mm(0)], relations=ids)
    check(not result.succeeded, f"refused: {result.status.value}")
    check("cannot follow" in (result.message or ""), f"reason names the outer wall: {(result.message or '')[:140]}")
    check(len(doc.Objects) == objects, "nothing was added to the document")

    print("\n[6] Move one bolt hole: the whole circle (and bore) slide as a unit")
    result = run(facade, graph, "DIRECT.MOVE.FACE", base=base, faces=[bolt_wall], feature=True,
                 translation=[mm(1.5), mm(-0.5), mm(0)])
    if check(result.succeeded, f"move bolt hole: {result.status.value} {result.message or ''}"):
        shape = doc.getObject(result.created[0].identifier).Shape
        check(at(shape, BORE_R, 1.5, -0.5) and at(shape, CBORE_R, 1.5, -0.5), "bore and counterbore slid with it")
        check(spacing_error(bolt_holes(shape), (1.5, -0.5)) < TOL, "bolt circle intact")

    print("\n[7] Resize the bolt circle to pitch diameter 90")
    result = run(facade, graph, "DIRECT.MOVE.FACE", base=base, faces=[bolt_wall], feature=True,
                 pitch_diameter=mm(90))
    if check(result.succeeded, f"resize: {result.status.value} {result.message or ''}"):
        shape = doc.getObject(result.created[0].identifier).Shape
        holes = bolt_holes(shape)
        check(len(holes) == BOLTS, "six holes")
        closed = all(any(abs(x - 45 * math.cos(2 * math.pi * k / BOLTS)) < TOL
                         and abs(y - 45 * math.sin(2 * math.pi * k / BOLTS)) < TOL for x, y in holes)
                     for k in range(BOLTS))
        check(closed, "holes at the closed-form positions 45 mm * (cos 60k, sin 60k)")
        check(spacing_error(holes, (0, 0)) < TOL, "equal spacing and one pitch radius")
        check(all(abs(r - BOLT_R) < 1e-9 for r, _x, _y, b in cylinders(shape) if b and 2 < r < 5), "radii all equal 4")
        check(at(shape, BORE_R, 0, 0) and at(shape, CBORE_R, 0, 0), "bore and counterbore untouched")
        check(abs(abs(shape.Volume) - volume) < 1e-6 * volume, "volume unchanged")
        payload = relations_payload(result)
        kept = {k["kind"] for k in payload["kept"]} if payload else set()
        check({"bolt_circle", "equal_radius", "concentric"} <= kept, f"kept: {sorted(kept)}")
    result = run(facade, graph, "DIRECT.MOVE.FACE", base=base, faces=[bore_wall], feature=True, pitch_diameter=mm(90))
    check(not result.succeeded and "bolt circle" in (result.message or ""), "pitch resize on a non-pattern hole is refused")
    result = run(facade, graph, "DIRECT.MOVE.FACE", base=base, faces=[bolt_wall], feature=True,
                 pitch_diameter=mm(90), relations=[i for i in ids if i.startswith("equal_radius")])
    if check(result.succeeded, "resize with the bolt circle unticked moves only the picked hole"):
        shape = doc.getObject(result.created[0].identifier).Shape
        check(spacing_error(bolt_holes(shape), (0, 0)) > 1.0, "spacing is (knowingly) no longer equal")
        payload = relations_payload(result)
        check(payload is not None and any(b["kind"] == "bolt_circle" for b in payload["broken"]), "broken relation reported")

    print("\n[8] Pull a bolt-hole radius: equal radius keeps all six together")
    result = run(facade, graph, "DIRECT.PULL.CYLINDRICAL", base=base, faces=[bolt_wall], distance=mm(0.5))
    if check(result.succeeded, f"pull radius: {result.status.value} {result.message or ''}"):
        shape = doc.getObject(result.created[0].identifier).Shape
        check(len([1 for r, _x, _y, b in cylinders(shape) if b and abs(r - 4.5) < 1e-6]) == BOLTS, "all six holes are now r 4.5")
        check(at(shape, BORE_R, 0, 0), "bore unchanged")
    result = run(facade, graph, "DIRECT.PULL.CYLINDRICAL", base=base, faces=[bolt_wall], distance=mm(0.5), relations=[])
    if check(result.succeeded, "with equal radius unticked only the picked hole grows"):
        shape = doc.getObject(result.created[0].identifier).Shape
        check(len([1 for r, _x, _y, b in cylinders(shape) if b and abs(r - 4.5) < 1e-6]) == 1, "exactly one r 4.5 hole")
        payload = relations_payload(result)
        check(payload is not None and any(b["kind"] == "equal_radius" for b in payload["broken"]), "broken equal radius reported")

    print("\n[9] Pull / replace the top face: holes stay coaxial, or the edit is refused")
    top = next(i for i, f in enumerate(flange.Shape.Faces, 1)
               if type(f.Surface).__name__ == "Plane" and abs(f.CenterOfMass.z - HEIGHT) < 1e-6
               and f.normalAt(0, 0).z > 0.5)
    result = run(facade, graph, "DIRECT.PULL.PLANAR", base=base, faces=[top], distance=mm(3))
    if check(result.succeeded, f"pull top +3: {result.status.value} {result.message or ''}"):
        shape = doc.getObject(result.created[0].identifier).Shape
        check(abs(shape.BoundBox.ZMax - (HEIGHT + 3)) < TOL, "top is at z 23")
        check(at(shape, BORE_R, 0, 0) and at(shape, CBORE_R, 0, 0) and len(bolt_holes(shape)) == BOLTS, "holes intact")
        payload = relations_payload(result)
        check(payload is not None and not payload["conflicts"] and len(payload["kept"]) >= 5, "relations kept and reported")
    result = run(facade, graph, "DIRECT.PULL.PLANAR", base=base, faces=[top], distance=mm(-17))
    check(not result.succeeded and "protected relation" in (result.message or ""),
          f"pull that removes the counterbore is refused: {(result.message or '')[:120]}")
    result = run(facade, graph, "DIRECT.PULL.PLANAR", base=base, faces=[top], distance=mm(-17), relations=[])
    check(result.succeeded, "the same pull is allowed once the user unticks the relations")
    target = doc.addObject("Part::Box", "Target")
    target.Length, target.Width, target.Height = 200, 200, 5
    target.Placement.Base = FoamApp.Vector(-100, -100, 25)
    doc.recompute()
    target_top = next(i for i, f in enumerate(target.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.5)
    result = run(facade, graph, "DIRECT.REPLACE_FACE.ANALYTIC", base=base, faces=[top], target=target.Name,
                 target_face=target_top)
    if check(result.succeeded, f"replace top onto the target plane z=30: {result.status.value} {result.message or ''}"):
        shape = doc.getObject(result.created[0].identifier).Shape
        check(abs(shape.BoundBox.ZMax - 30.0) < TOL, "top replaced onto z 30")
        check(at(shape, BORE_R, 0, 0) and at(shape, CBORE_R, 0, 0) and len(bolt_holes(shape)) == BOLTS, "holes intact")
        payload = relations_payload(result)
        check(payload is not None and not payload["conflicts"], "no protected relation broken")

    print("\n[10] Reproducible: recompute and save/reopen give the same geometry")
    moved = run(facade, graph, "DIRECT.MOVE.FACE", base=base, faces=[bore_wall], feature=True,
                translation=[mm(2), mm(0), mm(0)])
    node = doc.getObject(moved.created[0].identifier)
    node.touch()
    doc.recompute()
    check(node.isValid() and at(node.Shape, CBORE_R, 2, 0) and len(bolt_holes(node.Shape)) == BOLTS, "recompute reproduces the edit")
    saved = workdir / "q05.FCStd"
    doc.saveAs(str(saved))
    name = node.Name
    FoamApp.closeDocument(doc.Name)
    reopened = FoamApp.openDocument(str(saved))
    node = reopened.getObject(name)
    reopened.recompute()
    check(node is not None and node.isValid() and at(node.Shape, BORE_R, 2, 0) and at(node.Shape, CBORE_R, 2, 0)
          and abs(abs(node.Shape.Volume) - volume) < 1e-6 * volume, "save/reopen reproduces the edit")
    return report()


def report() -> int:
    print("\n" + "=" * 72)
    if _failures:
        print(f"{len(_failures)} failure(s):")
        for f in _failures:
            print("  -", f)
        return 1
    print("All Q05 / CR-05 checks passed.")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
