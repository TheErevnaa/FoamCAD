# SPDX-License-Identifier: LGPL-2.1-or-later
"""The FoamMesh hand-off GUI, without Qt (F8, F12, F13, F14, F24; 2026-12-06).

Pure functions over what the Facade returns, so the wording, the table rows and the 3D marks of the
"Publish to FoamMesh" button, the pairs panel and the CFD data panel are testable on a bare interpreter.
Nothing here decides a pairing, a check or a measurement: those are the facade operations named in
``Plan/artifacts/foammesh-handoff-20261206/CONTRACT.md``, called by name. An operation that is not
registered yet (lanes A and B land in parallel) leaves its control disabled with ``missing_reason``.
"""

from __future__ import annotations

import math
import os

try:
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

# -- facade operations (frozen names, CONTRACT.md) ---------------------------------------------------------------
SECTION = "PUB.FOAMMESH_SECTION"
MEASURE = "PUB.FOAMMESH_MEASURE"
HANDOVER = "PUB.FOAMMESH_HANDOVER"
CREATE = "SEM.INTERFACE.CREATE"
SET_KIND = "SEM.INTERFACE.SET_KIND"
SWAP = "SEM.INTERFACE.SWAP"
DELETE = "SEM.INTERFACE.DELETE"
CHECK = "SEM.INTERFACE.CHECK"
FIND = "SEM.INTERFACE.FIND"
FROM_REPORT = "SEM.INTERFACE.FROM_REPORT"
SET_CAD_PICKS = "SEM.VOLUME.SET_CAD_PICKS"
SELECT = "DIRECT.SELECT"
TRANSFORM_MATCH = "transform_match"  # the TRANSFORM_MATCH power-selection intent's value

#: The F3 pair kinds a person may choose; the legacy three are still read.
PAIR_KINDS = ("cyclic", "cyclicNonConformal", "slidingInterface", "mapped", "regionInterface")
LEGACY_KINDS = ("interface", "periodic", "coupled")
#: Report rows that can become pairs (F12); ``overlapping`` is refused by the operation with its own reason.
PAIRABLE_REPORT_KINDS = ("conformal", "non_conformal")

#: Side A / side B highlight colours (r, g, b in 0..1) and the transform mark.
SIDE_A_RGB = (0.10, 0.45, 0.95)
SIDE_B_RGB = (0.95, 0.55, 0.05)
TRANSFORM_RGB = (0.85, 0.10, 0.70)
GEOMETRY_RGB = (0.10, 0.70, 0.30)


# -- availability ------------------------------------------------------------------------------------------------

def registered(facade, operation_id) -> bool:
    """Whether ``facade`` has a handler for ``operation_id`` (False with no facade)."""
    handlers = getattr(facade, "_handlers", None)
    return bool(handlers) and operation_id in handlers


def missing_reason(operation_id) -> str:
    """Why a control is disabled while its operation is not registered."""
    return tr("{op} is not available in this build yet: its operation is not registered").format(op=operation_id)


def unavailable(facade, *operation_ids) -> str:
    """"" when every operation is registered, else the first missing one's reason."""
    if facade is None:
        return tr("open a document first")
    for operation_id in operation_ids:
        if not registered(facade, operation_id):
            return missing_reason(operation_id)
    return ""


# -- results -----------------------------------------------------------------------------------------------------

def find_payload(result, *keys):
    """The first artifact payload of ``result`` (a CommandResult) that is a dict holding any of ``keys``."""
    for artifact in getattr(result, "artifacts", None) or ():
        payload = getattr(artifact, "payload", None)
        if isinstance(payload, dict) and (not keys or any(key in payload for key in keys)):
            return payload
    return None


def result_message(result) -> str:
    return str(kernel_words(getattr(result, "message", "")) or tr("no result"))


# -- F8: Publish to FoamMesh -------------------------------------------------------------------------------------

def validation_of(payload) -> dict:
    """``handoff["validation"]`` (CONTRACT.md) from a PUB.FOAMMESH_SECTION payload, or {}."""
    if not isinstance(payload, dict):
        return {}
    validation = payload.get("validation")
    if not isinstance(validation, dict) and isinstance(payload.get("handoff"), dict):
        validation = payload["handoff"].get("validation")
    return validation if isinstance(validation, dict) else {}


