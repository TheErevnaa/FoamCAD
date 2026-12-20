# SPDX-License-Identifier: LGPL-2.1-or-later
"""PREP.PROTECT and PREP.AUTO: the protected set and Auto-Prep CFD (CF-1, CF-2, CR-11).

PREP.AUTO chains the bounded repairs that already exist -- check, heal, sew,
remove duplicates, defeature by preset -- into one reviewable operation. It adds
no geometry algorithm of its own. Each stage is the existing handler run under
its own tolerance budget, so every number in the report is that handler's
measurement and every refusal is that handler's refusal.

Three properties the stages are chained to keep:

* **Bounded.** A stage that would exceed its budget, or touch a protected face,
  is refused and reported; the others still run. Nothing is forced.
* **Honest.** `ready` is true only when the final check finds no blocking error
  and no warning. A gap, an overlap or an open shell that Auto-Prep does not
  close is listed as unresolved; it is never summarised away.
* **One step.** The stages run inside one Facade command, so Apply is one undo
  step and a preview (DRY_RUN) shows the whole run and changes nothing. The
  intermediate bodies the stages create are discarded; the original is kept
  (hidden) and the result links back to it.

It does not share topology across bodies, close openings, or infer inlets and
outlets (III.4(4)); those are separate, explicit tools.
"""

from __future__ import annotations

from dataclasses import replace

from ..cad.handlers import GeometryError, _doc, _object, _require
from ..cad.units import to_mm, to_mm2
from ..facade.dispatch import Facade, HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact, Quantity
from ..facade.params import UNSUPPORTED_OPERATION, input_error
from . import diagnose, presets, protect, review
from .handlers import (
    SUPERSEDES_PROPERTY,
    NothingToChange,
    NothingToDo,
    ProtectedRefusal,
    defeature_fillet,
    defeature_hole,
    heal,
    _face_keys,
    _locate_faces,
    remove_duplicates,
    remove_small,
    sew,
)

# ------------------------------------------------------------------ PREP.PROTECT

ACTIONS = ("add", "remove", "clear", "list")


def _region_faces(ctx: HandlerContext, base, regions) -> list[int]:
    """1-based face indices on `base` that the named semantic regions cover."""
    from ..naming.handlers import _region  # noqa: PLC0415 - semantic layer, lazily

    indices: list[int] = []
    for value in regions:
        region = _region(ctx, value)
        wanted = [
            membership for (sem_id, rev), membership in ctx.regions.memberships.items()
            if sem_id == region.sem_id
        ]
        # The membership at this revision first; an older one only when none exists.
        wanted.sort(key=lambda m: m.revision != ctx.revision.rev_id)
        found: list[int] = []
        for membership in wanted:
            for ref in membership.members:
                if ref.object_name == base.Name and ref.subelement.startswith("Face"):
                    try:
                        found.append(int(ref.subelement[4:]))
                    except ValueError:
                        continue
            if found:
                break
        if not found:
            raise GeometryError(
                f"PREP.PROTECT: region {value!r} covers no face of {base.Label}; "
                f"protect faces by index, or pick a region that lies on this body."
            )
        indices.extend(found)
    return indices


def _check_faces(operation: str, base, indices) -> list[int]:
    faces = [int(i) for i in indices]
    missing = [i for i in faces if not 1 <= i <= len(base.Shape.Faces)]
    if missing:
        raise input_error(GeometryError(
            f"{operation}: {base.Name} has {len(base.Shape.Faces)} faces; no face {missing}"))
    return faces


def add_protection(ctx: HandlerContext, base, indices, label: str = "") -> list[dict]:
    """Add the faces to `base`'s protected set; returns the entries that are new."""
    entries = protect.read(base)
    taken = max([int(str(e.get("id", "P0"))[1:] or 0) for e in entries] + [0])
    added = []
    for index in indices:
        face = base.Shape.Faces[index - 1]
        if any(protect.matches(e, face) for e in entries + added):
            continue
        taken += 1
        entry = protect.signature(face, f"Face{index}", label)
        entry["id"] = f"P{taken}"
        added.append(entry)
    if added:
        protect.write(base, entries + added)
        ctx.modified.append(EntityRef("object", base.Name))
    return added


