# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify CFD domain operations against corpus/cfd/* goldens.

The Capability Assurance Matrix requires every V1 `certification_corpus` path to
exist AND be exercised. This check exercises the analytic external-aerodynamics
class and the bounded internal-extraction classes:

  * corpus/cfd/external        -> CFD.ENCLOSURE.BOX / .CYLINDER / .SPHERE /
                                  .CUSTOM, each followed by
                                  CFD.SUBTRACT_OBSTACLE
  * corpus/cfd/internal/facade -> CFD.EXTRACT_INTERNAL, inside ADR-RG4-001's
                                  boundary
  * corpus/cfd/overset         -> CFD.OVERSET_REGION

Goldens are closed-form (bbox + margins for the box; pi*R^2*L for the tube;
4/3*pi*R^3 for the sphere; the product of the given extents for a custom
enclosure; the intersection of two axis-aligned boxes for an overset overlap;
enclosure - body for the fluid; l*w*h for a cavity), authored independently of
the operations.

Two of the classes here certify a *refusal*, and deliberately: an enclosure the
model protrudes through and an overset region that misses the background both
produce valid geometry and meaningless physics, so the operation returning
nothing is the certified behaviour, not a gap in coverage.

Several operations share corpus/cfd/external, so each case names its own in the
`operation` key of `expected/truth.json` and is dispatched on it; a case naming
an operation this check does not exercise is a [FAIL] rather than a silent skip.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/cfd_corpus_check.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import find_corpus  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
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
    doc = FoamApp.newDocument("cfd_corpus")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_cad(facade)
    register_naming(facade)
    register_cfd(facade)
    return doc, graph, facade


def run(facade, graph, command_id, **params):
    _counter[0] += 1
    return facade.execute(
        Command(
            command_id=command_id,
            actor=Actor.USER,
            source=Source.GUI,
            expected_revision=graph.head,
            idempotency_key=f"cfdcorpus-{_counter[0]}",
            params=params,
        )
    )


def _q(v):
    return Quantity(v, "mm")


def _shape_volume(doc, ident):
    """Read the produced solid's volume straight from the document.

    Used instead of the Facade CAD.MEASURE for geometry that lands in review: a
    revision awaiting review has not advanced the head, so a follow-up governed
    command would fail on the stale expected_revision. The volume of the shape
    the operation actually built is what this class certifies, and it is the
    same whether or not the revision is later approved.
    """
    obj = doc.getObject(ident)
    if obj is None or not hasattr(obj, "Shape"):
        return None
    shape = obj.Shape
    return {"volume_mm3": round(shape.Volume, 9), "solids": len(shape.Solids),
            "is_valid": shape.isValid()}


def certify_external(_facade_ignored, _graph_ignored, _doc_ignored):
    corpus = find_corpus("cfd", "external")
    if corpus is None:
        print(f"{INFO} corpus/cfd/external not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/cfd/external present with {len(cases)} case(s)")
    exercised = set()
    for case in cases:
        # Fresh facade per case: a subtract can land in review and leave the head
        # un-advanced for the next case.
        doc, graph, facade = _facade()
        try:
            exercised.add(_certify_external_case(facade, graph, doc, case))
        finally:
            FoamApp.closeDocument(doc.Name)
    for op in _ENCLOSURE_OPS:
        check(op in exercised, f"corpus/cfd/external exercises {op}")


#: The enclosure commands, and the parameters each shape takes. The margins are
#: named for the flow, and a shape ignores the ones that do not apply to it
#: (a tube has no top) -- so the call is built per shape rather than passed
#: through unchanged and hoped for.
_ENCLOSURE_OPS = ("CFD.ENCLOSURE.BOX", "CFD.ENCLOSURE.CYLINDER", "CFD.ENCLOSURE.SPHERE",
                  "CFD.ENCLOSURE.CUSTOM")


def _sphere_spec(truth):
    """How a sphere case says it is sized: a clearance, or an explicit radius.

    Read from whichever key the case carries, because a sphere takes neither
    margins nor a flow axis and different case vintages have named the block
    differently. A sphere case that says nothing about its size is a [FAIL],
    not a default.
    """
    for key in ("sphere", "sizing"):
        if isinstance(truth.get(key), dict) and truth[key]:
            return truth[key]
    return {}


def _enclosure_params(truth):
    """The parameters for this case's enclosure command."""
    op = truth["operation"]
    if op == "CFD.ENCLOSURE.SPHERE":
        spec = _sphere_spec(truth)
        # A sphere takes a radius or a clearance, not both (BUG-264 NEW-1:
        # the handler's bare 0.0 default used to force a clearance on every call).
        if "radius" in spec:
            return {"radius": _q(float(spec["radius"]))}
        return {"clearance": _q(float(spec.get("clearance", 0.0)))}
    params = {"margins": {k: _q(v) for k, v in truth["margins"].items()}}
    if "flow_axis" in truth:
        params["flow_axis"] = truth["flow_axis"]
    return params


def _artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def _refused(result) -> bool:
    """Did the operation refuse, as opposed to routing to review?

    `succeeded` is False for both, and the difference is the whole point of a
    refusal case: REQUIRES_REVIEW means the geometry was built and a human must
    look at it, while a refusal means no geometry exists at all. Grading a
    review as a refusal would let a domain that was actually created pass as
    one that was correctly declined.
    """
    from foamcad.facade import LifecycleState  # noqa: PLC0415

    return result.status in (LifecycleState.ROLLED_BACK, LifecycleState.FAILED)