def blocking_findings(validation) -> list:
    return [f for f in (validation or {}).get("findings") or () if f.get("severity") == "blocking"]


def warning_findings(validation) -> list:
    return [f for f in (validation or {}).get("findings") or () if f.get("severity") != "blocking"]


def finding_line(finding) -> str:
    """One finding as the user reads it, in the interface language: its message, without the code or the region ids
    (D-B037-5)."""
    message = kernel_words(finding.get("message") or finding.get("code") or "?")
    return message[:1].upper() + message[1:]


def publish_decision(validation) -> tuple:
    """("block" | "send", lines). Blocks on any blocking finding, or on a status of failed/blocked."""
    blocking = blocking_findings(validation)
    status = str((validation or {}).get("status") or "")
    if blocking or status in ("failed", "blocked"):
        lines = [finding_line(f) for f in blocking] or [tr("validation status: {status}").format(status=status)]
        return "block", lines  # i18n-ok: a decision token
    return "send", [finding_line(f) for f in warning_findings(validation)]  # i18n-ok: a decision token


NOT_FOUND = "FoamMesh was not found on this computer."  # i18n-ok: translated where it is shown (handover_text)


def handover_text(payload, path) -> str:
    """The message after PUB.FOAMMESH_HANDOVER; the spec's fallback wording when it says nothing."""
    payload = payload or {}
    message = str(payload.get("message") or "")
    if payload.get("launched"):
        if message == f"Opening {os.path.basename(str(path))} in FoamMesh.":
            return tr("Opening {name} in FoamMesh.").format(name=os.path.basename(str(path)))
        return message or tr("Sent {path} to FoamMesh.").format(path=path)
    if payload.get("problem"):
        return tr("Saved as {path}. Erevnaa.AI could not be asked to open {name} ({problem}). Open it in FoamMesh's tab "
                  "with File > Import.").format(path=path, name=os.path.basename(str(path)), problem=payload["problem"])
    if message and not payload.get("not_found", True):
        return message
    return tr(NOT_FOUND) + " " + (message or tr("Saved. Open {path} in FoamMesh with File > Import.").format(path=path))


# -- F14: pairs ---------------------------------------------------------------------------------------------------

def _plain(value):
    return None if value is None else str(value)


def pair_dict(pair) -> dict:
    """An ``InterfacePair`` (or its dict) as plain data, with the F3 fields when present."""
    if isinstance(pair, dict):
        data = dict(pair)
    else:
        to_dict = getattr(pair, "to_dict", None)
        data = dict(to_dict()) if callable(to_dict) else {}
        for name in ("side_a", "side_b", "kind", "transform", "match_tolerance", "check", "zone"):
            if name not in data and hasattr(pair, name):
                data[name] = getattr(pair, name)
    for name in ("side_a", "side_b", "zone"):
        if name in data and not isinstance(data[name], (list, tuple)):
            data[name] = _plain(data[name])
    return data


def side_text(side, names) -> str:
    """A side (one sem_id or a face set) in words."""
    if isinstance(side, (list, tuple)):
        return ", ".join(side_text(s, names) for s in side) or "-"
    return names.get(str(side), str(side)) if side else "-"


def _num(value) -> str:
    return "%.6g" % float(value)


def _vec(value) -> str:
    return "(" + ", ".join(_num(c) for c in value) + ")"


def transform_text(transform) -> str:
    if not transform:
        return "-"
    kind = transform.get("type")
    if kind == "coincident":
        return tr("coincident")
    if kind == "translational":
        return tr("translate {vector}").format(vector=_vec(transform.get("separationVector") or (0, 0, 0)))
    if kind == "rotational":
        return tr("rotate {angle} deg about {axis} at {centre}").format(
            angle=_num(transform.get("rotationAngleDegrees", 0.0)), axis=_vec(transform.get("rotationAxis") or (0, 0, 1)),
            centre=_vec(transform.get("rotationCentre") or (0, 0, 0)))
    return str(kind or "-")


