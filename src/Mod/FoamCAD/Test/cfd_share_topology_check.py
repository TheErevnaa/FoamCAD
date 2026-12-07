# SPDX-License-Identifier: LGPL-2.1-or-later
"""Conformal interfaces and seeded leak localisation (IB-01, IB-02, IB-12).

Drives the facade, headless:

  * CFD.CHT_SPLIT on a chip that covers only a corner of a plate face -- a
    partial contact the old centroid test could not see; names given before
    it follow its face lineage.
  * PREP.SHARE_TOPOLOGY on touching boxes: one shared face per contact, both
    sides named, an interface pairing them; overlapping bodies refused; the
    SharedTopology compound keeps the shared faces one face (isSame) across a
    document recompute and a save/reopen.
  * ISSUE-26: PREP.SHARE_TOPOLOGY and CFD.CHT_SPLIT on a body that is a
    compound of several solids: not fused -- its solids share their joint and
    it stays one compound -- names follow; its solids overlapping, or a loose
    face, is refused.
  * CFD.ROTATING_REGION with zone=<a solid body in the document>, and with a
    zone body of two solids (split per solid).
  * Seeded leak detection: a padded joint leaks, with a gap, a location at the
    passage and a path; a sealed cavity from the same seed does not.

Run:  foamcadcmd Test/cfd_share_topology_check.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cfd import internal  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    ExecutionMode,
    Facade,
    Quantity,
    Source,
)
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"cfdshare{_n[0]}")
    graph = RevisionGraph(root_actor="user")
    regions = RegionTable()
    f = Facade(
        graph=graph,
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_cad(f)
    register_prep(f)
    register_cfd(f)
    register_naming(f)

    def run(command_id, **params):
        _n[0] += 1
        return f.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                mode=ExecutionMode.EXECUTE,
                idempotency_key=f"cfdshare-{_n[0]}",
                params=params,
            )
        )

    return doc, regions, run


def add(doc, name, shape) -> str:
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj.Name


def matching(a, b) -> list:
    """Faces of `a` that `b` has an identical copy of: same area, centroid, vertices.

    Conformal on separate document objects means geometrically identical faces
    edge for edge; the SharedTopology compound is what keeps them one face.
    """
    def key(face):
        return (
            round(face.Area, 6),
            tuple(round(c, 6) for c in face.CenterOfMass),
            tuple(sorted(tuple(round(c, 6) for c in v.Point) for v in face.Vertexes)),
        )
    keys = {key(g) for g in b.Faces}
    return [f for f in a.Faces if key(f) in keys]


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def cht_partial_contact() -> None:
    print("\nCFD.CHT_SPLIT, chip on a corner of the plate face")
    doc, _, run = session()
    fl = add(doc, "Fluid", Part.makeBox(100, 100, 50))
    so = add(doc, "Chip", Part.makeBox(20, 20, 10, V(0, 0, 50)))
    r = run("CFD.CHT_SPLIT", fluid=fl, solid=so, tolerance=Quantity(0.001, "mm"))
    contact = artifact(r, "cht_contact") or {}
    check("succeeds", r.succeeded, r.message)
    check(
        "contact area is the chip footprint (400 mm^2)",
        abs(contact.get("contact_area_mm2", 0.0) - 400.0) < 1e-6,
        str(contact.get("contact_area_mm2")),
    )
    check("conformal", contact.get("conformal") is True and contact.get("paired", 0) >= 1)
    fluid, chip = doc.getObject(fl).Shape, doc.getObject(so).Shape
    shared = matching(fluid, chip)
    check("fluid and chip carry one identical contact face", len(shared) == 1, f"{len(shared)}")

    doc2, _, run2 = session()
    fl2 = add(doc2, "Fluid", Part.makeBox(100, 100, 50))
    so2 = add(doc2, "Chip", Part.makeBox(20, 20, 10, V(0, 0, 45)))
    r2 = run2("CFD.CHT_SPLIT", fluid=fl2, solid=so2, tolerance=Quantity(0.001, "mm"))
    check("an overlapping solid is refused", not r2.succeeded)


def share_topology() -> None:
    print("\nPREP.SHARE_TOPOLOGY")
    doc, regions, run = session()
    a = add(doc, "A", Part.makeBox(10, 10, 10))
    b = add(doc, "B", Part.makeBox(10, 10, 10, V(10, 0, 0)))
    c = add(doc, "C", Part.makeBox(4, 4, 4, V(3, 3, 10)))  # a pad on A's top
    r = run("PREP.SHARE_TOPOLOGY", bodies=[a, b, c])
    payload = artifact(r, "shared_topology") or {}
    interfaces = payload.get("interfaces", [])
    check("succeeds", r.succeeded, r.message)
    check("two interfaces (A-B, A-C)", len(interfaces) == 2, str([(i["a"], i["b"]) for i in interfaces]))
    areas = sorted(i["area_mm2"] for i in interfaces)
    check("areas 16 and 100 mm^2", [round(x, 6) for x in areas] == [16.0, 100.0], str(areas))
    check("every interface named and paired", all(i.get("interface") for i in interfaces))
    paired = [reg for reg in regions.regions.values() if reg.pair is not None]
    check("the region table holds two interface pairs", len(paired) == 2, f"{len(paired)}")
    shapes = [doc.getObject(n).Shape for n in (a, b, c)]
    check("A and B carry one identical face", len(matching(shapes[0], shapes[1])) == 1)
    check("A's top is imprinted with C's footprint", len(matching(shapes[0], shapes[2])) == 1)
    shared_after_recompute(doc, payload.get("compound", ""))

    doc2, _, run2 = session()
    a2 = add(doc2, "A", Part.makeBox(10, 10, 10))
    b2 = add(doc2, "B", Part.makeBox(10, 10, 10, V(5, 0, 0)))
    r2 = run2("PREP.SHARE_TOPOLOGY", bodies=[a2, b2])
    check("overlap refused", not r2.succeeded, r2.message[:160])
    check("refused bodies untouched", abs(doc2.getObject(a2).Shape.Volume - 1000.0) < 1e-6 and len(doc2.getObject(a2).Shape.Faces) == 6)

    doc3, _, run3 = session()
    a3 = add(doc3, "A", Part.makeBox(10, 10, 10))
    b3 = add(doc3, "B", Part.makeBox(10, 10, 10, V(30, 0, 0)))
    check("apart bodies refused", not run3("PREP.SHARE_TOPOLOGY", bodies=[a3, b3]).succeeded)


def share_topology_keeps_names() -> None:
    """ISSUE-25: faces named before PREP.SHARE_TOPOLOGY stay named after it.

    B (5 mm) sits on A's +X face (10 mm), so A's +X face is split into the
    contact patch and a ring, and every face of A and B is renumbered. The
    names must follow the kernel's history: the ring keeps "wall", the
    contact patch goes to the interface only, and nothing lands on the hidden
    SharedTopology compound or goes to review.
    """
    print("\nPREP.SHARE_TOPOLOGY keeps names given before it")
    doc, regions, run = session()
    a = add(doc, "A", Part.makeBox(10, 10, 10))
    b = add(doc, "B", Part.makeBox(5, 5, 5, V(10, 2, 2)))

    def face(name, normal):
        shape = doc.getObject(name).Shape
        return next(f"{name}.Face{i}" for i, f in enumerate(shape.Faces, 1)
                    if (f.normalAt(0.5, 0.5) - V(*normal)).Length < 1e-6)

    tags = {"inlet": (a, (-1, 0, 0), 100.0), "wall": (a, (1, 0, 0), 75.0),
            "outlet": (b, (1, 0, 0), 25.0), "top": (a, (0, 0, 1), 100.0)}
    for name, (obj, normal, _) in tags.items():
        role = name if name in ("inlet", "outlet") else "wall"
        run("SEM.SURFACE.CREATE", name=name, role=role, members=[face(obj, normal)])
    r = run("PREP.SHARE_TOPOLOGY", bodies=[a, b])
    check("commits without review", r.succeeded and r.message == "committed", r.message[:200])
    by_name = {reg.names.display_name: reg for reg in regions.regions.values()}
    for name, (obj, normal, area) in tags.items():
        reg = by_name.get(name)
        membership = regions.memberships.get((reg.sem_id, r.new_revision)) if reg else None
        members = sorted(membership.members, key=str) if membership else []
        faces = [(m.object_name, doc.getObject(m.object_name).getSubObject(m.subelement)) for m in members]
        ok = (len(faces) == 1 and faces[0][0] == obj
              and (faces[0][1].normalAt(0.5, 0.5) - V(*normal)).Length < 1e-6
              and abs(faces[0][1].Area - area) < 1e-6)
        check(f"{name!r} is still {obj}'s {normal} face ({area:g} mm^2)", ok,
              str([(m.object_name, m.subelement) for m in members]))


def cht_split_keeps_names() -> None:
    """CFD.CHT_SPLIT carries names given before it through its face lineage.

    The chip sits on a corner of the plate's -X face, the plate's first face,
    so that face is split and the faces after it are renumbered. "inlet" must
    stay on the plate's -X face (the part the chip does not cover), and every
    other name on its own face, on its own body.
    """
    print("\nCFD.CHT_SPLIT keeps names given before it")
    doc, regions, run = session()
    fl = add(doc, "Fluid", Part.makeBox(100, 100, 50))
    so = add(doc, "Chip", Part.makeBox(10, 20, 20, V(-10, 0, 0)))

    def face(name, normal):
        shape = doc.getObject(name).Shape
        return next(f"{name}.Face{i}" for i, f in enumerate(shape.Faces, 1)
                    if (f.normalAt(0.5, 0.5) - V(*normal)).Length < 1e-6)

    tags = {"inlet": (fl, (-1, 0, 0), 4600.0), "outlet": (fl, (1, 0, 0), 5000.0),
            "top": (fl, (0, 0, 1), 10000.0), "hot": (so, (-1, 0, 0), 400.0),
            "side": (so, (0, 1, 0), 200.0)}
    for name, (obj, normal, _) in tags.items():
        role = name if name in ("inlet", "outlet") else "wall"
        run("SEM.SURFACE.CREATE", name=name, role=role, members=[face(obj, normal)])
    r = run("CFD.CHT_SPLIT", fluid=fl, solid=so, tolerance=Quantity(0.001, "mm"))
    check("commits", r.succeeded, r.message[:200])
    by_name = {reg.names.display_name: reg for reg in regions.regions.values()}
    for name, (obj, normal, area) in tags.items():
        reg = by_name.get(name)
        membership = regions.memberships.get((reg.sem_id, r.new_revision)) if reg else None
        members = sorted(membership.members, key=str) if membership else []
        faces = [(m.object_name, doc.getObject(m.object_name).getSubObject(m.subelement)) for m in members]
        ok = (len(faces) == 1 and faces[0][0] == obj
              and (faces[0][1].normalAt(0.5, 0.5) - V(*normal)).Length < 1e-6
              and abs(faces[0][1].Area - area) < 1e-6)
        check(f"{name!r} is still {obj}'s {normal} face ({area:g} mm^2)", ok,
              str([(m.object_name, m.subelement) for m in members]))


def same_faces(compound) -> int:
    """Faces that two different bodies' solids in `compound` share: isSame, equal hash."""
    shape = compound.Shape
    owner, k = [], 0
    for count in compound.BodySolids:
        owner.append(shape.Solids[k:k + count])
        k += count
    n = 0
    for i in range(len(owner)):
        for j in range(i + 1, len(owner)):
            for f in (f for s in owner[i] for f in s.Faces):
                for g in (g for s in owner[j] for g in s.Faces):
                    n += f.isSame(g) and f.hashCode() == g.hashCode()
    return n