def _certify_custom_case(facade, graph, doc, case, truth):
    """CFD.ENCLOSURE.CUSTOM: walls given, so containment is the measurement.

    The other three enclosures contain the model by construction. This one is
    told where its walls are, and a body outside them is valid geometry that
    meshes, solves and lies -- so the corpus carries a case whose walls cut
    through the body, and the refusal is certified alongside the volumes.
    """
    body = truth["body"]
    spec = truth["custom"]
    analytic = truth["analytic"]
    expect = truth["expect"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]

    b = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"Body_{case.name}"[:40],
            kind="box", length=_q(body["length"]), width=_q(body["width"]),
            height=_q(body["height"]))
    if not check(b.succeeded, f"external {case.name}: body created"):
        return
    body_id = b.created[0].identifier

    params = {}
    source_id = None
    if spec["kind"] == "shape":
        s = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"Tube_{case.name}"[:40],
                kind=spec["shape"], radius=_q(spec["radius"]), height=_q(spec["height"]),
                position=tuple(_q(v) for v in spec["position"]))
        if not check(s.succeeded, f"external {case.name}: the supplied solid was created"):
            return
        source_id = s.created[0].identifier
        params["shape"] = source_id
    else:
        params["bounds"] = {"min": tuple(_q(v) for v in spec["min"]),
                            "max": tuple(_q(v) for v in spec["max"])}
    source_before = abs(doc.getObject(source_id).Shape.Volume) if source_id else None

    enclosure_name = f"Enc_{case.name}"[:40]
    enc = run(facade, graph, "CFD.ENCLOSURE.CUSTOM", around=[body_id],
              name=enclosure_name, **params)

    if expect["refused"]:
        check(_refused(enc) and not enc.created,
              f"external {case.name}: an enclosure the model protrudes through is "
              f"refused ({enc.status.value})")
        check(doc.getObject(enclosure_name) is None,
              f"external {case.name}: no enclosure object survives the refusal")
        # The refusal has to say which walls, or an analyst cannot act on it.
        check(all(wall in enc.message for wall in expect["protruding_walls"]),
              f"external {case.name}: the refusal names the protruding wall(s) "
              f"{expect['protruding_walls']}")
        return

    if not check(bool(enc.created),
                 f"external {case.name}: CFD.ENCLOSURE.CUSTOM produced geometry"):
        print(f"{INFO} {enc.message}")
        return
    enc_id = enc.created[0].identifier
    enc_golden = analytic["enclosure_volume_mm3"]
    ep = _shape_volume(doc, enc_id)
    if check(ep is not None, f"external {case.name}: enclosure measured"):
        rel = abs(ep["volume_mm3"] - enc_golden) / enc_golden
        check(rel <= tol, f"external {case.name}: enclosure V {ep['volume_mm3']:.4f} vs "
                          f"closed-form {enc_golden:.4f} (rel {rel:.2e})")

    payload = _artifact(enc, "enclosure")
    if check(payload is not None, f"external {case.name}: an enclosure report was emitted"):
        check(payload["mode"] == spec["kind"],
              f"external {case.name}: sized from {payload['mode']!r}, corpus says "
              f"{spec['kind']!r}")
        # The clearance to each wall is the arithmetic that says the model is
        # inside, and it is closed-form from the body's box and the given walls.
        observed = payload["custom"]["clearances"]
        for wall, want in sorted(analytic["clearances_mm"].items()):
            check(abs(observed[wall] - want) <= 1e-9,
                  f"external {case.name}: clearance at {wall} {observed[wall]:.6f} vs "
                  f"closed-form {want:.6f}")
        check(sorted(payload["custom"]["flush_walls"]) == sorted(expect["flush_walls"]),
              f"external {case.name}: flush wall(s) {payload['custom']['flush_walls']} "
              f"== {expect['flush_walls']}")
        # Bounding boxes said the model fits. This is the kernel's answer, and
        # it is the one that distinguishes a box's corner from a tube's wall.
        check(payload["model_outside_mm3"] == 0.0,
              f"external {case.name}: exactly none of the model lies outside the "
              f"enclosure (kernel cut: {payload['model_outside_mm3']} mm^3)")

    if source_id is not None:
        # §3.8: adopting a supplied solid copies it and moves no material. `abs`
        # on both, because OCCT's volume is signed and an orientation flip would
        # otherwise read as a change of twice the part.
        source_after = abs(doc.getObject(source_id).Shape.Volume)
        drift = abs(source_after - source_before)
        check(drift <= tol * source_before,
              f"external {case.name}: the supplied solid is unchanged "
              f"({source_before:.4f} -> {source_after:.4f} mm^3, moved {drift:.3e})")
        provenance = _artifact(enc, "provenance")
        check(provenance is not None and provenance["copied_from"] == source_id,
              f"external {case.name}: the enclosure records that it was copied from "
              f"{source_id}")

    sub = run(facade, graph, "CFD.SUBTRACT_OBSTACLE", enclosure=enc_id, obstacle=body_id,
              name=f"Fluid_{case.name}"[:40])
    if not check(bool(sub.created),
                 f"external {case.name}: CFD.SUBTRACT_OBSTACLE produced fluid geometry"):
        print(f"{INFO} {sub.message}")
        return
    fluid_golden = analytic["fluid_volume_mm3"]
    fp = _shape_volume(doc, sub.created[0].identifier)
    if check(fp is not None, f"external {case.name}: fluid measured"):
        rel = abs(fp["volume_mm3"] - fluid_golden) / fluid_golden
        check(rel <= tol, f"external {case.name}: fluid V {fp['volume_mm3']:.4f} vs "
                          f"closed-form {fluid_golden:.4f} (rel {rel:.2e})")