def check_state(check) -> tuple:
    """(state, text): state is passed | failed | stale | unchecked."""
    if not check:
        return "unchecked", tr("not checked")  # i18n-ok: the first is a state token
    status = str(check.get("status") or "unchecked")  # i18n-ok: a state token
    reason = check.get("reason")
    if status == "passed":
        return "passed", tr("passed")  # i18n-ok: the first is a state token
    if status == "failed":
        return "failed", tr("failed: {reason}").format(reason=reason or tr("no reason given"))  # i18n-ok: token
    if status == "stale":
        return "stale", tr("stale: {reason}").format(  # i18n-ok: the first is a state token
            reason=reason or tr("the shape changed since the check"))
    return status, status


def pair_rows(region_rows, details) -> list:
    """F14's rows: one per interface region that has two sides.

    ``region_rows`` is ``Facade.named_regions()``; ``details`` maps an interface sem_id to ``pair_dict``. A row
    carrying its own ``pair`` dict (a richer read model) wins over ``details``.
    """
    names = {row["sem_id"]: row.get("display_name") or row["sem_id"] for row in region_rows}
    members = {row["sem_id"]: list(row.get("members") or ()) for row in region_rows}
    rows = []
    for row in region_rows:
        pair = row.get("pair") if isinstance(row.get("pair"), dict) else details.get(row["sem_id"])
        if pair is None and not row.get("side_a"):
            continue
        pair = pair_dict(pair or {})
        side_a = pair.get("side_a") or row.get("side_a")
        side_b = pair.get("side_b") or row.get("side_b")
        state, state_text = check_state(pair.get("check"))
        tolerance = pair.get("match_tolerance")
        rows.append({
            "sem_id": row["sem_id"],
            "name": row.get("display_name") or row["sem_id"],
            "kind": pair.get("kind") or "interface",
            "side_a": side_a,
            "side_b": side_b,
            "side_a_text": side_text(side_a, names),
            "side_b_text": side_text(side_b, names),
            "faces_a": _faces(side_a, members),
            "faces_b": _faces(side_b, members),
            "transform": pair.get("transform"),
            "transform_text": transform_text(pair.get("transform")),
            "tolerance_text": "-" if tolerance is None else _num(tolerance),
            "state": state,
            "state_text": state_text,
        })
    return rows


def _faces(side, members) -> list:
    if isinstance(side, (list, tuple)):  # a face set: its entries are faces or regions
        found = []
        for entry in side:
            found.extend(members.get(str(entry), [str(entry)] if "Face" in str(entry) else []))
        return found
    return list(members.get(str(side), ())) if side else []


def attention_rows(rows) -> list:
    """Pairs whose check failed or is stale: what stops "Publish to FoamMesh" (F14)."""
    return [row for row in rows if row["state"] in ("failed", "stale")]


def attention_text(rows) -> str:
    bad = attention_rows(rows)
    unchecked = sum(1 for row in rows if row["state"] == "unchecked")
    if not rows:
        return "No pairs in this document."
    parts = ["%d pair(s)" % len(rows)]
    if bad:
        parts.append("%d failed or stale: these stop Publish to FoamMesh" % len(bad))
    if unchecked:
        parts.append("%d not checked" % unchecked)
    if not bad and not unchecked:
        parts.append("all checks passed")
    return "; ".join(parts) + "."


COLUMNS = ("Name", "Kind", "Side A", "Side B", "Transform", "Tolerance", "Check")
COLUMN_KEYS = ("name", "kind", "side_a_text", "side_b_text", "transform_text", "tolerance_text", "state_text")


def table_cells(row) -> tuple:
    return tuple(str(row[key]) for key in COLUMN_KEYS)


def split_member(member) -> tuple:
    """("Object", "FaceN") from a region member ("Doc#Object.FaceN" or "Object.FaceN"); ("", "") otherwise."""
    text = str(member).split("#", 1)[-1]
    obj, _dot, sub = text.rpartition(".")
    if not obj or not sub.startswith("Face"):
        return "", ""
    return obj, sub


# -- 3D marks ----------------------------------------------------------------------------------------------------

def _add(a, b):
    return [a[i] + b[i] for i in range(3)]


def _scale(a, s):
    return [c * s for c in a]


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    return [c / n for c in v] if n > 0 else [0.0, 0.0, 1.0]