def protect_set(ctx: HandlerContext) -> None:
    """PREP.PROTECT: declare faces and passages that repair must not modify.

    `action=add` (default) takes `faces=[n, ...]` and/or `regions=[...]`;
    `label` names them as one passage. `remove` takes the same selectors (or a
    `label`); `clear` empties the set; `list` only reports it. Every repair
    and defeature operation on the body then honours the set: implicit
    selections skip protected faces, explicit ones and any result that would
    alter them are refused with the face located.
    """
    base = _object(ctx, str(_require(ctx, "target")))
    params = ctx.command.params
    action = str(params.get("action") or "add")
    if action not in ACTIONS:
        raise input_error(GeometryError(f"PREP.PROTECT: action must be one of {ACTIONS}, got {action!r}"))
    label = str(params.get("label") or "")

    indices = list(params.get("faces") or [])
    if params.get("regions"):
        indices += _region_faces(ctx, base, params["regions"])
    indices = _check_faces("PREP.PROTECT", base, indices)

    entries = protect.read(base)
    changed: list[dict] = []
    if action == "add":
        if not indices:
            raise GeometryError("PREP.PROTECT: nothing to protect -- pass faces=[n, ...] or regions=[...]")
        changed = add_protection(ctx, base, indices, label)
        if not changed:
            raise NothingToChange("PREP.PROTECT: those faces are already protected")
    elif action in ("remove", "clear"):
        if action == "clear":
            drop = list(entries)
        else:
            if not indices and not label:
                raise GeometryError("PREP.PROTECT: remove needs faces=[...], regions=[...] or a label")
            at = {entries.index(e) for e in entries
                  if any(protect.matches(e, base.Shape.Faces[i - 1]) for i in indices)
                  or (label and e.get("label") == label)}
            drop = [entries[i] for i in sorted(at)]
        if not drop:
            raise NothingToChange("PREP.PROTECT: nothing in the protected set matches")
        protect.write(base, [e for e in entries if e not in drop])
        ctx.modified.append(EntityRef("object", base.Name))
        changed = drop

    now = protect.read(base)
    located = protect.locate(base.Shape, now)
    ctx.artifacts.append(OperationArtifact(kind="protected_set", payload={
        "target": base.Name,
        "action": action,
        "changed": [protect.describe(e) for e in changed],
        "entries": [
            dict(e, current_face=located.get(i), description=protect.describe(e))
            for i, e in enumerate(now)
        ],
    }))


# ------------------------------------------------------------------ PREP.AUTO

#: BUG-2775: the tool that closes a finding Fix All's stages leave open, named in its refusal.
#: D-B048-10: the path is the ribbon's (both tools sit in the Repair tab's Advanced menu).
_FILL_HOLES = "Repair > Advanced > Fill All Holes (PREP.FILL_HOLES) closes the openings."
NEXT_TOOL = {"GEOM.FREE_EDGES": _FILL_HOLES, "GEOM.OPEN_SHELL": _FILL_HOLES, "GEOM.NO_SOLID": _FILL_HOLES,
             "GEOM.THIN_GAP": "Repair > Advanced > Fix Topology with mode gap (PREP.FIX_TOPOLOGY) closes a thin "
                              "gap."}

#: Stage outcomes that mean "ran, changed nothing, nothing wrong".
_QUIET = {"nothing_to_do", "skipped"}


def _stage_name(ctx_stage: str) -> str:
    return {"duplicates": "PREP.REMOVE_DUPLICATES", "heal": "PREP.HEAL", "sew": "PREP.SEW",
            "holes": "PREP.DEFEATURE.HOLE", "rounds": "PREP.DEFEATURE.FILLET",
            "small_faces": "PREP.REMOVE_SMALL", "manifold": "PREP.FIX_TOPOLOGY",
            "self_intersect": "PREP.FIX_TOPOLOGY", "overlap": "PREP.FIX_TOPOLOGY"}[ctx_stage]


def _mm(value: float) -> Quantity:
    return Quantity(float(value), "mm")


