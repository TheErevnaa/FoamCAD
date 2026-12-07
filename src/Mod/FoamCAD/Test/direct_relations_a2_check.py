# SPDX-License-Identifier: LGPL-2.1-or-later
"""A2 check: relations beyond plain cylinders, rotate/copy, planar pull (BUG-530/531/532).

On real kernel solids, through the facade:

  * BUG-531 countersink: the cone is coaxial with its bore, so moving the bore
    takes the countersink with it (positions compared with a closed form);
  * BUG-531 slot: the two half-turn ends and the two flats are one feature --
    moving one end moves the whole slot, and the slot keeps its length/width;
  * BUG-531 planar pairs: mirrored walls are listed but off by default; ticked,
    an edit that would break the mirror is refused;
  * BUG-530 rotate: spinning a hole about its own axis keeps every relation;
    tilting it is refused because it would break the coaxial countersink;
  * BUG-530 copy: a copied hole leaves every original relation intact and the
    copy's own relations are listed;
  * BUG-532 planar pull: the rounds along the pulled face move with it and
    their tangency is verified (kept), not reported unverified.

The geometry is measured here from OCC faces directly, independently of
`foamcad.direct.relations`.

Run:  foamcadcmd Test/direct_relations_a2_check.py  (via Distribution/run_checks.py)
"""

from __future__ import annotations

import math
import sys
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
TOL = 1e-6


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def mm(value):
    return Quantity(float(value), "mm")


def vec(x, y, z):
    return FoamApp.Vector(x, y, z)


def run(facade, graph, command_id, **params):
    _counter[0] += 1
    return facade.execute(Command(
        command_id=command_id, actor=Actor.USER, source=Source.GUI,
        expected_revision=graph.head, idempotency_key=f"a2rel-{_counter[0]}", params=params))


def facade_for(doc):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_direct(facade)
    return facade, graph


def payload_of(result, kind="direct_relations"):
    for artifact in result.artifacts:
        if artifact.kind == kind:
            return artifact.payload
    return None


def plate():
    """100 x 60 x 10 plate: a countersunk hole, an obround slot, a plain hole."""
    body = Part.makeBox(100, 60, 10, vec(-50, -30, 0))
    body = body.cut(Part.makeCylinder(4, 12, vec(-30, 0, -1)))
    body = body.cut(Part.makeCone(4, 9, 5, vec(-30, 0, 6), vec(0, 0, 1)))
    body = body.cut(Part.makeBox(20, 10, 12, vec(10, -5, -1)))
    body = body.cut(Part.makeCylinder(5, 12, vec(10, 0, -1)))
    body = body.cut(Part.makeCylinder(5, 12, vec(30, 0, -1)))
    body = body.cut(Part.makeCylinder(3, 12, vec(-30, 20, -1)))
    return body.removeSplitter()


def face_where(shape, surface_name, test):
    for i, face in enumerate(shape.Faces, start=1):
        if type(face.Surface).__name__ == surface_name and test(face):
            return i
    raise AssertionError(f"no {surface_name} face matches")


def cyl_faces(shape):
    out = []
    for f in shape.Faces:
        s = f.Surface
        if type(s).__name__ == "Cylinder":
            out.append((round(float(s.Radius), 6), round(s.Center.x, 6), round(s.Center.y, 6)))
    return out


def cone_apex_x(shape):
    return [round(f.Surface.Apex.x, 6) for f in shape.Faces if type(f.Surface).__name__ == "Cone"]


def new_doc(name, shape):
    doc = FoamApp.newDocument(name)
    obj = doc.addObject("Part::Feature", "Body")
    obj.Shape = shape
    doc.recompute()
    return doc, obj


