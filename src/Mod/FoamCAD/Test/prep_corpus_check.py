# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify prep operations against corpus/prep/{defeature,heal}.

  corpus/prep/defeature -> PREP.DEFEATURE.HOLE  (fills a hole; volume restored)
                           PREP.DEFEATURE.RULE  (a threshold picks which holes go)
                           PREP.REMOVE_SMALL    (sliver faces go; material does not)
  corpus/prep/heal      -> PREP.HEAL / PREP.SEW  (repairs a dirty import to a solid)

Several operations share a corpus directory, so each case names its own in the
`operation` key of `expected/truth.json` and is dispatched on it. A case naming
an operation this check does not exercise is a [FAIL], not a silent skip:
"nothing ran" and "everything passed" must not look alike.

The defeature goldens are closed-form (the plain box volume; the box minus the
holes a rule keeps; the fused block a simplification must leave alone). The heal
inputs are the FoamCAD-authored dirty cases in corpus/prep/diagnose; the
expectation (a valid solid) is behavioural. None is read from the operation.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/prep_corpus_check.py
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
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    ExecutionMode,
    Facade,
    Quantity,
    Source,
)
from foamcad.prep import register_all as register_prep  # noqa: E402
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


def _facade_ex():
    """A fresh document, Facade, revision graph, and a `run` bound to them.

    `certify_govern` needs the Facade itself (to register a named region) and
    the graph (to address the region's membership at the current head), so the
    full tuple is available beside the two-value shorthand every other family
    uses.
    """
    doc = FoamApp.newDocument(f"prep_{_counter[0]}")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_prep(facade)

    def run(cid, **params):
        _counter[0] += 1
        mode = params.pop("_mode", ExecutionMode.EXECUTE)
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, mode=mode,
                                      idempotency_key=f"prep-{_counter[0]}", params=params))
    return doc, run, facade, graph


def _facade():
    doc, run, _facade_obj, _graph = _facade_ex()
    return doc, run


def _q(v):
    return Quantity(v, "mm")


def _shape(doc, ident):
    obj = doc.getObject(ident)
    return obj.Shape if (obj and hasattr(obj, "Shape")) else None


def _cylindrical_radii(shape):
    """Every cylindrical face's radius, by geometric predicate.

    Face indices are never guessed: which face is a hole wall is a property of
    its surface, and an index that happens to be right today is a fixture that
    breaks silently when the kernel renumbers.
    """
    return sorted({round(face.Surface.Radius, 6) for face in shape.Faces
                   if type(face.Surface).__name__ == "Cylinder"})


def _record_of(result):
    return next((a.payload for a in result.artifacts if a.kind == "operation_record"), None)


