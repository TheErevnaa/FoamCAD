# SPDX-License-Identifier: LGPL-2.1-or-later
"""Topological reference resolution and ambiguity handling (Master Plan §4, §7).

Enforces conservative reference resolution:
- Ambiguous queries with multiple candidates are refused with AMBIGUOUS_REFERENCE.
- Missing entities are refused with MISSING_REFERENCE.
- Silent fallback (e.g. 'nearest face') is strictly forbidden (§7).
"""

from __future__ import annotations

import math
from typing import Any, Mapping

from ..facade.result_names import hidden_base
from .errors import CadApiError, ErrorCode
from .inspection import _geometry, _round_val, _vec_to_list, element_descriptors, object_elements

#: How far (mm) a vertex may be from ``near`` and still match it.
VERTEX_TOLERANCE_MM = 1e-3


def _parse_axis_vector(axis: str | list[float] | tuple[float, ...]) -> list[float]:
    if isinstance(axis, (list, tuple)) and len(axis) == 3:
        mag = math.sqrt(axis[0] ** 2 + axis[1] ** 2 + axis[2] ** 2)
        if mag > 1e-9:
            return [axis[0] / mag, axis[1] / mag, axis[2] / mag]
        raise CadApiError(ErrorCode.INVALID_INPUT, "Reference normal must not be a zero vector")
    axis_str = str(axis).strip().lower()
    table = {
        "+x": [1.0, 0.0, 0.0],
        "-x": [-1.0, 0.0, 0.0],
        "+y": [0.0, 1.0, 0.0],
        "-y": [0.0, -1.0, 0.0],
        "+z": [0.0, 0.0, 1.0],
        "-z": [0.0, 0.0, -1.0],
        "x": [1.0, 0.0, 0.0],
        "y": [0.0, 1.0, 0.0],
        "z": [0.0, 0.0, 1.0],
    }
    if axis_str not in table:
        # Never guess +z: a typo would silently pick the wrong face (§7).
        raise CadApiError(ErrorCode.INVALID_INPUT, f"Unknown reference normal {axis!r}; use +x/-x/+y/-y/+z/-z or a vector")
    return table[axis_str]


