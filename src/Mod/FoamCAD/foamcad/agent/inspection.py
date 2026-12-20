# SPDX-License-Identifier: LGPL-2.1-or-later
"""Extended document and topology inspection (Master Plan §4, §7, FC10).

Exposes body/component hierarchy, stable IDs, local and world placements,
bounding boxes, volumes, face/edge descriptors, dependencies, and validation state.
"""

from __future__ import annotations

from ..cad.tolerance_health import valid_in_own_frame  # noqa: E402 - BUG-2497: the one validity rule

import copy
import math
import threading
from typing import Any


def _round_val(val: float, digits: int = 6) -> float:
    return round(float(val), digits)


def _draft_dimension(obj):
    """M7 D-B080-6: a Draft linear dimension's measured distance and its two points (mm), else None."""
    if getattr(getattr(obj, "Proxy", None), "Type", "") not in ("LinearDimension", "Dimension"):
        return None
    try:
        start, end = obj.Start, obj.End
        distance = obj.Distance
    except AttributeError:
        return None
    value = getattr(distance, "Value", distance)
    return {"distance_mm": _round_val(float(value)), "start_mm": _vec_to_list(start), "end_mm": _vec_to_list(end)}


def _vec_to_list(vec: Any, digits: int = 6) -> list[float]:
    return [_round_val(getattr(vec, attr, 0.0), digits) for attr in ("x", "y", "z")]


def _geometry(sub: Any, name: str) -> Any:
    """Underlying curve/surface, or None; degenerated edges (sphere poles) raise TypeError."""
    try:
        return getattr(sub, name, None)
    except Exception:
        return None


def _bbox(shape: Any, tight: bool = False) -> dict[str, Any] | None:
    """The loose `Shape.BoundBox` (guaranteed to enclose; on splines up to ~8%
    large), or with `tight` the `optimalBoundingBox` (SM-35, as CAD.MEASURE)."""
    bbox = getattr(shape, "BoundBox", None)
    if bbox:
        from ..cad.handlers import enclosing_bounds, optimal_bounds  # noqa: PLC0415

        bbox = optimal_bounds(shape) if tight else enclosing_bounds(shape)  # BUG-191: not the mesh's box
    if not bbox:
        return None
    # BUG-2916: an empty shape's box is void (min = +DBL_MAX, max = -DBL_MAX; its lengths overflow to -inf, which
    # JSON cannot carry): report no box for it, not a failure of the whole inspection
    keys = ("XMin", "YMin", "ZMin", "XMax", "YMax", "ZMax", "XLength", "YLength", "ZLength")
    values = [float(getattr(bbox, k, 0.0)) for k in keys]
    if not all(math.isfinite(v) for v in values) or any(lo > hi for lo, hi in zip(values[0:3], values[3:6])):
        return None
    return {
        "xmin": _round_val(bbox.XMin),
        "ymin": _round_val(bbox.YMin),
        "zmin": _round_val(bbox.ZMin),
        "xmax": _round_val(bbox.XMax),
        "ymax": _round_val(bbox.YMax),
        "zmax": _round_val(bbox.ZMax),
        "lengths": [
            _round_val(bbox.XLength),
            _round_val(bbox.YLength),
            _round_val(bbox.ZLength),
        ],
    }


#: BUG-2270: seconds one inspect call may spend on adaptive volumes. `Shape.Volume` is a fixed-point integral
#: that read 14.18 L for an airframe whose faces integrate to 13.17 L (7.6 % high); the adaptive integral costs
#: seconds per large freeform shape (about 80 s for the whole drone document), so a call past this budget reports
#: the plain read for the rest, marked `volume_approximate`, and the next call refines them (those summaries are
#: not cached).
VOLUME_BUDGET_S = 20.0
_volume_spent = [0.0]


