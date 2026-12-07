# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-09: quantitative geometry and surface quality, stored on the document.

``CAD.ANALYZE.CONTINUITY`` measures every selected edge (or every edge of a
whole body) and the B-Rep itself:

- a sewn edge shared by two faces is measured through each face's own p-curve:
  the positional gap is the distance between the two faces' surface points at
  the same edge parameter (model units), the tangent angle is the angle between
  the oriented face normals, and the curvature mismatch is the spectral norm of
  the shape-operator difference in the edge frame. Stations are the adaptive set
  of ``CAD.SURFACE.CONTINUITY`` (33+ per edge, doubled, bisected where a value
  varies), so the same numerical contract applies (surface plan 12.1);
- an unsewn pair (two free edges of different faces within the search radius)
  is measured as the face-pair report is: gap = distance to the partner edge;
- every edge that cannot be measured is listed with its reason (degenerate,
  periodic seam, no partner, non-manifold, too short, over the edge or time
  budget) and a location; singular stations are located too;
- the shape is checked with ``isValid`` and the OCCT BOP check; when it fails,
  the faces, edges and vertices that fail are located;
- the whole report is written to the document (hidden property
  ``FoamCADQualityReports``), so it survives save and reopen.

A class (G0/G1/G2) is only ever claimed from sampled stations; the report says so.
The top half of this module is pure Python (``Test/test_quality_report.py``); the
kernel half is checked by ``Test/quality_report_native_check.py`` under FoamCADCmd.
"""

from __future__ import annotations

from .tolerance_health import valid_in_own_frame  # noqa: E402 - BUG-2497: the one validity rule

import json
import time

from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact
from . import surface_analysis as sa
from .handlers import GeometryError, _object

PROPERTY = "FoamCADQualityReports"
SCHEMA = 1
KEEP_REPORTS = 12
DEFAULT_MAX_EDGES = 400
DEFAULT_TIME_BUDGET_S = 120.0
SHORT_EDGE_MM = 1e-6
CLASSES = ("none", "G0", "G1", "G2")
REQUIRED_CLASSES = ("G0", "G1", "G2")
#: Reasons an edge was not measured that leave the scope unproven (a doubt).
BLOCKING_UNSAMPLED = frozenset({"free_edge_no_partner", "non_manifold", "no_face", "too_short",
                                "budget_edges", "budget_time", "no_pcurve_and_singular"})
#: Reasons that are explained by the geometry itself (a cone apex, a cylinder's closing seam).
INFORMATIONAL_UNSAMPLED = frozenset({"degenerate", "periodic_seam"})

# ------------------------------------------------------------------ pure part


def class_rank(name) -> int:
    """Order of a class name; "inconclusive" ranks below "none" (nothing was proven)."""
    if name == "inconclusive":
        return -1
    return CLASSES.index(name) if name in CLASSES else 0


def lowest_class(names) -> str:
    names = list(names)
    return min(names, key=class_rank) if names else "none"


def below_required(achieved: str, required: str) -> bool:
    """True when *achieved* is a measured class below *required* (inconclusive is not a failure)."""
    if achieved == "inconclusive":
        return False
    return class_rank(achieved) < class_rank(required)


def where(edge_length: float, param, worst_item) -> dict | None:
    """The located form of one worst-station record."""
    if not worst_item:
        return None
    return {"fraction": worst_item.get("fraction"), "param": param, "point": worst_item.get("point"),
            "partner_point": worst_item.get("point_b")}


def edge_entry(edge_id, kind, faces, partner, length, report, params_of, required) -> dict:
    """The stored per-edge record from a ``surface_analysis.continuity`` report.

    *params_of* maps a station fraction to the edge parameter (kernel half supplies it)."""
    def located(metric):
        worst = (report.get(metric) or {}).get("worst") or []
        if not worst:
            return None
        item = worst[0]
        return where(length, params_of(item.get("fraction")), item)

    achieved = report.get("achieved", "none")
    stations = (report.get("coverage") or {}).get("station_status") or {}
    entry = {
        "id": edge_id, "kind": kind, "faces": list(faces), "partner": partner,
        "length_mm": length, "stations": sum(stations.values()), "station_status": stations,
        "achieved": achieved,
        "g0": {"status": report["g0"]["status"], "max_gap_mm": report["g0"]["max_gap_mm"], "where": located("g0")},
        "g1": {"status": report["g1"]["status"], "max_angle_deg": report["g1"]["max_angle_deg"],
               "where": located("g1")},
        "g2": {"status": report["g2"]["status"], "reason": report["g2"].get("reason"),
               "max_difference_per_mm": report["g2"]["max_difference_per_mm"],
               "max_relative": report["g2"].get("max_relative"), "where": located("g2")},
        "orientation": report.get("orientation"),
        "notes": list(report.get("inconclusive_reasons") or []),
        "below_required": below_required(achieved, required),
    }
    singular = (report.get("coverage") or {}).get("singular_points") or []
    if singular:
        entry["singular_points"] = singular
    return entry


def unsampled_entry(edge_id, reason, point=None, detail="", faces=()) -> dict:
    return {"id": edge_id, "reason": reason, "point": point, "detail": detail, "faces": list(faces),
            "blocking": reason in BLOCKING_UNSAMPLED}


def worst_across(entries, metric, count) -> list:
    """The *count* worst stations of *metric* over every measured edge, located."""
    key = {"g0": "max_gap_mm", "g1": "max_angle_deg", "g2": "max_difference_per_mm"}[metric]
    rows = [(e[metric][key], e) for e in entries if e[metric].get(key) is not None and e[metric].get("where")]
    rows.sort(key=lambda item: -item[0])
    return [{"edge": e["id"], "value": value, **e[metric]["where"]} for value, e in rows[:count]]


def overall(entries, unsampled, validity, required) -> dict:
    """Roll the per-edge records up. ``status`` is fail, inconclusive or pass."""
    achieved = lowest_class(e["achieved"] for e in entries) if entries else "none"
    failing = [e["id"] for e in entries if e["below_required"]]
    blocking = [u["id"] for u in unsampled if u["blocking"]]
    singular = sum(len(e.get("singular_points", ())) for e in entries)
    invalid = validity is not None and not validity.get("valid", True)
    if failing or invalid:
        status = "fail"
    elif blocking or not entries or any(e["achieved"] == "inconclusive" for e in entries):
        status = "inconclusive"
    else:
        status = "pass"
    return {
        "status": status, "required_class": required, "achieved_class": achieved,
        "measured_edges": len(entries), "unsampled_edges": len(unsampled),
        "unsampled_blocking": len(blocking), "failing_edges": failing, "singular_stations": singular,
        "brep_valid": None if validity is None else validity.get("valid"),
    }


def as_list(value) -> list:
    """A parameter that may be one item or a list, as a list (None is empty)."""
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def split_element(element_id):
    """("Obj", "Edge3") from "Obj.Edge3"; (None, None) when it is not a dotted element id."""
    name, dot, sub = str(element_id or "").rpartition(".")
    return (name, sub) if dot and name and sub else (None, None)


def _num(value, places=4):
    return "-" if value is None else ("%.*g" % (places, value))


def summary_text(report: dict) -> str:
    """One readable line for the panel header."""
    o = report["overall"]
    parts = ["%s: %d edge(s) measured, achieved %s (required %s)" % (
        o["status"].upper(), o["measured_edges"], o["achieved_class"], o["required_class"])]
    if o["failing_edges"]:
        parts.append("%d below %s" % (len(o["failing_edges"]), o["required_class"]))
    if o["unsampled_edges"]:
        parts.append("%d not measured (%d leave the scope unproven)" % (o["unsampled_edges"], o["unsampled_blocking"]))
    if o["singular_stations"]:
        parts.append("%d singular station(s)" % o["singular_stations"])
    if o["brep_valid"] is not None:
        parts.append("B-Rep " + ("valid" if o["brep_valid"] else "INVALID"))
    return "; ".join(parts)


def report_rows(report: dict) -> list:
    """Flat panel rows: edges, then unmeasured edges, then validity faults. Each carries a point to locate."""
    rows = []
    for e in report.get("edges", ()):
        where_ = (e["g1"].get("where") or e["g0"].get("where") or e["g2"].get("where") or {})
        worst_gap = (e["g0"].get("where") or {}).get("point")
        rows.append({
            "section": "edge", "id": e["id"], "state": "below" if e["below_required"] else "ok",
            "cells": [e["id"], e["achieved"], _num(e["g0"]["max_gap_mm"]), _num(e["g1"]["max_angle_deg"]),
                      _num(e["g2"]["max_difference_per_mm"]),
                      "below %s" % report["overall"]["required_class"] if e["below_required"] else
                      ("inconclusive" if e["achieved"] == "inconclusive" else "ok")],
            "point": worst_gap or where_.get("point"), "detail": "; ".join(e.get("notes", ())),
        })
    for u in report.get("unsampled", ()):
        rows.append({"section": "unsampled", "id": u["id"], "state": "blocking" if u["blocking"] else "info",
                     "cells": [u["id"], "-", "-", "-", "-", u["reason"].replace("_", " ")],
                     "point": u.get("point"), "detail": u.get("detail", "")})
    validity = report.get("validity") or {}
    for name, summary in (validity.get("objects") or {}).items():
        for f in summary.get("faults", ()):
            rows.append({"section": "fault", "id": f["id"], "state": "fault",
                         "cells": [f["id"], "-", "-", "-", "-", f["message"][:80]],
                         "point": f.get("point"), "detail": f["message"]})
        for t in summary.get("edges_over_tolerance", ()):
            rows.append({"section": "tolerance", "id": t["id"], "state": "info",
                         "cells": [t["id"], "-", "-", "-", "-", "tolerance %s mm" % _num(t["tolerance_mm"])],
                         "point": t.get("point"), "detail": "edge tolerance above the G0 threshold"})
    return rows


def stale_objects(report: dict, current: dict) -> list:
    """Names of objects whose shape no longer matches the report (current: name -> fingerprint or None)."""
    stale = []
    for name, stored in (report.get("fingerprints") or {}).items():
        now = current.get(name)
        if now is None or list(now) != list(stored):
            stale.append(name)
    return stale


def compact(report: dict) -> dict:
    """A copy safe to store: JSON-clean, no live shapes."""
    return json.loads(json.dumps(report, default=str))


def report_key(targets, edges) -> str:
    return "|".join(sorted(targets)) + "#" + ",".join(sorted(edges))


def store_into(property_text: str, report: dict) -> str:
    """Return the new property text: *report* first, replacing one with the same key, newest KEEP_REPORTS kept."""
    try:
        reports = json.loads(property_text).get("reports", []) if property_text else []
    except ValueError:
        reports = []
    reports = [r for r in reports if r.get("key") != report.get("key")]
    reports.insert(0, report)
    return json.dumps({"schema": SCHEMA, "reports": reports[:KEEP_REPORTS]}, separators=(",", ":"))


def load_from_text(property_text: str) -> list:
    if not property_text:
        return []
    try:
        data = json.loads(property_text)
    except ValueError:
        return []
    return list(data.get("reports", [])) if isinstance(data, dict) else []


def load_reports(document) -> list:
    """The stored reports of *document*, newest first (empty when none)."""
    return load_from_text(getattr(document, PROPERTY, "") if document is not None else "")


def store_report(document, report: dict) -> None:
    if not hasattr(document, PROPERTY):
        document.addProperty("App::PropertyString", PROPERTY, "FoamCAD", "CR-09 stored quality reports")
        try:
            document.setPropertyStatus(PROPERTY, "Hidden")
        except Exception:  # noqa: BLE001 - a visible property is harmless
            pass
    setattr(document, PROPERTY, store_into(getattr(document, PROPERTY, ""), report))


# ---------------------------------------------------------------- kernel part


def _t(v):
    return (float(v.x), float(v.y), float(v.z))


def _same_index(shape_list, item):
    for i, candidate in enumerate(shape_list, 1):
        if candidate.isSame(item):
            return i
    return None


def _faces_of(shape, edge):
    """Distinct faces of *shape* that contain *edge*."""
    import Part  # noqa: PLC0415

    out = []
    for face in shape.ancestorsOfType(edge, Part.Face):
        if not any(face.isSame(f) for f in out):
            out.append(face)
    return out


def fingerprint(shape) -> list:
    """Cheap identity of a shape, so a stored report can say it is out of date."""
    try:
        volume = round(float(shape.Volume), 6)
    except Exception:  # noqa: BLE001 - a shell has none
        volume = 0.0
    # A moved face keeps its area and counts; its extents change. BUG-2443: not `BoundBox`, which uses a cached
    # triangulation when the shape has one (a displayed master: -9.996892 for a radius-10 cylinder) and the
    # geometry when not (a worker replica, a fresh reopen: -10.0), so a report made on a worker read as out of date.
    optimal = getattr(shape, "optimalBoundingBox", None)
    box = optimal(False, False) if callable(optimal) else shape.BoundBox
    return [len(shape.Faces), len(shape.Edges), round(float(shape.Area), 6), volume,
            *(round(float(v), 6) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax))]


class _SharedSeam(sa._Seam):
    """A sewn edge measured through each face's own p-curve."""

    def __init__(self, edge, face_a, face_b, boundary_b, search, thresholds):
        super().__init__(edge, face_a, face_b, boundary_b, search, thresholds)
        self.pc_a = face_a.curveOnSurface(edge)  # (Curve2d, first, last); raises when absent
        self.pc_b = face_b.curveOnSurface(edge)

    @staticmethod
    def _uv(pcurve, p):
        curve, lo, hi = pcurve
        v = curve.value(min(max(p, lo), hi))
        return float(v.x), float(v.y)

    @staticmethod
    def _state(face, uv):
        u, v = uv
        try:
            n = sa.unit(sa._t(face.normalAt(u, v)))
            su, sv, suu, suv, svv = sa._derivatives(face, u, v)
        except Exception:  # noqa: BLE001 - a pole: no derivatives
            return None
        if n is None:
            return None
        s3 = sa.shape_operator(su, sv, suu, suv, svv, n)
        return None if s3 is None else {"n": n, "s3": s3, "uv": uv}

    def _at(self, fraction):
        p = self.edge.getParameterByLength(min(max(fraction, 0.0), 1.0) * self.length)
        uv_a, uv_b = self._uv(self.pc_a, p), self._uv(self.pc_b, p)
        return p, uv_a, uv_b, sa._t(self.edge.valueAt(p)), sa._t(self.edge.tangentAt(p))

    def orient(self):
        _p, uv_a, uv_b, pa, t = self._at(0.5)
        a, b = self._state(self.face_a, uv_a), self._state(self.face_b, uv_b)
        if a is None or b is None:
            return None
        step = max(1e-4, 1e-3 * self.length)
        sa_ = sa._inward_sign(self.face_a, pa, t, a["n"], step)
        sb_ = sa._inward_sign(self.face_b, pa, t, b["n"], step)
        if sa_ is None or sb_ is None:
            return None
        self.sign = 1 if sa.orientation_consistent(sa_, sb_) else -1
        self.co_a, self.co_b = sa_, sb_
        return self.sign

    def measure(self, fraction):
        _p, uv_a, uv_b, pa, t = self._at(fraction)
        qa, qb = self.face_a.Surface.value(*uv_a), self.face_b.Surface.value(*uv_b)
        row = {"fraction": fraction, "point": pa, "g0": float((qa - qb).Length), "point_b": sa._t(qb)}
        return self._compare(row, self._state(self.face_a, uv_a), self._state(self.face_b, uv_b), t)