def _perp(v):
    u = _unit(v)
    other = [1.0, 0.0, 0.0] if abs(u[0]) < 0.9 else [0.0, 1.0, 0.0]
    p = [u[1] * other[2] - u[2] * other[1], u[2] * other[0] - u[0] * other[2], u[0] * other[1] - u[1] * other[0]]
    return _unit(p)


def arrow(start, direction, length, rgb, width=3.0) -> list:
    """An arrow as overlay lines [(points, rgb, width)]: a shaft and two head strokes."""
    u = _unit(direction)
    tip = _add(start, _scale(u, length))
    side = _perp(u)
    back = _scale(u, -0.15 * length)
    head = [_add(_add(tip, back), _scale(side, 0.08 * length)), tip,
            _add(_add(tip, back), _scale(side, -0.08 * length))]
    return [([list(start), tip], rgb, width), (head, rgb, width)]


def axis_line(origin, direction, half_length, rgb, width=3.0) -> list:
    """A line through ``origin`` along ``direction``, with an arrow head at the positive end."""
    u = _unit(direction)
    start = _add(origin, _scale(u, -half_length))
    return arrow(start, u, 2.0 * half_length, rgb, width)


def box_lines(bounds, rgb, width=2.0) -> list:
    """The 12 edges of an axis-aligned box ``{"min": [..], "max": [..]}``."""
    lo, hi = bounds.get("min"), bounds.get("max")
    if not lo or not hi:
        return []
    c = [[(hi if (i >> k) & 1 else lo)[k] for k in range(3)] for i in range(8)]
    edges = [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)]
    return [([c[a], c[b]], rgb, width) for a, b in edges]


def cross(point, size, rgb, width=3.0) -> list:
    lines = []
    for axis in range(3):
        a, b = list(point), list(point)
        a[axis] -= size
        b[axis] += size
        lines.append(([a, b], rgb, width))
    return lines


def transform_lines(transform, anchor, size) -> list:
    """F14: the transform as an axis (rotational) or an arrow (translational); nothing for coincident."""
    if not transform:
        return []
    kind = transform.get("type")
    if kind == "translational":
        vector = transform.get("separationVector") or (0, 0, 0)
        length = math.sqrt(sum(float(c) ** 2 for c in vector))
        return arrow(list(anchor), vector, length, TRANSFORM_RGB) if length > 0 else []
    if kind == "rotational":
        centre = [float(c) for c in transform.get("rotationCentre") or (0, 0, 0)]
        return axis_line(centre, transform.get("rotationAxis") or (0, 0, 1), max(size, 1.0), TRANSFORM_RGB)
    return []


# -- F11 / F12: proposals ----------------------------------------------------------------------------------------

def proposals_of(payload) -> list:
    """The proposed pairs in a SEM.INTERFACE.FIND / FROM_REPORT payload."""
    if not isinstance(payload, dict):
        return []
    for key in ("proposals", "pairs", "proposed"):
        if isinstance(payload.get(key), list):
            return [p for p in payload[key] if isinstance(p, dict)]
    return []


def refusals_of(payload) -> list:
    if not isinstance(payload, dict):
        return []
    for key in ("refused", "refusals", "skipped"):
        if isinstance(payload.get(key), list):
            return payload[key]
    return []


def proposal_id(proposal, index) -> str:
    return str(proposal.get("id") or proposal.get("proposal_id") or index)


def proposal_text(proposal, names=None) -> str:
    names = names or {}
    label = proposal.get("name") or "%s <-> %s" % (
        side_text(proposal.get("sideA", proposal.get("side_a")), names),
        side_text(proposal.get("sideB", proposal.get("side_b")), names))
    state, state_text = check_state(proposal.get("check"))
    return "%s  [%s]  %s  (%s)" % (label, proposal.get("kind", "?"), transform_text(proposal.get("transform")),
                                   state_text if state != "unchecked" else tr("proposed"))