def _volume_of(shape: Any) -> tuple[float, bool]:
    """(volume, approximate): adaptive on freeform faces while the call's budget lasts.

    BUG-1860: a shape with solids that is not itself a Solid (a compound with a loose face) is the sum over its
    solids, each read the same way; its own Volume carries a spurious term per loose face. No solids: as before,
    except an open shape (M7 D-B040-5): a surface encloses nothing, and its Volume read was any sign and size.
    """
    solids = list(getattr(shape, "Solids", None) or ())
    if not solids and not bool(getattr(shape, "isClosed", lambda: True)()):
        return 0.0, False
    if solids and getattr(shape, "ShapeType", "Solid") != "Solid":
        parts = [_volume_of(solid) for solid in solids]
        return _round_val(sum(value for value, _approx in parts)), any(approx for _value, approx in parts)
    plain = _round_val(getattr(shape, "Volume", 0.0))
    try:
        import time  # noqa: PLC0415

        from ..cad.volume import ANALYTIC, reported_volume  # noqa: PLC0415

        if {type(face.Surface).__name__ for face in shape.Faces} <= ANALYTIC:
            return plain, False  # the plain read is exact on analytic faces
        if _volume_spent[0] >= VOLUME_BUDGET_S:
            return plain, True
        started = time.perf_counter()
        value = _round_val(reported_volume(shape))
        _volume_spent[0] += time.perf_counter() - started
        return value, False
    except Exception:  # noqa: BLE001 - a shape the integration cannot read keeps the plain read
        return plain, False


def _measure(shape: Any) -> dict[str, Any]:
    """Validity, mass properties and face/edge descriptors of one shape."""
    solids = len(getattr(shape, "Solids", ()))
    valid = valid_in_own_frame(shape)
    volume, approximate = _volume_of(shape)
    entry: dict[str, Any] = {"valid": valid, "solids": solids, "volume_mm3": volume}
    if approximate:
        entry["volume_approximate"] = True
    closed = bool(getattr(shape, "isClosed", lambda: True)())
    checks = failed_checks(shape, valid, solids, closed, volume)
    entry["failed_checks"] = checks  # PLAN-022 R4: which checks the body fails ([] for a sound one)
    entry["geometry"] = {
        "valid": valid,
        "closed": closed,
        "solids": solids,
        "faces_count": len(getattr(shape, "Faces", ())),
        "edges_count": len(getattr(shape, "Edges", ())),
        "volume_mm3": volume,
        "area_mm2": _round_val(getattr(shape, "Area", 0.0)),
        "bbox": _bbox(shape),  # loose; kept for compatibility
        "bbox_tight": _bbox(shape, tight=True),  # None when the build cannot compute it
    }
    entry.update(element_descriptors(shape))
    return entry


def element_descriptors(shape: Any) -> dict[str, list[dict[str, Any]]]:
    """{"faces": [...], "edges": [...]}: the face and edge descriptors of `_measure`, without its validity check,
    volume or tight box (BUG-4195/4239: reference_resolve needs only these)."""
    faces_info: list[dict[str, Any]] = []
    for findex, face in enumerate(getattr(shape, "Faces", ()), start=1):
        surf = _geometry(face, "Surface")
        surface_type = type(surf).__name__.replace("Geom", "").lower() if surf is not None else "other"

        normal = [0.0, 0.0, 0.0]
        try:
            # normalAt takes surface (u, v), not x/y; use the middle of the face's range.
            u0, u1, v0, v1 = face.ParameterRange
            norm = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
            normal = _vec_to_list(norm)
        except Exception:
            try:
                normal = _vec_to_list(face.Surface.Axis)
            except Exception:
                pass

        finfo: dict[str, Any] = {
            "reference": f"Face{findex}",
            "surface_type": surface_type,
            "area_mm2": _round_val(face.Area),
            "centroid_mm": _vec_to_list(face.CenterOfMass),
            "normal": normal,
        }
        if surface_type == "cylinder":
            try:
                finfo["radius_mm"] = _round_val(face.Surface.Radius)
            except Exception:
                pass
        faces_info.append(finfo)

    edges_info: list[dict[str, Any]] = []
    for eindex, edge in enumerate(getattr(shape, "Edges", ()), start=1):
        curve = _geometry(edge, "Curve")
        curve_type = type(curve).__name__.replace("Geom", "").lower() if curve is not None else "other"

        einfo: dict[str, Any] = {
            "reference": f"Edge{eindex}",
            "curve_type": curve_type,
            "length_mm": _round_val(edge.Length),
        }
        # BUG-057: a position for every curve type, so edges with no radius
        # or centre (B-spline blade/hub junctions) can still be told apart.
        try:
            first, last = edge.ParameterRange
            einfo["midpoint_mm"] = _vec_to_list(edge.valueAt((first + last) / 2))
            einfo["start_mm"] = _vec_to_list(edge.valueAt(first))
            einfo["end_mm"] = _vec_to_list(edge.valueAt(last))
        except Exception:
            pass  # a degenerated edge (sphere pole) has no curve to evaluate
        if curve_type == "circle":
            try:
                einfo["radius_mm"] = _round_val(edge.Curve.Radius)
                einfo["center_mm"] = _vec_to_list(edge.Curve.Center)
            except Exception:
                pass
        edges_info.append(einfo)
    return {"faces": faces_info, "edges": edges_info}