def _sane(point):
    return point is not None and all(abs(c) < 1e9 for c in point)


def _fault_point(sub):
    """A point on *sub* to mark in the view; the box centre when the shape's own is garbage (invalid faces)."""
    try:
        if sub.ShapeType == "Vertex":
            point = [round(c, 6) for c in _t(sub.Point)]
        elif sub.ShapeType == "Edge":
            point = [round(c, 6) for c in _t(sub.valueAt(0.5 * (sub.FirstParameter + sub.LastParameter)))]
        else:
            point = [round(c, 6) for c in _t(sub.CenterOfMass)]
        if _sane(point):
            return point
    except Exception:  # noqa: BLE001 - fall back to the box centre
        pass
    try:
        point = [round(c, 6) for c in _t(sub.BoundBox.Center)]
        return point if _sane(point) else None
    except Exception:  # noqa: BLE001
        return None


def _locate_interference(shape, label, limit=400):
    """Faces that pass alone but fail together (touching or overlapping, not sewn): located pairs."""
    faces = shape.Faces
    found, checked = [], 0
    for i, first in enumerate(faces):
        box = first.BoundBox
        for j in range(i + 1, len(faces)):
            if not box.intersect(faces[j].BoundBox):
                continue
            checked += 1
            if checked > limit:
                return found
            import Part  # noqa: PLC0415

            try:
                Part.Compound([first, faces[j]]).check(True)
            except Exception as exc:  # noqa: BLE001 - FoamCAD raises with the BOPAlgo text
                common = box.intersected(faces[j].BoundBox)
                found.append({"id": "%s.Face%d" % (label, i + 1), "kind": "interference",
                              "message": "Face%d and Face%d interfere (touching, not sewn): %s" % (
                                  i + 1, j + 1, " ".join(str(exc).split())[:120]),
                              "point": [round(c, 6) for c in _t(common.Center)]})
    return found


