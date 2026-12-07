# SPDX-License-Identifier: LGPL-2.1-or-later
"""SEMANTIC.REFERENCES.CHECK / .REPAIR (CR-03, Q14).

The facade face of ``semantic/identity.py`` for named regions (CFD tags).

CHECK is a query: it compares every stored region member against the faces the
document has now and returns a mapping preview (SAME / MOVED / SPLIT / MERGED /
RESHAPED / AMBIGUOUS / LOST, each with a confidence and its candidate faces).
Nothing is changed; a tag whose face was split is reported, never renamed.

REPAIR applies decisions, as one command (so one undo step):

  * members classified SAME or MOVED are refreshed in place (``auto_safe``);
  * for every other member the caller must choose, per region, ``accept`` (the
    named candidate faces become the members), ``reject`` (the stale members are
    dropped), or ``keep_dangling`` (the old members stay, the region is marked
    for review and blocks publication). A member without a decision is left
    exactly as it was and reported as undecided.

Ambiguous, reshaped and lost references can only be accepted with explicit
candidate keys taken from the CHECK preview.
"""

from __future__ import annotations

import dataclasses

from ..facade.dispatch import HandlerContext, document_signatures
from ..facade.envelope import OperationArtifact
from ..semantic.identity import RefStatus, ReferenceRecord, classify_references, face_extras, lookalike_offsets
from ..semantic.region import RegionStatus, ReviewState, SemanticRegion, TopologicalEntityRef
from .handlers import NamingError, _locked, _impact, _region, _revision

DISPOSITIONS = ("accept", "reject", "keep_dangling")
DANGLING_TAG = "identity:dangling"

#: Worst-first order used to summarise a region with several members.
_SEVERITY = (RefStatus.LOST, RefStatus.AMBIGUOUS, RefStatus.RESHAPED, RefStatus.SPLIT, RefStatus.MERGED,
             RefStatus.MOVED, RefStatus.SAME)


def with_peers(signature, all_signatures):
    """BUG-1601: record the repeat pattern (offsets to look-alike faces) with the signature.

    ``all_signatures`` is every live face signature; ``signature`` must be one of its values (the face
    itself is skipped by identity). Without it the reference is stored as before (``peers`` None).
    """
    if signature is None or not all_signatures:
        return signature
    return dataclasses.replace(signature, peers=lookalike_offsets(signature, list(all_signatures)))


def enrich_signature(document, ref: TopologicalEntityRef, signature, all_signatures=None):
    """Attach bbox, mapped name and (given ``all_signatures``) the repeat pattern, if readable."""
    if signature is None or not ref.subelement:
        return signature
    peers = with_peers(signature, all_signatures).peers if all_signatures else None
    if document is None and peers is None:
        return signature
    getter = getattr(document, "getObject", None)
    obj = getter(ref.object_name) if getter is not None else None  # a document double carries no shapes
    shape = getattr(obj, "Shape", None) if obj is not None else None
    bbox, mapped = face_extras(shape, ref.subelement) if shape is not None else (None, "")
    if bbox is None and not mapped and peers is None:
        return signature
    extra = {"bbox": bbox, "mapped_name": mapped} if (bbox is not None or mapped) else {}
    if peers is not None:
        extra["peers"] = peers
    return dataclasses.replace(signature, **extra)


def _live(ctx: HandlerContext) -> dict:
    # None means "no faces at all": every reference is then LOST, not unreadable.
    return document_signatures(ctx.document) or {}


def _split_key(key: str) -> TopologicalEntityRef:
    doc, _, rest = key.partition("#")
    obj, _, sub = rest.rpartition(".")
    return TopologicalEntityRef(obj, sub, doc)


def _regions(ctx: HandlerContext):
    wanted = ctx.command.params.get("region")
    if wanted not in (None, ""):
        return [_region(ctx, wanted)]
    return [r for r in ctx.regions.regions.values() if not r.is_interface]


def _collect(ctx: HandlerContext, regions):
    """Records for every face member of ``regions`` in the current revision."""
    revision = _revision(ctx)
    records, by_region = [], {}
    for region in regions:
        membership = ctx.regions.memberships.get((region.sem_id, revision))
        if membership is None:
            continue
        for ref in membership.members:
            if not ref.subelement:
                continue  # whole-object (volume) members have no face to track
            key = str(ref)
            sig = membership.signatures.get(key)
            record = ReferenceRecord(key=key, signature=sig, owner=str(region.sem_id),
                                     peers=getattr(sig, "peers", None))
            records.append(record)
            by_region.setdefault(region.sem_id, []).append(record)
    return records, by_region


def _evaluate(ctx: HandlerContext, regions):
    records, by_region = _collect(ctx, regions)
    live = _live(ctx)
    resolved = {}
    # One classification over every record so a face claimed by one reference is
    # not also offered as a fragment of another.
    for res in classify_references(records, live):
        resolved[(res.record.owner, res.record.key)] = res
    return live, by_region, resolved