def refusal_text(refusal) -> str:
    if isinstance(refusal, dict):
        what = refusal.get("pair") or refusal.get("row") or refusal.get("name") or ""
        if not what and (refusal.get("a") or refusal.get("b")):
            what = "%s/%s" % (refusal.get("a", "?"), refusal.get("b", "?"))
        if isinstance(what, dict):
            what = "%s/%s" % (what.get("a", "?"), what.get("b", "?"))
        return "%s: %s" % (what, refusal.get("reason") or refusal.get("message") or tr("refused"))
    return str(refusal)


def accept_params(proposals, checked) -> dict:
    """``accept=[ids]`` for the ticked proposals (the facade takes each proposal's kind as found)."""
    return {"accept": [proposal_id(p, i) for i, (p, on) in enumerate(zip(proposals, checked)) if on]}


def passing_ids(proposals) -> list:
    """The ids of the proposals whose check passed: the only ones the facade can create."""
    return [proposal_id(p, i) for i, p in enumerate(proposals) if check_state(p.get("check"))[0] == "passed"]


def pairable(row) -> bool:
    return row.get("kind") in PAIRABLE_REPORT_KINDS


def pairable_reason(row) -> str:
    """Why a report row cannot become a pair, or ""."""
    kind = row.get("kind")
    if kind in PAIRABLE_REPORT_KINDS:
        return ""
    if kind == "overlapping":
        return "the bodies overlap; who owns the overlap is your decision (resolve it first)"
    return "no face to pair (%s)" % str(kind).replace("_", " ")


def report_rows_for(rows, index=None) -> list:
    """The report rows to send to SEM.INTERFACE.FROM_REPORT: one row (``index``) or every pairable row."""
    if index is not None:
        return [rows[index]] if 0 <= index < len(rows) and pairable(rows[index]) else []
    return [row for row in rows if pairable(row)]


# -- F13: find partner -------------------------------------------------------------------------------------------

def partner_faces(payload) -> list:
    """The partner faces of a TRANSFORM_MATCH selection: every face but the seed."""
    if not isinstance(payload, dict):
        return []
    seed = str(payload.get("seed") or "")
    target = str(payload.get("target") or "")
    found = []
    for face in payload.get("partner") or payload.get("faces") or ():
        face = str(face)
        if face == seed or (target and face == "%s.%s" % (target, seed)):
            continue
        found.append(face if "." in face or not target else "%s.%s" % (target, face))
    return found


def kind_for_transform(transform, current, offered=LEGACY_KINDS + PAIR_KINDS) -> str:
    """The pair kind a found transform suggests among ``offered``: cyclic (else the legacy periodic) for a
    translation or rotation, else the current choice. Only pre-fills the form; the person decides."""
    if transform and transform.get("type") in ("translational", "rotational"):
        for kind in ("cyclic", "periodic"):
            if kind in offered:
                return kind
    return current


def seed_of(ref) -> tuple:
    """("Object", n) for one picked face "Object.FaceN"; (None, None) for anything else."""
    name, sub = split_member(ref)
    if not name or not sub.startswith("Face") or not sub[4:].isdigit():
        return None, None
    return name, int(sub[4:])


def partner_sides(rows, seed, partners) -> tuple:
    """(side_a, side_b) sem_ids for the seed face and its partner faces, or (None, reason).

    Side A is the one named surface holding the seed; side B the one named surface holding every partner face.
    """
    def owners(ref):
        return [row["sem_id"] for row in rows
                if any(str(member).split("#", 1)[-1] == ref for member in row.get("members", ()))]

    if not partners:
        return None, "no partner face matches the picked face by a translation or rotation"
    a = owners(seed)
    if len(a) != 1:
        return None, "the picked face %s is not in exactly one named surface; name it first" % seed
    b = {sem for ref in partners for sem in owners(ref)}
    unnamed = [ref for ref in partners if not owners(ref)]
    if unnamed or len(b) != 1:
        return None, ("the partner face(s) %s are not in one named surface; name them first"
                      % ", ".join(unnamed or partners))
    side_b = b.pop()
    if side_b == a[0]:
        return None, "the face and its partner are in the same named surface; split it into two first"
    return a[0], side_b


# -- F24: CFD data -----------------------------------------------------------------------------------------------

GROUPS = ("Rotating parts", "Domain", "Surfaces", "Regions", "Datums")