def validity_summary(shape, label, tolerance_mm) -> dict:
    """B-Rep validity: isValid, the OCCT BOP check, located faults and tolerance excess."""
    out = {"valid": valid_in_own_frame(shape), "bopcheck": "ok", "faults": [], "tolerance_mm": tolerance_mm}
    try:
        shape.check(True)
    except Exception as exc:  # noqa: BLE001 - FoamCAD raises with the BOPAlgo fault text
        out["bopcheck"] = " ".join(str(exc).split())
        out["valid"] = False
    if not out["valid"]:
        for kind, subs in (("Face", shape.Faces), ("Edge", shape.Edges), ("Vertex", shape.Vertexes)):
            for i, sub in enumerate(subs, 1):
                message = None
                if not sub.isValid():
                    message = "BRepCheck: %s is not valid" % kind.lower()
                if message is None and kind == "Face":
                    try:
                        sub.check(True)
                    except Exception as exc:  # noqa: BLE001
                        message = " ".join(str(exc).split())
                if message:
                    out["faults"].append({"id": "%s.%s%d" % (label, kind, i), "kind": kind.lower(),
                                          "message": message, "point": _fault_point(sub)})
    if not out["valid"] and not out["faults"]:
        out["faults"] += _locate_interference(shape, label)
    over = []
    max_edge = max((e.Tolerance for e in shape.Edges), default=0.0)
    max_vertex = max((v.Tolerance for v in shape.Vertexes), default=0.0)
    for i, e in enumerate(shape.Edges, 1):
        if e.Tolerance > tolerance_mm and not e.Degenerated:
            over.append({"id": "%s.Edge%d" % (label, i), "tolerance_mm": float(e.Tolerance),
                         "point": _fault_point(e)})
    out["max_edge_tolerance_mm"] = float(max_edge)
    out["max_vertex_tolerance_mm"] = float(max_vertex)
    out["edges_over_tolerance"] = over[:50]
    out["edges_over_tolerance_count"] = len(over)
    free = 0
    for e in shape.Edges:
        if not e.Degenerated and len(_faces_of(shape, e)) == 1 and not any(e.isSeam(f) for f in _faces_of(shape, e)):
            free += 1
    out["free_edges"] = free
    out["closed_shells"] = [bool(s.isClosed()) for s in shape.Shells]
    return out