#: PLAN-022 R4: the checks `failed_checks` names, in order; documented in Host/MCP-WORKFLOW.md.
CHECKS = ("not_closed", "self_intersecting", "zero_volume", "tolerance_above_limit", "invalid_topology",
          "recompute_failed", "degenerate_loft")


def _loft_faults(document: Any) -> dict:
    """{name: fault} of the document's lofts that are wrong for their sections (BUG-2722). OpenCascade builds a
    loft over a section of no size, or over sections out of station order, as a shape BRepCheck calls valid."""
    try:
        from ..cad import loft_precheck  # noqa: PLC0415

        return loft_precheck.faults(loft_precheck.features(document))
    except Exception:  # noqa: BLE001 - inspection never fails on a loft it cannot read
        return {}


def mark_loft_fault(entry: dict[str, Any], obj: Any, faults: dict) -> None:
    """BUG-2722: a loft that is wrong for its sections, and everything built on it, is not valid: the entry fails
    ``degenerate_loft`` and ``loft_fault`` names the loft, the pre-check code, the reason and the section."""
    if not faults or "valid" not in entry:
        return
    _apply_loft_fault(entry, _blamed(obj, faults))


def _blamed(obj: Any, faults: dict) -> Any:
    """`loft_precheck.blamed(obj, faults)` (reads the document: owner thread), or None without faults."""
    if not faults:
        return None
    from ..cad import loft_precheck  # noqa: PLC0415

    return loft_precheck.blamed(obj, faults)


def _apply_loft_fault(entry: dict[str, Any], blamed: Any) -> None:
    if blamed is None or "valid" not in entry:
        return
    entry["valid"] = False
    if "geometry" in entry:
        entry["geometry"]["valid"] = False
    entry["failed_checks"] = [*entry.get("failed_checks", ()), "degenerate_loft"]
    entry["loft_fault"] = {"loft": blamed[0], **{key: blamed[1][key] for key in ("code", "message", "station")}}


def _self_intersecting(shape: Any) -> bool:
    """Whether the BOP argument check finds a self-intersection (only run on a body that is already invalid)."""
    try:
        shape.check(True)
    except Exception as exc:  # noqa: BLE001 - the check reports its findings by raising
        return "SelfIntersect" in str(exc) or "self-intersect" in str(exc).lower()
    return False