def pick_setup(payload) -> tuple:
    """(setup, unit, to_model): the setup block to show (what is sent), its length unit, and the factor that
    turns its lengths into model millimetres for the 3D marks."""
    if not isinstance(payload, dict):
        return {}, "m", 1000.0
    # PUB.FOAMMESH_MEASURE returns {setup_mm, setup_m, findings, cached}: show the metres block, as it is sent
    if isinstance(payload.get("setup_m"), dict):
        return payload["setup_m"], "m", 1000.0
    if isinstance(payload.get("setup_mm"), dict):
        return payload["setup_mm"], "mm", 1.0  # i18n-ok: unit symbol
    setup = payload.get("setup") if isinstance(payload.get("setup"), dict) else payload
    units = payload.get("units") or setup.get("units") or {}
    unit = str(units.get("length", "m")) if isinstance(units, dict) else "m"
    to_model = {"m": 1000.0, "mm": 1.0, "cm": 10.0, "in": 25.4}.get(unit, 1000.0)
    return setup, unit, to_model


def _value_text(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return _num(value)
    if isinstance(value, dict) and "min" in value and "max" in value:
        return "%s .. %s" % (_vec(value["min"]), _vec(value["max"]))
    if isinstance(value, (list, tuple)):
        if value and all(isinstance(c, (int, float)) for c in value):
            return _vec(value)
        return ", ".join(str(v) for v in value) or "-"
    return str(value)


def _fields(record, skip=()) -> list:
    return [(key, _value_text(value)) for key, value in record.items() if key not in skip]


def cfd_rows(setup, names=None) -> list:
    """F24's tree: [(group, [entity])]; entity = {label, kind, record, fields[(key, text)], pick}. *names* maps a
    region's stable id to its display name (D-B034-7: rows showed 'surfreg_01M9...' where the Regions dock says
    'Inlet'); an id it does not hold is shown as it is."""
    names = {str(k): str(v) for k, v in (names or {}).items()}
    groups = []
    rotating = []
    for part in setup.get("rotatingParts") or ():
        rotating.append({"label": part.get("name") or part.get("id") or "rotor", "kind": "rotor", "record": part,
                         "fields": _fields(part, ("name",)), "pick": part.get("zone")})
    groups.append((tr("Rotating parts"), rotating))
    domain = []
    if setup.get("domain"):
        d = setup["domain"]
        domain.append({"label": "Enclosure", "kind": "domain", "record": d,
                       "fields": _fields(d, ("body",)), "pick": None})
        if isinstance(d.get("body"), dict):
            domain.append({"label": "Body in the domain", "kind": "body", "record": d["body"],
                           "fields": _fields(d["body"]), "pick": None})
    for sym in setup.get("symmetry") or ():
        domain.append({"label": "Symmetry %s" % names.get(sym.get("surface"), sym.get("surface", "")),
                       "kind": "symmetry", "record": sym, "fields": _fields(sym), "pick": None})
    groups.append((tr("Domain"), domain))
    surfaces = [{"label": names.get(str(s.get("surface")), str(s.get("surface", "surface"))), "kind": "surface",
                 "record": s, "fields": _fields(s, ("surface",)), "pick": None} for s in setup.get("surfaces") or ()]
    surfaces += [{"label": "%s (%s)" % (names.get(str(s.get("surface")), s.get("surface", "surface")),
                                        s.get("kind", "jump")), "kind": "surface",
                  "record": s, "fields": _fields(s, ("surface",)), "pick": None}
                 for s in setup.get("jumpSurfaces") or ()]
    groups.append((tr("Surfaces"), surfaces))
    groups.append((tr("Regions"), [{"label": names.get(str(r.get("region")), str(r.get("region", "region"))),
                                "kind": "region", "record": r,
                                "fields": _fields(r, ("region",)), "pick": None} for r in setup.get("regions") or ()]))
    groups.append((tr("Datums"), [{"label": str(d.get("name") or d.get("id") or "datum"), "kind": "datum", "record": d,
                               "fields": _fields(d, ("name",)), "pick": None} for d in setup.get("datums") or ()]))
    return groups


def _mm(value, to_model):
    return [float(c) * to_model for c in value]


def cfd_lines(entity, to_model) -> list:
    """F24: what a row shows in 3D: rotor axis, flow axis, a surface normal, a region's bounds, a datum."""
    r = entity.get("record") or {}
    kind = entity.get("kind")
    lines = []
    if kind == "rotor" and r.get("origin") and r.get("axis"):
        size = float(r.get("diameter") or r.get("zoneHeight") or r.get("tipRadius") or 0.05) * to_model
        origin = _mm(r["origin"], to_model)
        lines += axis_line(origin, r["axis"], 0.75 * size, TRANSFORM_RGB)
        lines += cross(origin, 0.05 * size, TRANSFORM_RGB)
    elif kind == "domain":
        bounds = r.get("bounds") or {}
        if bounds.get("min") and bounds.get("max"):
            lo, hi = _mm(bounds["min"], to_model), _mm(bounds["max"], to_model)
            lines += box_lines({"min": lo, "max": hi}, GEOMETRY_RGB)
            if r.get("flowAxis"):
                centre = [(a + b) / 2.0 for a, b in zip(lo, hi)]
                span = max(b - a for a, b in zip(lo, hi))
                lines += axis_line(centre, r["flowAxis"], 0.4 * span, TRANSFORM_RGB)
    elif kind == "body" and r.get("centre"):
        lines += cross(_mm(r["centre"], to_model), 5.0, TRANSFORM_RGB)
    elif kind in ("surface", "symmetry"):
        point = r.get("centre") or r.get("planePoint")
        normal = r.get("normal") or r.get("planeNormal")
        if r.get("boundingBox"):
            box = r["boundingBox"]
            lines += box_lines({"min": _mm(box["min"], to_model), "max": _mm(box["max"], to_model)}, GEOMETRY_RGB)
        if point and normal:
            area = float(r.get("area") or 0.0) * to_model * to_model
            length = max(math.sqrt(area) * 0.5, 5.0)
            lines += arrow(_mm(point, to_model), normal, length, TRANSFORM_RGB)
    elif kind == "region":
        if r.get("boundingBox"):
            box = r["boundingBox"]
            lines += box_lines({"min": _mm(box["min"], to_model), "max": _mm(box["max"], to_model)}, GEOMETRY_RGB)
        if r.get("insidePoint"):
            lines += cross(_mm(r["insidePoint"], to_model), 5.0, TRANSFORM_RGB)
    elif kind == "datum":
        dkind = r.get("kind")
        if dkind == "point" and r.get("position"):
            lines += cross(_mm(r["position"], to_model), 5.0, TRANSFORM_RGB)
        elif dkind == "plane" and r.get("point") and r.get("normal"):
            lines += arrow(_mm(r["point"], to_model), r["normal"], 20.0, TRANSFORM_RGB)
        elif dkind == "axis" and (r.get("point") or r.get("origin")) and (r.get("direction") or r.get("axis")):
            lines += axis_line(_mm(r.get("point") or r.get("origin"), to_model), r.get("direction") or r.get("axis"),
                               25.0, TRANSFORM_RGB)
        elif dkind == "frame" and r.get("origin"):
            origin = _mm(r["origin"], to_model)
            for key, rgb in (("e1", (0.9, 0.1, 0.1)), ("e2", (0.1, 0.7, 0.1))):
                if r.get(key):
                    lines += arrow(origin, r[key], 20.0, rgb)
    return lines


def cad_pick_params(zone, rotor_bodies=None, axis_source=None) -> dict:
    """SEM.VOLUME.SET_CAD_PICKS parameters for a rotating zone; only the picks given are sent."""
    params = {"region": str(zone)}
    if rotor_bodies is not None:
        params["rotor_bodies"] = [str(b) for b in rotor_bodies]
    if axis_source is not None:
        params["axis_source"] = str(axis_source)
    return params


def patch_type_choices(record) -> list:
    """BUG-4664: ``(patch type or None, checked)`` for the Patch Type menu of a surface row, the role's default
    first; empty for a row without one of its own (a volume, or a surface typed by its pair)."""
    if record.get("effective_patch_type") is None:
        return []
    from foamcad.semantic.foammesh_defaults import PATCH_TYPES  # noqa: PLC0415

    current = record.get("patch_type")
    return [(value, value == current) for value in (None, *PATCH_TYPES)]