def _dot(a: list[float], b: list[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _vertices(shape: Any) -> list[dict[str, Any]]:
    return [{"reference": f"Vertex{k}", "point_mm": _vec_to_list(v.Point)}
            for k, v in enumerate(getattr(shape, "Vertexes", ()), start=1)]


def _member_elements(document: Any, body_name: str) -> dict[str, list]:
    """BUG-2789: ``Asm.Sub.LA`` names a member of an assembly; its elements in the top assembly's frame."""
    top_name, _, sub = body_name.partition(".")
    top = document.getObject(top_name)
    if top is None:
        raise CadApiError(ErrorCode.MISSING_REFERENCE,
                          f"Object {top_name!r} does not exist in document {getattr(document, 'Name', '')}")
    try:
        found = top.getSubObject(sub + ".", retType=1)
        shape = top.getSubObject(sub + ".", retType=0)  # the member's shape, placed in the top object's frame
    except Exception:  # noqa: BLE001 - a path the object cannot follow
        found = shape = None
    if found is None:
        raise CadApiError(ErrorCode.MISSING_REFERENCE, f"{top_name} has no member {sub!r} (path {body_name!r})")
    if shape is None or not hasattr(shape, "isNull") or shape.isNull():
        raise CadApiError(ErrorCode.MISSING_REFERENCE, f"Member {body_name!r} contains no valid geometry")
    measured = element_descriptors(shape)  # BUG-4195/4239: elements only, no BRepCheck or volume
    return {"face": measured["faces"], "edge": measured["edges"], "vertex": _vertices(shape)}


def _drawn(view: Any, getter: str) -> list:
    """Every element a drawing view draws, in the page's own numbering (from 0)."""
    found = []
    while True:
        try:
            element = getattr(view, getter)(len(found))
        except Exception:  # noqa: BLE001 - past the last index
            return found
        if element is None:
            return found
        found.append(element)


def _view_elements(view: Any) -> dict[str, list]:
    """BUG-2789: a drawing view's drawn edges and vertices (``View.Edge0``, ``View.Vertex0``), in sheet mm."""
    scale = float(getattr(view, "Scale", 1.0) or 1.0)
    edges = []
    for k, edge in enumerate(_drawn(view, "getEdgeByIndex")):
        curve = _geometry(edge, "Curve")
        entry = {"reference": f"Edge{k}",
                 "curve_type": type(curve).__name__.replace("Geom", "").lower() if curve is not None else "other",
                 "length_mm": _round_val(edge.Length * scale)}
        try:
            first, last = edge.ParameterRange
            mid = edge.valueAt((first + last) / 2)
            entry["midpoint_mm"] = [_round_val(mid.x * scale), _round_val(mid.y * scale)]
        except Exception:  # noqa: BLE001 - a degenerated edge has no curve to evaluate
            pass
        if entry["curve_type"] == "circle":
            try:
                entry["radius_mm"] = _round_val(edge.Curve.Radius * scale)
            except Exception:  # noqa: BLE001
                pass
        edges.append(entry)
    vertices = []
    for k, vertex in enumerate(_drawn(view, "getVertexByIndex")):
        point = getattr(vertex, "Point", vertex)
        vertices.append({"reference": f"Vertex{k}",
                         "point_mm": [_round_val(point.x * scale), _round_val(point.y * scale)]})
    return {"face": [], "edge": edges, "vertex": vertices}


def resolve_reference(
    document: Any,
    query: Mapping[str, Any],
    *,
    facade: Any = None,
    expected_revision: str | None = None,
) -> dict[str, Any]:
    """Resolve a topological reference safely against the active document.

    Raises CadApiError with:
    - STALE_REVISION if expected_revision does not match current head.
    - MISSING_REFERENCE if the body or target element is not found.
    - AMBIGUOUS_REFERENCE if multiple elements match the query criteria.
    """
    head_rev = str(facade.head) if facade and hasattr(facade, "head") else ""
    if expected_revision and head_rev and expected_revision != head_rev:
        raise CadApiError(
            ErrorCode.STALE_REVISION,
            f"Document revision changed from {expected_revision} to {head_rev}; replan query against current state",
        )

    body_name = str(query.get("body", ""))
    if not body_name:
        raise CadApiError(
            ErrorCode.INVALID_INPUT,
            "Reference query must specify 'body' (the target object name)",
        )

    element_type = str(query.get("type", "face")).lower()
    obj = getattr(document, "getObject", lambda _: None)(body_name)
    if obj is None and "." in body_name:
        elements = _member_elements(document, body_name)
    elif obj is None:
        raise CadApiError(
            ErrorCode.MISSING_REFERENCE,
            f"Object {body_name!r} does not exist in document {getattr(document, 'Name', '')}",
        )
    elif str(getattr(obj, "TypeId", "")).startswith("TechDraw::") and hasattr(obj, "getEdgeByIndex"):
        if element_type == "face":
            raise CadApiError(ErrorCode.INVALID_INPUT,
                              f"{body_name} is a drawing view: it draws edges and vertices, not faces")
        elements = _view_elements(obj)
    else:
        # BUG-4195/4239: this runs on the owner (GUI) thread; only the named object's elements are read, not a whole
        # document inspection (every body's BRepCheck, adaptive volume and tight box)
        shape = getattr(obj, "Shape", None)
        if shape is None or not hasattr(shape, "isNull") or shape.isNull():
            raise CadApiError(
                ErrorCode.MISSING_REFERENCE,
                f"Object {body_name!r} contains no valid geometry",
            )
        measured = object_elements(getattr(document, "Name", "Unnamed"), body_name, shape)
        elements = {"face": measured["faces"], "edge": measured["edges"],
                    "vertex": _vertices(shape) if element_type == "vertex" else []}

    candidates: list[dict[str, Any]] = []

    if element_type == "face":
        wanted_surface = query.get("surface")
        wanted_normal = query.get("normal")
        wanted_radius = query.get("radius")
        min_area = query.get("min_area")
        max_area = query.get("max_area")

        for face in elements["face"]:
            if wanted_surface and wanted_surface.lower() not in face["surface_type"].lower():
                continue
            if wanted_normal is not None:
                vec = _parse_axis_vector(wanted_normal)
                fnorm = face.get("normal", [0, 0, 0])
                if _dot(vec, fnorm) < 0.95:  # within ~18 degrees
                    continue
            if wanted_radius is not None:
                if "radius_mm" not in face or abs(face["radius_mm"] - float(wanted_radius)) > 1e-3:
                    continue
            if min_area is not None and face["area_mm2"] < float(min_area):
                continue
            if max_area is not None and face["area_mm2"] > float(max_area):
                continue
            candidates.append(face)

    elif element_type == "edge":
        wanted_curve = query.get("curve")
        wanted_radius = query.get("radius")
        min_len = query.get("min_length")
        max_len = query.get("max_length")

        for edge in elements["edge"]:
            if wanted_curve and wanted_curve.lower() not in edge["curve_type"].lower():
                continue
            if wanted_radius is not None:
                if "radius_mm" not in edge or abs(edge["radius_mm"] - float(wanted_radius)) > 1e-3:
                    continue
            if min_len is not None and edge["length_mm"] < float(min_len):
                continue
            if max_len is not None and edge["length_mm"] > float(max_len):
                continue
            candidates.append(edge)
    elif element_type == "vertex":
        near = query.get("near")
        if near is not None and not (isinstance(near, (list, tuple)) and len(near) in (2, 3)):
            raise CadApiError(ErrorCode.INVALID_INPUT, "Reference near must be a point [x, y, z] in mm")
        for vertex in elements["vertex"]:
            point = vertex["point_mm"]
            if near is not None and math.dist(point, [float(v) for v in near][:len(point)]) > VERTEX_TOLERANCE_MM:
                continue
            candidates.append(vertex)
    else:
        raise CadApiError(
            ErrorCode.INVALID_INPUT,
            f"Unknown element type {element_type!r}; expected 'face', 'edge' or 'vertex'",
        )

    if not candidates:
        raise CadApiError(
            ErrorCode.MISSING_REFERENCE,
            f"No matching {element_type} found on {body_name} for criteria {dict(query)!r}",
        )

    if len(candidates) > 1:
        # Refuse ambiguous reference with candidate disclosure (§4, §7)
        raise CadApiError(
            ErrorCode.AMBIGUOUS_REFERENCE,
            f"Ambiguous reference: query matched {len(candidates)} {element_type}s on {body_name}. "
            f"Explicit disambiguation required; candidate details disclosed.",
            candidates=candidates,
        )

    matched = candidates[0]
    answer = {
        "document": getattr(document, "Name", ""),
        "body": body_name,
        "type": element_type,
        "reference": matched["reference"],
        "revision": head_rev,
        "descriptor": matched,
    }
    note = hidden_base(obj) if obj is not None else None
    if note is not None:  # BUG-4302: the Name still resolves on the base; say so and name the body the user sees
        answer["hidden_base"] = note
    return answer