def _certify_external_case(facade, graph, doc, case):
    truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
    op = truth["operation"]
    if not check(op in _ENCLOSURE_OPS, f"external {case.name}: {op} has a certification here"):
        return op
    if op == "CFD.ENCLOSURE.CUSTOM":
        # Its walls are given rather than derived, so it shares neither the
        # margin parameters below nor the assumption that it must succeed.
        _certify_custom_case(facade, graph, doc, case, truth)
        return op
    body = truth["body"]
    enc_golden = truth["analytic"]["enclosure_volume_mm3"]
    # A case certifies the goldens it declares. Every enclosure case declares
    # its own volume; a case that also declares the fluid volume goes on to
    # subtract the obstacle. Silence about the fluid is not a fluid that passed,
    # so it is reported rather than skipped quietly.
    fluid_golden = truth["analytic"].get("fluid_volume_mm3")
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    if op == "CFD.ENCLOSURE.SPHERE" and not check(
            bool(_sphere_spec(truth)), f"external {case.name}: the case says how the sphere is sized"):
        return op
    # Only the sphere cases are sized without margins. A box or cylinder case
    # that declares none cannot be run here, and that is a [FAIL] naming the
    # case -- not a KeyError out of `_enclosure_params` that ends the file.
    if op != "CFD.ENCLOSURE.SPHERE" and not check(
            isinstance(truth.get("margins"), dict) and bool(truth["margins"]),
            f"external {case.name}: the case declares its enclosure margins"):
        return op

    b = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"Body_{case.name}"[:40],
            kind="box", length=_q(body["length"]), width=_q(body["width"]), height=_q(body["height"]))
    if not check(b.succeeded, f"external {case.name}: body created"):
        return op
    body_id = b.created[0].identifier
    enc = run(facade, graph, op, around=[body_id], name=f"Enc_{case.name}"[:40],
              **_enclosure_params(truth))
    if not check(enc.succeeded, f"external {case.name}: {op} executed"):
        print(f"{INFO} {enc.message}")
        return op
    enc_id = enc.created[0].identifier
    ep = _shape_volume(doc, enc_id)
    if check(ep is not None, f"external {case.name}: enclosure measured"):
        rel = abs(ep["volume_mm3"] - enc_golden) / enc_golden
        check(rel <= tol, f"external {case.name}: enclosure V {ep['volume_mm3']:.4f} vs closed-form {enc_golden:.4f} (rel {rel:.2e})")

    if fluid_golden is None:
        print(f"{INFO} {case.name}: no fluid golden declared; the enclosure alone is certified")
        return op

    # The subtract lands the fluid geometry even when semantic safety sends
    # the revision to review (a symmetric domain can trip a critical-region
    # review). We certify the *geometry* here; the review outcome is
    # recorded but is not a geometry failure.
    sub = run(facade, graph, "CFD.SUBTRACT_OBSTACLE", enclosure=enc_id, obstacle=body_id, name=f"Fluid_{case.name}"[:40])
    landed = bool(sub.created)
    review_note = "" if sub.succeeded else f" [review: {sub.message[:40]}]"
    if not check(landed, f"external {case.name}: CFD.SUBTRACT_OBSTACLE produced fluid geometry{review_note}"):
        print(f"{INFO} {sub.message}")
        return op
    fp = _shape_volume(doc, sub.created[0].identifier)
    if check(fp is not None, f"external {case.name}: fluid measured"):
        rel = abs(fp["volume_mm3"] - fluid_golden) / fluid_golden
        check(rel <= tol, f"external {case.name}: fluid V {fp['volume_mm3']:.4f} vs closed-form {fluid_golden:.4f} (rel {rel:.2e})")
    return op


def _vessel(recipe):
    """A solid wall with the recipe's cavities cut out of it.

    The fluid is modelled first and the wall derived from it, so the cavity
    volumes are known by construction rather than measured from the extractor.
    """
    import Part  # noqa: PLC0415

    def box(spec):
        return Part.makeBox(float(spec["length"]), float(spec["width"]), float(spec["height"]),
                            FoamApp.Vector(float(spec["x"]), float(spec["y"]), float(spec["z"])))

    shape = box(recipe["outer"])
    for cavity in recipe["cavities"]:
        shape = shape.cut(box(cavity))
    return shape


def _extraction_of(result):
    return next((a.payload for a in result.artifacts if a.kind == "internal_extraction"), None)