def failed_checks(shape: Any, valid: bool, solids: int, closed: bool, volume: float) -> list[str]:
    """The checks a body fails (PLAN-022 R4): not_closed, self_intersecting, zero_volume, tolerance_above_limit,
    and invalid_topology when BRepCheck refuses it for none of those. [] for a sound body or a non-solid shape that
    is valid (a surface is not expected to be closed)."""
    checks = []
    if solids and not closed:
        checks.append("not_closed")
    if not valid and _self_intersecting(shape):
        checks.append("self_intersecting")
    if solids:
        try:
            size = float(shape.BoundBox.DiagonalLength)
        except Exception:  # noqa: BLE001
            size = 0.0
        if abs(volume) <= 1e-9 * max(size, 1.0) ** 3:
            checks.append("zero_volume")
    try:
        from ..cad.tolerance_health import damaged  # noqa: PLC0415

        if (solids or not valid) and damaged(shape):
            checks.append("tolerance_above_limit")
    except Exception:  # noqa: BLE001 - no tolerance read, no tolerance finding
        pass
    if not valid and not checks:
        checks.append("invalid_topology")
    return checks


def mark_invalid_since(entries: list[dict[str, Any]]) -> None:
    """PLAN-022 R4: each invalid entry's ``invalid_since``, the earliest feature in its own dependency chain that is
    invalid itself (the history ``root`` when the feature state names one); the entry itself when its inputs are
    sound. An entry is invalid when it fails a check, is not valid, its recompute failed, or its history state is
    error or blocked (a feature the user suppressed is not invalid)."""
    by_name = {entry["id"]: entry for entry in entries}

    def bad(entry):
        return bool(entry.get("failed_checks") or entry.get("state") or entry.get("valid") is False
                    or (entry.get("feature_state") or {}).get("kind") in ("error", "blocked"))

    def ancestors(name):
        order, seen, frontier = [], {name}, list(by_name[name].get("children", ()))
        while frontier:
            current = frontier.pop(0)
            if current in seen or current not in by_name:
                continue
            seen.add(current)
            order.append(current)
            frontier.extend(by_name[current].get("children", ()))
        return order

    for entry in entries:
        if not bad(entry):
            # A feature with no shape of its own downstream of a bad one was never rebuilt: blocked by its input.
            if entry.get("valid") is None and entry.get("children"):
                inputs = [a for a in ancestors(entry["id"]) if bad(by_name[a])]
                if inputs:
                    entry["invalid_since"] = next((a for a in inputs if not any(bad(by_name[b])
                                                                                for b in ancestors(a))), inputs[0])
            continue
        root = (entry.get("feature_state") or {}).get("root")
        if root and root in by_name:
            entry["invalid_since"] = root
            continue
        earliest = entry["id"]
        for name in ancestors(entry["id"]):  # nearest first: the last bad one with no bad input of its own
            if bad(by_name[name]) and not any(bad(by_name[a]) for a in ancestors(name)):
                earliest = name
        entry["invalid_since"] = earliest


#: BUG-080: {document name: {object name: (shape, summary)}}. Measuring every
#: face of every shape held the GUI thread for over two minutes per call on the
#: quadcopter (445 links, ~800 shapes), and agents inspect after most steps. A
#: summary is reused while the object's shape is the same one -- same TShape,
#: orientation and matrix -- and rebuilt per call, so only live objects stay.
_SUMMARIES: dict[str, dict[str, tuple[Any, dict[str, Any]]]] = {}

#: Documents tracked at once; the oldest is dropped first.
_SUMMARY_DOCUMENTS = 8


def _same_shape(a: Any, b: Any) -> bool:
    try:
        return a.isEqual(b) or (a.isPartner(b) and a.Orientation == b.Orientation
                                and a.Matrix == b.Matrix)
    except Exception:
        return False


def _rigid(matrix: Any) -> bool:
    """Whether `matrix` is a rotation plus translation (no scale or shear)."""
    rows = [[matrix.A[4 * r + c] for c in range(3)] for r in range(3)]
    return all(abs(sum(rows[i][k] * rows[j][k] for k in range(3)) - (i == j)) < 1e-9
               for i in range(3) for j in range(3))


