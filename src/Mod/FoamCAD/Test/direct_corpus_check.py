# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify direct-edit operations against corpus/direct/* goldens.

The Capability Assurance Matrix requires every V1 `certification_corpus` path to
exist AND be exercised. This check exercises the analytic direct-edit classes:

  * corpus/direct/pull     -> DIRECT.PULL.PLANAR / CYLINDRICAL / EDGE_ROUND /
                              SKETCH_REGION / CONICAL / REVOLVE / SWEEP
  * corpus/direct/fill     -> DIRECT.FILL.HOLE / ROUND / FACE_SET / LOOP_PATCH
  * corpus/direct/combine  -> DIRECT.COMBINE.MERGE / SUBTRACT / INTERSECT

Each golden is a closed-form value authored independently of the operation
(corpus/direct/*/authoring), so a match certifies the operation.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/direct_corpus_check.py
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import find_corpus  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

INFO = "     ->"
_failures = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


def _facade():
    doc = FoamApp.newDocument("direct_corpus")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_cad(facade)
    register_direct(facade)
    return doc, graph, facade


def run(facade, graph, command_id, **params):
    _counter[0] += 1
    return facade.execute(
        Command(
            command_id=command_id,
            actor=Actor.USER,
            source=Source.GUI,
            expected_revision=graph.head,
            idempotency_key=f"directcorpus-{_counter[0]}",
            params=params,
        )
    )


def _q(v):
    return Quantity(v, "mm")


def _box_params(p):
    kw = dict(kind="box", length=_q(p["length"]), width=_q(p["width"]), height=_q(p["height"]))
    if "position" in p:
        kw["position"] = tuple(_q(c) for c in p["position"])
    return kw


def _measure(facade, graph, ident):
    result = run(facade, graph, "CAD.MEASURE", target=ident)
    if not result.succeeded or not result.artifacts:
        return None
    return result.artifacts[0].payload


def _plus_z_face_index(doc, ident):
    """1-based index of the face whose outward normal is +Z."""
    shape = doc.getObject(ident).Shape
    for i, face in enumerate(shape.Faces, start=1):
        try:
            n = face.normalAt(0, 0)
        except Exception:  # noqa: BLE001
            continue
        if abs(n.z - 1) < 1e-6 and abs(n.x) < 1e-6 and abs(n.y) < 1e-6:
            return i
    return None


# --------------------------------------------------------------- selection
#
# Every selection below is a geometric predicate -- a surface type, a radius, an
# edge direction, a plane's position relative to the shape's own bounding hull.
# None of them is a stored or guessed index: a guessed index certifies the
# numbering the case happened to be authored against, not the operation.


def _cylinder_faces(doc, ident, radius):
    """1-based indices of the cylindrical faces of the given radius."""
    shape = doc.getObject(ident).Shape
    return [
        i for i, face in enumerate(shape.Faces, start=1)
        if type(face.Surface).__name__ == "Cylinder"
        and abs(float(face.Surface.Radius) - float(radius)) < 1e-7
    ]


def _planar_faces_at(doc, ident, axis, value):
    """1-based indices of the planar faces lying flat at `axis = value`.

    A geometric predicate, like every other selection in this check: the face
    is named by where it is, never by the index it happened to land on.
    """
    shape = doc.getObject(ident).Shape
    found = []
    for i, face in enumerate(shape.Faces, start=1):
        if type(face.Surface).__name__ != "Plane":
            continue
        box = face.BoundBox
        lo, hi = {
            "X": (box.XMin, box.XMax),
            "Y": (box.YMin, box.YMax),
            "Z": (box.ZMin, box.ZMax),
        }[axis]
        if abs(lo - value) < 1e-7 and abs(hi - value) < 1e-7:
            found.append(i)
    return found


def _planar_faces_at_z(doc, ident, z):
    return _planar_faces_at(doc, ident, "Z", z)


def _edges_parallel_to_z(doc, ident):
    """1-based indices of the straight edges running along Z."""
    shape = doc.getObject(ident).Shape
    found = []
    for i, edge in enumerate(shape.Edges, start=1):
        if len(edge.Vertexes) != 2:
            continue
        direction = edge.Vertexes[1].Point - edge.Vertexes[0].Point
        if direction.Length < 1e-9:
            continue
        direction.normalize()
        if abs(abs(direction.z) - 1) < 1e-9:
            found.append(i)
    return found


def _planes_off_the_bounding_hull(doc, ident):
    """1-based indices of the planar faces that are not on the bounding box.

    A pocket cut into a block leaves exactly the pocket's own faces inside the
    block's bounding hull; every original face of the block still lies on one of
    the six bounding planes. So "not on the hull" names the pocket without
    knowing anything about how the faces are numbered.
    """
    shape = doc.getObject(ident).Shape
    bb = shape.BoundBox
    hull = (
        (FoamApp.Vector(1, 0, 0), bb.XMin), (FoamApp.Vector(1, 0, 0), bb.XMax),
        (FoamApp.Vector(0, 1, 0), bb.YMin), (FoamApp.Vector(0, 1, 0), bb.YMax),
        (FoamApp.Vector(0, 0, 1), bb.ZMin), (FoamApp.Vector(0, 0, 1), bb.ZMax),
    )
    found = []
    for i, face in enumerate(shape.Faces, start=1):
        if type(face.Surface).__name__ != "Plane":
            continue
        try:
            normal = face.normalAt(0, 0)
        except Exception:  # noqa: BLE001
            continue
        point = face.CenterOfMass
        on_hull = any(
            abs(abs(normal.dot(axis)) - 1) < 1e-7 and abs(point.dot(axis) - offset) < 1e-7
            for axis, offset in hull
        )
        if not on_hull:
            found.append(i)
    return found


_serial = [0]


def _name(prefix):
    """A short, unique, collision-free document name.

    Case directory names are long and FoamCAD truncates object names, so
    building a name out of one risks two cases colliding on the same object.
    """
    _serial[0] += 1
    return f"{prefix}{_serial[0]}"


def _cases_for(family, *operations):
    """Corpus cases in `corpus/direct/<family>` whose truth names one operation.

    Each family here now speaks one schema, so every case an operation claims is
    a case this check can run. There used to be a `requires` filter that named
    the keys a section needed and reported the cases missing them as
    uncertified, because these families carried two authoring generations whose
    schemas differed. It went with the second generation: one authoring script
    per family now emits every case, so a missing key is a bug rather than a
    dialect, and reading it should fail loudly instead of quietly dropping the
    case. `_section` still turns any such abort into a visible failure of that
    section alone.

    The `operation` key is what lets several rows share a directory; a case with
    no such key belongs to none of them and is skipped rather than mis-run.
    """
    corpus = find_corpus("direct", family)
    if corpus is None:
        return None, []
    wanted = set(operations)
    found = []
    for path in sorted(corpus.iterdir()):
        truth_path = path / "expected" / "truth.json"
        if not truth_path.exists():
            continue
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        if truth.get("operation") in wanted:
            found.append((path, truth))
    return corpus, found


def _volume_check(label, props, golden, tol):
    rel = abs(props["volume_mm3"] - golden) / golden if golden else abs(props["volume_mm3"])
    check(rel <= tol,
          f"{label}: V {props['volume_mm3']:.6f} vs closed-form {golden:.6f} (rel {rel:.2e})")
    check(props["solids"] == 1 and props["is_valid"], f"{label}: one valid solid")


def certify_pull(facade, graph, doc):
    corpus, cases = _cases_for("pull", "DIRECT.PULL.PLANAR")
    if corpus is None:
        print(f"{INFO} corpus/direct/pull not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/pull present with {len(cases)} planar case(s)")
    for case, truth in cases:
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"PU_{case.name}", **_box_params(truth["base"]))
        if not check(box.succeeded, f"pull {case.name}: base box created"):
            continue
        box_id = box.created[0].identifier
        if truth["face_selection"] != "plus_z":
            check(False, f"pull {case.name}: unknown face_selection")
            continue
        top = _plus_z_face_index(doc, box_id)
        if not check(top is not None, f"pull {case.name}: located +Z face"):
            continue
        result = run(facade, graph, "DIRECT.PULL.PLANAR", base=box_id,
                     faces=[top], distance=_q(truth["distance"]), name=f"PL_{case.name}")
        if not check(result.succeeded, f"pull {case.name}: DIRECT.PULL.PLANAR executed"):
            print(f"{INFO} {result.message}")
            continue
        props = _measure(facade, graph, result.created[0].identifier)
        if not check(props is not None, f"pull {case.name}: measured"):
            continue
        rel = abs(props["volume_mm3"] - golden) / golden if golden else abs(props["volume_mm3"])
        check(rel <= tol, f"pull {case.name}: V {props['volume_mm3']:.6f} vs closed-form {golden:.6f} (rel {rel:.2e})")
        check(props["solids"] == 1 and props["is_valid"], f"pull {case.name}: one valid solid")


def certify_pull_cylindrical(facade, graph, doc):
    """DIRECT.PULL.CYLINDRICAL: does changing a radius by d land on pi*(r+d)^2*h?

    Both a boss and a bore, each grown and shrunk. The pairing is deliberate:
    the tool that computes this used to reach past the face's own axial extent,
    which grew a boss correctly while welding a sleeve below it and shrank a
    bore correctly while leaving a ring protruding from both ends. Certifying
    only one direction of one kind would have passed over the bug.
    """
    corpus, cases = _cases_for("pull", "DIRECT.PULL.CYLINDRICAL")
    if corpus is None:
        print(f"{INFO} corpus/direct/pull not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/pull has {len(cases)} cylindrical case(s)")
    for case, truth in cases:
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        # One spelling: every case in this row names the cylinder under
        # `feature`, a dict carrying `kind`, `radius` and `height`. The fallback
        # that used to reconstruct that dict from a `fixture` recipe string
        # went with the second authoring generation it existed for.
        feature = truth["feature"]
        radius = feature["radius"]
        base = truth["base"]

        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("PCB"), **_box_params(base))
        if not check(box.succeeded, f"pullcyl {case.name}: block created"):
            continue
        box_id = box.created[0].identifier

        if feature["kind"] == "boss":
            cyl = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("PCC"), kind="cylinder",
                      radius=_q(radius), height=_q(feature["height"]),
                      position=(_q(base["length"] / 2.0), _q(base["width"] / 2.0),
                                _q(base["height"])))
            if not check(cyl.succeeded, f"pullcyl {case.name}: boss cylinder created"):
                continue
            built = run(facade, graph, "CAD.BOOLEAN.FUSE", base=box_id,
                        tool=cyl.created[0].identifier, name=_name("PCF"))
        elif feature["kind"] == "bore":
            built = run(facade, graph, "CAD.HOLE", base=box_id, diameter=_q(2 * radius),
                        through=True, axis="Z",
                        position=(_q(base["length"] / 2.0), _q(base["width"] / 2.0), _q(0)),
                        name=_name("PCH"))
        else:
            check(False, f"pullcyl {case.name}: unknown feature kind {feature['kind']!r}")
            continue
        if not check(built.succeeded, f"pullcyl {case.name}: {feature['kind']} built"):
            print(f"{INFO} {built.message}")
            continue
        built_id = built.created[0].identifier

        before = _measure(facade, graph, built_id)
        if before is not None:
            want = truth["analytic"]["volume_before_mm3"]
            rel = abs(before["volume_mm3"] - want) / want
            check(rel <= tol,
                  f"pullcyl {case.name}: pre-pull V {before['volume_mm3']:.6f} vs {want:.6f}")

        faces = _cylinder_faces(doc, built_id, radius)
        if not check(len(faces) == 1,
                     f"pullcyl {case.name}: one R{radius} cylindrical face ({len(faces)} found)"):
            continue

        result = run(facade, graph, "DIRECT.PULL.CYLINDRICAL", base=built_id, faces=faces,
                     distance=_q(truth["distance"]), name=_name("PCR"))
        if not check(result.succeeded, f"pullcyl {case.name}: DIRECT.PULL.CYLINDRICAL executed"):
            print(f"{INFO} {result.message}")
            continue
        props = _measure(facade, graph, result.created[0].identifier)
        if check(props is not None, f"pullcyl {case.name}: measured"):
            _volume_check(f"pullcyl {case.name}", props, golden, tol)


def certify_pull_edge_round(facade, graph, doc):
    """DIRECT.PULL.EDGE_ROUND: does rounding an edge remove (1 - pi/4)*r^2 per mm?"""
    corpus, cases = _cases_for("pull", "DIRECT.PULL.EDGE_ROUND")
    if corpus is None:
        print(f"{INFO} corpus/direct/pull not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/pull has {len(cases)} edge-round case(s)")
    for case, truth in cases:
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("ERB"), **_box_params(truth["base"]))
        if not check(box.succeeded, f"edgeround {case.name}: base box created"):
            continue
        box_id = box.created[0].identifier

        if truth["edge_selection"] != "parallel_to_z":
            check(False, f"edgeround {case.name}: unknown edge_selection")
            continue
        edges = _edges_parallel_to_z(doc, box_id)
        if not check(len(edges) == truth["expect_edges"],
                     f"edgeround {case.name}: {len(edges)} vertical edge(s) == "
                     f"{truth['expect_edges']}"):
            continue

        result = run(facade, graph, "DIRECT.PULL.EDGE_ROUND", base=box_id, edges=edges,
                     distance=_q(truth["radius"]), name=_name("ERR"))
        if not check(result.succeeded, f"edgeround {case.name}: DIRECT.PULL.EDGE_ROUND executed"):
            print(f"{INFO} {result.message}")
            continue
        props = _measure(facade, graph, result.created[0].identifier)
        if check(props is not None, f"edgeround {case.name}: measured"):
            _volume_check(f"edgeround {case.name}", props, golden, tol)


def certify_pull_sketch_region(facade, graph, doc):
    """DIRECT.PULL.SKETCH_REGION: is a region of area A pulled by d a prism A*d?"""
    corpus, cases = _cases_for("pull", "DIRECT.PULL.SKETCH_REGION")
    if corpus is None:
        print(f"{INFO} corpus/direct/pull not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/pull has {len(cases)} sketch-region case(s)")
    for case, truth in cases:
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        region = truth["region"]
        sketch = run(facade, graph, "CAD.SKETCH.CONSTRAIN", name=_name("SRP"),
                     plane=region["plane"], width=_q(region["width"]), height=_q(region["height"]))
        if not check(sketch.succeeded, f"sketchregion {case.name}: profile created"):
            continue
        # `base` is the DIRECT convention for the thing an operation acts on.
        # Passing it is the point: this row delegates to CAD.PAD, and used to
        # forward the parameters untranslated and reject its own convention.
        result = run(facade, graph, "DIRECT.PULL.SKETCH_REGION",
                     base=sketch.created[0].identifier, distance=_q(truth["distance"]),
                     name=_name("SRR"))
        if not check(result.succeeded,
                     f"sketchregion {case.name}: DIRECT.PULL.SKETCH_REGION accepted "
                     f"the DIRECT 'base' parameter"):
            print(f"{INFO} {result.message}")
            continue
        props = _measure(facade, graph, result.created[0].identifier)
        if check(props is not None, f"sketchregion {case.name}: measured"):
            _volume_check(f"sketchregion {case.name}", props, golden, tol)


# ------------------------------------------------------- post-V1 pull rows
#
# DIRECT.PULL.CONICAL / REVOLVE / SWEEP. Each golden is closed-form -- a
# frustum by the prismatoid rule, a solid of revolution by Pappus, a prism on
# the perpendicular height -- and derived in the authoring script from the
# dimensions alone, never read back from the operation.
#
# Every one of these rows also declares semantic_impact and moves material, so
# each section checks the operation record's own deviation report (3.8: an
# operation that changes geometry says by how much) as well as the volume.


def _material_delta(result, label):
    """The `direct_edit` artifact's reported material change, or None.

    3.8: an operation that moves material must report the deviation. Checking
    that the record exists and is arithmetically consistent is how the corpus
    holds it to that, rather than trusting the docstring.
    """
    payload = next(
        (a.payload for a in result.artifacts if a.kind == "direct_edit"), None
    )
    if not check(payload is not None, f"{label}: carries a direct_edit record"):
        return None
    before = payload.get("material_before_mm3")
    after = payload.get("material_after_mm3")
    delta = payload.get("material_delta_mm3")
    consistent = (
        before is not None and after is not None and delta is not None
        and abs((after - before) - delta) <= 1e-6
    )
    check(consistent,
          f"{label}: record reports material {before} -> {after} (delta {delta})")
    return payload


def certify_pull_conical(facade, graph, doc):
    """DIRECT.PULL.CONICAL: is a drafted pull the frustum its dimensions imply?

    Both directions, because a taper is signed geometry: growing puts the
    inset face at the far end of the pull, cutting puts it at the bottom of the
    pocket, and an implementation that offset the boundary the wrong way would
    produce a perfectly valid solid of the wrong size in exactly one of them.
    """
    corpus, cases = _cases_for("pull", "DIRECT.PULL.CONICAL")
    if corpus is None:
        print(f"{INFO} corpus/direct/pull not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/pull has {len(cases)} conical case(s)")
    for case, truth in cases:
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("CNB"),
                  **_box_params(truth["base"]))
        if not check(box.succeeded, f"conical {case.name}: base box created"):
            continue
        box_id = box.created[0].identifier

        if truth["face_selection"] != "plus_z":
            check(False, f"conical {case.name}: unknown face_selection")
            continue
        top = _plus_z_face_index(doc, box_id)
        if not check(top is not None, f"conical {case.name}: located +Z face"):
            continue

        result = run(facade, graph, "DIRECT.PULL.CONICAL", base=box_id, faces=[top],
                     distance=_q(truth["distance"]),
                     taper=Quantity(float(truth["taper_deg"]), "deg"),
                     name=_name("CNR"))
        if not check(result.succeeded, f"conical {case.name}: DIRECT.PULL.CONICAL executed"):
            print(f"{INFO} {result.message}")
            continue
        _material_delta(result, f"conical {case.name}")
        props = _measure(facade, graph, result.created[0].identifier)
        if check(props is not None, f"conical {case.name}: measured"):
            _volume_check(f"conical {case.name}", props, golden, tol)


def certify_pull_revolve(facade, graph, doc):
    """DIRECT.PULL.REVOLVE: does revolving a face land on Pappus's theorem?

    The face is located by the predicate the case states -- the planar face in
    the plane y = 0, which is the plane the Z axis lies in. That is the whole
    precondition for Pappus, and the operation refuses any face for which it
    does not hold, so the corpus can assert the theorem rather than a fit.
    """
    corpus, cases = _cases_for("pull", "DIRECT.PULL.REVOLVE")
    if corpus is None:
        print(f"{INFO} corpus/direct/pull not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/pull has {len(cases)} revolve case(s)")
    for case, truth in cases:
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("RVB"),
                  **_box_params(truth["base"]))
        if not check(box.succeeded, f"revolve {case.name}: base box created"):
            continue
        box_id = box.created[0].identifier

        if truth["face_selection"] != "y0_plane":
            check(False, f"revolve {case.name}: unknown face_selection")
            continue
        faces = _planar_faces_at(doc, box_id, "Y", 0.0)
        if not check(len(faces) == 1,
                     f"revolve {case.name}: one face in the plane y=0 "
                     f"({len(faces)} found)"):
            continue

        result = run(facade, graph, "DIRECT.PULL.REVOLVE", base=box_id, faces=faces,
                     axis=truth["axis"],
                     angle=Quantity(float(truth["angle_deg"]), "deg"),
                     name=_name("RVR"))
        if not check(result.succeeded, f"revolve {case.name}: DIRECT.PULL.REVOLVE executed"):
            print(f"{INFO} {result.message}")
            continue
        payload = _material_delta(result, f"revolve {case.name}")
        if payload is not None:
            swept = truth["analytic"]["swept_volume_mm3"]
            check(abs(payload["material_delta_mm3"] - swept) / swept <= tol,
                  f"revolve {case.name}: reported material delta "
                  f"{payload['material_delta_mm3']:.6f} == Pappus swept volume "
                  f"{swept:.6f}")
        props = _measure(facade, graph, result.created[0].identifier)
        if check(props is not None, f"revolve {case.name}: measured"):
            _volume_check(f"revolve {case.name}", props, golden, tol)


def _sweep_path(doc, truth, name):
    """Build the case's path object from its stated recipe.

    Built from the case's own dimensions and never measured off the body: the
    path is an *input* to the operation, and reading it back out of the shape
    the operation is about to edit would make the golden depend on the thing it
    is meant to certify.

    The path always starts at the +Z face's centroid, which is what makes the
    goldens exact: for the straight cases the profile rides the spine, and for
    the arc case the profile's centroid sits at the arc radius, so Pappus's
    `Rc` is the radius the case names.
    """
    base = truth["base"]
    start = FoamApp.Vector(base["length"] / 2.0, base["width"] / 2.0, base["height"])
    spec = truth["path"]

    if spec["kind"] == "line":
        wire = Part.Wire([Part.makeLine(start, start + FoamApp.Vector(*spec["vector"]))])
    elif spec["kind"] == "arc":
        radius = float(spec["radius"])
        angle = math.radians(float(spec["angle_deg"]))
        centre = start + FoamApp.Vector(radius, 0, 0)
        points = [
            centre + FoamApp.Vector(-radius * math.cos(angle * k), 0,
                                    radius * math.sin(angle * k))
            for k in (0.0, 0.5, 1.0)
        ]
        wire = Part.Wire([Part.Arc(*points).toShape()])
    else:
        return None

    obj = doc.addObject("Part::Feature", name)
    obj.Shape = wire
    doc.recompute()
    return obj


def certify_pull_sweep(facade, graph, doc):
    """DIRECT.PULL.SWEEP: a prism on the perpendicular height, or Pappus.

    The oblique straight case is the one that earns its place: a slanted sweep
    of the same *slant* length has a smaller volume than a perpendicular one,
    so an implementation that used the path length instead of the projection
    would pass the perpendicular case and fail here.
    """
    corpus, cases = _cases_for("pull", "DIRECT.PULL.SWEEP")
    if corpus is None:
        print(f"{INFO} corpus/direct/pull not found; skipping")
        return
    check(len(cases) >= 2, f"corpus/direct/pull has {len(cases)} sweep case(s)")
    for case, truth in cases:
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("SWB"),
                  **_box_params(truth["base"]))
        if not check(box.succeeded, f"sweep {case.name}: base box created"):
            continue
        box_id = box.created[0].identifier

        if truth["face_selection"] != "plus_z":
            check(False, f"sweep {case.name}: unknown face_selection")
            continue
        top = _plus_z_face_index(doc, box_id)
        if not check(top is not None, f"sweep {case.name}: located +Z face"):
            continue

        path = _sweep_path(doc, truth, _name("SWP"))
        if not check(path is not None,
                     f"sweep {case.name}: path kind {truth['path']['kind']!r} built"):
            continue

        result = run(facade, graph, "DIRECT.PULL.SWEEP", base=box_id, faces=[top],
                     path=path.Name, frenet=bool(truth["frenet"]), name=_name("SWR"))
        if not check(result.succeeded, f"sweep {case.name}: DIRECT.PULL.SWEEP executed"):
            print(f"{INFO} {result.message}")
            continue
        payload = _material_delta(result, f"sweep {case.name}")
        if payload is not None:
            swept = truth["analytic"]["swept_volume_mm3"]
            check(abs(payload["material_delta_mm3"] - swept) / swept <= tol,
                  f"sweep {case.name}: reported material delta "
                  f"{payload['material_delta_mm3']:.6f} == closed-form swept "
                  f"volume {swept:.6f}")
        props = _measure(facade, graph, result.created[0].identifier)
        if check(props is not None, f"sweep {case.name}: measured"):
            _volume_check(f"sweep {case.name}", props, golden, tol)


# -------------------------------------------------------------------- fill
#
# Every fill case restores a plain shape, so the golden is that shape's own
# closed form -- known before the feature was ever made, and independent of the
# operation that removes it.


def _fill_hole_case(facade, graph, doc, case, truth):
    base = truth["base"]
    feature = truth["feature"]
    box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("FHB"), **_box_params(base))
    if not check(box.succeeded, f"fillhole {case.name}: base box created"):
        return None

    if feature["kind"] == "boss":
        # A boss is fused ON the block, so it is built as a cylinder and fused
        # rather than drilled. Its face is then named by the geometric
        # predicate the case advertises -- the cylinder of the boss radius --
        # never by a guessed index.
        cyl = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("FHC"), kind="cylinder",
                  radius=_q(feature["diameter"] / 2.0), height=_q(feature["extent"]),
                  position=tuple(_q(c) for c in feature["position"]))
        if not check(cyl.succeeded, f"fillhole {case.name}: boss cylinder created"):
            return None
        built = run(facade, graph, "CAD.BOOLEAN.FUSE", base=box.created[0].identifier,
                    tool=cyl.created[0].identifier, name=_name("FHF"))
        if not check(built.succeeded, f"fillhole {case.name}: boss fused"):
            print(f"{INFO} {built.message}")
            return None
        built_id = built.created[0].identifier
        # A boss is two faces, not one: the cylindrical side and the flat disc
        # capping its free end. Removing only the side leaves the cap with no
        # neighbour that can close the gap, and the heal refuses -- correctly.
        # Both are located by predicate: the cylinder of the boss radius, and
        # the plane lying at the boss's free-end height.
        free_end_z = feature["position"][2] + feature["extent"]
        faces = (_cylinder_faces(doc, built_id, feature["diameter"] / 2.0)
                 + _planar_faces_at_z(doc, built_id, free_end_z))
        if not check(len(faces) == truth["expect_faces"],
                     f"fillhole {case.name}: {len(faces)} boss face(s) located by predicate "
                     f"== {truth['expect_faces']} (cylinder + free end)"):
            return None
        return run(facade, graph, "DIRECT.FILL.HOLE", base=built_id, faces=faces,
                   name=_name("FHR")), built_id

    params = dict(base=box.created[0].identifier, diameter=_q(feature["diameter"]),
                  through=bool(feature["through"]), axis="Z",
                  position=tuple(_q(c) for c in feature["position"]), name=_name("FHH"))
    if not feature["through"]:
        params["depth"] = _q(feature["depth"])
    bored = run(facade, graph, "CAD.HOLE", **params)
    if not check(bored.succeeded, f"fillhole {case.name}: hole drilled"):
        print(f"{INFO} {bored.message}")
        return None
    # No `faces`: the operation's own default selects every internal cylindrical
    # face, which is the predicate this row advertises.
    return run(facade, graph, "DIRECT.FILL.HOLE", base=bored.created[0].identifier,
               name=_name("FHR")), bored.created[0].identifier


def _fill_round_case(facade, graph, doc, case, truth):
    box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("FRB"), **_box_params(truth["base"]))
    if not check(box.succeeded, f"fillround {case.name}: base box created"):
        return None
    spec = truth["round"]
    if spec["edge_selection"] != "parallel_to_z":
        check(False, f"fillround {case.name}: unknown edge_selection")
        return None
    edges = _edges_parallel_to_z(doc, box.created[0].identifier)
    if not check(len(edges) == spec["expect_edges"],
                 f"fillround {case.name}: {len(edges)} vertical edge(s) == {spec['expect_edges']}"):
        return None
    rounded = run(facade, graph, "CAD.FILLET", base=box.created[0].identifier,
                  radius=_q(spec["radius"]), edges=edges, name=_name("FRF"))
    if not check(rounded.succeeded, f"fillround {case.name}: rounds created"):
        print(f"{INFO} {rounded.message}")
        return None
    rounded_id = rounded.created[0].identifier
    faces = _cylinder_faces(doc, rounded_id, spec["radius"])
    if not check(len(faces) == spec["expect_edges"],
                 f"fillround {case.name}: {len(faces)} round face(s) == {spec['expect_edges']}"):
        return None
    return run(facade, graph, "DIRECT.FILL.ROUND", base=rounded_id, faces=faces,
               name=_name("FRR")), rounded_id


def _fill_face_set_case(facade, graph, doc, case, truth):
    box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("FSB"), **_box_params(truth["base"]))
    pocket = truth["pocket"]
    tool = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=_name("FSP"), kind="box",
               length=_q(pocket["length"]), width=_q(pocket["width"]), height=_q(pocket["depth"]),
               position=tuple(_q(c) for c in pocket["position"]))
    if not check(box.succeeded and tool.succeeded, f"fillfaceset {case.name}: block and tool created"):
        return None
    cut = run(facade, graph, "CAD.BOOLEAN.CUT", base=box.created[0].identifier,
              tool=tool.created[0].identifier, name=_name("FSC"))
    if not check(cut.succeeded, f"fillfaceset {case.name}: pocket cut"):
        print(f"{INFO} {cut.message}")
        return None
    cut_id = cut.created[0].identifier
    if truth["face_selection"] != "planes_off_the_bounding_hull":
        check(False, f"fillfaceset {case.name}: unknown face_selection")
        return None
    faces = _planes_off_the_bounding_hull(doc, cut_id)
    if not check(len(faces) == truth["expect_faces"],
                 f"fillfaceset {case.name}: {len(faces)} pocket face(s) == {truth['expect_faces']}"):
        return None
    return run(facade, graph, "DIRECT.FILL.FACE_SET", base=cut_id, faces=faces,
               name=_name("FSR")), cut_id


_FILL_SOLID = {
    "DIRECT.FILL.HOLE": ("fillhole", _fill_hole_case),
    "DIRECT.FILL.ROUND": ("fillround", _fill_round_case),
    "DIRECT.FILL.FACE_SET": ("fillfaceset", _fill_face_set_case),
}


def certify_fill(facade, graph, doc):
    corpus, cases = _cases_for(
        "fill", "DIRECT.FILL.HOLE", "DIRECT.FILL.ROUND", "DIRECT.FILL.FACE_SET",
        "DIRECT.FILL.LOOP_PATCH",
    )
    if corpus is None:
        print(f"{INFO} corpus/direct/fill not found; skipping")
        return
    check(len(cases) >= 8, f"corpus/direct/fill present with {len(cases)} case(s)")
    seen = set()
    for case, truth in cases:
        operation = truth["operation"]
        seen.add(operation)
        tol = truth["tolerance_basis"]["derived_tol_rel"]

        if operation == "DIRECT.FILL.LOOP_PATCH":
            loop = truth["loop"]
            golden = truth["analytic"]["area_mm2"]
            sketch = run(facade, graph, "CAD.SKETCH.CONSTRAIN", name=_name("LPS"),
                         plane=loop["plane"], width=_q(loop["width"]), height=_q(loop["height"]))
            if not check(sketch.succeeded, f"looppatch {case.name}: boundary loop created"):
                continue
            result = run(facade, graph, "DIRECT.FILL.LOOP_PATCH",
                         base=sketch.created[0].identifier, wire=truth["wire"], name=_name("LPR"))
            if not check(result.succeeded, f"looppatch {case.name}: DIRECT.FILL.LOOP_PATCH executed"):
                print(f"{INFO} {result.message}")
                continue
            props = _measure(facade, graph, result.created[0].identifier)
            if not check(props is not None, f"looppatch {case.name}: measured"):
                continue
            rel = abs(props["area_mm2"] - golden) / golden
            check(rel <= tol,
                  f"looppatch {case.name}: A {props['area_mm2']:.6f} vs closed-form "
                  f"{golden:.6f} (rel {rel:.2e})")
            check(props["faces"] == 1 and props["is_valid"],
                  f"looppatch {case.name}: one valid patch face")
            continue

        label, builder = _FILL_SOLID[operation]
        golden = truth["analytic"]["volume_mm3"]
        built = builder(facade, graph, doc, case, truth)
        if built is None:
            continue
        result, featured_id = built

        # The feature must really have been there: check the pre-fill volume
        # against its own closed form before crediting the fill with restoring
        # it. A fill that silently did nothing would otherwise pass.
        before = _measure(facade, graph, featured_id)
        if before is not None:
            want = truth["analytic"]["volume_before_mm3"]
            rel = abs(before["volume_mm3"] - want) / want
            check(rel <= tol,
                  f"{label} {case.name}: pre-fill V {before['volume_mm3']:.6f} vs {want:.6f} "
                  f"(rel {rel:.2e})")

        if not check(result.succeeded, f"{label} {case.name}: {operation} executed"):
            print(f"{INFO} {result.message}")
            continue
        props = _measure(facade, graph, result.created[0].identifier)
        if check(props is not None, f"{label} {case.name}: measured"):
            _volume_check(f"{label} {case.name}", props, golden, tol)

    for operation in ("DIRECT.FILL.HOLE", "DIRECT.FILL.ROUND", "DIRECT.FILL.FACE_SET",
                      "DIRECT.FILL.LOOP_PATCH"):
        check(operation in seen, f"corpus/direct/fill carries a case for {operation}")


def certify_split(facade, graph, doc):
    corpus = find_corpus("direct", "combine")
    if corpus is None:
        return
    cases = sorted(p for p in corpus.iterdir()
                   if (p / "expected" / "truth.json").exists()
                   and json.loads((p / "expected" / "truth.json").read_text(encoding="utf-8")).get("operation") == "DIRECT.SPLIT.BODY")
    if not cases:
        return
    check(len(cases) >= 2, f"corpus/direct/combine has {len(cases)} split case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        base = truth["base"]
        total_g = truth["analytic"]["total_volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        b = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"SB_{case.name}"[:40], **_box_params(base))
        # A half-space tool covering z >= cut_z, wide enough to cross the base.
        tool = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"ST_{case.name}"[:40],
                   kind="box", length=_q(base["length"] + 100), width=_q(base["width"] + 100),
                   height=_q(base["height"] + 100),
                   position=(_q(-50), _q(-50), _q(truth["cut_z"])))
        if not check(b.succeeded and tool.succeeded, f"split {case.name}: base and tool created"):
            continue
        r = run(facade, graph, "DIRECT.SPLIT.BODY", base=b.created[0].identifier,
                tool=tool.created[0].identifier, name=f"SR_{case.name}"[:40])
        if not check(r.succeeded, f"split {case.name}: DIRECT.SPLIT.BODY executed"):
            print(f"{INFO} {r.message}")
            continue
        # BUG-3946: one body per region; the total is over every created body
        objs = [doc.getObject(ref.identifier) for ref in r.created]
        shapes = [o.Shape for o in objs if o is not None and hasattr(o, "Shape")]
        vol = round(sum(s.Volume for s in shapes), 9) if shapes else None
        solids = sum(len(s.Solids) for s in shapes) if shapes else None
        if check(vol is not None, f"split {case.name}: measured"):
            rel = abs(vol - total_g) / total_g
            check(rel <= tol, f"split {case.name}: total V {vol:.4f} vs conserved {total_g:.4f} (rel {rel:.2e})")
            check(solids == truth["expect"]["solids"], f"split {case.name}: {solids} pieces == {truth['expect']['solids']}")


def certify_combine(facade, graph):
    corpus = find_corpus("direct", "combine")
    if corpus is None:
        print(f"{INFO} corpus/direct/combine not found; skipping")
        return
    _COMBINE = {"DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.SUBTRACT", "DIRECT.COMBINE.INTERSECT"}
    cases = [p for p in sorted(corpus.iterdir())
             if (p / "expected" / "truth.json").exists()
             and json.loads((p / "expected" / "truth.json").read_text(encoding="utf-8")).get("operation") in _COMBINE]
    check(len(cases) >= 3, f"corpus/direct/combine present with {len(cases)} merge/cut/common case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        op = truth["operation"]
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        operands = truth["operands"]
        base = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"CA_{case.name}", **_box_params(operands["base"]))
        tool = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"CB_{case.name}", **_box_params(operands["tool"]))
        if not check(base.succeeded and tool.succeeded, f"combine {case.name}: operands created"):
            continue
        result = run(facade, graph, op, base=base.created[0].identifier,
                     tool=tool.created[0].identifier, name=f"CR_{case.name}")
        if not check(result.succeeded, f"combine {case.name}: {op} executed"):
            print(f"{INFO} {result.message}")
            continue
        props = _measure(facade, graph, result.created[0].identifier)
        if not check(props is not None, f"combine {case.name}: measured"):
            continue
        rel = abs(props["volume_mm3"] - golden) / golden if golden else abs(props["volume_mm3"])
        check(rel <= tol, f"combine {case.name}: V {props['volume_mm3']:.6f} vs closed-form {golden:.6f} (rel {rel:.2e})")
        check(props["solids"] == 1 and props["is_valid"], f"combine {case.name}: one valid solid")


def _certify_planar_shift(facade, graph, doc, op, corpus_name, label):
    corpus = find_corpus("direct", corpus_name)
    if corpus is None:
        print(f"{INFO} corpus/direct/{corpus_name} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/direct/{corpus_name} present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"{label}_{case.name}"[:40], **_box_params(truth["base"]))
        if not check(box.succeeded, f"{corpus_name} {case.name}: base box created"):
            continue
        top = _plus_z_face_index(doc, box.created[0].identifier)
        if not check(top is not None, f"{corpus_name} {case.name}: located +Z face"):
            continue
        result = run(facade, graph, op, base=box.created[0].identifier,
                     faces=[top], distance=_q(truth["distance"]), name=f"{label}R_{case.name}"[:40])
        if not check(result.succeeded, f"{corpus_name} {case.name}: {op} executed"):
            print(f"{INFO} {result.message}")
            continue
        props = _measure(facade, graph, result.created[0].identifier)
        if not check(props is not None, f"{corpus_name} {case.name}: measured"):
            continue
        rel = abs(props["volume_mm3"] - golden) / golden if golden else abs(props["volume_mm3"])
        check(rel <= tol, f"{corpus_name} {case.name}: V {props['volume_mm3']:.6f} vs closed-form {golden:.6f} (rel {rel:.2e})")
        check(props["solids"] == 1 and props["is_valid"], f"{corpus_name} {case.name}: one valid solid")


def certify_move(facade, graph, doc):
    corpus = find_corpus("direct", "move")
    if corpus is None:
        print(f"{INFO} corpus/direct/move not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 3, f"corpus/direct/move present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        op = truth["operation"]
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"MV_{case.name}"[:40], **_box_params(truth["base"]))
        if not check(box.succeeded, f"move {case.name}: base box created"):
            continue
        box_id = box.created[0].identifier
        if op == "DIRECT.MOVE.FACE":
            top = _plus_z_face_index(doc, box_id)
            if not check(top is not None, f"move {case.name}: located +Z face"):
                continue
            result = run(facade, graph, op, base=box_id, faces=[top], distance=_q(truth["distance"]), name=f"MVR_{case.name}"[:40])
            measure_id = result.created[0].identifier if (result.succeeded and result.created) else None
        else:  # MOVE.BODY: rigid, modifies in place -> measure the base
            t = truth["translate"]
            result = run(facade, graph, op, base=box_id,
                         position=tuple(_q(c) for c in t))
            measure_id = (result.created[0].identifier if (result.succeeded and result.created) else box_id)
        if not check(result.succeeded, f"move {case.name}: {op} executed"):
            print(f"{INFO} {result.message}")
            continue
        props = _measure(facade, graph, measure_id)
        if not check(props is not None, f"move {case.name}: measured"):
            continue
        rel = abs(props["volume_mm3"] - golden) / golden if golden else abs(props["volume_mm3"])
        check(rel <= tol, f"move {case.name}: V {props['volume_mm3']:.6f} vs closed-form {golden:.6f} (rel {rel:.2e})")
        check(props["solids"] == 1 and props["is_valid"], f"move {case.name}: one valid solid")


def certify_select(facade, graph):
    corpus = find_corpus("direct", "select")
    if corpus is None:
        print(f"{INFO} corpus/direct/select not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/direct/select present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"SL_{case.name}"[:40], **_box_params(truth["base"]))
        if not check(box.succeeded, f"select {case.name}: base box created"):
            continue
        result = run(facade, graph, "DIRECT.SELECT", target=box.created[0].identifier,
                     seed=truth["seed"], intent=truth["intent"])
        if not check(result.succeeded and result.artifacts, f"select {case.name}: DIRECT.SELECT executed"):
            print(f"{INFO} {result.message}")
            continue
        faces = result.artifacts[0].payload.get("faces", [])
        check(len(faces) == truth["expect"]["selected_faces"],
              f"select {case.name}: {len(faces)} face(s) == {truth['expect']['selected_faces']}")


def certify_replace(facade, graph, doc):
    corpus = find_corpus("direct", "replace")
    if corpus is None:
        print(f"{INFO} corpus/direct/replace not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/direct/replace present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"RP_{case.name}"[:40], **_box_params(truth["base"]))
        if not check(box.succeeded, f"replace {case.name}: base box created"):
            continue
        top = _plus_z_face_index(doc, box.created[0].identifier)
        if not check(top is not None, f"replace {case.name}: located +Z face"):
            continue
        r = run(facade, graph, "DIRECT.REPLACE_FACE.ANALYTIC", base=box.created[0].identifier,
                faces=[top], offset=_q(truth["offset"]), name=f"RR_{case.name}"[:40])
        if not check(r.succeeded, f"replace {case.name}: DIRECT.REPLACE_FACE.ANALYTIC executed"):
            print(f"{INFO} {r.message}")
            continue
        props = _measure(facade, graph, r.created[0].identifier)
        if check(props is not None, f"replace {case.name}: measured"):
            rel = abs(props["volume_mm3"] - golden) / golden
            check(rel <= tol, f"replace {case.name}: V {props['volume_mm3']:.4f} vs closed-form {golden:.4f} (rel {rel:.2e})")


def certify_stack(facade, graph, doc):
    corpus = find_corpus("direct", "stack")
    if corpus is None:
        print(f"{INFO} corpus/direct/stack not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/direct/stack present with {len(cases)} case(s)")
    for n, case in enumerate(cases, 1):
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        pulled_g = truth["analytic"]["pulled_volume_mm3"]
        suppressed_g = truth["analytic"]["suppressed_volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        away = tuple(_q(c) for c in (1000.0 * n, 0.0, 0.0))  # a Pull joins the bodies it runs into
        box = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"SB_{case.name}"[:40], **dict(_box_params(truth["base"]), position=away))
        if not check(box.succeeded, f"stack {case.name}: base box created"):
            continue
        top = _plus_z_face_index(doc, box.created[0].identifier)
        pull = run(facade, graph, "DIRECT.PULL.PLANAR", base=box.created[0].identifier,
                   faces=[top], distance=_q(truth["pull_distance"]), name=f"SP_{case.name}"[:40])
        if not check(pull.succeeded, f"stack {case.name}: pull executed"):
            continue
        pulled_id = pull.created[0].identifier
        pp = _measure(facade, graph, pulled_id)
        if pp is not None:
            rel = abs(pp["volume_mm3"] - pulled_g) / pulled_g
            check(rel <= tol, f"stack {case.name}: pulled V {pp['volume_mm3']:.4f} vs {pulled_g:.4f} (rel {rel:.2e})")
        sup = run(facade, graph, "DIRECT.STACK.SUPPRESS", target=pulled_id, suppressed=True)
        if not check(sup.succeeded or bool(sup.created), f"stack {case.name}: DIRECT.STACK.SUPPRESS executed"):
            print(f"{INFO} {sup.message}")
            continue
        # Read the shape directly: suppression reverts geometry regardless of the
        # revision's review status.
        obj = doc.getObject(pulled_id)
        vol = round(obj.Shape.Volume, 9) if (obj and hasattr(obj, "Shape")) else None
        if check(vol is not None, f"stack {case.name}: suppressed geometry measured"):
            rel = abs(vol - suppressed_g) / suppressed_g
            check(rel <= tol, f"stack {case.name}: suppressed V {vol:.4f} vs pre-pull {suppressed_g:.4f} (rel {rel:.2e})")


def _section(label, fn, *args) -> None:
    """Run one certify section, converting an abort into a visible failure.

    A KeyError from corpus schema drift used to escape `main()`. Because
    foamcadcmd runs a script as a non-__main__ module and exits 0 after
    printing the traceback, every later section silently stopped running while
    the runner still graded the check PASS on its partial [PASS] count.

    A section that cannot run is a failure of that section, and must not take
    the others down with it -- the same rule 10.3 states for batch defeaturing.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def main() -> int:
    print("=" * 72)
    print("FoamCAD direct-edit corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    doc, graph, facade = _facade()
    _section("[1] Certify DIRECT.PULL.PLANAR against corpus/direct/pull", certify_pull, facade, graph, doc)
    _section("[2] Certify DIRECT.COMBINE.* against corpus/direct/combine", certify_combine, facade, graph)
    _section("[3] Certify DIRECT.MOVE.FACE / MOVE.BODY against corpus/direct/move", certify_move, facade, graph, doc)
    _section("[4] Certify DIRECT.OFFSET.FACE against corpus/direct/offset", _certify_planar_shift, facade, graph, doc, "DIRECT.OFFSET.FACE", "offset", "OF")
    _section("[5] Certify DIRECT.SELECT against corpus/direct/select", certify_select, facade, graph)
    _section("[6] Certify DIRECT.STACK.SUPPRESS against corpus/direct/stack", certify_stack, facade, graph, doc)
    _section("[7] Certify DIRECT.SPLIT.BODY against corpus/direct/combine", certify_split, facade, graph, doc)
    _section("[9] Certify DIRECT.REPLACE_FACE.ANALYTIC against corpus/direct/replace", certify_replace, facade, graph, doc)
    _section("[10] Certify DIRECT.PULL.CYLINDRICAL against corpus/direct/pull", certify_pull_cylindrical, facade, graph, doc)
    _section("[11] Certify DIRECT.PULL.EDGE_ROUND against corpus/direct/pull", certify_pull_edge_round, facade, graph, doc)
    _section("[12] Certify DIRECT.PULL.SKETCH_REGION against corpus/direct/pull", certify_pull_sketch_region, facade, graph, doc)
    _section("[13] Certify DIRECT.FILL.* against corpus/direct/fill", certify_fill, facade, graph, doc)
    _section("[14] Certify DIRECT.PULL.CONICAL against corpus/direct/pull", certify_pull_conical, facade, graph, doc)
    _section("[15] Certify DIRECT.PULL.REVOLVE against corpus/direct/pull", certify_pull_revolve, facade, graph, doc)
    _section("[16] Certify DIRECT.PULL.SWEEP against corpus/direct/pull", certify_pull_sweep, facade, graph, doc)
    FoamApp.closeDocument(doc.Name)

    print("\n" + "=" * 72)
    if _failures:
        print(f"DIRECT CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("DIRECT CORPUS CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    return 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