def main() -> int:
    print("=" * 72)
    print("FoamCAD A2 relations beyond cylinders, rotate/copy, planar pull")
    print("=" * 72)

    print("\n[1] Inference on a real plate: countersink, slot, planar pairs")
    doc, body = new_doc("a2rel", plate())
    facade, graph = facade_for(doc)
    model = R.model_of_shape(body.Shape)
    kinds = sorted({r.kind for r in model.relations})
    print(f"{INFO} {[(k, len([r for r in model.relations if r.kind == k])) for k in kinds]}")
    cone_ids = [c.id for c in model.cylinders.values() if c.cone]
    check(len(cone_ids) == 1, "the countersink cone is one wall")
    coax = [r for r in model.relations if r.kind == "coaxial" and cone_ids and cone_ids[0] in r.members]
    check(len(coax) == 1, "the cone is coaxial with its bore")
    slots = [r for r in model.relations if r.kind == "slot"]
    check(len(slots) == 1 and len(slots[0].data["flats"]) == 2, "one slot with two flats")
    check(abs(slots[0].data["length"] - 20.0) < TOL if slots else False, "slot ends 20 mm apart (closed form)")
    planar = [r for r in model.relations if r.kind == "symmetric" and r.data.get("planar")]
    check(len(planar) >= 1, f"{len(planar)} mirrored planar pair(s) listed")
    default = R.default_enabled(model)
    check(not any(r.id in default for r in planar), "planar-pair symmetry is off by default")

    print("\n[2] Move the countersunk bore 5 mm in X: the cone follows")
    bore = face_where(body.Shape, "Cylinder", lambda f: abs(f.Surface.Radius - 4) < 1e-6)
    volume = abs(body.Shape.Volume)
    result = run(facade, graph, "DIRECT.MOVE.FACE", base=body.Name, faces=[bore], feature=True,
                 translation=[mm(5), mm(0), mm(0)])
    if not check(result.succeeded, f"move bore: {result.status.value} {result.message or ''}"):
        return report()
    shape = doc.getObject(result.created[0].identifier).Shape
    check((4.0, -25.0, 0.0) in cyl_faces(shape), "bore now at x = -25")
    check(cone_apex_x(shape) == [-25.0], f"countersink followed: apex x {cone_apex_x(shape)} (closed form -25)")
    check(abs(abs(shape.Volume) - volume) < 1e-6 * volume, "volume unchanged by a pure move")
    payload = payload_of(result)
    check(payload is not None and any(k["kind"] == "coaxial" for k in payload["kept"]), "coaxial reported kept")

    print("\n[3] Move one slot end 3 mm in Y: the other end and both flats come along")
    doc2, body2 = new_doc("a2slot", plate())
    facade2, graph2 = facade_for(doc2)
    end = face_where(body2.Shape, "Cylinder",
                     lambda f: abs(f.Surface.Radius - 5) < 1e-6 and abs(f.Surface.Center.x - 10) < 1e-6)
    result = run(facade2, graph2, "DIRECT.MOVE.FACE", base=body2.Name, faces=[end], feature=True,
                 translation=[mm(0), mm(3), mm(0)])
    if check(result.succeeded, f"move slot: {result.status.value} {result.message or ''}"):
        shape = doc2.getObject(result.created[0].identifier).Shape
        ends = sorted((c for c in cyl_faces(shape) if c[0] == 5.0), key=lambda c: c[1])
        check(ends == [(5.0, 10.0, 3.0), (5.0, 30.0, 3.0)], f"both ends at y = 3: {ends}")
        flats = sorted(round(f.CenterOfMass.y, 6) for f in shape.Faces
                       if type(f.Surface).__name__ == "Plane" and abs(f.normalAt(0, 0).y) > 0.99
                       and 10 < f.CenterOfMass.x < 30)
        check(flats == [-2.0, 8.0], f"flats at y = -2 and 8 (closed form): {flats}")
        check(abs(abs(shape.Volume) - volume) < 1e-6 * volume, "volume unchanged")
        payload = payload_of(result)
        check(payload is not None and any(k["kind"] == "slot" for k in payload["kept"]), "slot reported kept")
    result = run(facade2, graph2, "DIRECT.MOVE.FACE", base=body2.Name, faces=[end], feature=True,
                 rotation=Quantity(30.0, "deg"))
    check(not result.succeeded and "slot" in (result.message or "").lower(),
          f"rotating a slot is refused with a reason: {(result.message or '')[:100]}")

    print("\n[4] Rotate the countersunk hole about its own axis, then tilt it")
    doc3, body3 = new_doc("a2rot", plate())
    facade3, graph3 = facade_for(doc3)
    bore3 = face_where(body3.Shape, "Cylinder", lambda f: abs(f.Surface.Radius - 4) < 1e-6)
    result = run(facade3, graph3, "DIRECT.MOVE.FACE", base=body3.Name, faces=[bore3], feature=True,
                 rotation=Quantity(30.0, "deg"), axis="Z")
    if check(result.succeeded, f"spin about Z: {result.status.value} {result.message or ''}"):
        payload = payload_of(result)
        check(payload is not None and not payload["conflicts"] and len(payload["kept"]) >= 1,
              "relations kept and reported after a rotation")
        shape = doc3.getObject(result.created[0].identifier).Shape
        check(abs(abs(shape.Volume) - volume) < 1e-6 * volume, "volume unchanged")
    objects = len(doc3.Objects)
    result = run(facade3, graph3, "DIRECT.MOVE.FACE", base=body3.Name, faces=[bore3], feature=True,
                 rotation=Quantity(10.0, "deg"), axis="X")
    check(not result.succeeded and "protected relation" in (result.message or ""),
          f"tilting the bore is refused: {(result.message or '')[:110]}")
    check(len(doc3.Objects) == objects, "nothing was added by the refused tilt")
    keep = [r.id for r in R.model_of_shape(body3.Shape).relations if r.kind != "coaxial"]
    result = run(facade3, graph3, "DIRECT.MOVE.FACE", base=body3.Name, faces=[bore3], feature=True,
                 rotation=Quantity(10.0, "deg"), axis="X", relations=keep)
    # A tilted through-bore pokes out of a plate of the same thickness: with the coaxial relation released
    # the refusal is geometric (a recorded limit), no longer a protected relation.
    check(not result.succeeded and "protected relation" not in (result.message or "")
          and "sit wholly" in (result.message or ""),
          f"tilting a through-bore is refused for its geometry once the relation is released: {(result.message or '')[:90]}")

    print("\n[5] Copy the plain hole 20 mm in -Y: the originals' relations stay intact")
    doc4, body4 = new_doc("a2copy", plate())
    facade4, graph4 = facade_for(doc4)
    plain = face_where(body4.Shape, "Cylinder", lambda f: abs(f.Surface.Radius - 3) < 1e-6)
    result = run(facade4, graph4, "DIRECT.MOVE.FACE", base=body4.Name, faces=[plain], feature=True,
                 copy=True, translation=[mm(0), mm(-40), mm(0)])
    if check(result.succeeded, f"copy: {result.status.value} {result.message or ''}"):
        shape = doc4.getObject(result.created[0].identifier).Shape
        holes = sorted(c[1:] for c in cyl_faces(shape) if c[0] == 3.0)
        check(holes == [(-30.0, -20.0), (-30.0, 20.0)], f"original and copy present: {holes}")
        payload = payload_of(result)
        check(payload is not None and not payload["conflicts"] and len(payload["kept"]) >= 3,
              "every original relation reported kept")
        copy_payload = payload_of(result, "direct_relations_copy")
        check(copy_payload is not None, "the relations the copy adds are reported")
        check(not any("not maintained" in w for w in result.warnings), "no 'relations not maintained' warning")

    print("\n[6] Opt-in planar symmetry: refused only when ticked")
    doc5, body5 = new_doc("a2sym", plate())
    facade5, graph5 = facade_for(doc5)
    model5 = R.model_of_shape(body5.Shape)
    end_x = face_where(body5.Shape, "Plane", lambda f: abs(f.normalAt(0, 0).x - 1) < 1e-6
                       and abs(f.CenterOfMass.x - 50) < 1e-6)
    sym_ids = [r.id for r in model5.relations if r.kind == "symmetric" and r.data.get("planar")
               and end_x in r.members]
    check(len(sym_ids) == 1, f"the plate ends are a mirrored pair: {sym_ids}")
    result = run(facade5, graph5, "DIRECT.PULL.PLANAR", base=body5.Name, faces=[end_x], distance=mm(3))
    check(result.succeeded, f"pull an end by default: {result.status.value} {result.message or ''}")
    objects = len(doc5.Objects)
    result = run(facade5, graph5, "DIRECT.PULL.PLANAR", base=body5.Name, faces=[end_x], distance=mm(3),
                 relations=R.default_enabled(model5) + sym_ids)
    check(not result.succeeded and "symmetric" in (result.message or "").lower(),
          f"refused when the pair is ticked: {(result.message or '')[:110]}")
    check(len(doc5.Objects) == objects, "nothing was added by the refused pull")

    print("\n[7] Planar pull carries the rounds along the face (BUG-532)")
    block = Part.makeBox(40, 40, 20)
    top_edges = [e for e in block.Edges if abs(e.CenterOfMass.z - 20.0) < 1e-9]
    block = block.makeFillet(3.0, top_edges)
    doc6, body6 = new_doc("a2round", block)
    facade6, graph6 = facade_for(doc6)
    top = face_where(body6.Shape, "Plane", lambda f: abs(f.CenterOfMass.z - 20.0) < 1e-9
                     and f.normalAt(0, 0).z > 0.5)
    before = R.model_of_shape(body6.Shape)
    tangent_before = [r for r in before.relations if r.kind == "tangent"]
    check(len(tangent_before) >= 4, f"{len(tangent_before)} tangent relations around the rounds")
    result = run(facade6, graph6, "DIRECT.PULL.PLANAR", base=body6.Name, faces=[top], distance=mm(4))
    if check(result.succeeded, f"pull top +4: {result.status.value} {result.message or ''}"):
        shape = doc6.getObject(result.created[0].identifier).Shape
        check(abs(shape.BoundBox.ZMax - 24.0) < TOL, "top at z 24")
        rounds = [f for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"]
        check(len(rounds) == 4 and all(abs(f.Surface.Radius - 3.0) < 1e-6 for f in rounds),
              "four rounds of radius 3 carried with the face")
        check(all(abs(f.BoundBox.ZMax - 24.0) < 1e-6 for f in rounds), "the rounds sit under the new top")
        payload = payload_of(result)
        kept_tangent = [k for k in payload["kept"] if k["kind"] == "tangent"] if payload else []
        check(len(kept_tangent) >= 4, f"tangency verified, not skipped: {len(kept_tangent)} tangent kept")
        check(payload is not None and not payload["unverified"], "no relation left unverified")
    return report()


def report() -> int:
    print("\n" + "=" * 72)
    if _failures:
        print(f"{len(_failures)} failure(s):")
        for f in _failures:
            print("  -", f)
        return 1
    print("All A2 relation checks passed.")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