def _scope(ctx, params, op):
    """(entries) = [(obj, shape, index, edge)] for explicit edges and whole targets, de-duplicated."""
    seen, scope, objects = set(), [], {}

    def add(obj, index, edge):
        key = (obj.Name, index)
        if key not in seen:
            seen.add(key)
            scope.append((obj, obj.Shape, index, edge))
        objects[obj.Name] = obj

    for ref in as_list(params.get("edge_refs")):
        obj, edge, label = sa._element(ctx, ref, "Edge")
        add(obj, int(label.rsplit("Edge", 1)[1]), edge)
    for name in as_list(params.get("target")):
        obj = _object(ctx, str(name))
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or not shape.Edges:
            raise GeometryError(f"{op}: {obj.Name} has no edges to analyse")
        for i, edge in enumerate(shape.Edges, 1):
            add(obj, i, edge)
    if not scope:
        raise GeometryError(f"{op} needs target (object names) or edge_refs (Object.EdgeN references)")
    return scope, objects


def _free_pool(objects):
    """Free edges (one face, not a seam, not degenerate) of every involved object."""
    pool = []
    for obj in objects.values():
        shape = obj.Shape
        for i, edge in enumerate(shape.Edges, 1):
            if edge.Degenerated or edge.Length < SHORT_EDGE_MM:
                continue
            faces = _faces_of(shape, edge)
            if len(faces) == 1 and not edge.isSeam(faces[0]):
                pool.append((obj, shape, i, edge, faces[0]))
    return pool