def _certify_sealed(doc, graph, facade, case, truth):
    """The certified automatic class: an enclosed cavity is an inner shell."""
    analytic = truth["analytic"]
    expect = truth["expect"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]

    wall = _vessel(truth["recipe"])
    obj = doc.addObject("Part::Feature", f"W_{case.name}"[:40])
    obj.Shape = wall
    doc.recompute()
    # The fixture before the operation: a vessel that was not built as declared
    # cannot be allowed to pass as an extraction that worked.
    wall_golden = analytic["wall_volume_mm3"]
    rel = abs(wall.Volume - wall_golden) / wall_golden
    check(rel <= tol, f"extract {case.name}: wall V {wall.Volume:.4f} vs closed-form "
                      f"{wall_golden:.4f} (rel {rel:.2e})")
    check(len(wall.Shells) == 1 + expect["cavities"],
          f"extract {case.name}: {len(wall.Shells)} shell(s) = outer skin + "
          f"{expect['cavities']} void(s)")

    r = run(facade, graph, "CFD.EXTRACT_INTERNAL", walls=[obj.Name],
            name=f"Fl_{case.name}"[:36], region_name=f"R_{case.name}"[:36])
    if not check(r.succeeded, f"extract {case.name}: CFD.EXTRACT_INTERNAL executed"):
        print(f"{INFO} {r.message}")
        return
    payload = _extraction_of(r)
    if not check(payload is not None, f"extract {case.name}: an extraction report was emitted"):
        return
    check(payload["method"] == expect["method"],
          f"extract {case.name}: method {payload['method']!r} == {expect['method']!r}")
    check(not payload["leaks"], f"extract {case.name}: a sealed vessel reports no leak")
    check(len(r.created) == expect["cavities"],
          f"extract {case.name}: {len(r.created)} cavity object(s), corpus says "
          f"{expect['cavities']}")

    # §11.2 step 7: cavities are enumerated for include/exclude, not summed.
    # Comparing the sorted lists is what makes that a measurement rather than a
    # slogan -- a summed answer fails it, and a summed answer is the plausible
    # wrong one.
    golden = sorted(analytic["cavity_volumes_mm3"], reverse=True)
    observed = []
    for entity in r.created:
        shape = doc.getObject(entity.identifier).Shape
        observed.append(shape.Volume)
        check(shape.isValid() and shape.isClosed() and len(shape.Solids) >= 1,
              f"extract {case.name}: {entity.identifier} is a valid closed solid (§11.2 step 10)")
    observed.sort(reverse=True)
    if check(len(observed) == len(golden), f"extract {case.name}: cavity count matches"):
        for got, want in zip(observed, golden):
            rel = abs(got - want) / want
            check(rel <= tol, f"extract {case.name}: cavity V {got:.4f} vs closed-form "
                              f"{want:.4f} (rel {rel:.2e})")