# Stages that must never change how many solids the body holds (only duplicate removal may).
_KEEPS_SOLID_COUNT = {"holes", "rounds", "small_faces"}


def _run_stage(ctx: HandlerContext, stage: str, handler, params: dict, current: str):
    """Run one existing handler as a stage; (outcome, name of the body after it).

    The handler is the same function the stand-alone operation runs, called with
    the command swapped, so its budget check, protection check and review all
    apply unchanged. Its refusals are caught here and recorded, not raised: one
    stage refusing must not discard the others (10.3).
    """
    operation = _stage_name(stage)
    original = ctx.command
    created_before, artifacts_before = len(ctx.created), len(ctx.artifacts)
    outcome = {"stage": stage, "operation": operation, "status": "applied", "message": ""}
    base = _object(ctx, current)
    outcome["faces_before"] = len(base.Shape.Faces)
    try:
        ctx.command = replace(original, command_id=operation, params=dict(params, target=current))
        handler(ctx)
    except ProtectedRefusal as exc:
        outcome.update(status="refused_protected", message=str(exc))
    except (NothingToChange, NothingToDo) as exc:
        outcome.update(status="nothing_to_do", message=str(exc))
    except GeometryError as exc:
        outcome.update(status="refused", message=str(exc))
    finally:
        ctx.command = original

    new_artifacts = ctx.artifacts[artifacts_before:]
    reviews = [a.payload for a in new_artifacts if a.kind == "prep_review"]
    if reviews:
        outcome["review"] = reviews[-1]
        outcome["max_deviation_mm"] = reviews[-1]["max_deviation_mm"]
        outcome["volume_change_mm3"] = reviews[-1]["volume_change_mm3"]
        outcome["findings"] = reviews[-1]["findings"]
        if outcome["status"] == "refused" and reviews[-1]["verdict"] == "rejected_tolerance":
            outcome["status"] = "refused_budget"
    after = current
    if outcome["status"] == "applied":
        if len(ctx.created) == created_before:
            outcome.update(status="nothing_to_do", message="no new body was produced")
        else:
            after = ctx.created[-1].identifier
            outcome["faces_after"] = len(_object(ctx, after).Shape.Faces)
            solids_before = len(base.Shape.Solids)
            solids_after = len(_object(ctx, after).Shape.Solids)
            if stage in _KEEPS_SOLID_COUNT and solids_before != solids_after:
                # BUG-571: no stage may merge (or drop) distinct input solids. Discard what it made.
                names = ", ".join("%s.Solid%d" % (base.Label, i) for i in range(1, solids_before + 1))
                doc = _doc(ctx)
                for ref in ctx.created[created_before:]:
                    doc.removeObject(ref.identifier)
                    ctx.revision.body_inventory.pop(ref.identifier, None)
                del ctx.created[created_before:]
                outcome.update(
                    status="refused_merge", faces_after=outcome["faces_before"],
                    message="%s changed the solid count %d -> %d (%s); the result was discarded because "
                            "Auto-Prep never merges distinct bodies" % (operation, solids_before, solids_after, names),
                    findings=[{"id": "PREP.BODY_COUNT_CHANGED", "severity": "error",
                               "explanation": "%s would turn %d solids (%s) into %d" % (
                                   operation, solids_before, names, solids_after)}])
                after = current
    return outcome, after


def _diagnosis_summary(shape, name: str) -> dict:
    found = diagnose.analyze(shape, name, interference=1 < len(shape.Solids) <= 60)
    return {
        "classification": found.classification(),
        "valid": found.is_valid,
        "solids": found.solids,
        "faces": found.faces,
        "free_edges": found.free_edges,
        "volume_mm3": found.volume_mm3,
        "findings": [
            {"id": f.finding_id, "severity": f.severity.value, "explanation": f.explanation}
            for f in found.findings
        ],
    }