def _worst(results) -> str:
    present = {r.status for r in results}
    for status in _SEVERITY:
        if status in present:
            return status.value
    return "empty"


def _preview(ctx, regions, by_region, resolved) -> dict:
    entries, counts = [], {s.value: 0 for s in RefStatus}
    for region in regions:
        records = by_region.get(region.sem_id, [])
        if not records:
            continue
        results = [resolved[(str(region.sem_id), r.key)] for r in records]
        for r in results:
            counts[r.status.value] += 1
        entries.append({
            "sem_id": str(region.sem_id),
            "display_name": region.display_name,
            "role": region.role.value,
            "critical": region.is_critical,
            "status": _worst(results),
            "dangling": DANGLING_TAG in region.tags,
            "needs_decision": any(not r.safe_to_apply for r in results),
            "members": [r.to_dict() for r in results],
        })
    return {"regions": entries, "counts": counts,
            "needs_decision": sum(1 for e in entries if e["needs_decision"])}


def references_check(ctx: HandlerContext) -> None:
    """SEMANTIC.REFERENCES.CHECK: mapping preview for stored face references. Changes nothing."""
    regions = _regions(ctx)
    _live_sigs, by_region, resolved = _evaluate(ctx, regions)
    payload = _preview(ctx, regions, by_region, resolved)
    ctx.artifacts.append(OperationArtifact(kind="reference_identity", payload=payload))
    if payload["needs_decision"]:
        ctx.warnings.append(
            f"{payload['needs_decision']} region(s) hold references that no longer match their faces "
            f"({', '.join(f'{k}={v}' for k, v in payload['counts'].items() if v and k not in ('same', 'moved'))}). "
            f"Nothing was reassigned; decide with SEMANTIC.REFERENCES.REPAIR."
        )


def _refresh_member(ctx, membership, old_ref, new_key, live):
    new_ref = _split_key(new_key)
    new_ref = TopologicalEntityRef(new_ref.object_name, new_ref.subelement,
                                   old_ref.document_name or new_ref.document_name)
    signature = enrich_signature(ctx.document, new_ref, live.get(new_key), live.values())
    if new_ref != old_ref:
        index = membership.members.index(old_ref)
        membership.remove(old_ref)
        if new_ref not in membership.members:
            membership.members.insert(index, new_ref)
    membership.signatures[str(new_ref)] = signature
    return new_ref


def _member_decisions(ctx, region, unsafe, spec) -> dict:
    """{member key: (decision, candidate keys)} for the stale members the caller decided.

    ``spec`` is ``{'decision', 'candidates'}`` for the whole region, and/or ``{'members': {key: {...}}}`` to
    decide members one by one (the panel does); a member's own entry wins over the region's.
    """
    if spec is None:
        return {}
    if not isinstance(spec, dict):
        raise NamingError(f"{ctx.command.command_id}: the disposition for {region.display_name!r} must be a mapping")
    per_member = spec.get("members") or {}
    if not isinstance(per_member, dict):
        raise NamingError(f"{ctx.command.command_id}: 'members' for {region.display_name!r} must be {{face key: {{decision, candidates}}}}")
    stale = {r.key for r in unsafe}
    for key in per_member:
        if key not in stale:
            raise NamingError(f"{ctx.command.command_id}: {key!r} is not a stale member of {region.display_name!r}; "
                              f"stale members are {sorted(stale)}")

    def parse(entry, where):
        decision = str(entry.get("decision", "")).strip().lower()
        if decision not in DISPOSITIONS:
            raise NamingError(f"{ctx.command.command_id}: decision for {where} must be one of {DISPOSITIONS}, got {decision!r}")
        return decision, list(entry.get("candidates") or [])

    default = parse(spec, repr(region.display_name)) if ("decision" in spec or not per_member) else None
    out = {}
    for res in unsafe:
        if res.key in per_member:
            out[res.key] = parse(per_member[res.key], repr(res.key))
        elif default is not None:
            out[res.key] = default
    return out


