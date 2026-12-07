# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Python-side state a worker facade needs, and what it hands back (PLAN-019 P3, design 3.4).

The document travels as change sets (`foamcad.replica`). Everything else a handler can see lives in
`HandlerContext`: the head revision (`body_inventory`, `measurements`, ...) and the region table. This module
turns that into JSON and back:

  `export_state(facade)`        master -> worker, with each task: the head revision row, the head's region
                                 names (`revision.persistence.head_state`), its blocking findings.
  `build_facade(state, doc)`    worker: a `Facade` whose graph is a one-revision stub at that head.
  `export_outcome(...)`         worker -> master: the child revision's inventory delta, the new names, the
                                 journal facts.

Pure Python (no FoamApp import): it receives the document as an argument.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from ..revision.model import ArtifactStatus, Revision, RevisionGraph, RevisionStatus, SoftwareStamp, SourceAsset
from ..semantic.ids import SemanticId


def _json_clean(value):
    """Round-trip through JSON so the state is plain data (inventory entries may hold tuples)."""
    return json.loads(json.dumps(value, sort_keys=True))


def revision_row(revision: Revision) -> dict:
    return _json_clean(revision.to_dict())


def revision_from_row(row: dict, *, status: RevisionStatus | None = None) -> Revision:
    row = dict(row)
    for key in ("rev_id", "parent", "publication"):
        row[key] = SemanticId.parse(row[key]) if row.get(key) else None
    row["status"] = status or RevisionStatus(row["status"])
    row["validation_status"] = ArtifactStatus(row["validation_status"])
    row["software"] = SoftwareStamp.from_dict(row["software"]) if row.get("software") else None
    row["source_assets"] = [SourceAsset(**a) for a in row.get("source_assets", [])]
    row["operations"] = [SemanticId.parse(v) for v in row.get("operations", [])]
    return Revision(**row)


def inventory_delta(inventory: dict, base: dict) -> dict:
    """What `inventory` changed against `base`: entries set and names removed (as `agent.persistence` stores it)."""
    missing = object()
    return {"set": {n: copy.deepcopy(e) for n, e in inventory.items() if base.get(n, missing) != e},
            "removed": sorted(n for n in base if n not in inventory)}


def apply_inventory_delta(inventory: dict, delta: dict) -> dict:
    removed = set(delta.get("removed", ()))
    out = {n: e for n, e in inventory.items() if n not in removed}
    out.update(copy.deepcopy(delta.get("set", {})))
    return out


# -- master -> worker ----------------------------------------------------------------------------------------
def export_state(facade) -> dict:
    """The mirror of `facade` that a worker needs. Sent with every task (first version; design Q5)."""
    from ..revision.persistence import head_state  # noqa: PLC0415

    head = facade.head
    revision = facade._graph.get(head)
    policy = facade._policy
    return {
        "head": str(head),
        "head_row": revision_row(revision),
        "regions": head_state(facade._regions, head),
        "region_history": _older_members(facade._regions, head),
        "blocking":sorted([fid, entity] for fid, entity in facade._blocking_by_revision.get(head, ())),
        "semantic_origin": facade._semantic_origin,
        "policy": {"profile": policy.profile.value, "mode": policy.mode.value},
    }


def _older_members(table, head) -> list:
    """2D.4: the distinct member lists a region had at earlier revisions, oldest kept first.

    A handler may fall back to an older membership when the head's is empty or does not cover a body
    (`prep.auto._region_faces`: Auto-Prep protecting a region after an earlier run left it unmapped). The worker's
    stub graph has no history, so without these a worker run refused what the in-process run did. Only distinct
    member lists travel: a carried membership repeats its parent's.
    """
    from ..revision.persistence import _encode_ref  # noqa: PLC0415

    seen, out = set(), []
    for (sem_id, revision), membership in table.memberships.items():
        if revision == head or not membership.members or sem_id not in table.regions:
            continue
        key = (str(sem_id), tuple(str(ref) for ref in membership.members))
        if key in seen:
            continue
        seen.add(key)
        out.append({"sem_id": str(sem_id), "revision": str(revision),
                    "members": [_encode_ref(ref) for ref in membership.members]})
    return out


def _restore_older_members(table, entries) -> None:
    from ..revision.persistence import _decode_ref  # noqa: PLC0415

    for entry in entries or ():
        sem_id = SemanticId.parse(entry["sem_id"])
        if sem_id not in table.regions:      # restored after the head's names: a region gone since is not revived
            continue
        target = table.membership(sem_id, SemanticId.parse(entry["revision"]))
        for ref in entry["members"]:
            target.add(_decode_ref(ref))


_CAPABILITIES = []


def _capabilities():
    if not _CAPABILITIES:
        from ..capability import CapabilityRegistry  # noqa: PLC0415
        _CAPABILITIES.append(CapabilityRegistry.from_csv())
    return _CAPABILITIES[0]


def families():
    from .. import cad, cfd, direct, naming, param, prep, publish  # noqa: PLC0415
    return (cad, cfd, direct, naming, param, prep, publish)


def build_facade(state: dict, document: Any, *, register=None):
    """A worker `Facade` over `document` standing at the master's head (a stub graph, no history)."""
    from ..capability.modes import BuildProfile, OperatingMode, resolve  # noqa: PLC0415
    from ..revision.persistence import restore_head_state  # noqa: PLC0415
    from ..semantic.region import RegionTable  # noqa: PLC0415
    from ..facade.dispatch import Facade  # noqa: PLC0415

    head = SemanticId.parse(state["head"])
    graph = RevisionGraph()
    graph._revisions.clear()
    graph._children.clear()
    revision = revision_from_row(state["head_row"], status=RevisionStatus.COMMITTED)
    revision.parent = None  # the stub has no history; the worker's child records the real head as its parent
    graph._revisions[head] = revision
    graph._children[head] = []
    graph._root = graph._head = head
    regions = RegionTable()
    restore_head_state(regions, state["regions"], head)
    _restore_older_members(regions, state.get("region_history"))
    facade = Facade(graph=graph, regions=regions, capabilities=_capabilities(), document=document,
                    policy=resolve(BuildProfile(state["policy"]["profile"]), OperatingMode(state["policy"]["mode"])))
    facade._blocking_by_revision[head] = frozenset((f, e) for f, e in state.get("blocking", ()))
    facade._semantic_origin = state.get("semantic_origin")
    for family in (register or families()):
        family.register_all(facade)
    return facade


# -- worker -> master ----------------------------------------------------------------------------------------
def export_outcome(facade, command, result, head_state_before: str) -> dict:
    """What the master needs to adopt `result`: the child revision as a delta, the names, the journal facts."""
    from ..revision.persistence import head_state  # noqa: PLC0415

    entries = list(facade.journal)
    entry = entries[-1] if entries else None
    out = {"journal": {"status": entry.status if entry else result.status.value,
                       "note": entry.note if entry else "",
                       "key": bool(entry.idempotency_key) if entry else False,
                       "own_revision": bool(entry and result.new_revision is not None
                                            and entry.revision == result.new_revision)},
           "semantic_origin": facade._semantic_origin, "child": None}
    child_id = result.new_revision
    if child_id is not None and child_id in facade._graph:
        child = facade._graph.get(child_id)
        parent = facade._graph.get(child.parent)
        row = revision_row(child)
        row.pop("body_inventory")
        out["child"] = {
            "row": row,
            "inventory": inventory_delta(child.body_inventory, parent.body_inventory),
            "regions": head_state(facade._regions, child_id),
            "regions_before": head_state_before,
        }
    return out
