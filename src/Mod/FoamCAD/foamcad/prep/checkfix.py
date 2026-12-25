"""Check -> Fix: which repair answers which finding, and the export scorecard (CF-2).

Pure data and arithmetic over a `diagnose` payload (`Diagnosis.to_dict()`): nothing here
touches a shape.  The Repair tab's Check lists the findings; each fixable one carries the
stage that answers it, so "Fix" on one finding and "Fix all" are the same PREP.FIX call with
a different id list.  The scorecard is a geometry-readiness verdict for export and hand-off.
FoamCAD does not mesh, so it claims nothing about mesh quality.
"""
from __future__ import annotations

#: finding id -> the PREP.FIX stage that answers it (the stage names of prep.auto).
FIX_STAGE = {
    "GEOM.INVALID_SHAPE": "heal",
    "GEOM.OPEN_SHELL": "heal",
    "GEOM.FREE_EDGES": "sew",
    "GEOM.NO_SOLID": "sew",
    "GEOM.SLIVER_FACES": "small_faces",
    "GEOM.SHORT_EDGES": "small_faces",
    # wave D1: the topology findings that used to be detect-only.
    "GEOM.NON_MANIFOLD": "manifold",
    "GEOM.SELF_INTERSECT": "self_intersect",
    "GEOM.OVERLAP": "overlap",
}

#: the order the stages run in: heal first, then re-cut the topology, then stitch, then drop small
#: features.  (A thin gap between bodies is not here: closing it moves a body, so it stays an
#: explicit PREP.FIX_TOPOLOGY mode=gap with the largest gap to close.)
STAGE_ORDER = ("heal", "manifold", "self_intersect", "overlap", "sew", "small_faces")

STAGE_OPERATION = {"heal": "PREP.HEAL", "sew": "PREP.SEW", "small_faces": "PREP.REMOVE_SMALL",
                   "manifold": "PREP.FIX_TOPOLOGY", "self_intersect": "PREP.FIX_TOPOLOGY",
                   "overlap": "PREP.FIX_TOPOLOGY"}

#: parameters a stage always passes to its operation (the topology tool is one op with a mode).
STAGE_PARAMS = {"manifold": {"mode": "non_manifold"}, "self_intersect": {"mode": "self_intersection"},
                "overlap": {"mode": "overlap"}}

#: severity levels, worst first, as PREP.ANALYZE names them.
SEVERITY_LEVELS = ("blocking_error", "warning", "recommendation", "information")

#: scorecard rows: (key, label, finding-id prefixes it covers)
SCORE_ROWS = (
    ("valid", "Valid shape", ("GEOM.INVALID_SHAPE", "GEOM.EMPTY", "GEOM.ZERO_VOLUME")),
    ("closed", "Closed solid", ("GEOM.NO_SOLID", "GEOM.OPEN_SHELL", "GEOM.FREE_EDGES", "GEOM.NON_MANIFOLD")),
    ("clean", "No sliver faces or tiny edges", ("GEOM.SLIVER_FACES", "GEOM.SHORT_EDGES")),
    ("interference", "No overlap, gap or self-intersection",
     ("GEOM.SELF_INTERSECT", "GEOM.OVERLAP", "GEOM.OVERLAP_UNCHECKED", "GEOM.THIN_GAP")),
    ("scale", "Plausible size", ("SCALE.",)),
    ("single", "One body", ("GEOM.MULTIPLE_SOLIDS",)),
)

NOTE = ("Geometry readiness for export or hand-off only: FoamCAD does not mesh, so nothing here "
        "says anything about mesh quality.")

_BLOCKING = ("blocking", "blocking_error", "error")


def fixable(findings: list[dict]) -> list[dict]:
    """The findings a PREP.FIX stage answers: id, severity, explanation, stage, operation."""
    out = []
    for f in findings:
        stage = FIX_STAGE.get(f.get("id", ""))
        if stage:
            out.append({"id": f["id"], "severity": f.get("severity", ""),
                        "explanation": f.get("explanation", ""), "stage": stage,
                        "operation": STAGE_OPERATION[stage]})
    return out


def stages_for(finding_ids) -> list[str]:
    """The stages for these finding ids, in run order, each once.  Unknown ids raise ValueError."""
    wanted = set()
    for fid in finding_ids:
        if fid not in FIX_STAGE:
            raise ValueError(f"{fid} has no automatic fix; fixable findings are {sorted(FIX_STAGE)}")
        wanted.add(FIX_STAGE[fid])
    return [s for s in STAGE_ORDER if s in wanted]


def _row_status(findings: list[dict]) -> str:
    if any(f.get("severity") in _BLOCKING for f in findings):
        return "fail"
    if any(f.get("severity") == "warning" for f in findings):
        return "warn"
    if findings:
        return "info"
    return "pass"


def scorecard(payload: dict, extra_findings: list[dict] | None = None) -> dict:
    """The "ready for export" scorecard of one diagnosis payload."""
    findings = list(payload.get("findings", [])) + list(extra_findings or [])
    rows = []
    for key, label, prefixes in SCORE_ROWS:
        mine = [f for f in findings if any(f.get("id", "").startswith(p) for p in prefixes)]
        rows.append({
            "key": key, "label": label, "status": _row_status(mine),
            "findings": [f["id"] for f in mine],
            "fixable": any(f.get("id") in FIX_STAGE for f in mine),
        })
    blockers = sum(1 for r in rows if r["status"] == "fail")
    warnings = sum(1 for r in rows if r["status"] == "warn")
    return {
        "schema": "foamcad.export_scorecard.v1",
        "ready_for_export": blockers == 0 and warnings == 0,
        "blockers": blockers,
        "warnings": warnings,
        "passed": sum(1 for r in rows if r["status"] in ("pass", "info")),
        "total": len(rows),
        "rows": rows,
        "classification": payload.get("classification", ""),
        "note": NOTE,
    }