def auto_prep(ctx: HandlerContext) -> None:
    """PREP.AUTO (CF-1): check -> heal/sew -> remove duplicates -> defeature -> report."""
    params = ctx.command.params
    base = _object(ctx, str(_require(ctx, "target")))
    shape = base.Shape
    if shape.isNull() or not shape.Faces:
        raise GeometryError(f"PREP.AUTO: {base.Label} has no faces to prepare")

    key = str(params.get("preset") or presets.DEFAULT_PRESET)
    try:
        presets.preset(key)
    except ValueError as exc:
        raise input_error(GeometryError(f"PREP.AUTO: {exc}")) from None

    cfg = presets.resolve(
        key, shape.BoundBox.DiagonalLength,
        tolerance_mm=to_mm(params["tolerance"]) if params.get("tolerance") is not None
        else presets.DEFAULT_TOLERANCE_MM,
        max_hole_mm=to_mm(params["max_hole_diameter"]) if params.get("max_hole_diameter") is not None else None,
        max_fillet_mm=to_mm(params["max_fillet_radius"]) if params.get("max_fillet_radius") is not None else None,
        max_deviation_mm=to_mm(params["max_deviation"]) if params.get("max_deviation") is not None else None,
        min_face_area_mm2=to_mm2(params["min_face_area"]) if params.get("min_face_area") is not None else None,
        holes=params.get("fill_holes"), rounds=params.get("remove_rounds"),
        small_faces=params.get("remove_small_faces"),
    )

    # Protection for this run joins the body's persistent set, so the result
    # (and every later repair) keeps honouring it.
    extra = list(params.get("protect_faces") or [])
    if params.get("protect_regions"):
        extra += _region_faces(ctx, base, params["protect_regions"])
    if extra:
        add_protection(ctx, base, _check_faces("PREP.AUTO", base, extra), str(params.get("protect_label") or ""))
    entries = protect.read(base)

    stages: list[dict] = []
    before = _diagnosis_summary(shape, base.Name)
    stages.append({"stage": "check", "operation": "PREP.ANALYZE", "status": "applied",
                   "message": "%s: %d finding(s)" % (before["classification"], len(before["findings"])),
                   "findings": before["findings"]})

    tolerance = _mm(cfg["tolerance_mm"])
    repair_ceiling = _mm(cfg["repair_ceiling_mm"])
    deviation = _mm(cfg["max_deviation_mm"])
    current = base.Name
    produced: list[str] = []

    def run(stage, handler, stage_params):
        nonlocal current
        outcome, after = _run_stage(ctx, stage, handler, stage_params, current)
        stages.append(outcome)
        if after != current:
            produced.append(after)
            current = after
        return outcome

    def skip(stage, why):
        stages.append({"stage": stage, "operation": _stage_name(stage), "status": "skipped", "message": why})

    ids = {f["id"] for f in before["findings"]}
    if "GEOM.INVALID_SHAPE" in ids or "GEOM.OPEN_SHELL" in ids:
        run("heal", heal, {"tolerance": tolerance, "max_deviation": repair_ceiling})
    else:
        skip("heal", "the shape is valid and closed")

    live = _object(ctx, current).Shape
    if not live.Solids and diagnose._free_edges(live):
        run("sew", sew, {"tolerance": tolerance, "max_deviation": repair_ceiling})
    else:
        skip("sew", "no open boundary to stitch")

    run("duplicates", remove_duplicates, {})

    if cfg["holes"]:
        run("holes", defeature_hole, {
            "max_diameter": _mm(cfg["max_hole_diameter_mm"]), "keep_through": cfg["keep_through"],
            "tolerance": tolerance, "max_deviation": deviation})
    else:
        skip("holes", "the preset removes no holes")
    if cfg["rounds"]:
        run("rounds", defeature_fillet, {
            "max_radius": _mm(cfg["max_fillet_radius_mm"]),
            "tolerance": tolerance, "max_deviation": deviation})
    else:
        skip("rounds", "the preset keeps rounds")
    if cfg["small_faces"]:
        small = {"tolerance": tolerance, "max_deviation": deviation}
        if cfg["min_face_area_mm2"] is not None:
            small["min_area"] = Quantity(cfg["min_face_area_mm2"], "mm^2")
        run("small_faces", remove_small, small)
    else:
        skip("small_faces", "small-face removal is switched off")

    # ---- one result: discard the intermediates, keep the original and the last
    doc = _doc(ctx)
    final = _object(ctx, current)
    if produced:
        final.Label = str(params.get("name") or "Prepared")
        if hasattr(final, SUPERSEDES_PROPERTY):
            setattr(final, SUPERSEDES_PROPERTY, base)
        for name in reversed(produced[:-1]):
            doc.removeObject(name)
            ctx.revision.body_inventory.pop(name, None)
        survivors = {obj.Name for obj in doc.Objects}
        ctx.created[:] = [ref for ref in ctx.created if ref.identifier == final.Name]
        seen = set()
        ctx.modified[:] = [
            ref for ref in ctx.modified
            if ref.identifier in survivors and not (ref.identifier in seen or seen.add(ref.identifier))
        ]
        protect.carry(base, final, entries)

    result_shape = final.Shape
    unresolved = review.unresolved(result_shape, final.Name)
    after_summary = _diagnosis_summary(result_shape, final.Name)
    broken = protect.violations(entries, result_shape) if entries else []
    ready, reasons = presets.is_ready(unresolved, protected_intact=not broken)
    for stage in stages:
        if stage["status"] == "refused_merge":
            ready = False
            reasons.append("PREP.BODY_COUNT_CHANGED: %s" % stage["message"])

    changed = bool(produced)
    summary = {
        "schema": "foamcad.autoprep.v1",
        "preset": cfg["preset"],
        "target": base.Name,
        "result": final.Name if produced else None,
        "original_retained": base.Name,
        "changed": changed,
        "ready": ready,
        "not_ready_because": reasons,
        "parameters": {k: v for k, v in cfg.items() if k != "preset"},
        "before": {k: before[k] for k in ("classification", "valid", "solids", "faces", "free_edges", "volume_mm3")},
        "after": {k: after_summary[k] for k in ("classification", "valid", "solids", "faces", "free_edges", "volume_mm3")},
        "stages": stages,
        "unresolved": unresolved,
        "protected": {"entries": len(entries), "intact": not broken,
                      "violations": [protect.describe(e) for e in broken]},
        "excluded": ["share topology", "auto-close openings", "inlet/outlet inference"],
    }
    ctx.artifacts.append(OperationArtifact(kind="autoprep_report", payload=summary))
    if not ready:
        ctx.warnings.append(
            "PREP.AUTO: not ready -- %d unresolved: %s" % (len(reasons), "; ".join(r.split(":")[0] for r in reasons)))
    if not changed:
        ctx.warnings.append("PREP.AUTO: no further changes -- every stage found nothing to do or was refused.")