def _partner(pool, entry_key, edge, face, search):
    """Nearest free edge of a different face that runs along *edge* within *search*, or None."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    box = edge.BoundBox
    box.enlarge(search)
    mid = edge.valueAt(edge.getParameterByLength(0.5 * edge.Length))
    best = None
    for obj, shape, index, other, other_face in pool:
        if (obj.Name, index) == entry_key or other_face.isSame(face):
            continue
        if not box.intersect(other.BoundBox):
            continue
        if sa._interior_near(edge, other, search) == 0:
            continue
        dist = other.distToShape(Part.Vertex(FoamApp.Vector(mid.x, mid.y, mid.z)))[0]
        if best is None or dist < best[0]:
            best = (dist, obj, shape, index, other, other_face)
    return best


def analyze(ctx: HandlerContext, params: dict, op: str) -> dict:
    """The CR-09 report (kernel half): no document write, no artifact."""
    thresholds = (
        sa._length(params.get("g0_tolerance"), sa.DEFAULT_G0_MM, "g0_tolerance", op),
        sa._angle(params.get("g1_tolerance"), sa.DEFAULT_G1_DEG, "g1_tolerance", op),
        sa._scalar(params.get("g2_absolute_per_mm"), sa.DEFAULT_G2_ABSOLUTE, "g2_absolute_per_mm", op),
        sa._scalar(params.get("g2_relative"), sa.DEFAULT_G2_RELATIVE, "g2_relative", op),
    )
    if min(thresholds) < 0 or thresholds[0] <= 0 or thresholds[1] <= 0:
        raise GeometryError(f"{op}: tolerances must be positive")
    search = sa._length(params.get("search_tolerance"), sa.DEFAULT_SEARCH_MM, "search_tolerance", op)
    base = int(sa._scalar(params.get("stations"), sa.MIN_STATIONS, "stations", op))
    if base < sa.MIN_STATIONS:
        raise GeometryError(f"{op}: stations must be at least {sa.MIN_STATIONS} per edge (section 12.1)")
    levels = int(sa._scalar(params.get("refine_levels"), sa.DEFAULT_REFINE_LEVELS, "refine_levels", op))
    worst = int(sa._scalar(params.get("worst"), sa.DEFAULT_WORST, "worst", op))
    max_edges = int(sa._scalar(params.get("max_edges"), DEFAULT_MAX_EDGES, "max_edges", op))
    budget = float(sa._scalar(params.get("time_budget_s"), DEFAULT_TIME_BUDGET_S, "time_budget_s", op))
    required = str(params.get("min_class") or "G1").upper()
    if required not in REQUIRED_CLASSES:
        raise GeometryError(f"{op}: min_class must be one of {', '.join(REQUIRED_CLASSES)}")
    want_validity = params.get("validity", True) is not False

    scope, objects = _scope(ctx, params, op)
    pool = None
    started = time.monotonic()
    entries, unsampled, consumed = [], [], set()
    measured = 0

    for obj, shape, index, edge in scope:
        label = f"{obj.Name}.Edge{index}"
        key = (obj.Name, index)
        if key in consumed:
            continue
        if edge.Degenerated:
            point = [round(c, 6) for c in _t(edge.Vertexes[0].Point)] if edge.Vertexes else None
            unsampled.append(unsampled_entry(label, "degenerate", point,
                                             "degenerate edge: a collapsed boundary (cone apex or sphere pole); "
                                             "the surface is singular here"))
            continue
        if edge.Length < SHORT_EDGE_MM:
            unsampled.append(unsampled_entry(label, "too_short", _fault_point(edge),
                                             f"edge shorter than {SHORT_EDGE_MM} mm"))
            continue
        faces = _faces_of(shape, edge)
        face_ids = [f"{obj.Name}.Face{_same_index(shape.Faces, f)}" for f in faces]
        point = _fault_point(edge)
        if not faces:
            unsampled.append(unsampled_entry(label, "no_face", point, "edge belongs to no face (a wire)"))
            continue
        if len(faces) > 2:
            unsampled.append(unsampled_entry(label, "non_manifold", point,
                                             f"edge shared by {len(faces)} faces; continuity is defined for two",
                                             face_ids))
            continue
        if len(faces) == 1 and edge.isSeam(faces[0]):
            unsampled.append(unsampled_entry(label, "periodic_seam", point,
                                             "closing seam of a periodic face; both sides are the same face",
                                             face_ids))
            continue
        if measured >= max_edges:
            unsampled.append(unsampled_entry(label, "budget_edges", point,
                                             f"edge budget of {max_edges} reached", face_ids))
            continue
        if time.monotonic() - started > budget:
            unsampled.append(unsampled_entry(label, "budget_time", point,
                                             f"time budget of {budget:g} s reached", face_ids))
            continue

        partner_label = None
        note = None
        if len(faces) == 2:
            face_a, face_b = faces
            edges_a = edges_b = [edge]
            boundary_a = boundary_b = edge
            kind = "shared"
            try:
                _SharedSeam(edge, face_a, face_b, edge, search, thresholds)
                factory = _SharedSeam
            except Exception:  # noqa: BLE001 - no p-curve: fall back to the projected measure
                factory = None
                note = ("no p-curve on one of the faces: positional gap not measured on the faces' own "
                        "parametrisation (the shared edge is its own nearest point)")
        else:
            if pool is None:
                pool = _free_pool(objects)
            found = _partner(pool, key, edge, faces[0], search)
            if found is None:
                unsampled.append(unsampled_entry(
                    label, "free_edge_no_partner", point,
                    f"free edge with no other free edge within {search:g} mm: an open boundary", face_ids))
                continue
            _d, p_obj, p_shape, p_index, p_edge, p_face = found
            consumed.add((p_obj.Name, p_index))
            face_a, face_b = faces[0], p_face
            edges_a, edges_b = [edge], [p_edge]
            boundary_a, boundary_b = edge, p_edge
            kind = "free_pair"
            factory = None
            partner_label = f"{p_obj.Name}.Edge{p_index}"
            face_ids.append(f"{p_obj.Name}.Face{_same_index(p_shape.Faces, p_face)}")
        report = sa.continuity(face_a, face_b, edges_a, boundary_b, edges_b, boundary_a,
                               thresholds=thresholds, search=search, base=base, levels=levels, worst=worst,
                               seam_factory=factory)
        measured += 1
        length = float(edge.Length)

        def params_of(fraction, edge=edge, length=length):
            if fraction is None:
                return None
            return round(float(edge.getParameterByLength(min(max(fraction, 0.0), 1.0) * length)), 9)

        entry = edge_entry(label, kind, face_ids, partner_label, round(length, 9), report, params_of, required)
        if note:
            entry["notes"].append(note)
        entry["thresholds"] = report["thresholds"]
        entries.append(entry)

    validity = None
    if want_validity:
        validity = {}
        valid = True
        for name, obj in objects.items():
            summary = validity_summary(obj.Shape, name, thresholds[0])
            validity[name] = summary
            valid = valid and summary["valid"]
        validity = {"valid": valid, "objects": validity}

    singular = [{"edge": e["id"], "point": p} for e in entries for p in e.get("singular_points", ())]
    return {
        "schema": SCHEMA,
        "units": {"length": "mm", "angle": "deg", "curvature": "1/mm"},
        "frame": "document global coordinates; G2 frame per station is (edge tangent, normal x tangent)",
        "thresholds": {"g0_mm": thresholds[0], "g1_deg": thresholds[1], "g2_absolute_per_mm": thresholds[2],
                       "g2_relative": thresholds[3], "search_mm": search, "stations": base,
                       "refine_levels": levels},
        "overall": overall(entries, unsampled, validity, required),
        "edges": entries,
        "worst": {m: worst_across(entries, m, worst) for m in ("g0", "g1", "g2")},
        "unsampled": unsampled,
        "singular": singular,
        "validity": validity,
        "targets": sorted(objects),
        "fingerprints": {name: fingerprint(obj.Shape) for name, obj in objects.items()},
        "evidence": ("sampled stations along each edge (adaptive refinement); a class is not a formal global "
                     "continuity proof. Edges listed under unsampled were not measured."),
        "elapsed_s": round(time.monotonic() - started, 3),
    }


def analyze_continuity(ctx: HandlerContext) -> None:
    """CAD.ANALYZE.CONTINUITY (CR-09): edge/body continuity with located failures, stored on the document."""
    op = ctx.command.command_id
    params = ctx.command.params
    report = analyze(ctx, params, op)
    report["scope"] = {"target": [str(t) for t in as_list(params.get("target"))],
                       "edges": [str(e) for e in as_list(params.get("edge_refs")) if not isinstance(e, dict)]}
    report["id"] = "QR-%d" % int(time.time() * 1000)
    report["created"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    report["key"] = report_key(report["targets"], report["scope"]["edges"])
    report = compact(report)
    stored = False
    if params.get("store", True) is not False and not ctx.dry_run and ctx.document is not None:
        store_report(ctx.document, report)
        stored = True
    report["stored"] = stored
    ctx.artifacts.append(OperationArtifact(kind="quality_continuity_report", payload=report))


#: Merged into the CAD handlers by ``features.FEATURE_HANDLERS``.
QUALITY_HANDLERS = {"CAD.ANALYZE.CONTINUITY": analyze_continuity}