def _defeature_hole_case(doc, run, case, truth):
    base = truth["base"]
    golden = truth["analytic"]["defeatured_volume_mm3"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    b = run("CAD.PRIMITIVE.CREATE", kind="box", name="Box",
            length=_q(base["length"]), width=_q(base["width"]), height=_q(base["height"]))
    h = run("CAD.HOLE", base=b.created[0].identifier, diameter=_q(truth["drill_diameter"]),
            through=True, axis="Z",
            position=(_q(base["length"] / 2.0), _q(base["width"] / 2.0), _q(0)), name="Holed")
    if not check(h.succeeded, f"defeature {case.name}: hole drilled"):
        return
    d = run("PREP.DEFEATURE.HOLE", target=h.created[0].identifier, name="Defeatured")
    if not check(d.succeeded, f"defeature {case.name}: PREP.DEFEATURE.HOLE executed"):
        print(f"{INFO} {d.message}")
        return
    shape = _shape(doc, d.created[0].identifier)
    if check(shape is not None, f"defeature {case.name}: measured"):
        rel = abs(shape.Volume - golden) / golden
        check(rel <= tol, f"defeature {case.name}: V {shape.Volume:.4f} vs restored box {golden:.4f} (rel {rel:.2e})")
        # A bare Solid reports .Solids == [] (not [self]); use ShapeType.
        is_solid = shape.ShapeType == "Solid" or len(shape.Solids) >= 1
        check(is_solid and shape.isValid(), f"defeature {case.name}: a valid solid")


def _defeature_fillet_case(doc, run, case, truth):
    """PREP.DEFEATURE.FILLET (10.1): a round goes and the sharp edge returns.

    The golden is the plain box, and the filleted input is checked first --
    against its own closed form -- so a case that failed to build the round
    cannot "pass" the defeature by starting where it was meant to finish.
    """
    base = truth["base"]
    analytic = truth["analytic"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    radius = float(truth["fillet_radius"])
    n_edges = int(truth["filleted_vertical_edges"])

    b = run("CAD.PRIMITIVE.CREATE", kind="box", name="FBox",
            length=_q(base["length"]), width=_q(base["width"]), height=_q(base["height"]))
    if not check(b.succeeded, f"fillet {case.name}: base box created"):
        return
    box_id = b.created[0].identifier
    shape = _shape(doc, box_id)
    if not check(shape is not None, f"fillet {case.name}: base box measured"):
        return

    # The edges to round are named by predicate -- straight, parallel to Z --
    # and the first `n` of them in index order, so the case's own count is what
    # decides how many are rounded rather than a hand-picked index list.
    vertical = []
    for index, edge in enumerate(shape.Edges, start=1):
        if len(edge.Vertexes) != 2:
            continue
        direction = edge.Vertexes[1].Point - edge.Vertexes[0].Point
        if direction.Length < 1e-9:
            continue
        direction.normalize()
        if abs(abs(direction.z) - 1.0) < 1e-9:
            vertical.append(index)
    if not check(len(vertical) >= n_edges,
                 f"fillet {case.name}: {len(vertical)} vertical edge(s) available, "
                 f"case rounds {n_edges}"):
        return

    f = run("CAD.FILLET", base=box_id, radius=_q(radius),
            edges=vertical[:n_edges], name="Filleted")
    if not check(f.succeeded, f"fillet {case.name}: round created"):
        print(f"{INFO} {f.message}")
        return
    filleted = _shape(doc, f.created[0].identifier)
    if not check(filleted is not None, f"fillet {case.name}: filleted block measured"):
        return
    want_filleted = analytic["filleted_volume_mm3"]
    rel_in = abs(filleted.Volume - want_filleted) / want_filleted
    check(rel_in <= tol,
          f"fillet {case.name}: filleted V {filleted.Volume:.4f} vs closed-form "
          f"l*w*h - n*(1-pi/4)*r^2*h {want_filleted:.4f} (rel {rel_in:.2e})")

    d = run("PREP.DEFEATURE.FILLET", target=f.created[0].identifier,
            max_radius=_q(radius + 1e-6), name="FilletRemoved")
    if not check(d.succeeded, f"fillet {case.name}: PREP.DEFEATURE.FILLET executed"):
        print(f"{INFO} {d.message}")
        return
    out = _shape(doc, d.created[0].identifier)
    if not check(out is not None, f"fillet {case.name}: defeatured block measured"):
        return
    golden = analytic["defeatured_volume_mm3"]
    rel = abs(out.Volume - golden) / golden
    check(rel <= tol, f"fillet {case.name}: V {out.Volume:.4f} vs restored box "
                      f"{golden:.4f} (rel {rel:.2e})")
    is_solid = out.ShapeType == "Solid" or len(out.Solids) >= 1
    check(is_solid and out.isValid() and len(out.Solids or [out]) == truth["expect"]["solids"],
          f"fillet {case.name}: a valid solid")


def _defeature_rule_case(doc, run, case, truth):
    """PREP.DEFEATURE.RULE (10.2, 10.3): a diameter threshold selects holes.

    The golden is the box minus the holes the rule *keeps*, which is the one
    formula that is wrong for both interesting failures: a rule that matched
    nothing lands on the drilled volume, and one that matched everything lands
    on the plain box.
    """
    base = truth["base"]
    expect = truth["expect"]
    analytic = truth["analytic"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    threshold = truth["rule"]["max_hole_diameter"]
    holes = truth["holes"]
    # Which holes survive is a property of the case's own declared holes and
    # threshold, so it is derived rather than restated -- and a case that also
    # states it is checked against the derivation below.
    kept = [h["diameter"] for h in holes if h["diameter"] > threshold]
    matched_golden = expect["matched"]
    check(matched_golden == len(holes) - len(kept),
          f"rule {case.name}: the corpus's matched count {matched_golden} agrees with "
          f"its own holes and threshold ({len(holes) - len(kept)})")
    declared_kept = expect["kept_diameters"]
    check(sorted(declared_kept) == sorted(kept),
          f"rule {case.name}: declared survivors {sorted(declared_kept)} agree with "
          f"the threshold ({sorted(kept)})")
    succeeds = expect["succeeds"]

    b = run("CAD.PRIMITIVE.CREATE", kind="box", name="RBox",
            length=_q(base["length"]), width=_q(base["width"]), height=_q(base["height"]))
    if not check(b.succeeded, f"rule {case.name}: base box created"):
        return
    target = b.created[0].identifier
    for index, hole in enumerate(holes, start=1):
        h = run("CAD.HOLE", base=target, diameter=_q(hole["diameter"]), through=True,
                axis="Z", position=(_q(hole["x"]), _q(hole["y"]), _q(0)), name=f"Drill{index}")
        if not check(h.succeeded, f"rule {case.name}: {hole['diameter']} mm hole drilled"):
            print(f"{INFO} {h.message}")
            return
        target = h.created[0].identifier

    # The fixture is checked before the operation is: a case that failed to
    # drill what it declared would otherwise "pass" the rule by arithmetic
    # coincidence.
    drilled = _shape(doc, target)
    if not check(drilled is not None, f"rule {case.name}: drilled block measured"):
        return
    drilled_golden = analytic["drilled_volume_mm3"]
    rel = abs(drilled.Volume - drilled_golden) / drilled_golden
    check(rel <= tol, f"rule {case.name}: drilled V {drilled.Volume:.4f} vs closed-form "
                      f"{drilled_golden:.4f} (rel {rel:.2e})")

    r = run("PREP.DEFEATURE.RULE", target=target,
            max_hole_diameter=_q(threshold), name="RuleDefeatured")

    # 10.3: the plan is reported per rule, whether or not anything matched.
    plan = next((a.payload for a in r.artifacts if a.kind == "defeature_plan"), None)
    if check(plan is not None, f"rule {case.name}: a defeature plan was previewed (10.3)"):
        matched = sum(rule["matched"] for rule in plan["rules"])
        check(matched == matched_golden,
              f"rule {case.name}: {matched} feature(s) matched the threshold, "
              f"corpus says {matched_golden}")

    if not succeeds:
        # Nothing matched: 10.3 wants the batch refused with an explanation, and
        # the geometry left alone.
        check(not r.succeeded and not r.created,
              f"rule {case.name}: nothing matched, so nothing was changed")
        check("no features matched" in r.message,
              f"rule {case.name}: the refusal says why ({r.message[:60]!r})")
        return

    if not check(r.succeeded, f"rule {case.name}: PREP.DEFEATURE.RULE executed"):
        print(f"{INFO} {r.message}")
        return
    shape = _shape(doc, r.created[0].identifier)
    if not check(shape is not None, f"rule {case.name}: measured"):
        return
    golden = analytic["defeatured_volume_mm3"]
    rel = abs(shape.Volume - golden) / golden
    check(rel <= tol, f"rule {case.name}: V {shape.Volume:.4f} vs box minus the kept "
                      f"holes {golden:.4f} (rel {rel:.2e})")
    check(shape.isValid() and (shape.ShapeType == "Solid" or len(shape.Solids) >= 1),
          f"rule {case.name}: a valid solid")

    # Volume alone cannot tell "filled the small hole" from "shrank the block":
    # the holes that were meant to survive must still be there, selected by
    # radius rather than by index.
    radii = _cylindrical_radii(shape)
    for diameter in kept:
        check(round(diameter / 2.0, 6) in radii,
              f"rule {case.name}: the {diameter} mm hole survived (radii {radii})")


def _remove_small_fixture(truth):
    """The block whose sliver faces PREP.REMOVE_SMALL is asked to drop.

    Two recipes, named by the case's own `fixture.kind`, and both make the same
    point: the slivers are coplanar with the walls they sit on, so a correct
    simplification merges them away and moves no material.

      * `slab` -- a wafer-thin slab fused flush on top; the slivers are its four
        sides (l*t and w*t). Golden l*w*(h+t).
      * `seam` -- the block split into two along x and fused back; the slivers
        are the thin part's four sides. Golden l*w*h, because the pieces tile
        the original block exactly.

    Returns (shape, golden_volume).
    """
    import Part  # noqa: PLC0415

    base = truth["base"]
    fixture = truth["fixture"]
    length, width, height = float(base["length"]), float(base["width"]), float(base["height"])
    if fixture["kind"] == "slab":
        thickness = float(fixture["thickness"])
        shape = Part.makeBox(length, width, height).fuse(
            Part.makeBox(length, width, thickness, FoamApp.Vector(0, 0, height)))
        return shape, length * width * (height + thickness)
    if fixture["kind"] == "seam":
        seam = float(fixture["seam_x"])
        shape = Part.makeBox(seam, width, height).fuse(
            Part.makeBox(length - seam, width, height, FoamApp.Vector(seam, 0, 0)))
        return shape, length * width * height
    raise ValueError(f"unknown remove_small fixture kind {fixture['kind']!r}")


def _remove_small_case(doc, run, case, truth):
    """PREP.REMOVE_SMALL (10.1, 10.2): sliver faces go, material stays.

    Simplification here is *structural*: the slivers merge into the faces they
    are coplanar with, so the volume is exactly the closed form of the fused
    block. A volume that moved would mean a wall moved, which 3.8 forbids doing
    silently -- so the golden is deliberately the unchanged one.
    """
    expect = truth["expect"]
    min_area = float(truth["min_area_mm2"])
    tol = truth["tolerance_basis"]["derived_tol_rel"]

    shape_in, volume_golden = _remove_small_fixture(truth)
    obj = doc.addObject("Part::Feature", f"Slb_{case.name}"[:30])
    obj.Shape = shape_in
    doc.recompute()

    before = obj.Shape
    if expect.get("faces_before") is not None:
        check(len(before.Faces) == expect["faces_before"],
              f"remove_small {case.name}: fixture has {len(before.Faces)} faces, "
              f"corpus says {expect['faces_before']}")
    smallest = min(face.Area for face in before.Faces)
    declared = min(truth["analytic"]["sliver_areas_mm2"])
    check(abs(smallest - declared) <= 1e-9 * max(declared, 1.0),
          f"remove_small {case.name}: the smallest face is {smallest:.6f} mm^2, "
          f"the constructed sliver {declared:.6f} mm^2")

    # min_area is dimensionless by the handler's contract (to_scalar), so it
    # travels as Quantity(value, "") -- a bare float is refused at the boundary
    # by Contract A.3, and "mm^2" is refused by to_scalar.
    r = run("PREP.REMOVE_SMALL", target=obj.Name, min_area=Quantity(min_area, ""),
            name=f"Sm_{case.name}"[:30])

    # A case that declares no outcome is asserting the ordinary one: the
    # slivers it constructed are below its own threshold, so the operation runs.
    succeeds = expect.get("succeeds", declared < min_area)
    if not succeeds:
        check(not r.succeeded and not r.created,
              f"remove_small {case.name}: nothing is below {min_area} mm^2, so nothing ran")
        check("no faces smaller than" in r.message,
              f"remove_small {case.name}: the refusal names the threshold ({r.message[:60]!r})")
        return

    if not check(r.succeeded, f"remove_small {case.name}: PREP.REMOVE_SMALL executed"):
        print(f"{INFO} {r.message}")
        return
    shape = _shape(doc, r.created[0].identifier)
    if not check(shape is not None, f"remove_small {case.name}: measured"):
        return

    # The case states the golden; the fixture derives the same number
    # independently. They must agree, or the case is not the block it describes.
    golden = truth["analytic"]["volume_mm3"]
    if check(golden is not None, f"remove_small {case.name}: the case states its volume"):
        check(abs(golden - volume_golden) <= tol * volume_golden,
              f"remove_small {case.name}: the declared volume {golden:.4f} is the "
              f"fixture's closed form {volume_golden:.4f}")
        rel = abs(shape.Volume - golden) / golden
        check(rel <= tol, f"remove_small {case.name}: V {shape.Volume:.4f} vs the fused block "
                          f"{golden:.4f} (rel {rel:.2e}) -- simplification moved no material")
    if expect.get("faces_after") is not None:
        check(len(shape.Faces) == expect["faces_after"],
              f"remove_small {case.name}: {len(shape.Faces)} faces left, corpus says "
              f"{expect['faces_after']}")
    remaining = min(face.Area for face in shape.Faces)
    check(remaining >= min_area,
          f"remove_small {case.name}: no face below {min_area} mm^2 survives "
          f"(smallest is {remaining:.4f})")
    record = _record_of(r)
    if check(record is not None, f"remove_small {case.name}: a 9.3 operation record was emitted"):
        deviation_golden = expect.get("max_deviation_mm", 0.0)
        check(record["max_deviation_mm"] == deviation_golden,
              f"remove_small {case.name}: deviation {record['max_deviation_mm']} mm "
              f"== {deviation_golden} (structural only)")


#: Which operation each handler certifies. A case naming anything else is
#: reported as un-exercised -- loudly, and in the summary -- rather than passed
#: over: "no case ran" and "every case passed" must not read alike.
_DEFEATURE_CASES = {
    "PREP.DEFEATURE.HOLE": _defeature_hole_case,
    "PREP.DEFEATURE.RULE": _defeature_rule_case,
    "PREP.DEFEATURE.FILLET": _defeature_fillet_case,
    "PREP.REMOVE_SMALL": _remove_small_case,
}


def certify_defeature():
    corpus = find_corpus("prep", "defeature")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/prep/defeature present with {len(cases)} case(s)")
    exercised = set()
    unexercised = {}
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        op = truth["operation"]
        certify = _DEFEATURE_CASES.get(op)
        if certify is None:
            unexercised.setdefault(op, []).append(case.name)
            print(f"{INFO} {case.name}: {op} is NOT exercised by this check")
            continue
        exercised.add(op)
        # A fresh facade per case: a refused command leaves the head where it
        # was, and a committed one moves it; sharing either across cases makes
        # one case's outcome depend on its neighbour's.
        doc, run = _facade()
        try:
            certify(doc, run, case, truth)
        finally:
            FoamApp.closeDocument(doc.Name)
    for op in sorted(_DEFEATURE_CASES):
        check(op in exercised, f"corpus/prep/defeature exercises {op}")
    for op, names in sorted(unexercised.items()):
        # Stated, not counted. A corpus path that exists but is certified by
        # nothing is a coverage gap, and the matrix should hear about it from
        # here rather than from silence.
        print(f"{INFO} NOT CERTIFIED HERE: {op} ({len(names)} case(s): {', '.join(sorted(names))})")


def certify_orient_fix():
    """PREP.ORIENT_FIX: the sign flips, the material does not.

    These two cases were authored as orphans and left uncertified because the
    operation refused them, which was a real product defect and not a corpus
    problem: OCCT reports a SIGNED volume, so a solid whose faces point inward
    measures negative, and the governance layer differenced the signed values
    and called a pure orientation flip a material change of twice the part.

    The fix is in `_volume_change`, and this section is the regression guard
    for it. It asserts the thing the defect got wrong -- that the corrected
    solid holds exactly the material the construction says it does, with the
    sign positive -- rather than merely that the call succeeded, which is what
    a golden loosened to make the refusal go away would have asserted.
    """
    import Part  # noqa: PLC0415

    corpus = find_corpus("prep", "heal")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = []
    for case in sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists()):
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        if truth["operation"] == "PREP.ORIENT_FIX":
            cases.append((case, truth))
    check(len(cases) >= 2, f"corpus/prep/heal carries {len(cases)} PREP.ORIENT_FIX case(s)")

    for case, truth in cases:
        spec = truth["solid"]
        if spec["type"] == "box":
            shape = Part.makeBox(spec["length"], spec["width"], spec["height"])
        elif spec["type"] == "cylinder":
            shape = Part.makeCylinder(spec["radius"], spec["height"])
        else:
            check(False, f"orient {case.name}: unknown solid type {spec['type']!r}")
            continue

        golden = float(truth["analytic"]["oriented_volume_mm3"])
        tol = golden * float(truth["tolerance_basis"]["derived_tol_rel"])

        doc, run = _facade()
        try:
            reversed_shape = shape.copy()
            reversed_shape.reverse()
            obj = doc.addObject("Part::Feature", "Reversed")
            obj.Shape = reversed_shape
            doc.recompute()

            # The premise of the case: the input really is inside-out. Assert
            # it, because a fixture that quietly built a correctly-oriented
            # solid would let the whole section pass without exercising
            # anything.
            check(
                _shape(doc, obj.Name).Volume < 0.0,
                f"orient {case.name}: the fixture is inside-out "
                f"(V {_shape(doc, obj.Name).Volume:.4f} < 0)",
            )

            result = run("PREP.ORIENT_FIX", target=obj.Name, name="Oriented")
            if not check(result.succeeded,
                         f"orient {case.name}: committed ({result.message})"):
                continue

            fixed = _shape(doc, result.created[0].identifier)
            if not check(fixed is not None, f"orient {case.name}: result has a shape"):
                continue
            check(
                len(fixed.Solids) == truth["expect"]["solids"],
                f"orient {case.name}: {len(fixed.Solids)} solid(s)",
            )
            check(
                abs(fixed.Volume - golden) <= tol,
                f"orient {case.name}: V {fixed.Volume:.6f} vs closed form "
                f"{golden:.6f} (tol {tol:.2e})",
            )
            # Positive, stated separately. The magnitude alone would still pass
            # on a solid left inside-out, which is the entire defect class this
            # operation exists to repair.
            check(
                fixed.Volume > 0.0,
                f"orient {case.name}: the corrected solid measures positive",
            )
        finally:
            FoamApp.closeDocument(doc.Name)


def certify_heal():
    corpus = find_corpus("prep", "heal")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/prep/heal present with {len(cases)} case(s)")
    unexercised = {}
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        op = truth["operation"]
        # This family certifies the repairs that start from a dirty STEP import.
        # A case naming any other operation is said out loud and left alone
        # rather than mis-run against a fixture it never described.
        #
        # PREP.ORIENT_FIX has its own section below; it does not start from a
        # dirty STEP import, so it is skipped here rather than mis-run.
        if op not in ("PREP.HEAL", "PREP.SEW") or "diagnose_case" not in truth:
            unexercised.setdefault(op, []).append(case.name)
            print(f"{INFO} {case.name}: {op} is NOT exercised by this check")
            continue
        diag = find_corpus("prep", "diagnose", truth["diagnose_case"])
        if not check(diag is not None, f"heal {case.name}: dirty input {truth['diagnose_case']} present"):
            continue
        steps = list((diag / "input").glob("*.step"))
        if not check(steps, f"heal {case.name}: a STEP input exists"):
            continue
        doc, run = _facade()
        try:
            imp = run("DOC.IMPORT.STEP", path=str(steps[0]))
            if not check(imp.succeeded, f"heal {case.name}: dirty shape imported"):
                continue
            ident = imp.created[0].identifier
            r = run(op, target=ident, name="Repaired")
            # A repair with nothing to change is refused (TD-L5-008); the truth
            # is then measured on the untouched input, which must already match.
            no_op = not r.created and "nothing to change" in r.message
            if not check(r.succeeded or bool(r.created) or no_op,
                         f"heal {case.name}: {op} executed{' (refused as a no-op)' if no_op else ''}"):
                print(f"{INFO} {r.message}")
                continue
            shape = _shape(doc, r.created[0].identifier if r.created else ident)
            if check(shape is not None, f"heal {case.name}: measured"):
                check(shape.isValid() == truth["expect"]["valid"], f"heal {case.name}: repaired shape is valid")
                # A free (naked) edge belongs to exactly one face; a closed
                # repair has none.
                import Part  # noqa: PLC0415
                free = len(shape.getFreeEdges().Edges) if hasattr(shape, "getFreeEdges") else \
                    sum(1 for e in shape.Edges if len(shape.ancestorsOfType(e, Part.Face)) < 2)
                check(free == truth["expect"]["free_edges"],
                      f"heal {case.name}: {free} free edge(s) == {truth['expect']['free_edges']}")
        finally:
            FoamApp.closeDocument(doc.Name)
    for op, names in sorted(unexercised.items()):
        print(f"{INFO} NOT CERTIFIED HERE: {op} ({len(names)} case(s): {', '.join(sorted(names))})")


def _dirty_shape(recipe):
    """Build one corpus/prep/dirty fixture.

    Every recipe is primitives and predicates only -- no index into `Faces`
    survives an OCCT renumbering, so the face to drop is named by its normal.
    """
    import Part  # noqa: PLC0415
    if recipe == "open_shell":
        box = Part.makeBox(40, 40, 40)
        faces = [f for f in box.Faces if not (abs(f.normalAt(0, 0).z - 1) < 1e-6)]
        return Part.Shell(faces)
    if recipe == "multiple_solids":
        return Part.makeCompound([Part.makeBox(20, 20, 20),
                                  Part.makeBox(15, 15, 15, FoamApp.Vector(40, 0, 0))])
    if recipe == "sliver":
        return Part.makeBox(100, 100, 0.01)
    if recipe == "tiny":
        return Part.makeBox(0.01, 0.01, 0.01)
    if recipe == "invalid_solid":
        # §9.1 "invalid solids". A Part.Solid over an open shell is the one
        # kernel-invalid shape that IS deterministically authorable from
        # primitives: the boundary has a hole, so isValid() is False every
        # time. The FC5 ledger recorded this class as unauthorable; it is not.
        box = Part.makeBox(46, 34, 28)
        shell = Part.Shell([f for f in box.Faces
                            if not (abs(f.normalAt(0, 0).z - 1) < 1e-6)])
        return Part.Solid(shell)
    if recipe == "coincident_boxes":
        # §9.1 "coincident bodies" / "interferences". Two 30x24x18 boxes offset
        # 20 mm in x share a 10x24x18 = 4320 mm^3 slab.
        return Part.makeCompound([
            Part.makeBox(30, 24, 18),
            Part.makeBox(30, 24, 18, FoamApp.Vector(20, 0, 0)),
        ])
    raise ValueError(recipe)


def _free_edge_count(shape):
    """Edges bounded by fewer than two faces, asked of the KERNEL.

    This used to say "deliberately not `diagnose._free_edges`", and it was --
    by provenance. It did not import the module. It was also a line-for-line
    reimplementation of the same algorithm: the same `Counter` over the same
    `face.Edges`, compared the same way. Independent in origin, identical in
    method, and therefore able only to agree.

    It agreed with a defect. Both counted a periodic face's seam once, because
    `face.Edges` lists it once, so both called every seam free -- a plain
    cylinder 1, a sphere 3, a torus 2 -- and the check confirmed the diagnosis
    it existed to test. A verifier that reimplements the implementation's
    algorithm cannot detect that algorithm's error; it can only detect a typo.
    That is the same failure as a golden read from the implementation, one
    level up, and it is harder to see because the file says the opposite.

    So this now asks OCCT a different QUESTION rather than recomputing the same
    answer: how many faces claim this edge as an ancestor. Topology query
    versus enumeration -- a method that can disagree.
    """
    import Part  # noqa: PLC0415

    free = 0
    for edge in shape.Edges:
        if getattr(edge, "Degenerated", False):
            continue
        if len(shape.ancestorsOfType(edge, Part.Face)) < 2:
            free += 1
    return free


def _verify_dirty_construction(case, shape, built):
    """The fixture is what the case says it is, measured from raw topology.

    Without this the classification assertion is circular in the one way that
    matters: if the recipe drifted, PREP.ANALYZE would be judged against a
    truth.json describing a shape that is no longer on the table.
    """
    if "faces" in built:
        check(len(shape.Faces) == built["faces"],
              f"dirty {case}: fixture has {len(shape.Faces)} face(s), corpus says {built['faces']}")
    if "solids" in built:
        check(len(shape.Solids) == built["solids"],
              f"dirty {case}: fixture has {len(shape.Solids)} solid(s), corpus says {built['solids']}")
    if "free_edges" in built:
        free = _free_edge_count(shape)
        check(free == built["free_edges"],
              f"dirty {case}: fixture has {free} free edge(s), corpus says {built['free_edges']}")
    if "valid" in built:
        check(shape.isValid() == built["valid"],
              f"dirty {case}: fixture isValid() is {shape.isValid()}, corpus says {built['valid']}")
    if "volume_mm3" in built:
        golden = float(built["volume_mm3"])
        check(abs(shape.Volume - golden) <= 1e-9 * max(golden, 1.0),
              f"dirty {case}: fixture V {shape.Volume:.6g} == closed form {golden:.6g}")
    if "min_face_area_mm2" in built:
        smallest = min(f.Area for f in shape.Faces)
        golden = float(built["min_face_area_mm2"])
        check(abs(smallest - golden) <= 1e-9 * max(golden, 1.0),
              f"dirty {case}: smallest face {smallest:.6g} mm^2 == closed form {golden:.6g}")
    if "min_edge_mm" in built:
        shortest = min(e.Length for e in shape.Edges)
        golden = float(built["min_edge_mm"])
        check(abs(shortest - golden) <= 1e-9 * max(golden, 1.0),
              f"dirty {case}: shortest edge {shortest:.6g} mm == closed form {golden:.6g}")
    if "overlap_volume_mm3" in built:
        # §9.1's "interferences", measured so the case can say what is not
        # reported without hand-waving about it.
        a, b = shape.Solids[0], shape.Solids[1]
        overlap = a.common(b).Volume
        golden = float(built["overlap_volume_mm3"])
        check(abs(overlap - golden) <= 1e-9 * max(golden, 1.0),
              f"dirty {case}: the two bodies really do interfere by {overlap:.4f} mm^3 "
              f"== closed form {golden:.4f}")
    if "compound_volume_mm3" in built and "union_volume_mm3" in built:
        compound = float(built["compound_volume_mm3"])
        union = float(built["union_volume_mm3"])
        check(abs(shape.Volume - compound) <= 1e-9 * compound,
              f"dirty {case}: the compound reports {shape.Volume:.4f} mm^3, which "
              f"double-counts the overlap ({compound:.4f}, true union {union:.4f})")


def certify_dirty():
    corpus = find_corpus("prep", "dirty")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 6, f"corpus/prep/dirty present with {len(cases)} case(s)")
    undetected = []
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        expected = truth["expect"]["classification"]
        doc, run = _facade()
        try:
            obj = doc.addObject("Part::Feature", f"Dirty_{case.name}"[:30])
            obj.Shape = _dirty_shape(truth["recipe"])
            doc.recompute()

            # The fixture first, the diagnostic second.
            _verify_dirty_construction(case.name, obj.Shape, truth.get("construction", {}))

            r = run("PREP.ANALYZE", target=obj.Name)
            diag = next((a.payload for a in r.artifacts if a.kind == "diagnosis"), None)
            if not check(diag is not None, f"dirty {case.name}: PREP.ANALYZE produced a diagnosis"):
                print(f"{INFO} {r.message}")
                continue
            got = diag.get("classification")
            check(got == expected, f"dirty {case.name}: classified {got!r} == {expected!r}")

            # Which findings, not merely how many. A case declaring [] is the
            # strongest of the lot: it asserts the diagnostic stays quiet.
            declared = truth["expect"].get("finding_ids")
            if declared is not None:
                reported = sorted({f["id"] for f in diag["findings"]
                                   if f["id"].startswith("GEOM.")})
                check(reported == sorted(declared),
                      f"dirty {case.name}: findings {reported} == corpus {sorted(declared)}")
            for finding in truth.get("not_detected", []):
                undetected.append(f"{case.name}: {finding}")
        finally:
            FoamApp.closeDocument(doc.Name)

    # §3.14: a gap the corpus knows about is stated in the evidence, not left
    # for a reader to infer from the absence of a case.
    if undetected:
        print(f"{INFO} §9.1 conditions present in these fixtures and NOT reported:")
        for item in undetected:
            print(f"{INFO}   {item}")


def certify_cap():
    import Part  # noqa: PLC0415
    corpus = find_corpus("prep", "internal")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 2, f"corpus/prep/internal present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        ob = truth["open_box"]
        golden = truth["analytic"]["capped_volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        doc, run = _facade()
        try:
            box = Part.makeBox(float(ob["length"]), float(ob["width"]), float(ob["height"]))
            faces = [f for f in box.Faces if not (abs(f.normalAt(0, 0).z - 1) < 1e-6)]
            obj = doc.addObject("Part::Feature", f"Open_{case.name}"[:30])
            obj.Shape = Part.Shell(faces)
            doc.recompute()
            r = run("PREP.CAP_OPENING", target=obj.Name, name=f"Cap_{case.name}"[:30])
            if not check(r.succeeded, f"cap {case.name}: PREP.CAP_OPENING executed"):
                print(f"{INFO} {r.message}")
                continue
            shape = _shape(doc, r.created[0].identifier)
            if check(shape is not None, f"cap {case.name}: measured"):
                rel = abs(shape.Volume - golden) / golden
                check(rel <= tol, f"cap {case.name}: V {shape.Volume:.4f} vs closed box {golden:.4f} (rel {rel:.2e})")
                is_solid = shape.ShapeType == "Solid" or len(shape.Solids) >= 1
                check(is_solid and shape.isValid(), f"cap {case.name}: capped to a valid solid")
        finally:
            FoamApp.closeDocument(doc.Name)


# ------------------------------------------------ 9.3 / 10.3: governance
#
# corpus/prep/govern. The distinction this family exists to draw:
#
#   corpus/prep/{heal,defeature}  the repair ran and the geometry is right
#   corpus/prep/govern            the repair can be *audited*
#
# §9.3 makes the record a precondition of publishing, so "an operation_record
# artifact was emitted" is not the assertion -- "every one of the ten things
# §9.3 enumerates is present AND carries a value" is. A record whose
# max_deviation is missing, or whose semantic_impacts is empty because nothing
# looked, passes the weak form and defeats the section's entire purpose.


def _govern_fixture(spec):
    """Build a governance fixture from its closed-form description.

    `drilled_block` cuts each bore with a cylinder based *below* the block, so
    the bore face's axis is +Z. That is not a stylistic choice: see the §10.1
    note in `certify_govern` -- the fill misbehaves on a bore whose face axis
    is -Z, and these cases are about the record, not about that.
    """
    import Part  # noqa: PLC0415

    length = float(spec["length"])
    width = float(spec["width"])
    height = float(spec["height"])

    if spec["kind"] == "seamed_block":
        seam = float(spec["seam_x"])
        return Part.makeBox(seam, width, height).fuse(
            Part.makeBox(length - seam, width, height, FoamApp.Vector(seam, 0, 0)))

    if spec["kind"] == "drilled_block":
        shape = Part.makeBox(length, width, height)
        for hole in spec["holes"]:
            tool = Part.makeCylinder(
                float(hole["diameter"]) / 2.0, 3.0 * height,
                FoamApp.Vector(float(hole["x"]), float(hole["y"]), -height),
                FoamApp.Vector(0, 0, 1))
            shape = shape.cut(tool)
        return shape

    raise ValueError(spec["kind"])


def _name_a_region(facade, graph, doc, target, display):
    """Register a semantic region on `target` and return its stable ID.

    §9.3's closing clause -- "if a repair affects named geometry, semantic
    remapping must run before the operation can be committed as publishable" --
    only has anything to say when something is actually named.
    """
    from foamcad.semantic import (  # noqa: PLC0415
        NameTriple,
        PublishIntent,
        SemanticRegion,
        SemanticRole,
        TopologicalEntityRef,
        new_surface_region_id,
    )

    region = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display(display),
        role=SemanticRole.WALL,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    facade._regions.add_region(region)
    facade._regions.membership(region.sem_id, graph.head).add(
        TopologicalEntityRef(target, "Face1", doc.Name))
    return str(region.sem_id)


def _dotted(payload, path):
    """Follow `a.b` through a record. Returns (found, value)."""
    node = payload
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return False, None
        node = node[part]
    return True, node


def _is_populated(value):
    """A field carries a value, as opposed to merely existing.

    `0.0` counts: a structural repair really did move nothing, and refusing to
    accept that would push cases towards operations that deviate, which is the
    opposite of what should be easy to certify. `None`, `""`, `[]` and `{}` do
    not count -- those are the shapes an unwritten field takes.
    """
    if value is None:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return True
    return bool(value)


def _certify_record_fields(case, record, required):
    """§9.3: every enumerated field present, and carrying a value."""
    for row in required:
        path = row["field"]
        found, value = _dotted(record, path)
        check(found, f"govern {case}: the record carries {path!r} ({row['requirement']})")
        if found:
            check(_is_populated(value),
                  f"govern {case}: {path!r} is populated ({row['requirement']}: {value!r})")


def _govern_record_case(case, truth):
    """A §9.3 case: run one repair on a named body and audit its receipt."""
    # The §9.3 cases are the only ones in this family that name a region and
    # declare the record fields to audit. A case that certifies 9.3 without
    # them cannot be run here, and must say so rather than raise a KeyError
    # from the middle of the run.
    missing = [key for key in ("named_region", "required_fields")
               if truth.get(key) is None]
    if not check(not missing,
                 f"govern {case}: the case declares {', '.join(missing) or 'its 9.3 inputs'}"):
        return
    fixture = truth["fixture"]
    analytic = truth["analytic"]
    params = truth["params"]
    expect = truth["expect"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]

    doc, run, facade, graph = _facade_ex()
    try:
        obj = doc.addObject("Part::Feature", "Gv")
        obj.Shape = _govern_fixture(fixture)
        doc.recompute()
        before = obj.Shape

        # The fixture is what the case says it is, before anything is repaired.
        check(len(before.Faces) == analytic["faces_before"],
              f"govern {case}: fixture has {len(before.Faces)} face(s), corpus says "
              f"{analytic['faces_before']}")
        golden_before = float(analytic["volume_before_mm3"])
        rel = abs(before.Volume - golden_before) / golden_before
        check(rel <= tol, f"govern {case}: fixture V {before.Volume:.6f} vs closed form "
                          f"{golden_before:.6f} (rel {rel:.2e})")

        region_id = _name_a_region(facade, graph, doc, obj.Name, truth["named_region"])

        kwargs = {
            "target": obj.Name,
            "policy": params["policy"],
            "tolerance": _q(params["working_tolerance_mm"]),
            "max_deviation": _q(params["maximum_tolerance_mm"]),
            "name": "Repaired",
        }
        if "min_area_mm2" in params:
            kwargs["min_area"] = Quantity(float(params["min_area_mm2"]), "")
        if "max_diameter_mm" in params:
            kwargs["max_diameter"] = _q(params["max_diameter_mm"])

        r = run(truth["operation"], **kwargs)
        if not check(bool(r.created), f"govern {case}: {truth['operation']} produced a result"):
            print(f"{INFO} {r.status.value}: {r.message}")
            return

        # §9.3's last clause: a repair that touched named geometry must not be
        # reported as committed until reconciliation has been reviewed. This is
        # the assertion the ten fields cannot make -- a complete record beside a
        # silently-committed change is exactly the failure §9.3 legislates for.
        check(r.status.name == expect["lifecycle"],
              f"govern {case}: a repair on a named body reports {r.status.name} "
              f"(expected {expect['lifecycle']}), not a plain commit")

        record = _record_of(r)
        if not check(record is not None, f"govern {case}: a 9.3 operation record was emitted"):
            return
        _certify_record_fields(case, record, truth["required_fields"])

        # The fields carry the *right* values, not merely some value.
        check(record["operation"] == truth["operation"],
              f"govern {case}: the record names its own operation")
        check(record["entities"] == [obj.Name],
              f"govern {case}: the record names the body it was given ({record['entities']})")
        check(record["tolerance"]["policy"] == params["policy"],
              f"govern {case}: the record carries the declared policy "
              f"{record['tolerance']['policy']!r}")
        check(record["tolerance"]["working_mm"] == params["working_tolerance_mm"]
              and record["tolerance"]["maximum_mm"] == params["maximum_tolerance_mm"],
              f"govern {case}: working {record['tolerance']['working_mm']} and maximum "
              f"{record['tolerance']['maximum_mm']} mm are both recorded (9.3)")
        check(record["max_deviation_mm"] == analytic["max_deviation_mm"],
              f"govern {case}: deviation {record['max_deviation_mm']} mm == closed form "
              f"{analytic['max_deviation_mm']} (the repair is structural)")
        check(record["within_budget"] is expect["within_budget"],
              f"govern {case}: the record judges the repair against its own ceiling")
        check(record["changed_entity_count"] == analytic["changed_entity_count"],
              f"govern {case}: changed entity count {record['changed_entity_count']} == "
              f"{analytic['changed_entity_count']} ({analytic['faces_before']} -> "
              f"{analytic['faces_after']} faces)")
        check(record["topology"]["faces"] == [analytic["faces_before"], analytic["faces_after"]],
              f"govern {case}: the topology delta is {record['topology']['faces']}, corpus says "
              f"[{analytic['faces_before']}, {analytic['faces_after']}]")
        check(record["topology"]["topology_changed"] is True,
              f"govern {case}: the record says the topology changed (10.3: estimate topology "
              f"changes)")
        if "deleted_count" in analytic:
            check(len(record["deleted"]) == analytic["deleted_count"],
                  f"govern {case}: {len(record['deleted'])} entity(ies) recorded deleted, "
                  f"corpus says {analytic['deleted_count']}")
        check(region_id in record["semantic_impacts"],
              f"govern {case}: the named region is identified by its stable ID (9.3)")
        check(record["validation"] == expect["validation"],
              f"govern {case}: validation result {record['validation']!r}")

        # Before/after measurements (3.8), and the geometry they describe.
        golden_after = float(analytic["volume_after_mm3"])
        check(abs(record["volume_before_mm3"] - golden_before) <= tol * golden_before
              and abs(record["volume_after_mm3"] - golden_after) <= tol * golden_after,
              f"govern {case}: the record's before/after volumes are the closed forms "
              f"({golden_before:.4f} -> {golden_after:.4f})")
        shape = _shape(doc, r.created[0].identifier)
        if check(shape is not None, f"govern {case}: measured"):
            rel = abs(shape.Volume - golden_after) / golden_after
            check(rel <= tol, f"govern {case}: V {shape.Volume:.6f} vs closed form "
                              f"{golden_after:.6f} (rel {rel:.2e})")
            check(len(shape.Faces) == analytic["faces_after"],
                  f"govern {case}: {len(shape.Faces)} face(s) left, corpus says "
                  f"{analytic['faces_after']}")
            if "solids_after" in analytic:
                check(len(shape.Solids) == analytic["solids_after"],
                      f"govern {case}: {len(shape.Solids)} solid(s), corpus says "
                      f"{analytic['solids_after']} -- one body, not a compound of plug "
                      f"and block")
    finally:
        FoamApp.closeDocument(doc.Name)


def _govern_preview_subset_case(case, truth):
    """§10.3: preview affected features, exclude one, process the rest.

    The exclusion is by predicate (keep the larger bore), never by the face
    index the plan happens to print -- the plan is read for *which features
    exist*, and the choice among them is made on their geometry.
    """
    fixture = truth["fixture"]
    analytic = truth["analytic"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    threshold = float(truth["params"]["max_hole_diameter_mm"])

    doc, run, _facade_obj, _graph = _facade_ex()
    try:
        obj = doc.addObject("Part::Feature", "Gp")
        obj.Shape = _govern_fixture(fixture)
        doc.recompute()
        before = obj.Shape
        check(len(before.Faces) == analytic["faces_before"],
              f"govern {case}: fixture has {len(before.Faces)} face(s), corpus says "
              f"{analytic['faces_before']}")
        golden_before = float(analytic["volume_before_mm3"])
        rel = abs(before.Volume - golden_before) / golden_before
        check(rel <= tol, f"govern {case}: fixture V {before.Volume:.6f} vs closed form "
                          f"{golden_before:.6f} (rel {rel:.2e})")

        # 10.3 step 1: preview. A dry run must change nothing.
        dry = run("PREP.DEFEATURE.RULE", target=obj.Name,
                  max_hole_diameter=_q(threshold), _mode=ExecutionMode.DRY_RUN)
        plan = next((a.payload for a in dry.artifacts if a.kind == "defeature_plan"), None)
        if not check(plan is not None, f"govern {case}: the rule previewed a plan (10.3)"):
            print(f"{INFO} {dry.message}")
            return
        matched = sum(rule["matched"] for rule in plan["rules"])
        check(matched == analytic["preview_matched"],
              f"govern {case}: the preview found {matched} feature(s), corpus says "
              f"{analytic['preview_matched']}")
        check(len(doc.getObject(obj.Name).Shape.Faces) == analytic["faces_before"],
              f"govern {case}: the preview changed nothing (3.8)")

        # 10.3 step 2: per-feature inclusion/exclusion. The plan says which
        # features exist; the operator picks among them on their geometry.
        candidates = sorted({i for rule in plan["rules"] for i in rule["faces"]})
        radii = [(i, before.Faces[i - 1].Surface.Radius) for i in candidates
                 if type(before.Faces[i - 1].Surface).__name__ == "Cylinder"]
        check(len(radii) == analytic["preview_matched"],
              f"govern {case}: every previewed feature is a bore ({radii})")
        included = min(radii, key=lambda pair: pair[1])
        excluded = max(radii, key=lambda pair: pair[1])
        check(abs(included[1] * 2.0 - analytic["included_diameter"]) <= 1e-9,
              f"govern {case}: the included bore is the {analytic['included_diameter']} mm one")
        check(abs(excluded[1] * 2.0 - analytic["excluded_diameter"]) <= 1e-9,
              f"govern {case}: the excluded bore is the {analytic['excluded_diameter']} mm one")

        # 10.3 step 3: act on the surviving selection only.
        r = run("PREP.DEFEATURE.HOLE", target=obj.Name, faces=[included[0]],
                policy=truth["params"]["policy"], name="Subset")
        if not check(bool(r.created), f"govern {case}: the included feature was processed"):
            print(f"{INFO} {r.status.value}: {r.message}")
            return
        check(r.status.name == truth["expect"]["lifecycle"],
              f"govern {case}: {r.status.name} (nothing is named, so no review gate)")

        shape = _shape(doc, r.created[0].identifier)
        if not check(shape is not None, f"govern {case}: measured"):
            return
        golden_after = float(analytic["volume_after_mm3"])
        rel = abs(shape.Volume - golden_after) / golden_after
        check(rel <= tol, f"govern {case}: V {shape.Volume:.6f} vs box minus the excluded bore "
                          f"{golden_after:.6f} (rel {rel:.2e})")
        check(len(shape.Faces) == analytic["faces_after"],
              f"govern {case}: {len(shape.Faces)} face(s) left, corpus says "
              f"{analytic['faces_after']}")

        # Both halves, by predicate. Volume alone cannot tell "filled the small
        # bore" from "filled the large one and shrank the block".
        surviving = _cylindrical_radii(shape)
        check(surviving == [round(x, 6) for x in analytic["surviving_radii"]],
              f"govern {case}: the excluded bore survives and the included one is gone "
              f"(radii {surviving}, corpus says {analytic['surviving_radii']})")

        record = _record_of(r)
        if check(record is not None, f"govern {case}: a 9.3 record accompanies the subset op"):
            check(len(record["deleted"]) == analytic["deleted_count"],
                  f"govern {case}: exactly {analytic['deleted_count']} feature recorded "
                  f"deleted ({record['deleted']})")
            check(record["max_deviation_mm"] == analytic["max_deviation_mm"],
                  f"govern {case}: deviation {record['max_deviation_mm']} mm == closed form "
                  f"{analytic['max_deviation_mm']}")
            check(record["topology"]["faces"] == [analytic["faces_before"],
                                                  analytic["faces_after"]],
                  f"govern {case}: the topology estimate matches the outcome "
                  f"{record['topology']['faces']}")
    finally:
        FoamApp.closeDocument(doc.Name)


def _govern_mixed_batch_case(case, truth):
    """§10.3's failure clause: report failures individually rather than failing the batch.

    This WAS a pinned non-conformance (the batch was atomic).  PREP.DEFEATURE.RULE now falls back
    to one feature group at a time, so the fillable bore is filled and every group that could not
    be removed is listed with its rule and reason.  This case failed as its docstring predicted and
    the expectation was updated in the corpus; it stays as a regression case.
    """
    fixture = truth["fixture"]
    analytic = truth["analytic"]
    params = truth["params"]
    expect = truth["expect"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]

    doc, run, _facade_obj, _graph = _facade_ex()
    try:
        obj = doc.addObject("Part::Feature", "Gm")
        obj.Shape = _govern_fixture(fixture)
        doc.recompute()
        before = obj.Shape
        check(len(before.Faces) == analytic["faces_before"],
              f"govern {case}: fixture has {len(before.Faces)} face(s), corpus says "
              f"{analytic['faces_before']}")
        golden_before = float(analytic["volume_before_mm3"])
        rel = abs(before.Volume - golden_before) / golden_before
        check(rel <= tol, f"govern {case}: fixture V {before.Volume:.6f} vs closed form "
                          f"{golden_before:.6f} (rel {rel:.2e})")

        area_limit = float(params["min_face_area_mm2"])
        diameter_limit = float(params["max_hole_diameter_mm"])
        expect_area = sum(1 for f in before.Faces if f.Area < area_limit)
        expect_hole = sum(1 for f in before.Faces
                          if type(f.Surface).__name__ == "Cylinder"
                          and f.Surface.Radius * 2.0 <= diameter_limit)
        check(expect_area == analytic["area_rule_matched"],
              f"govern {case}: {expect_area} face(s) are under {area_limit} mm^2, corpus says "
              f"{analytic['area_rule_matched']}")
        check(expect_hole == analytic["hole_rule_matched"],
              f"govern {case}: {expect_hole} bore(s) are under {diameter_limit} mm, corpus says "
              f"{analytic['hole_rule_matched']}")

        r = run("PREP.DEFEATURE.RULE", target=obj.Name,
                max_hole_diameter=_q(diameter_limit),
                min_face_area=Quantity(area_limit, ""),
                policy=params["policy"], name="Mixed")

        # -- half one: each rule is reported separately -----------------------
        plan = next((a.payload for a in r.artifacts if a.kind == "defeature_plan"), None)
        if check(plan is not None, f"govern {case}: a plan is emitted"):
            by_rule = {rule["rule"]: rule for rule in plan["rules"]}
            check(set(by_rule) == {"hole_diameter_below_threshold",
                                   "face_area_below_threshold"},
                  f"govern {case}: both rules are reported separately ({sorted(by_rule)})")
            check(by_rule["hole_diameter_below_threshold"]["matched"]
                  == analytic["hole_rule_matched"],
                  f"govern {case}: the diameter rule reports its own match count")
            check(by_rule["face_area_below_threshold"]["matched"]
                  == analytic["area_rule_matched"],
                  f"govern {case}: the area rule reports its own match count")
            check(plan["total_faces"] == analytic["union_matched"],
                  f"govern {case}: the plan de-duplicates the overlap "
                  f"({plan['total_faces']} distinct features, corpus says "
                  f"{analytic['union_matched']})")
            for rule in plan["rules"]:
                check("threshold_mm" in rule or "threshold_mm2" in rule,
                      f"govern {case}: rule {rule['rule']!r} states the threshold it applied")

        check(r.status.name == expect["lifecycle"],
              f"govern {case}: the batch is {r.status.name} (expected {expect['lifecycle']})")
        report = next((a.payload for a in r.artifacts if a.kind == "defeature_features"), {})
        failed = report.get("failed") or []
        if expect["failure_reported_individually"]:
            check(bool(failed) and all(f.get("rule") and f.get("reason") for f in failed),
                  f"govern {case}: every group that could not be removed is listed with its "
                  f"rule and reason ({[(f.get('rule'), (f.get('reason') or '')[:40]) for f in failed]})")
        if expect["failure_names_each_rule"]:
            check(any("could not be removed" in w for w in r.warnings),
                  f"govern {case}: the result warns which feature groups were kept")

        # -- half two: the others ARE still processed -------------------------
        check(len(r.created) == expect["created"],
              f"govern {case}: one result body was created ({r.created})")
        untouched = doc.getObject(obj.Name).Shape
        check(len(untouched.Faces) == analytic["faces_before"]
              and abs(untouched.Volume - golden_before) <= tol * golden_before,
              f"govern {case}: the source body is untouched")
        out = doc.getObject(r.created[0].identifier) if r.created else None
        if expect["others_still_processed"]:
            bores = 0 if out is None else sum(
                1 for f in out.Shape.Faces if type(f.Surface).__name__ == "Cylinder")
            check(out is not None and bores == 0,
                  f"govern {case}: the fillable bore was filled although other groups failed "
                  f"({bores} cylindrical face(s) left)")
    finally:
        FoamApp.closeDocument(doc.Name)


def _govern_paired_bore_case(case, truth):
    """§10.1 "Remove selected hole": the same bore, made two ways.

    The two fixtures are identical geometry. The only difference is the sign of
    the bore face's surface axis, and that decides whether PREP.DEFEATURE.HOLE
    removes the bore or leaves a plug floating above the part. Both report the
    same volume, so this asserts the geometry instead.

    The `drilled_by_cad_hole` half WAS a pinned non-conformance: `_plug_for`
    called `axis.multiply(low)`, which mutates in place, so a negative `low`
    flipped the plug's direction and built it outside the part. The defect is
    fixed (`axis * low`), this case failed exactly as its previous docstring
    predicted, and the expectation has been updated in the corpus.

    It is kept as a REGRESSION case rather than deleted, because the failure
    was invisible to the obvious check: the misplaced plug displaced precisely
    what the bore removed, so the volume matched its golden while the hole was
    still there. Surviving radii, solid count and zmax are what caught it, and
    they are what this asserts.
    """
    import Part  # noqa: PLC0415

    fixture = truth["fixture"]
    analytic = truth["analytic"]
    tol = truth["tolerance_basis"]["derived_tol_rel"]
    length = float(fixture["length"])
    width = float(fixture["width"])
    height = float(fixture["height"])
    hole = fixture["holes"][0]
    diameter = float(hole["diameter"])
    golden_before = float(analytic["volume_before_mm3"])
    golden_after = float(analytic["volume_after_mm3"])
    radius = round(float(analytic["bore_radius"]), 6)

    def _fill(label, target_name, doc, run, expected):
        shape_in = doc.getObject(target_name).Shape
        check(len(shape_in.Faces) == analytic["faces_before"],
              f"govern {case}/{label}: fixture has {len(shape_in.Faces)} face(s), corpus says "
              f"{analytic['faces_before']}")
        rel = abs(shape_in.Volume - golden_before) / golden_before
        check(rel <= tol, f"govern {case}/{label}: fixture V {shape_in.Volume:.6f} vs closed "
                          f"form {golden_before:.6f} (rel {rel:.2e}) -- the two fixtures are "
                          f"the same part")
        check(radius in _cylindrical_radii(shape_in),
              f"govern {case}/{label}: the bore is present before the fill")

        r = run("PREP.DEFEATURE.HOLE", target=target_name,
                max_diameter=_q(truth["params"]["max_diameter_mm"]),
                policy=truth["params"]["policy"], name=f"F{label[:6]}")
        if not check(bool(r.created), f"govern {case}/{label}: the fill ran"):
            print(f"{INFO} {r.status.value}: {r.message}")
            return
        out = _shape(doc, r.created[0].identifier)
        if not check(out is not None, f"govern {case}/{label}: measured"):
            return

        # Both paths land on the same volume. That is the whole point.
        rel = abs(out.Volume - golden_after) / golden_after
        check(rel <= tol, f"govern {case}/{label}: V {out.Volume:.6f} == the restored block "
                          f"{golden_after:.6f} (rel {rel:.2e})")

        surviving = _cylindrical_radii(out)
        expected_radii = [round(x, 6) for x in expected["surviving_radii"]]
        check(surviving == expected_radii,
              f"govern {case}/{label}: surviving bore radii {surviving} == corpus "
              f"{expected_radii}")
        check(len(out.Solids) == expected["solids_after"],
              f"govern {case}/{label}: {len(out.Solids)} solid(s), corpus says "
              f"{expected['solids_after']}")
        zmax = out.BoundBox.ZMax
        check(abs(zmax - expected["zmax_after"]) <= 1e-6,
              f"govern {case}/{label}: the result reaches z = {zmax:.4f} mm, corpus says "
              f"{expected['zmax_after']} (the block is {height} mm tall)")
        record = _record_of(r)
        if check(record is not None, f"govern {case}/{label}: a 9.3 record was emitted"):
            check(abs(record["max_deviation_mm"] - expected["max_deviation_mm"]) <= 1e-9,
                  f"govern {case}/{label}: recorded deviation {record['max_deviation_mm']} mm "
                  f"== closed form {expected['max_deviation_mm']}")

    # -- the bore cut from below: face axis +Z, and the fill is correct -------
    doc, run, _f, _g = _facade_ex()
    try:
        obj = doc.addObject("Part::Feature", "Cb")
        tool = Part.makeCylinder(diameter / 2.0, 3.0 * height,
                                 FoamApp.Vector(float(hole["x"]), float(hole["y"]), -height),
                                 FoamApp.Vector(0, 0, 1))
        obj.Shape = Part.makeBox(length, width, height).cut(tool)
        doc.recompute()
        _fill("cut_below", obj.Name, doc, run, analytic["cut_below"])
    finally:
        FoamApp.closeDocument(doc.Name)

    # -- the same bore drilled by CAD.HOLE: face axis -Z, and the fill misses --
    doc, run, _f, _g = _facade_ex()
    try:
        b = run("CAD.PRIMITIVE.CREATE", kind="box", name="Db",
                length=_q(length), width=_q(width), height=_q(height))
        if not check(b.succeeded, f"govern {case}/drilled: base box created"):
            return
        h = run("CAD.HOLE", base=b.created[0].identifier, diameter=_q(diameter),
                through=True, axis="Z",
                position=(_q(hole["x"]), _q(hole["y"]), _q(0)), name="Drilled")
        if not check(h.succeeded, f"govern {case}/drilled: bore drilled"):
            print(f"{INFO} {h.message}")
            return
        _fill("drilled_by_cad_hole", h.created[0].identifier, doc, run,
              analytic["drilled_by_cad_hole"])
        check(truth["expect"]["hole_actually_removed"] is True,
              f"govern {case}: REGRESSION GUARD -- §10.1 'Remove selected hole' removes a "
              f"bore whose face axis is -Z (every bore CAD.HOLE makes). It did not, until "
              f"_plug_for stopped calling axis.multiply(low), which mutates in place and "
              f"flipped the plug outside the part. Volume alone could not tell")
    finally:
        FoamApp.closeDocument(doc.Name)


#: Dispatch is on the case's own `certifies` plus its declared shape, not on a
#: guessed operation: two cases here name PREP.DEFEATURE.RULE and assert
#: opposite outcomes, and two name PREP.DEFEATURE.HOLE for different sections.
def certify_govern():
    corpus = find_corpus("prep", "govern")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 5, f"corpus/prep/govern present with {len(cases)} case(s)")
    seen = set()
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        certifies = truth["certifies"]
        seen.add(certifies)
        if certifies == "9.3":
            _govern_record_case(case.name, truth)
        elif truth["fixture"]["kind"] == "paired_bore":
            _govern_paired_bore_case(case.name, truth)
        elif "failure_reported_individually" in truth["expect"]:
            _govern_mixed_batch_case(case.name, truth)
        elif certifies == "10.3":
            _govern_preview_subset_case(case.name, truth)
        else:
            check(False, f"govern {case.name}: certifies {certifies!r}, which nothing here "
                         f"exercises")
    for section in ("9.3", "10.1", "10.3"):
        check(section in seen, f"corpus/prep/govern certifies Master Plan {section}")

    # §3.14: the non-conformances this family pins, said out loud in the
    # evidence rather than left in a JSON file nobody greps.
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        if truth.get("nonconformance"):
            print(f"{INFO} NON-CONFORMANCE (§{truth['certifies']}, {case.name}):")
            print(f"{INFO}   {truth['nonconformance']}")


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
    print("FoamCAD prep corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)
    _section("[defeature] corpus/prep/defeature", certify_defeature)
    _section("[heal] corpus/prep/heal", certify_heal)
    _section("[orient] corpus/prep/heal (PREP.ORIENT_FIX)", certify_orient_fix)
    _section("[dirty] corpus/prep/dirty", certify_dirty)
    _section("[cap] corpus/prep/internal", certify_cap)
    _section("[govern] corpus/prep/govern (9.3 healing governance, "
             "10.3 preview and audit)", certify_govern)

    print("\n" + "=" * 72)
    if _failures:
        print(f"PREP CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("PREP CORPUS CHECK: ALL CHECKS PASSED")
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