def _certify_leaking(doc, graph, facade, case, truth):
    """The certified leak class: a joint gap is measured and located."""
    import Part  # noqa: PLC0415

    analytic = truth["analytic"]
    expect = truth["expect"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    recipe = truth["recipe"]
    outer = recipe["outer"]
    joint = recipe["joint"]
    gap = float(joint["gap"])
    split_z = float(joint["split_z"])

    wall = _vessel(recipe)
    width, depth = float(outer["length"]), float(outer["width"])
    height = float(outer["height"])
    lower = wall.common(Part.makeBox(width, depth, split_z))
    upper = wall.common(Part.makeBox(width, depth, height - split_z,
                                     FoamApp.Vector(0, 0, split_z)))
    upper.translate(FoamApp.Vector(0, 0, gap))
    lo = doc.addObject("Part::Feature", f"Lo_{case.name}"[:40])
    lo.Shape = lower
    up = doc.addObject("Part::Feature", f"Up_{case.name}"[:40])
    up.Shape = upper
    doc.recompute()

    # Splitting a wall and sliding one half moves material; it does not create
    # or destroy any. If it did, the leak the extractor finds would be a leak in
    # a vessel nobody meant to build.
    wall_golden = analytic["wall_volume_mm3"]
    total = lower.Volume + upper.Volume
    rel = abs(total - wall_golden) / wall_golden
    check(rel <= tol, f"extract {case.name}: the two halves total {total:.4f} vs the "
                      f"whole wall {wall_golden:.4f} (rel {rel:.2e})")

    r = run(facade, graph, "CFD.EXTRACT_INTERNAL", walls=[lo.Name, up.Name],
            name=f"Fl_{case.name}"[:36], region_name=f"R_{case.name}"[:36])

    # The refusal IS the certified behaviour: an assembly that is not closed has
    # no inside, and a plausible solid returned here meshes, solves and reports
    # with nothing downstream able to tell.
    check(not r.succeeded and not r.created,
          f"extract {case.name}: a leaking assembly is refused a fluid volume")
    payload = _extraction_of(r)
    if not check(payload is not None, f"extract {case.name}: the leak is reported, not just refused"):
        return
    check(payload["method"] == expect["method"],
          f"extract {case.name}: method {payload['method']!r} == {expect['method']!r}")
    check(not payload["cavities"], f"extract {case.name}: no cavity is offered alongside the leak")
    if not check(len(payload["leaks"]) == expect["leaks"],
                 f"extract {case.name}: {len(payload['leaks'])} leak(s), corpus says "
                 f"{expect['leaks']}"):
        return
    leak = payload["leaks"][0]
    check(abs(leak["gap_mm"] - analytic["gap_mm"]) <= 1e-6,
          f"extract {case.name}: gap measured {leak['gap_mm']:.6f} mm, constructed "
          f"{analytic['gap_mm']} mm")
    # Located by its plane, not by a point: two halves parted across their whole
    # mating face have no unique closest point (ADR-RG4-001).
    plane_error = abs(leak["location"][2] - analytic["leak_plane_z_mm"])
    check(plane_error <= 1e-6,
          f"extract {case.name}: located on the joint plane z={leak['location'][2]:.4f}, "
          f"constructed z={analytic['leak_plane_z_mm']} (off by {plane_error:.2e} mm)")
    check(list(leak["between"]) == list(analytic["between"]),
          f"extract {case.name}: located between solids {leak['between']}")


def _certify_open_duct(doc, graph, facade, case, truth):
    """Guided only (§21.5): an uncapped bore is refused, and says so."""
    import Part  # noqa: PLC0415

    analytic = truth["analytic"]
    expect = truth["expect"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    duct = truth["recipe"]["duct"]
    outer_r, inner_r = float(duct["outer_radius"]), float(duct["inner_radius"])
    height = float(duct["height"])

    tube = Part.makeCylinder(outer_r, height).cut(Part.makeCylinder(inner_r, height))
    obj = doc.addObject("Part::Feature", f"D_{case.name}"[:40])
    obj.Shape = tube
    doc.recompute()
    wall_golden = analytic["wall_volume_mm3"]
    rel = abs(tube.Volume - wall_golden) / wall_golden
    check(rel <= tol, f"extract {case.name}: duct wall V {tube.Volume:.4f} vs "
                      f"pi*(R^2-r^2)*h {wall_golden:.4f} (rel {rel:.2e})")

    r = run(facade, graph, "CFD.EXTRACT_INTERNAL", walls=[obj.Name],
            name=f"Fl_{case.name}"[:36], region_name=f"R_{case.name}"[:36])
    check(not r.succeeded and not r.created,
          f"extract {case.name}: an uncapped duct yields no cavity")
    payload = _extraction_of(r)
    if not check(payload is not None, f"extract {case.name}: and it says so rather than guessing"):
        return
    check(payload["method"] == expect["method"],
          f"extract {case.name}: method {payload['method']!r} == {expect['method']!r}")
    check(not payload["cavities"] and not payload["leaks"],
          f"extract {case.name}: nothing invented -- no cavity, no leak")
    # The bore has a volume (pi*r^2*h); the point is that it must not be
    # returned. An extractor that answered here would be guessing a fluid
    # domain, which is the failure RG4 exists to bound.
    check("caps=" in r.message,
          f"extract {case.name}: the refusal names the guided workflow's remedy")
    check(analytic["bore_volume_mm3"] > 0.0,
          f"extract {case.name}: the bore it declined to return is "
          f"{analytic['bore_volume_mm3']:.4f} mm^3, not an empty one")


_EXTRACT_SCENARIOS = {
    "sealed": _certify_sealed,
    "leaking_joint": _certify_leaking,
    "open_duct": _certify_open_duct,
}


def certify_extract():
    """CFD.EXTRACT_INTERNAL against corpus/cfd/internal/facade.

    Only the classes ADR-RG4-001 certifies are claimed here: enclosed cavities
    (including disconnected ones) and joint gaps between solids. Uncapped ducts
    appear as what the ADR says they are -- guided only -- and the case that
    covers them certifies the refusal. The 12 STEP cases one directory up are
    the extraction *engine's* evidence and are run by Test/rg4_extraction_check.
    """
    corpus = find_corpus("cfd", "internal", "facade")
    print("\n[extract] corpus/cfd/internal/facade")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/cfd/internal/facade present with {len(cases)} case(s)")
    seen = set()
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        if not check(truth["operation"] == "CFD.EXTRACT_INTERNAL",
                     f"extract {case.name}: names CFD.EXTRACT_INTERNAL"):
            continue
        scenario = truth["scenario"]
        certify = _EXTRACT_SCENARIOS.get(scenario)
        if not check(certify is not None,
                     f"extract {case.name}: scenario {scenario!r} has a certification here"):
            continue
        seen.add(scenario)
        # Fresh facade per case: a refused extraction leaves the head where it
        # was and a committed one moves it, and neither case should depend on
        # its neighbour's outcome.
        doc, graph, facade = _facade()
        try:
            certify(doc, graph, facade, case, truth)
        finally:
            FoamApp.closeDocument(doc.Name)
    for scenario in sorted(_EXTRACT_SCENARIOS):
        check(scenario in seen, f"corpus/cfd/internal/facade covers the {scenario} class")


def certify_zones(facade, graph, doc):
    import Part  # noqa: PLC0415
    for sub in ("rotating", "porous"):
        corpus = find_corpus("cfd", sub)
        print(f"\n[zones/{sub}] corpus/cfd/{sub}")
        if corpus is None:
            print(f"{INFO} not found; skipping")
            continue
        cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
        check(len(cases) >= 1, f"corpus/cfd/{sub} present with {len(cases)} case(s)")
        for case in cases:
            truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
            op = truth["operation"]
            fluid = truth["fluid"]
            zone = truth["zone"]
            inside_g = truth["analytic"]["inside_volume_mm3"]
            outside_g = truth["analytic"]["outside_volume_mm3"]
            tol = truth["tolerance_basis"]["derived_tol_rel"]
            # Build the fluid cylinder as a raw feature (the domain the zone splits).
            f = doc.addObject("Part::Feature", f"Fluid_{case.name}"[:40])
            f.Shape = Part.makeCylinder(float(fluid["radius"]), float(fluid["height"]))
            doc.recompute()
            r = run(facade, graph, op, fluid=f.Name, zone="cylinder",
                    radius=_q(zone["radius"]), height=_q(zone["height"]),
                    base=(_q(0), _q(0), _q(zone["base_z"])), axis=(0, 0, 1),
                    name=f"Z_{case.name}"[:40], region_name=f"R_{case.name}"[:40])
            split = next((a.payload for a in r.artifacts if a.kind == "zone_split"), None)
            if not check(split is not None, f"{sub} {case.name}: {op} recorded a zone split"):
                print(f"{INFO} {r.message}")
                continue
            inside = split["inside"]["volume_mm3"]
            outside = split["outside"]["volume_mm3"]
            ri = abs(inside - inside_g) / inside_g
            ro = abs(outside - outside_g) / outside_g
            check(ri <= tol, f"{sub} {case.name}: inside V {inside:.4f} vs closed-form {inside_g:.4f} (rel {ri:.2e})")
            check(ro <= tol, f"{sub} {case.name}: outside V {outside:.4f} vs closed-form {outside_g:.4f} (rel {ro:.2e})")
            check(split["inside"]["role"] == truth["role"], f"{sub} {case.name}: inside role == {truth['role']}")


#: The meshing intent every overset case is run with. Passed on purpose: §17.5
#: gives FoamCAD "publishes intent only" for these, so the region's geometry
#: must be bit-for-bit the same whether they are given or not. The volumes are
#: certified against goldens derived without them, which is what makes that a
#: measurement rather than a claim.
_OVERSET_INTENT = {"refinement_level": 2, "target_size_mm": 4.0}


def _overset_box(doc, prefix, case_name, spec):
    import Part  # noqa: PLC0415

    obj = doc.addObject("Part::Feature", f"{prefix}_{case_name}"[:40])
    obj.Shape = Part.makeBox(
        float(spec["length"]), float(spec["width"]), float(spec["height"]),
        FoamApp.Vector(*(float(v) for v in spec["position"])),
    )
    return obj


def certify_overset(facade, graph, doc):
    """CFD.OVERSET_REGION against corpus/cfd/overset.

    An overset region overlaps the background by construction -- that overlap is
    the operation's purpose, and certifying it is certifying that the two solids
    genuinely share volume rather than that one was cut out of the other. So
    every case checks three volumes against closed forms (region, overlap, the
    part left outside) and, separately, that the background came out of the
    operation the volume it went in as (§3.8, compared as material).

    The disjoint case certifies the refusal. A component grid that misses the
    background has no donor cells; returning a region there would be a hole in
    the interpolation that nothing downstream can see.
    """
    corpus = find_corpus("cfd", "overset")
    print("\n[overset] corpus/cfd/overset")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/cfd/overset present with {len(cases)} case(s)")

    seen = set()
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        if not check(truth["operation"] == "CFD.OVERSET_REGION",
                     f"overset {case.name}: names CFD.OVERSET_REGION"):
            continue
        seen.add(truth["scenario"])
        _certify_overset_case(facade, graph, doc, case, truth)

    for scenario in ("contained", "protruding", "disjoint"):
        check(scenario in seen, f"corpus/cfd/overset covers the {scenario} class")

    _certify_overset_ownership(facade, graph, doc)


def _certify_overset_case(facade, graph, doc, case, truth):
    analytic = truth["analytic"]
    expect = truth["expect"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]

    background = _overset_box(doc, "Bg", case.name, truth["background"])
    body = _overset_box(doc, "Bd", case.name, truth["body"])
    doc.recompute()

    # The fixture before the operation: a background that was not built as
    # declared cannot be allowed to pass as an overlap that was measured right.
    bg_golden = analytic["background_volume_mm3"]
    bg_before = abs(background.Shape.Volume)
    rel = abs(bg_before - bg_golden) / bg_golden
    check(rel <= tol, f"overset {case.name}: background V {bg_before:.4f} vs closed-form "
                      f"{bg_golden:.4f} (rel {rel:.2e})")

    region_name = f"Ov_{case.name}"[:40]
    r = run(facade, graph, "CFD.OVERSET_REGION", around=[body.Name],
            background=background.Name,
            margins={k: _q(v) for k, v in truth["margins"].items()},
            flow_axis=truth["flow_axis"], up_axis=truth["up_axis"],
            name=region_name, region_name=f"R_{case.name}"[:40],
            refinement_level=_OVERSET_INTENT["refinement_level"],
            target_size=_q(_OVERSET_INTENT["target_size_mm"]))

    # §3.8 in both directions: the background must survive an operation that
    # refuses just as unchanged as one that commits. Material, not signed volume.
    bg_after = abs(background.Shape.Volume)
    drift = abs(bg_after - bg_before)
    check(drift <= tol * bg_before,
          f"overset {case.name}: the background is unchanged by the operation "
          f"({bg_before:.4f} -> {bg_after:.4f} mm^3, moved {drift:.3e})")

    if expect["refused"]:
        check(_refused(r) and not r.created,
              f"overset {case.name}: a region that misses the background is refused "
              f"({r.status.value})")
        check(doc.getObject(region_name) is None,
              f"overset {case.name}: no region object survives the refusal")
        check("donor" in r.message,
              f"overset {case.name}: the refusal says why -- no donor cells")
        check(_artifact(r, "overset_region") is None,
              f"overset {case.name}: no overset report is offered for a region that "
              f"does not exist")
        return

    payload = _artifact(r, "overset_region")
    if not check(payload is not None, f"overset {case.name}: an overset report was emitted"):
        print(f"{INFO} {r.message}")
        return

    exact = payload["exact"]
    for label, observed, golden in (
        ("region", exact["region_volume_mm3"], analytic["region_volume_mm3"]),
        ("overlap", exact["overlap_volume_mm3"], analytic["overlap_volume_mm3"]),
    ):
        rel = abs(observed - golden) / golden
        check(rel <= tol, f"overset {case.name}: {label} V {observed:.4f} vs closed-form "
                          f"{golden:.4f} (rel {rel:.2e})")

    # The volume left outside is the finding, so it is certified in its own
    # right rather than inferred from the other two. Both solids are
    # axis-aligned boxes, so their difference is exact -- an absolute
    # comparison is honest here and a relative one would divide by zero on a
    # contained case.
    outside_golden = analytic["outside_volume_mm3"]
    check(abs(exact["outside_volume_mm3"] - outside_golden) <= 1e-6,
          f"overset {case.name}: outside V {exact['outside_volume_mm3']:.4f} vs "
          f"closed-form {outside_golden:.4f}")
    check(exact["contained"] == expect["contained"],
          f"overset {case.name}: contained == {expect['contained']!r} "
          f"(got {exact['contained']!r})")
    check(payload["contained"] == exact["contained"],
          f"overset {case.name}: the bounding-box verdict and the kernel's agree on a "
          f"box background")

    # The overlap is the point of the operation, not a defect: assert it is
    # positive out loud, so a future change that made this a boolean cut would
    # fail here rather than quietly certify a different operation.
    check(exact["overlap_volume_mm3"] > 0.0,
          f"overset {case.name}: the region genuinely overlaps the background "
          f"({exact['overlap_volume_mm3']:.4f} mm^3)")

    check(payload["role"] == expect["role"],
          f"overset {case.name}: role == {expect['role']}")
    check(bool(payload["region"]),
          f"overset {case.name}: the region carries a stable semantic ID (§17.5)")
    check(payload["background"] == background.Name and payload["background_unchanged"],
          f"overset {case.name}: the report names the background it overlapped")

    # §17.5: FoamCAD publishes these, the mesher owns them. Carried verbatim and
    # marked as intent -- and the volumes above were certified against goldens
    # derived without them, so nothing here moved geometry.
    intent = payload["mesh_intent"]
    check(intent["owner"] == "mesher",
          f"overset {case.name}: meshing parameters are published as the mesher's, "
          f"not owned")
    check(intent.get("refinement_level") == _OVERSET_INTENT["refinement_level"]
          and intent.get("target_size_mm") == _OVERSET_INTENT["target_size_mm"],
          f"overset {case.name}: the meshing intent is carried verbatim "
          f"({intent.get('refinement_level')}, {intent.get('target_size_mm')})")

    check(any("review" in w for w in r.warnings),
          f"overset {case.name}: the operation says it is review_required")
    if not expect["contained"]:
        check(any("no background behind them" in w for w in r.warnings),
              f"overset {case.name}: the unfilled part of the region is reported")


def _certify_overset_ownership(facade, graph, doc):
    """§17.5's line, enforced rather than documented.

    A solver-side parameter accepted and ignored is the worst of the three
    outcomes: worse than owning it, and worse than refusing it, because the
    analyst has evidence they set it and no evidence it did nothing.
    """
    import Part  # noqa: PLC0415

    bg = doc.addObject("Part::Feature", "Bg_ownership")
    bg.Shape = Part.makeBox(400.0, 300.0, 200.0)
    bd = doc.addObject("Part::Feature", "Bd_ownership")
    bd.Shape = Part.makeBox(40.0, 30.0, 20.0, FoamApp.Vector(100.0, 100.0, 60.0))
    doc.recompute()

    margins = {k: _q(v) for k, v in
               {"upstream": 20, "downstream": 40, "side": 15, "top": 10, "bottom": 12}.items()}
    for param, owner in (("interpolation_scheme", "solver"), ("fringe_layers", "mesher")):
        r = run(facade, graph, "CFD.OVERSET_REGION", around=[bd.Name], background=bg.Name,
                margins=margins, name=f"Own_{param}"[:40], **{param: 2})
        check(_refused(r) and not r.created,
              f"overset ownership: {param} is refused, not accepted and ignored "
              f"({r.status.value})")
        check(owner in r.message and "17.5" in r.message,
              f"overset ownership: the refusal names {owner} and §17.5")


def certify_refine(facade, graph, doc):
    corpus = find_corpus("cfd", "refine")
    print("\n[refine] corpus/cfd/refine")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/cfd/refine present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        body = truth["body"]
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        b = run(facade, graph, "CAD.PRIMITIVE.CREATE", name=f"RB_{case.name}"[:40],
                kind="box", length=_q(body["length"]), width=_q(body["width"]), height=_q(body["height"]))
        if not check(b.succeeded, f"refine {case.name}: body created"):
            continue
        margins = {k: _q(v) for k, v in truth["margins"].items()}
        r = run(facade, graph, "CFD.REFINEMENT_VOLUME", around=[b.created[0].identifier],
                margins=margins, name=f"Ref_{case.name}"[:40])
        if not check(r.succeeded, f"refine {case.name}: CFD.REFINEMENT_VOLUME executed"):
            print(f"{INFO} {r.message}")
            continue
        p = _shape_volume(doc, r.created[0].identifier)
        if check(p is not None, f"refine {case.name}: measured"):
            rel = abs(p["volume_mm3"] - golden) / golden
            check(rel <= tol, f"refine {case.name}: V {p['volume_mm3']:.4f} vs closed-form {golden:.4f} (rel {rel:.2e})")


def certify_cht(facade, graph, doc):
    import Part  # noqa: PLC0415
    corpus = find_corpus("cfd", "cht")
    print("\n[cht] corpus/cfd/cht")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/cfd/cht present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        c = truth["coolant"]
        s = truth["solid"]
        px, py, pz = truth["position"]
        coolant = doc.addObject("Part::Feature", f"Cool_{case.name}"[:30])
        coolant.Shape = Part.makeBox(float(c["length"]), float(c["width"]), float(c["height"]))
        solid = doc.addObject("Part::Feature", f"Sol_{case.name}"[:30])
        solid.Shape = Part.makeBox(float(s["length"]), float(s["width"]), float(s["height"]),
                                   FoamApp.Vector(float(px), float(py), float(pz)))
        doc.recompute()
        r = run(facade, graph, "CFD.CHT_SPLIT", fluid=coolant.Name, solid=solid.Name, tolerance=Quantity(0.001, "mm"))
        # A successful pairing records a cht_contact (it may still route to
        # review as a critical region); a non-contact is refused with none.
        contact = next((a.payload for a in r.artifacts if a.kind == "cht_contact"), None)
        observed = {"paired": bool(contact and contact.get("fluid_faces"))}
        if "has_contact" in truth["expect"]:
            observed["has_contact"] = bool(contact and contact.get("fluid_faces"))
        for key, want in truth["expect"].items():
            check(observed.get(key) == want, f"cht {case.name}: {key} == {want!r} (got {observed.get(key)!r})")


def certify_thin(facade, graph, doc):
    import Part  # noqa: PLC0415
    from foamcad.facade import LifecycleState  # noqa: PLC0415
    corpus = find_corpus("cfd", "thin")
    print("\n[thin] corpus/cfd/thin")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/cfd/thin present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        obj = doc.addObject("Part::Feature", f"Baf_{case.name}"[:30])
        if truth["scenario"] == "surface":
            obj.Shape = Part.makePlane(40.0, 30.0)
        else:  # solid
            obj.Shape = Part.makeBox(20.0, 20.0, 20.0)
        doc.recompute()
        r = run(facade, graph, "CFD.BAFFLE_DEFINE", object=obj.Name, name=f"B_{case.name}"[:30])
        # A defined baffle records a "baffle" artifact (it may route to review as
        # a critical region); a solid is refused and records none.
        baffle = next((a.payload for a in r.artifacts if a.kind == "baffle"), None)
        defined = baffle is not None
        check(defined == truth["expect"]["defined"],
              f"thin {case.name}: defined == {truth['expect']['defined']!r} (got {defined!r})")


def _fresh(fn):
    """Run a family section against a facade of its own.

    Enclosure and zone splits land revisions in review, so sharing one document
    across families would leave a stale head for the next one.
    """
    doc, graph, facade = _facade()
    try:
        fn(facade, graph, doc)
    finally:
        FoamApp.closeDocument(doc.Name)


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
    print("FoamCAD CFD corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    _section("[1] Certify CFD.ENCLOSURE.BOX / .CYLINDER / .SPHERE + SUBTRACT_OBSTACLE against corpus/cfd/external",
             _fresh, certify_external)
    # Owns its facades per case (a refused extraction must not carry a stale
    # head into the next), so it takes none.
    _section("[1b] Certify CFD.EXTRACT_INTERNAL against corpus/cfd/internal/facade",
             certify_extract)
    _section("[2] Certify CFD.ROTATING_REGION / POROUS_REGION against corpus/cfd/{rotating,porous}",
             _fresh, certify_zones)
    _section("[3] Certify CFD.REFINEMENT_VOLUME against corpus/cfd/refine",
             _fresh, certify_refine)
    _section("[4] Certify CFD.CHT_SPLIT against corpus/cfd/cht",
             _fresh, certify_cht)
    _section("[5] Certify CFD.BAFFLE_DEFINE against corpus/cfd/thin",
             _fresh, certify_thin)
    _section("[6] Certify CFD.OVERSET_REGION against corpus/cfd/overset",
             _fresh, certify_overset)

    print("\n" + "=" * 72)
    if _failures:
        print(f"CFD CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("CFD CORPUS CHECK: ALL CHECKS PASSED")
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