def shared_after_recompute(doc, name: str) -> None:
    """IB-02 follow-up: the shared faces stay one face across recompute and reopen."""
    import os  # noqa: PLC0415
    import tempfile  # noqa: PLC0415

    compound = doc.getObject(name) if name else None
    check("a SharedTopology compound is created", compound is not None, name)
    if compound is None:
        return
    check("compound: 2 faces shared across bodies", same_faces(compound) == 2, str(same_faces(compound)))
    for obj in compound.Bodies:
        obj.touch()
    doc.recompute()
    check("after a document recompute: still 2 shared (isSame)", same_faces(compound) == 2, str(same_faces(compound)))
    path = os.path.join(tempfile.mkdtemp(), "shared.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    compound = doc.getObject(name)
    check("after save and reopen: still 2 shared", same_faces(compound) == 2, str(same_faces(compound)))
    compound.Bodies[0].touch()
    doc.recompute()
    check("after reopen + recompute: still 2 shared", same_faces(compound) == 2, str(same_faces(compound)))
    FoamApp.closeDocument(doc.Name)


def rotating_zone_body() -> None:
    print("\nCFD.ROTATING_REGION, zone=<body>")
    doc, _, run = session()
    fl = add(doc, "Fluid", Part.makeBox(100, 100, 100))
    rotor = add(doc, "Cylinder", Part.makeCylinder(20, 40, V(50, 50, 30)))
    r = run("CFD.ROTATING_REGION", fluid=fl, zone=rotor)
    split = artifact(r, "zone_split") or {}
    check("succeeds", r.succeeded, r.message)
    inside = split.get("inside", {})
    expected = 3.141592653589793 * 20 * 20 * 40
    check("inside volume is the body", abs(inside.get("volume_mm3", 0.0) - expected) < 1e-3, str(inside.get("volume_mm3")))
    ins = doc.getObject(inside.get("object", "")).Shape if inside else None
    out = doc.getObject(split.get("outside", {}).get("object", "")).Shape if inside else None
    shared = matching(ins, out) if ins else []
    check("interface conformal (3 shared faces)", len(shared) == 3, f"{len(shared)}")

    doc2, _, run2 = session()
    fl2 = add(doc2, "Fluid", Part.makeBox(100, 100, 100))
    rotors = add(doc2, "Rotors", Part.Compound([Part.makeCylinder(10, 20, V(30, 50, 30)),
                                                Part.makeCylinder(10, 20, V(70, 50, 30))]))
    r2 = run2("CFD.ROTATING_REGION", fluid=fl2, zone=rotors)
    inside2 = (artifact(r2, "zone_split") or {}).get("inside", {})
    check("ISSUE-26: a zone body of two solids is split per solid, not refused",
          r2.succeeded and abs(inside2.get("volume_mm3", 0.0) - 2 * 3.141592653589793 * 10 * 10 * 20) < 1e-3,
          f"{r2.message[:160]} {inside2.get('volume_mm3')}")


def seeded_leaks() -> None:
    print("\nSeeded leak detection")
    outer = Part.makeBox(100, 100, 100)
    vessel = outer.cut(Part.makeBox(80, 80, 80, V(10, 10, 10)))
    lower = vessel.common(Part.makeBox(200, 200, 50, V(-50, -50, 0)))
    seated = vessel.common(Part.makeBox(200, 200, 50, V(-50, -50, 50)))
    lifted = seated.translated(V(0, 0, 0.1))
    padded = lower.fuse(Part.makeBox(5, 5, 0.1, V(0, 0, 50))).removeSplitter()
    seed = (50, 50, 50)

    result = internal.extract([padded, lifted], seed=seed).to_dict()
    leaks = result.get("leaks", [])
    check("a padded joint leaks from the seed", bool(leaks))
    if leaks:
        leak = leaks[0]
        check("gap measured (0.1 mm)", leak.get("gap_mm") is not None and abs(leak["gap_mm"] - 0.1) < 1e-3, str(leak.get("gap_mm")))
        loc = leak.get("location") or [0, 0, -1]
        check("located at the joint (z 50..50.1)", 50.0 - 1e-6 <= loc[2] <= 50.1 + 1e-6, str(loc))
        check("a path from seed to outside", len(leak.get("path") or []) >= 2)
    sealed = internal.extract([lower, seated], seed=seed).to_dict()
    check("a sealed vessel from the same seed: no leak", not sealed.get("leaks"), str(sealed.get("method")))
    try:
        internal.extract([vessel], seed=(5, 5, 5))
        check("a seed inside a wall is refused", False)
    except Exception as exc:  # noqa: BLE001
        check("a seed inside a wall is refused", type(exc).__name__ == "ExtractionError", type(exc).__name__)

    doc, _, run = session()
    x = add(doc, "Lower", padded)
    y = add(doc, "Upper", lifted)
    r = run("CFD.EXTRACT_INTERNAL", walls=[x, y], seed=[Quantity(v, "mm") for v in seed])
    text = r.message
    check("through the facade: refused with the leak located", not r.succeeded and "leak" in text.lower(), text[:200])


def _face_at(doc, name, normal, centre):
    """`name.FaceN` of the face with this outward normal whose centre is `centre`."""
    shape = doc.getObject(name).Shape
    return next(f"{name}.Face{i}" for i, f in enumerate(shape.Faces, 1)
                if (f.normalAt(0.5, 0.5) - V(*normal)).Length < 1e-6
                and (f.CenterOfMass - V(*centre)).Length < 1e-6)


def _names_follow(doc, regions, r, tags) -> None:
    """Each name in `tags` is one face of its body, at its centre, of its area."""
    by_name = {reg.names.display_name: reg for reg in regions.regions.values()}
    for name, (obj, centre, area) in tags.items():
        reg = by_name.get(name)
        membership = regions.memberships.get((reg.sem_id, r.new_revision)) if reg else None
        members = sorted(membership.members, key=str) if membership else []
        faces = [(m.object_name, doc.getObject(m.object_name).getSubObject(m.subelement)) for m in members]
        ok = (len(faces) == 1 and faces[0][0] == obj
              and abs(faces[0][1].Area - area) < 1e-6
              and (centre is None or (faces[0][1].CenterOfMass - V(*centre)).Length < 1e-6))
        check(f"{name!r} is still {obj}'s face at {centre} ({area:g} mm^2)", ok,
              str([(m.object_name, m.subelement) for m in members]))


def _own_shared(shape) -> int:
    """Faces a body's own solids share (isSame): the joints between them."""
    solids = shape.Solids
    return sum(f.isSame(g) for i, s in enumerate(solids) for t in solids[i + 1:]
               for f in s.Faces for g in t.Faces)


def _cross_shared(compound) -> int:
    shape, owner, k = compound.Shape, [], 0
    for count in compound.BodySolids:
        owner.append(shape.Solids[k:k + count])
        k += count
    return sum(f.isSame(g) for i in range(len(owner)) for j in range(i + 1, len(owner))
               for f in (f for s in owner[i] for f in s.Faces)
               for g in (g for s in owner[j] for g in s.Faces))


def share_topology_multi_solid() -> None:
    """ISSUE-26: a body held as several solids shares topology without being fused.

    A is a placed compound of two touching 10 mm boxes; B (5 mm) sits on the
    far +X face of A's second solid. A must stay two solids -- not fused --
    whose joint becomes one shared face; B's contact is imprinted on A's second
    solid only; names on A (its ends and the joint) and on B follow; the
    SharedTopology compound lists A as 2 solids and keeps the A-B face shared
    across recompute and save/reopen.
    """
    print("\nPREP.SHARE_TOPOLOGY, a body that is a compound of two solids")
    doc, regions, run = session()
    a = add(doc, "A", Part.Compound([Part.makeBox(10, 10, 10), Part.makeBox(10, 10, 10, V(10, 0, 0))]))
    doc.getObject(a).Placement = FoamApp.Placement(V(0, 0, 5), FoamApp.Rotation())
    doc.recompute()
    b = add(doc, "B", Part.makeBox(5, 5, 5, V(20, 2, 7)))
    before = {n: (str(doc.getObject(n).Shape.BoundBox), str(doc.getObject(n).Placement)) for n in (a, b)}
    tags = {"inlet": (a, (0, 5, 10), 100.0), "joint": (a, (10, 5, 10), 100.0),
            "wall": (a, None, 75.0), "outlet": (b, (25, 4.5, 9.5), 25.0)}
    picks = {"inlet": _face_at(doc, a, (-1, 0, 0), (0, 5, 10)),
             "joint": _face_at(doc, a, (1, 0, 0), (10, 5, 10)),
             "wall": _face_at(doc, a, (1, 0, 0), (20, 5, 10)),
             "outlet": _face_at(doc, b, (1, 0, 0), (25, 4.5, 9.5))}
    for name, member in picks.items():
        role = name if name in ("inlet", "outlet") else "wall"
        run("SEM.SURFACE.CREATE", name=name, role=role, members=[member])

    # A's joint faces (its Face2 and Face7) coincide. They used to be two
    # exact candidates and sent "joint" to review at SEM.SURFACE.CREATE; the
    # stored normal now says which side was named (ISSUE-26), so nothing is
    # pending before the operation and nothing blocks after it.
    pending = {reg.names.display_name for reg in regions.regions.values()
               if reg.review_state.value == "pending_review"}
    check("naming a joint face does not go to review", pending == set(), str(pending))
    r = run("PREP.SHARE_TOPOLOGY", bodies=[a, b])
    blocking = [f.explanation for f in r.findings if "BLOCK" in str(f.severity).upper()]
    check("commits; nothing blocks",
          r.new_revision is not None and not blocking,
          f"{r.message[:120]} {blocking}")
    report = artifact(r, "reconciliation") or {}
    outcomes = {o["display_name"]: o["outcome"] for o in report.get("outcomes", [])}
    check("the operation's lineage maps every name, 'joint' included",
          outcomes == {n: "accepted_automatic" for n in tags}, str(outcomes))
    shape = doc.getObject(a).Shape
    check("A stays two solids (not fused), valid, 2000 mm^3",
          len(shape.Solids) == 2 and shape.isValid() and abs(shape.Volume - 2000.0) < 1e-6,
          f"{len(shape.Solids)} solid(s), valid={shape.isValid()}, {shape.Volume:.6g}")
    check("A's two solids share their joint face", _own_shared(shape) == 1, str(_own_shared(shape)))
    for n in (a, b):
        after = str(doc.getObject(n).Shape.BoundBox), str(doc.getObject(n).Placement)
        check(f"{n} bbox and Placement unchanged", after == before[n], f"{before[n]} -> {after}")
    payload = artifact(r, "shared_topology") or {}
    interfaces = payload.get("interfaces", [])
    check("one interface A-B of 25 mm^2",
          [(i["a"], i["b"], i["area_mm2"]) for i in interfaces] == [(a, b, 25.0)], str(interfaces)[:200])
    _names_follow(doc, regions, r, tags)

    compound = doc.getObject(payload.get("compound", "")) if payload else None
    check("SharedTopology lists A as 2 solids, B as 1",
          compound is not None and list(compound.BodySolids) == [2, 1],
          str(list(compound.BodySolids)) if compound else "missing")
    if compound is not None:
        check("compound: 1 face shared across bodies", _cross_shared(compound) == 1, str(_cross_shared(compound)))
        for obj in compound.Bodies:
            obj.touch()
        doc.recompute()
        check("after a document recompute: still 1 shared, BodySolids [2, 1]",
              _cross_shared(compound) == 1 and list(compound.BodySolids) == [2, 1],
              f"{_cross_shared(compound)} {list(compound.BodySolids)}")
        name = compound.Name
        path = os.path.join(tempfile.mkdtemp(), "multi.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        compound = doc.getObject(name)
        check("after save and reopen: still 1 shared", _cross_shared(compound) == 1, str(_cross_shared(compound)))
        check("after save and reopen: A's joint still shared", _own_shared(doc.getObject(a).Shape) == 1)
        compound.Bodies[0].touch()
        doc.recompute()
        check("after reopen + recompute: still 1 shared", _cross_shared(compound) == 1, str(_cross_shared(compound)))
    FoamApp.closeDocument(doc.Name)

    print("\nPREP.SHARE_TOPOLOGY, a body whose own solids overlap")
    doc, _, run = session()
    a = add(doc, "A", Part.Compound([Part.makeBox(10, 10, 10), Part.makeBox(10, 10, 10, V(5, 0, 0))]))
    b = add(doc, "B", Part.makeBox(5, 5, 5, V(15, 2, 2)))
    r = run("PREP.SHARE_TOPOLOGY", bodies=[a, b])
    check("refused with a reason", not r.succeeded and "overlap" in r.message, r.message[:200])
    check("A untouched", len(doc.getObject(a).Shape.Solids) == 2 and len(doc.getObject(a).Shape.Faces) == 12)
    FoamApp.closeDocument(doc.Name)

    print("\nPREP.SHARE_TOPOLOGY, a body of two solids and a loose face")
    doc, _, run = session()
    a = add(doc, "A", Part.Compound([Part.makeBox(10, 10, 10), Part.makeBox(10, 10, 10, V(10, 0, 0)),
                                     Part.makePlane(5, 5, V(40, 0, 0))]))
    b = add(doc, "B", Part.makeBox(5, 5, 5, V(20, 2, 2)))
    r = run("PREP.SHARE_TOPOLOGY", bodies=[a, b])
    check("refused with a reason", not r.succeeded and "loose faces" in r.message, r.message[:200])
    check("nothing was added", len(doc.Objects) == 2, str([o.Name for o in doc.Objects]))
    FoamApp.closeDocument(doc.Name)


def cht_split_multi_solid() -> None:
    """ISSUE-26: CFD.CHT_SPLIT with a solid that is a compound of two solids.

    Two stacked chips (one compound) on a corner of the fluid's top face. The
    solid stays two solids -- not fused -- with its joint shared; the contact
    is the lower chip's footprint; names on the fluid and on both chips follow.
    """
    print("\nCFD.CHT_SPLIT, the solid a compound of two stacked chips")
    doc, regions, run = session()
    fl = add(doc, "Fluid", Part.makeBox(100, 100, 50))
    so = add(doc, "Chips", Part.Compound([Part.makeBox(20, 20, 10, V(0, 0, 50)),
                                          Part.makeBox(20, 20, 10, V(0, 0, 60))]))
    before = {n: (str(doc.getObject(n).Shape.BoundBox), str(doc.getObject(n).Placement)) for n in (fl, so)}
    tags = {"top": (fl, None, 9600.0), "inlet": (fl, (0, 50, 25), 5000.0),
            "lower": (so, (10, 0, 55), 200.0), "upper": (so, (10, 0, 65), 200.0),
            "cap": (so, (10, 10, 70), 400.0)}
    picks = {"top": _face_at(doc, fl, (0, 0, 1), (50, 50, 50)),
             "inlet": _face_at(doc, fl, (-1, 0, 0), (0, 50, 25)),
             "lower": _face_at(doc, so, (0, -1, 0), (10, 0, 55)),
             "upper": _face_at(doc, so, (0, -1, 0), (10, 0, 65)),
             "cap": _face_at(doc, so, (0, 0, 1), (10, 10, 70))}
    for name, member in picks.items():
        run("SEM.SURFACE.CREATE", name=name, role="inlet" if name == "inlet" else "wall", members=[member])

    r = run("CFD.CHT_SPLIT", fluid=fl, solid=so, tolerance=Quantity(0.001, "mm"))
    check("commits", r.succeeded, r.message[:200])
    shape = doc.getObject(so).Shape
    check("the solid stays two solids (not fused), valid, 8000 mm^3",
          len(shape.Solids) == 2 and shape.isValid() and abs(shape.Volume - 8000.0) < 1e-6,
          f"{len(shape.Solids)} solid(s), valid={shape.isValid()}, {shape.Volume:.6g}")
    check("the chips share their joint face", _own_shared(shape) == 1, str(_own_shared(shape)))
    contact = artifact(r, "cht_contact") or {}
    check("contact is the lower chip's footprint (400 mm^2)",
          abs(contact.get("contact_area_mm2", 0.0) - 400.0) < 1e-6, str(contact.get("contact_area_mm2")))
    for n in (fl, so):
        after = str(doc.getObject(n).Shape.BoundBox), str(doc.getObject(n).Placement)
        check(f"{n} bbox and Placement unchanged", after == before[n], f"{before[n]} -> {after}")
    _names_follow(doc, regions, r, tags)
    doc.recompute()
    check("a document recompute keeps the chips two solids",
          len(doc.getObject(so).Shape.Solids) == 2, str(len(doc.getObject(so).Shape.Solids)))
    FoamApp.closeDocument(doc.Name)


def main() -> int:
    for step in (cht_partial_contact, share_topology, share_topology_keeps_names,
                 cht_split_keeps_names, share_topology_multi_solid, cht_split_multi_solid,
                 rotating_zone_body, seeded_leaks):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            check(f"{step.__name__} raised", False, repr(exc))
    print(f"\n{'FAIL' if _failures else 'PASS'}: {len(_failures)} failure(s)")
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
