# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-3: PREP.DEFEATURE.RULE as one tool with rule types, planned before applied.

Headless, through the facade, on closed-form fixtures (one feature type per plate and one
combined plate): every rule type matches exactly the features it names, `plan_only` reports the
face count without touching the model, a dry run changes nothing, and the real run removes the
features with the volume change the geometry predicts.

Run:  foamcadcmd Test/defeature_rules_check.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    detail = detail if len(detail) <= 260 else detail[:260] + "..."
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def mm(v):
    return Quantity(float(v), "mm")


def session():
    _n[0] += 1
    doc = FoamApp.newDocument(f"cf3_{_n[0]}")
    graph = RevisionGraph(root_actor="user")
    f = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
               journal=OperationJournal(), document=doc)
    register_cad(f)
    register_prep(f)

    def run(command_id, **params):
        _n[0] += 1
        mode = params.pop("_mode", ExecutionMode.EXECUTE)
        return f.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=graph.head, mode=mode,
            idempotency_key=f"cf3-{_n[0]}", params=params))

    return doc, run


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def plate():
    return Part.makeBox(60, 40, 10)


def fixture_hole():
    return plate().cut(Part.makeCylinder(1.5, 30, V(30, 20, -10)))


def fixture_rounds():
    box = plate()
    edges = [e for e in box.Edges if abs(e.tangentAt(e.FirstParameter).z) > 0.99]
    return box.makeFillet(2.0, edges)


def fixture_chamfer():
    box = plate()
    edge = next(e for e in box.Edges
                if abs(e.Vertexes[0].Z - 10) < 1e-9 and abs(e.Vertexes[1].Z - 10) < 1e-9
                and abs(e.Vertexes[0].Y) < 1e-9 and abs(e.Vertexes[1].Y) < 1e-9)
    return box.makeChamfer(1.0, [edge])


def fixture_step():
    return plate().fuse(Part.makeBox(30, 40, 1, V(0, 0, 10))).removeSplitter()


def fixture_boss():
    return plate().fuse(Part.makeCylinder(2.0, 2.0, V(30, 20, 10))).removeSplitter()


def fixture_pad():
    return plate().fuse(Part.makeBox(10, 10, 0.5, V(25, 15, 10))).removeSplitter()


def fixture_pocket():
    return plate().cut(Part.makeBox(10, 10, 0.3, V(25, 15, 9.7)))


def fixture_thin():
    return Part.makeBox(100, 100, 0.5)


def solid_ok(shape) -> bool:
    return shape.isValid() and len(shape.Solids) == 1