def _moved(summary: dict[str, Any], shape: Any, relative: Any) -> dict[str, Any]:
    """`summary` of a partner shape, carried to `shape` by the rigid `relative`."""
    a = relative.A  # row-major 4x4

    def direction(values):
        return [_round_val(sum(a[4 * r + c] * values[c] for c in range(3))) for r in range(3)]

    def point(values):
        return [_round_val(sum(a[4 * r + c] * values[c] for c in range(3)) + a[4 * r + 3])
                for r in range(3)]

    result = copy.deepcopy(summary)
    result["geometry"]["bbox"] = _bbox(shape)
    result["geometry"]["bbox_tight"] = _bbox(shape, tight=True)  # a moved tight box is not the old one moved
    for face in result["faces"]:
        face["centroid_mm"] = point(face["centroid_mm"])
        if any(face["normal"]):
            face["normal"] = direction(face["normal"])
    for edge in result["edges"]:
        for key in ("center_mm", "midpoint_mm", "start_mm", "end_mm"):
            if key in edge:
                edge[key] = point(edge[key])
    return result


def _link_source(obj: Any, shape: Any) -> tuple[str, Any, Any] | None:
    """(source name, source shape, rigid relative matrix) when `obj` is a link whose shape is its source's TShape
    at another placement, else None. Reads the document, so it runs on the owner thread (BUG-4270)."""
    try:
        source = obj.getLinkedObject(True) if obj.isDerivedFrom("App::Link") else None
    except Exception:
        source = None
    if source is None or source is obj:
        return None
    source_shape = getattr(source, "Shape", None)
    try:
        partner = (source_shape is not None and not source_shape.isNull() and source_shape.isPartner(shape)
                   and source_shape.Orientation == shape.Orientation)
        relative = shape.Matrix.multiply(source_shape.Matrix.inverse()) if partner else None
    except Exception:
        relative = None
    if relative is None or not _rigid(relative):
        return None
    return getattr(source, "Name", ""), source_shape, relative


def _summary(name: str, shape: Any, link: tuple | None, cache: dict, fresh: dict) -> dict[str, Any]:
    """`_measure(shape)`, reused from the last call or from a link's source. Reads shapes only (BUG-4270)."""
    hit = cache.get(name) or fresh.get(name)
    if hit is not None and _same_shape(hit[0], shape):
        fresh[name] = hit
        return copy.deepcopy(hit[1])
    if link is not None:
        # A link's shape is its source's TShape at another placement: validity,
        # volume, areas and counts carry over; points move with the placement.
        source_name, source_shape, relative = link
        summary = _moved(_summary(source_name, source_shape, None, cache, fresh), shape, relative)
    else:
        summary = _measure(shape)
    if not summary.get("volume_approximate"):
        fresh[name] = (shape, summary)  # an approximate volume is recomputed by the next call
    return copy.deepcopy(summary)


def _feature_state(obj: Any) -> dict[str, str] | None:
    """The history state of a feature that is not ok (error, blocked, suppressed, rolled back), or None.

    BUG-2279: a feature a failed rebuild put into an error state (or blocked behind one) was listed like
    a healthy one; the agent learned of the failure only from the run status.
    """
    try:
        from ..cad import history  # noqa: PLC0415

        state = history.state_of(obj)
    except Exception:  # noqa: BLE001 - inspection never fails on a feature it cannot classify
        return None
    if state.get("kind", "ok") == "ok":
        return None
    return {key: value for key, value in state.items() if value}


def _metadata(obj: Any) -> dict[str, Any]:
    """`cad.part_properties.object_metadata`, or {} when it cannot be read (BUG-2476)."""
    try:
        from ..cad.part_properties import object_metadata  # noqa: PLC0415

        return object_metadata(obj)
    except Exception:  # noqa: BLE001 - inspection never fails on metadata it cannot read
        return {}


_FINISH_LOCK = threading.Lock()  # `_SUMMARIES` and `_volume_spent` are shared by every session thread