def references_repair(ctx: HandlerContext) -> None:
    """SEMANTIC.REFERENCES.REPAIR: apply the user's disposition for stale references."""
    params = ctx.command.params
    auto_safe = params.get("auto_safe", True)
    dispositions = params.get("dispositions") or {}
    if not isinstance(dispositions, dict):
        raise NamingError(f"{ctx.command.command_id}: dispositions must be {{region id: {{decision, candidates}}}}")
    regions = _regions(ctx)
    live, by_region, resolved = _evaluate(ctx, regions)
    revision = _revision(ctx)

    known = {str(r.sem_id): r for r in regions}
    for rid in dispositions:
        if rid not in known:
            raise NamingError(f"{ctx.command.command_id}: disposition names {rid!r}, which is not a region with face members")

    applied, undecided = [], []
    for region in regions:
        records = by_region.get(region.sem_id, [])
        if not records:
            continue
        results = [resolved[(str(region.sem_id), r.key)] for r in records]
        membership = ctx.regions.membership(region.sem_id, revision)
        unsafe = [r for r in results if not r.safe_to_apply]
        rid = str(region.sem_id)
        spec = dispositions.get(rid)

        if auto_safe:
            for res in (r for r in results if r.safe_to_apply):
                old_ref = next(m for m in membership.members if str(m) == res.key)
                new_key = res.candidates[0].key
                if new_key != res.key or res.status is RefStatus.MOVED:
                    _locked(ctx, region)
                    _refresh_member(ctx, membership, old_ref, new_key, live)
                    applied.append({"region": rid, "key": res.key, "action": "refreshed", "to": new_key})
        if not unsafe:
            continue
        decided = _member_decisions(ctx, region, unsafe, spec)
        pending = [r for r in unsafe if r.key not in decided]
        if not decided:
            undecided.extend({"region": rid, "key": r.key, "status": r.status.value} for r in unsafe)
            continue

        _locked(ctx, region)
        was = region.review_state.value
        replacements = {}
        for res in unsafe:
            decision, chosen = decided.get(res.key, (None, []))
            if decision != "accept":
                continue
            offered = [c.key for c in res.candidates]
            if res.status is RefStatus.LOST or not offered:
                raise NamingError(f"{ctx.command.command_id}: {res.key} is lost; there is nothing to accept. Reject it, keep it dangling, or re-tag.")
            pick = [k for k in chosen if k in offered]
            if res.status in (RefStatus.SPLIT, RefStatus.MERGED) and not chosen:
                pick = offered  # every fragment of a split, the merged face of a merge: unambiguous by construction
            if not pick:
                raise NamingError(
                    f"{ctx.command.command_id}: {res.key} is {res.status.value}; name the candidate(s) to accept "
                    f"from {offered} in dispositions[{rid!r}]['candidates']")
            replacements[res.key] = pick
        for old_key, picks in replacements.items():
            old_ref = next(m for m in membership.members if str(m) == old_key)
            index = membership.members.index(old_ref)
            membership.remove(old_ref)
            for offset, key in enumerate(picks):
                ref = _split_key(key)
                ref = TopologicalEntityRef(ref.object_name, ref.subelement, old_ref.document_name or ref.document_name)
                if ref in membership.members:
                    continue
                membership.members.insert(index + offset, ref)
                membership.signatures[str(ref)] = enrich_signature(ctx.document, ref, live.get(key), live.values())
            applied.append({"region": rid, "key": old_key, "action": "accepted", "to": picks})
        rejected = [r for r in unsafe if decided.get(r.key, (None,))[0] == "reject"]
        for res in rejected:
            old_ref = next(m for m in membership.members if str(m) == res.key)
            membership.remove(old_ref)
            applied.append({"region": rid, "key": res.key, "action": "rejected"})
        kept = [r for r in unsafe if decided.get(r.key, (None,))[0] == "keep_dangling"]
        for res in kept:
            applied.append({"region": rid, "key": res.key, "action": "kept_dangling"})
        undecided.extend({"region": rid, "key": r.key, "status": r.status.value} for r in pending)

        if kept:
            region.tags = frozenset(region.tags | {DANGLING_TAG})
            membership.status = RegionStatus.STALE
            region.review_state = ReviewState.PENDING_REVIEW
            _impact(ctx, region, "review_required", "identity repair: stale references kept dangling")
        elif pending:
            _impact(ctx, region, "modified", "identity repair: some stale references decided, others still undecided")
        else:
            region.tags = frozenset(region.tags - {DANGLING_TAG})
            if not membership.members:
                membership.status = RegionStatus.UNMAPPED
                region.review_state = ReviewState.INVALIDATED
                _impact(ctx, region, "modified", "identity repair: stale references rejected")
                if region.is_published:
                    ctx.warnings.append(f"{region.display_name!r} now has no members and blocks publication (12.16) until re-tagged.")
            elif rejected:
                membership.status = RegionStatus.PARTIALLY_UNMAPPED
                _impact(ctx, region, "modified", "identity repair: stale references rejected")
            else:
                membership.status = RegionStatus.CURRENT
                if region.review_state in (ReviewState.PENDING_REVIEW, ReviewState.INVALIDATED):
                    region.review_state = ReviewState.REVIEWED_OK
                _impact(ctx, region, "modified", f"identity repair: accepted candidate(s); review {was} -> {region.review_state.value}")

    ctx.artifacts.append(OperationArtifact(kind="reference_repair", payload={
        "applied": applied, "undecided": undecided, "reviewer": str(ctx.command.actor.value)}))
    if undecided:
        ctx.warnings.append(f"{len(undecided)} stale reference(s) have no disposition and were left unchanged.")


HANDLERS = {
    "SEMANTIC.REFERENCES.CHECK": references_check,
    "SEMANTIC.REFERENCES.REPAIR": references_repair,
}