def one(name, shape, rule, expect_faces, expect_dvol=None, sense=None, nfaces_drop=None,
        expect_matched=None, expect_none=False):
    """Plan, dry-run, then apply one rule on one fixture and check the model."""
    print(f"\n[{name}] {rule}")
    doc, run = session()
    body = doc.addObject("Part::Feature", "Body")
    body.Shape = shape
    doc.recompute()
    faces0, vol0 = len(shape.Faces), shape.Volume
    params = dict(rule)
    if sense:
        params["feature_sense"] = sense

    planned = run("PREP.DEFEATURE.RULE", target="Body", plan_only=True, _mode=ExecutionMode.DRY_RUN, **params)
    plan = artifact(planned, "defeature_plan")
    check("plan_only returns a plan", plan is not None, planned.message[:120] if planned.message else "")
    if plan is None:
        return
    matched = [r["matched"] for r in plan["rules"]]
    if expect_none:
        check("nothing matches (the sense / threshold excludes it)", sum(matched) == 0, str(matched))
        return
    check("the plan counts the matching features", matched == [expect_matched or 1], str(matched))
    check("the plan reports the faces it would remove", plan["faces_to_remove"] == expect_faces,
          f"{plan['faces_to_remove']} vs {expect_faces}")
    check("the plan changed nothing", len(doc.getObject("Body").Shape.Faces) == faces0)

    dry = run("PREP.DEFEATURE.RULE", target="Body", _mode=ExecutionMode.DRY_RUN, **params)
    check("a dry run succeeds and still changes nothing",
          dry.status.name == "PLANNED" and len(doc.getObject("Body").Shape.Faces) == faces0,
          dry.message[:160] if dry.message else "")
    review = artifact(dry, "prep_review")
    check("BUG-453: the dry run reviews deviation and volume before Apply",
          bool(review) and review.get("max_deviation_mm") is not None and review.get("volume_change_mm3") is not None,
          str({k: review.get(k) for k in ("max_deviation_mm", "volume_change_mm3")} if review else None))

    real = run("PREP.DEFEATURE.RULE", target="Body", policy="unbounded", **params)
    ok = real.succeeded or real.needs_review
    check("the rule applies", ok, (real.message or "")[:200])
    if not ok:
        return
    out = doc.getObject(real.created[0].identifier)
    check("one valid solid", solid_ok(out.Shape))
    drop = nfaces_drop if nfaces_drop is not None else expect_faces
    check("the face count drops as planned", faces0 - len(out.Shape.Faces) >= drop - 0,
          f"{faces0} -> {len(out.Shape.Faces)} (planned >= {drop})")
    if expect_dvol is not None:
        dv = out.Shape.Volume - vol0
        check("the volume changes by what the feature held", abs(dv - expect_dvol) <= 1e-3 * max(abs(expect_dvol), 1.0),
              f"{dv:.4f} vs {expect_dvol:.4f}")
    rep = artifact(real, "defeature_features")
    check("the report counts faces removed", bool(rep) and rep.get("faces_removed") == faces0 - len(out.Shape.Faces),
          str(rep.get("faces_removed") if rep else None))


def combo() -> None:
    print("\n[combined] hole + boss + pad + pocket in one pass; failures are reported per rule")
    doc, run = session()
    shape = plate().cut(Part.makeCylinder(1.5, 30, V(8, 8, -10)))
    shape = shape.fuse(Part.makeCylinder(2.0, 2.0, V(50, 30, 10)))
    shape = shape.fuse(Part.makeBox(10, 10, 0.5, V(25, 5, 10)))
    shape = shape.cut(Part.makeBox(8, 8, 0.3, V(25, 25, 9.7))).removeSplitter()
    body = doc.addObject("Part::Feature", "Body")
    body.Shape = shape
    doc.recompute()
    vol0, faces0 = shape.Volume, len(shape.Faces)
    params = dict(max_hole_diameter=mm(5), max_boss_diameter=mm(5), max_protrusion_height=mm(1),
                  max_emboss_depth=mm(0.5))
    planned = run("PREP.DEFEATURE.RULE", target="Body", plan_only=True, _mode=ExecutionMode.DRY_RUN, **params)
    plan = artifact(planned, "defeature_plan")
    names = {r["rule"]: r["matched"] for r in (plan or {}).get("rules", [])}
    check("every asked-for rule is a row, each with its own count",
          names == {"hole_diameter_below_threshold": 1, "boss_diameter_below_threshold": 1,
                    "protrusion_height_below_threshold": 1, "emboss_depth_below_threshold": 1}, str(names))
    real = run("PREP.DEFEATURE.RULE", target="Body", policy="unbounded", **params)
    ok = real.succeeded or real.needs_review
    check("the combined pass applies", ok, (real.message or "")[:200])
    if ok:
        out = doc.getObject(real.created[0].identifier)
        rep = artifact(real, "defeature_features")
        check("a plain plate is left (6 faces)", len(out.Shape.Faces) == 6, f"{faces0} -> {len(out.Shape.Faces)}")
        check("no failures were hidden", rep is not None and rep.get("failed") == [], str(rep.get("failed") if rep else None))
        expected = 30 * 40 * 0 + 60 * 40 * 10  # the plain plate
        check("volume is the plain plate's", abs(out.Shape.Volume - expected) <= 1e-3 * expected,
              f"{out.Shape.Volume:.3f} vs {expected}")

    print("\n[combined] rule sets: one rule matching nothing does not fail the rest")
    doc2, run2 = session()
    body2 = doc2.addObject("Part::Feature", "Body")
    body2.Shape = fixture_hole()
    doc2.recompute()
    refused = run2("PREP.DEFEATURE.RULE", target="Body", max_hole_diameter=mm(5), max_round_radius=mm(1),
                   _mode=ExecutionMode.DRY_RUN)
    check("a rule set where one rule matches nothing still works", refused.status.name == "PLANNED",
          (refused.message or "")[:160])
    nothing = run2("PREP.DEFEATURE.RULE", target="Body", max_chamfer_width=mm(1), plan_only=True,
                   _mode=ExecutionMode.DRY_RUN)
    plan = artifact(nothing, "defeature_plan")
    check("a rule that matches nothing reports zero, not an error",
          plan is not None and plan["rules"][0]["matched"] == 0, str(plan and plan["rules"]))