def filter_severity(rows: list[dict], level: str) -> list[dict]:
    """The rows at `level` or worse ("all" keeps every row); an unknown level raises ValueError."""
    if level == "all":
        return list(rows)
    if level not in SEVERITY_LEVELS:
        raise ValueError(f"severity filter {level!r} is not one of all, {', '.join(SEVERITY_LEVELS)}")
    keep = SEVERITY_LEVELS[: SEVERITY_LEVELS.index(level) + 1]
    return [r for r in rows if r.get("severity") in keep]


def zoom_target(finding: dict) -> list[str]:
    """The sub-element names ("Edge3", "Face2") a finding points at, for the 3D highlight."""
    evidence = finding.get("evidence") or {}

    def indices(key):  # a count (e.g. "edges": 12) is not a list of indices
        value = evidence.get(key)
        return list(value) if isinstance(value, (list, tuple)) else []

    return [f"Edge{i}" for i in indices("edges")] + [f"Face{i}" for i in indices("faces")]


def zoom_point(finding: dict):
    """A witness point (x, y, z in mm) the view can frame when a finding has no sub-element."""
    point = (finding.get("evidence") or {}).get("location_mm")
    return tuple(float(v) for v in point) if point else None


def feature_criteria(min_feature_mm: float) -> dict:
    """The one "minimum feature" number as the two criteria it stands for (edge length, face area)."""
    value = float(min_feature_mm)
    if value <= 0.0:
        raise ValueError("the minimum feature size must be greater than zero")
    return {"min_edge_mm": value, "min_area_mm2": value * value}


# ------------------------------------------------------------------ A2-08: fix some instances only

#: The findings whose stage can fix some of their instances and leave the others alone (the
#: small-feature stage's face pass takes a face list).  Every other stage repairs the whole body.
PER_INSTANCE = ("GEOM.SLIVER_FACES",)


class WholeBodyFix(ValueError):
    """An instance limit the stage that fixes the finding cannot honour (it repairs the whole body)."""


def instances_of(finding: dict) -> list:
    """A finding's instances as Check steps through them: its sub-elements, or [None] (the whole body)."""
    return zoom_target(finding) or [None]


def _pairs(entries) -> list[tuple]:
    if isinstance(entries, dict):
        entries = [entries]
    out = []
    for entry in entries or ():
        if not isinstance(entry, dict) or not entry.get("finding"):
            raise ValueError(f"an instance is an object with keys finding and element, got {entry!r}")
        element = entry.get("element")
        out.append((str(entry["finding"]), str(element) if element else None))
    return out


def select_instances(findings: list[dict], instances=None, exclude=None) -> dict:
    """finding id -> {"fix", "leave", "only"} for each finding `instances` or `exclude` limits.

    Both hold {"finding": id, "element": "Face3"} pairs; no element means every instance of the
    finding (the one instance of a finding with no sub-elements).  A finding `instances` names is
    fixed at the elements listed only ("only": True); `exclude` takes elements out.  "fix" and
    "leave" are sets of element names; a finding left whole is not in the result.  An unknown
    finding or element raises ValueError naming the known ones.
    """
    known = {f["id"]: instances_of(f) for f in findings}

    def checked(entries):
        pairs = _pairs(entries)
        for fid, element in pairs:
            if fid not in known:
                raise ValueError(f"{fid} is not a finding of this body; its findings are "
                                 f"{', '.join(sorted(known)) or 'none'}")
            if element is not None and element not in known[fid]:
                listed = [e for e in known[fid] if e]
                raise ValueError(f"{element} is not an instance of {fid}; " + (
                    f"its instances are {', '.join(listed)}" if listed
                    else "it has no sub-elements (give the finding without an element)"))
        return pairs

    limits: dict = {}
    for fid, element in checked(instances):
        entry = limits.setdefault(fid, {"fix": set(), "only": True})
        entry["fix"].update(known[fid] if element is None else [element])
    for fid, element in checked(exclude):
        entry = limits.setdefault(fid, {"fix": set(known[fid]), "only": False})
        entry["fix"].difference_update(known[fid] if element is None else [element])
    out = {}
    for fid, entry in limits.items():
        if entry["fix"] != set(known[fid]):
            out[fid] = dict(entry, leave=set(known[fid]) - entry["fix"])
    return out


def check_limits(findings: list[dict], stages, limits: dict, active=(), edge_pass: bool = False) -> None:
    """Raise WholeBodyFix when a stage that runs would also fix an instance the limits leave alone.

    `active` are the finding ids this fix answers; `edge_pass` says the small-feature stage collapses
    short edges (a minimum feature was given), which it does on the whole body.
    """
    for f in fixable(findings):
        fid, stage = f["id"], f["stage"]
        if fid not in limits or stage not in stages:
            continue
        if fid not in PER_INSTANCE:
            left = sorted(e or "(whole body)" for e in limits[fid]["leave"])
            raise WholeBodyFix(f"{f['operation']} fixes {fid} on the whole body, so it cannot leave "
                               f"{', '.join(left)} alone; fix every instance of {fid} or leave out every "
                               f"finding {f['operation']} answers")
        if edge_pass and "GEOM.SHORT_EDGES" in active:
            raise WholeBodyFix(f"with a minimum feature, {f['operation']} also collapses every short edge on the "
                               f"whole body, which changes the {fid} instances left alone; fix them without "
                               f"GEOM.SHORT_EDGES or fix every instance")