def finish_inspection(job: tuple, pace: Any = None) -> None:
    """BUG-4270: measure the shapes of one `inspect_document` job and fill its entries in place. It reads shapes
    only, so a live session runs it on its own thread: the tight box and the adaptive volume held the window for
    seconds when they ran on the owner thread. *pace* (a no-op run on the owner thread) gives the window a turn
    after every `PACE_S` of running, as the inventory's measuring does (BUG-4131)."""
    from ..query.read_models import _paced, _quick_switch  # noqa: PLC0415

    doc_name, shaped, entries = job
    with _FINISH_LOCK, _quick_switch(), _paced(pace):
        cache = _SUMMARIES.pop(doc_name, {})
        _volume_spent[0] = 0.0
        fresh: dict[str, tuple[Any, dict[str, Any]]] = {}
        for entry, name, shape, link, stale, blamed in shaped:
            entry.update(_summary(name, shape, link, cache, fresh))
            if stale:
                entry["failed_checks"] = stale + [c for c in entry.get("failed_checks", ()) if c not in stale]
            _apply_loft_fault(entry, blamed)
        mark_invalid_since(entries)
        while len(_SUMMARIES) >= _SUMMARY_DOCUMENTS:
            del _SUMMARIES[next(iter(_SUMMARIES))]
        _SUMMARIES[doc_name] = fresh


def object_elements(doc_name: str, name: str, shape: Any) -> dict[str, list[dict[str, Any]]]:
    """BUG-4195/4239: the face and edge descriptors of one object's `shape`, from the last inspection's summary
    while the shape is the same one, else read from the shape alone. reference_resolve runs on the owner (GUI)
    thread and measured the whole document for them: every body's BRepCheck, adaptive volume and tight box."""
    hit = _SUMMARIES.get(doc_name, {}).get(name)  # no _FINISH_LOCK: a running inspection must not hold this thread
    if hit is not None and _same_shape(hit[0], shape):
        return {"faces": copy.deepcopy(hit[1]["faces"]), "edges": copy.deepcopy(hit[1]["edges"])}
    return element_descriptors(shape)