def refusals() -> None:
    print("\n[refusals] no rule, a bad sense")
    doc, run = session()
    body = doc.addObject("Part::Feature", "Body")
    body.Shape = plate()
    doc.recompute()
    r = run("PREP.DEFEATURE.RULE", target="Body", _mode=ExecutionMode.DRY_RUN)
    check("no rule given is refused with the rule names", not r.succeeded and "max_round_radius" in (r.message or ""),
          (r.message or "")[:140])
    r = run("PREP.DEFEATURE.RULE", target="Body", max_hole_diameter=mm(3), feature_sense="sideways",
            _mode=ExecutionMode.DRY_RUN)
    check("an unknown feature_sense is refused", not r.succeeded, (r.message or "")[:140])


def main() -> None:
    one("hole", fixture_hole(), dict(max_hole_diameter=mm(5)), 1, expect_dvol=math.pi * 1.5 ** 2 * 10)
    one("rounds", fixture_rounds(), dict(max_round_radius=mm(3)), 4, expect_matched=4)
    one("rounds convex-only", fixture_rounds(), dict(max_round_radius=mm(3)), 4, sense="convex", expect_matched=4)
    one("rounds concave-only", fixture_rounds(), dict(max_round_radius=mm(3)), 0, sense="concave",
        expect_none=True)
    one("chamfer", fixture_chamfer(), dict(max_chamfer_width=mm(2)), 1, expect_dvol=30.0)
    one("chamfer concave-only", fixture_chamfer(), dict(max_chamfer_width=mm(2)), 0, sense="concave",
        expect_none=True)
    one("step", fixture_step(), dict(max_step_height=mm(2)), 1, nfaces_drop=1)
    one("boss", fixture_boss(), dict(max_boss_diameter=mm(5)), 2, expect_dvol=-math.pi * 4 * 2)
    one("boss too big", fixture_boss(), dict(max_boss_diameter=mm(3)), 0, expect_none=True)
    one("protrusion", fixture_pad(), dict(max_protrusion_height=mm(1)), 5, expect_dvol=-10 * 10 * 0.5)
    one("protrusion too tall", fixture_pad(), dict(max_protrusion_height=mm(0.2)), 0, expect_none=True)
    one("emboss", fixture_pocket(), dict(max_emboss_depth=mm(0.5)), 5, expect_dvol=10 * 10 * 0.3)
    one("emboss does not match a raised pad", fixture_pad(), dict(max_emboss_depth=mm(1)), 0, expect_none=True)
    doc, run = session()
    thin = doc.addObject("Part::Feature", "Body")
    thin.Shape = fixture_thin()
    doc.recompute()
    print("\n[aspect] long thin faces")
    r = run("PREP.DEFEATURE.RULE", target="Body", min_aspect_ratio=50, plan_only=True, _mode=ExecutionMode.DRY_RUN)
    plan = artifact(r, "defeature_plan")
    check("the four thin side faces match; the two big faces do not",
          plan is not None and plan["rules"][0]["matched"] == 4, str(plan and plan["rules"][0]["matched"]))
    combo()
    refusals()
    print()
    if _failures:
        print(f"RESULT: FAIL ({len(_failures)}): {_failures}")
    else:
        print("RESULT: PASS")


main()