def prep_fix(ctx: HandlerContext) -> None:
    """PREP.FIX (CF-2): fix the findings Check reports -- all of them, or the ids given.

    The Repair tab's Check lists PREP.ANALYZE's findings; "Fix" on one finding and "Fix all"
    are this operation with one id or none.  Each fixable finding maps to one existing stage
    (`checkfix.FIX_STAGE`: heal, sew, remove small faces), run as PREP.AUTO runs it -- the same
    handler under its own budget, refusals recorded, not raised -- inside one command, so Apply is
    one undo step and a preview shows the result and changes nothing.  What no stage answers
    (overlap, gap, self-intersection, several bodies) stays in the report as unresolved.
    """
    from . import checkfix  # noqa: PLC0415

    params = ctx.command.params
    base = _object(ctx, str(_require(ctx, "target")))
    shape = base.Shape
    if shape.isNull() or not shape.Faces:
        raise GeometryError(f"PREP.FIX: {base.Label} has no faces to fix")

    feature_mm = to_mm(params["min_feature"]) if params.get("min_feature") is not None else None
    before = diagnose.analyze(shape, base.Name, interference=(0 < len(shape.Solids) <= 60) or (not shape.Solids and bool(shape.Shells)),
                              min_feature_mm=feature_mm)
    before_payload = before.to_dict()
    fixable = checkfix.fixable(before_payload["findings"])
    asked = params.get("findings")
    # A2-08: `instances` / `exclude` limit a finding to some of its instances (Check's k of n).
    limits = {}
    if params.get("instances") or params.get("exclude"):
        try:
            limits = checkfix.select_instances(before_payload["findings"], params.get("instances"),
                                               params.get("exclude"))
            named = sorted({fid for fid, _ in checkfix._pairs(params.get("instances"))})
        except ValueError as exc:
            raise input_error(GeometryError(f"PREP.FIX: {exc}")) from None
        if named and asked:
            listed = [str(a) for a in (asked if isinstance(asked, (list, tuple)) else [asked])]
            stray = [fid for fid in named if fid not in listed]
            if stray:
                raise input_error(GeometryError(
                    f"PREP.FIX: instances name {', '.join(stray)}, which findings does not list"))
        asked = asked or named
    if asked:
        asked = [str(a) for a in (asked if isinstance(asked, (list, tuple)) else [asked])]
        try:
            stages_wanted = checkfix.stages_for(asked)
        except ValueError as exc:
            raise input_error(GeometryError(f"PREP.FIX: {exc}")) from None
        present = {f["stage"] for f in fixable if f["id"] in asked}
        stages_wanted = [s for s in stages_wanted if s in present]
        if not stages_wanted:
            raise NothingToDo(f"PREP.FIX: {', '.join(asked)} is not a finding of {base.Name}; nothing to fix")
    else:
        stages_wanted = [s for s in checkfix.STAGE_ORDER if s in {f["stage"] for f in fixable}]
        if not stages_wanted:
            raise NothingToDo(f"PREP.FIX: {base.Name} has no finding with an automatic fix; nothing to do")
    if limits:
        active = {f["id"] for f in fixable if (not asked or f["id"] in asked)
                  and not (f["id"] in limits and not limits[f["id"]]["fix"])}
        stages_wanted = [s for s in stages_wanted if s in {checkfix.FIX_STAGE[fid] for fid in active}]
        if not stages_wanted:
            raise NothingToDo(f"PREP.FIX: every instance asked for on {base.Name} is excluded; nothing to fix")
        try:
            checkfix.check_limits(before_payload["findings"], stages_wanted, limits, active,
                                  edge_pass=params.get("min_feature") is not None)
        except checkfix.WholeBodyFix as exc:
            raise input_error(GeometryError(f"PREP.FIX: {exc}"), UNSUPPORTED_OPERATION) from None

    tolerance = _mm(to_mm(params["tolerance"]) if params.get("tolerance") is not None
                    else presets.DEFAULT_TOLERANCE_MM)
    ceiling = _mm(to_mm(params["max_deviation"]) if params.get("max_deviation") is not None
                  else presets.REPAIR_CEILING_FACTOR * to_mm(tolerance))
    entries = protect.read(base)
    from .repair_extra import fix_topology  # noqa: PLC0415

    handlers = {"heal": heal, "sew": sew, "small_faces": remove_small, "manifold": fix_topology,
                "self_intersect": fix_topology, "overlap": fix_topology}
    stage_params = {
        "heal": {"tolerance": tolerance, "max_deviation": ceiling},
        "sew": {"tolerance": tolerance, "max_deviation": ceiling},
        "small_faces": {"tolerance": tolerance, "max_deviation": ceiling},
    }
    if feature_mm is not None:  # R4-m59: the one number drives the small-feature stage
        stage_params["small_faces"]["min_feature"] = _mm(feature_mm)
    for stage, extra in checkfix.STAGE_PARAMS.items():
        stage_params[stage] = dict(extra, tolerance=tolerance, max_deviation=ceiling)
    sliver = limits.get("GEOM.SLIVER_FACES")
    if sliver is not None:
        # A2-08: the face pass takes only the chosen slivers (or every face but the ones left alone),
        # located by centre and area in whatever body an earlier stage left.  check_limits already
        # refused a whole-body edge pass, so a minimum feature is passed as the face area alone.
        indices = sorted(int(e[4:]) for e in sliver["fix" if sliver["only"] else "leave"])
        sliver_keys = (sliver["only"], _face_keys(shape, indices))
        if feature_mm is not None:
            stage_params["small_faces"].pop("min_feature", None)
            stage_params["small_faces"]["min_area"] = Quantity(feature_mm * feature_mm, "mm^2")
    stages: list[dict] = []
    current, produced = base.Name, []
    for stage in stages_wanted:
        if stage == "small_faces" and sliver is not None:
            live = _object(ctx, current).Shape
            found = set(_locate_faces(live, sliver_keys[1]))
            stage_params[stage]["faces"] = sorted(found if sliver_keys[0]
                                                  else set(range(1, len(live.Faces) + 1)) - found)
        outcome, after = _run_stage(ctx, stage, handlers[stage], stage_params[stage], current)
        stages.append(outcome)
        if after != current:
            produced.append(after)
            current = after

    doc = _doc(ctx)
    final = _object(ctx, current)
    if produced:
        final.Label = str(params.get("name") or "Fixed")
        if hasattr(final, SUPERSEDES_PROPERTY):
            setattr(final, SUPERSEDES_PROPERTY, base)
        for name in reversed(produced[:-1]):
            doc.removeObject(name)
            ctx.revision.body_inventory.pop(name, None)
        survivors = {obj.Name for obj in doc.Objects}
        ctx.created[:] = [ref for ref in ctx.created if ref.identifier == final.Name]
        seen = set()
        ctx.modified[:] = [
            ref for ref in ctx.modified
            if ref.identifier in survivors and not (ref.identifier in seen or seen.add(ref.identifier))
        ]
        protect.carry(base, final, entries)
    elif params.get("refuse_unchanged"):
        # BUG-2623: Fix All asks for this instead of a DRY_RUN first (that ran every stage twice, the first time on
        # the GUI thread). Nothing was produced, so the body is the one analysed before: no second analysis.
        remaining = sorted({str(f["id"]) for f in before_payload["findings"]
                            if f["severity"] in ("warning", "blocking_error")})
        tail = f" Still open after trying: {', '.join(remaining[:4])}." if remaining else ""
        # BUG-2775: name the tool that fixes what Fix All's stages could not, once per tool.
        pointers = list(dict.fromkeys(NEXT_TOOL[i] for i in remaining if i in NEXT_TOOL))
        tail += "".join(f" {p}" for p in pointers)
        raise NothingToChange(f"PREP.FIX: nothing to fix on {base.Name} -- every automatic stage found nothing "
                              f"to do or was refused.{tail}")

    after_payload = diagnose.analyze(
        final.Shape, final.Name, interference=(0 < len(final.Shape.Solids) <= 60) or (not final.Shape.Solids and bool(final.Shape.Shells)),
        min_feature_mm=feature_mm).to_dict()
    after_card = checkfix.scorecard(after_payload)
    ctx.artifacts.append(OperationArtifact(kind="fix_report", payload={
        "schema": "foamcad.fix.v1",
        "target": base.Name,
        "result": final.Name if produced else None,
        "original_retained": base.Name,
        "changed": bool(produced),
        "requested": list(asked) if asked else "all",
        "limited": {fid: {"fix": sorted(e or "" for e in lim["fix"]), "leave": sorted(e or "" for e in lim["leave"])}
                    for fid, lim in limits.items()},
        "stages": stages,
        "before": checkfix.scorecard(before_payload),
        "after": after_card,
        "remaining": [f for f in after_payload["findings"]
                      if f["severity"] in ("warning", "blocking_error")],
    }))
    if not produced:
        ctx.warnings.append("PREP.FIX: nothing changed -- every stage found nothing to do or was refused.")
    elif not after_card["ready_for_export"]:
        ctx.warnings.append(
            f"PREP.FIX: not ready for export -- {after_card['blockers']} blocker(s), "
            f"{after_card['warnings']} warning(s) remain.")


HANDLERS = {
    "PREP.PROTECT": protect_set,
    "PREP.AUTO": auto_prep,
    "PREP.FIX": prep_fix,
}


def register_all(facade: Facade) -> list[str]:
    for operation_id, handler in HANDLERS.items():
        facade.register(operation_id, handler)
    return sorted(HANDLERS)