def inspect_document(document: Any, facade: Any = None, deferred: list | None = None) -> dict[str, Any]:
    """Expose complete CAD inspection state required by §4 and §7.

    BUG-4270: with a `deferred` list the shapes are not measured here: the call reads the document (on the owner
    thread) and appends one job, which `finish_inspection` measures on the caller's own thread, filling the
    returned entries in place. Without it the call measures them itself, as before."""
    head_rev = str(facade.head) if facade and hasattr(facade, "head") else ""
    doc_name = getattr(document, "Name", "Unnamed")

    components: list[dict[str, Any]] = []
    objects: list[dict[str, Any]] = []
    shaped: list[tuple] = []  # (entry, name, shape, link, stale failed_checks, loft blame)
    loft_faults = _loft_faults(document)
    try:  # BUG-2953: every placed copy of an object, with the tree selection path Select All Instances uses
        from ..cad.instances import instances_by_source  # noqa: PLC0415

        all_instances = instances_by_source(document)
    except Exception:  # noqa: BLE001 - inspection never fails on a record it cannot read
        all_instances = {}

    for obj in getattr(document, "Objects", ()):
        type_id = getattr(obj, "TypeId", "")
        obj_name = getattr(obj, "Name", "")
        obj_label = getattr(obj, "Label", obj_name)

        # Placement
        placement = getattr(obj, "Placement", None)
        base = _vec_to_list(placement.Base) if placement else [0.0, 0.0, 0.0]
        rot = placement.Rotation if placement else None
        rotation_dict = {
            "axis": _vec_to_list(rot.Axis) if rot else [0.0, 0.0, 1.0],
            "angle_deg": _round_val(math.degrees(rot.Angle)) if rot else 0.0,
        }

        # Hierarchy & Dependencies
        parents = [p.Name for p in getattr(obj, "InList", ())]
        children = [c.Name for c in getattr(obj, "OutList", ())]

        is_component = type_id in ("App::Part", "Part::Part")

        entry: dict[str, Any] = {
            "id": obj_name,
            "label": obj_label,
            "type": type_id,
            "is_component": is_component,
            "placement": {"base_mm": base, "rotation": rotation_dict},
            "parents": parents,
            "children": children,
            # BUG-2504: headless there is no view provider; the object's own Visibility is what a save keeps
            "visible": getattr(getattr(obj, "ViewObject", None) or obj, "Visibility", True),
        }
        if getattr(obj, "Suppressed", False) is True:  # BUG-1920: a feature an edit switched off is not silent
            entry["suppressed"] = True
        if getattr(obj, "RefineSkipped", False) is True:  # BUG-2478/2486: Refine is on but the shape is unrefined
            entry["refine_skipped"] = True
        broken = [s for s in (getattr(obj, "State", None) or ()) if s in ("Invalid", "Error")]
        if broken:
            entry["state"] = broken
            # BUG-2279: a feature whose recompute failed keeps its last good shape; say so, with the reason
            entry["shape_stale"] = True
            try:
                status = obj.getStatusString()
            except Exception:  # noqa: BLE001 - the reason is a courtesy
                status = ""
            if status and status != "Valid":
                entry["error"] = status
            entry["failed_checks"] = ["recompute_failed"]  # PLAN-022 R4; the shape's own checks follow
        held = _feature_state(obj)
        if held is not None:
            entry["feature_state"] = held
        measured = _draft_dimension(obj)
        if measured:  # M7 D-B080-6: what a Draft dimension says, not only its (zero) placement
            entry["dimension"] = measured
        if obj_name in all_instances:
            entry["instances"] = all_instances[obj_name]
        metadata = _metadata(obj)
        if metadata:  # BUG-2476: description, comment and custom properties read back
            entry["metadata"] = metadata
        if "RelationKind" in (getattr(obj, "PropertiesList", None) or ()):  # BUG-2498: a lasting feature relation
            try:
                from ..cad.feature_relations import describe  # noqa: PLC0415

                entry["relation"] = describe(obj)
            except Exception:  # noqa: BLE001 - inspection never fails on a record it cannot read
                pass
        color = getattr(obj, "FoamCADColor", None)  # set by CAD.APPEARANCE.SET (BUG-043)
        if color is not None:
            entry["appearance"] = {
                "color": [_round_val(c, 4) for c in tuple(color)[:3]],
                "transparency": int(getattr(obj, "FoamCADTransparency", 0) or 0),
            }
            from ..cad.assembly_operations import native_appearance  # noqa: PLC0415

            native = native_appearance(obj)
            if native is not None:  # ISSUE-37: a native Set Appearance since; report the screen
                entry["appearance"] = {
                    "color": [_round_val(c, 4) for c in native[0]],
                    "transparency": native[1],
                    "source": "view",
                    "stored": entry["appearance"],
                }

        shape = getattr(obj, "Shape", None)
        if shape is not None and not getattr(shape, "isNull", lambda: True)():
            shaped.append((entry, obj_name, shape, _link_source(obj, shape), entry.pop("failed_checks", []),
                           _blamed(obj, loft_faults)))

        if is_component:
            components.append(entry)
        else:
            objects.append(entry)

    job = (doc_name, shaped, objects + components)
    if deferred is None:
        finish_inspection(job)
    else:
        deferred.append(job)
    result = {
        "document": doc_name,
        "revision": head_rev,
        "components": components,
        "objects": objects,
        "total_objects": len(objects) + len(components),
    }
    try:  # BUG-2478: values set but not regenerated (PARAM.SET without rebuild, a refused PARAM.REGENERATE);
        # formula-driven ones follow what they read and are left out
        pending = {row["export_name"]: {"value": row.get("value"), "model_value": row["model_value"]}
                   for row in facade.parameters()
                   if row.get("regenerate_pending") and not row.get("formula")} if facade is not None else {}
    except Exception:  # noqa: BLE001 - a facade without a registry read has nothing pending
        pending = {}
    if pending:
        result["parameters_pending"] = pending
    return result
