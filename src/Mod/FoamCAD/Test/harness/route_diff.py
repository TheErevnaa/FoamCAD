# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 0-D: compare a GUI commit with an MCP replay of the same operation, object by object.

Replaces the volume-only diffs of the PLAN-023 audit. A *capture* is a plain dict, so it can be written to JSON in
one process and compared in another:

    {"objects": {name: {"type", "label", "visible", "gui_visible", "placement", "properties", "shape"}},
     "undo_steps": int | None, "history_steps": int | None}

``capture_document(doc)`` builds one from a live document (FoamApp, optionally FoamGui). Everything else here is
pure Python, so the unit tests and the offline re-runs of old audit data use it without FoamCAD.

``compare(gui, mcp)`` reports, separately: objects only on one side, type, key properties, placement, visibility,
shape signature (volume, area, topology counts, validity) and bounding box. A bounding box is triangulation
dependent for curved faces, so it is judged with a tolerance scaled to the part, and a box that differs beyond it
while volume, area and topology agree is reported as ``bbox_only`` (not a failure), as the L1 lane did by hand.
``round_trip(before, reopened)`` is the same comparison for a saved and reopened document.
"""
from __future__ import annotations

import math

#: Shape signature keys compared exactly (counts, validity) or with the relative tolerance (volume, area).
COUNT_KEYS = ("solids", "shells", "faces", "edges", "vertices")
MEASURE_KEYS = ("volume", "area")
REL_TOL = 1e-4
ABS_TOL = 1e-6
#: Bounding box: |a - b| <= max(BBOX_ABS, BBOX_REL * diagonal) per coordinate.
BBOX_ABS = 1e-3
BBOX_REL = 1e-3
#: Placement: position in mm, rotation as a quaternion.
PLACEMENT_TOL = 1e-6

#: Property types captured as key properties (simple values only).
PROPERTY_TYPES = frozenset((
    "App::PropertyFloat", "App::PropertyFloatConstraint", "App::PropertyPrecision", "App::PropertyQuantity",
    "App::PropertyQuantityConstraint", "App::PropertyLength", "App::PropertyDistance", "App::PropertyAngle",
    "App::PropertyArea", "App::PropertyVolume", "App::PropertyInteger", "App::PropertyIntegerConstraint",
    "App::PropertyBool", "App::PropertyEnumeration", "App::PropertyPercent",
))
#: Properties that differ between two equal models for reasons that are not the operation's result.
IGNORED_PROPERTIES = frozenset(("Visibility", "Label", "Label2", "Placement", "Shape", "ExpressionEngine",
                                "_GroupTouched", "Content",
                                # stale until a restore: the GUI commit comes back as a transferred copy, an MCP
                                # replay does not (foamcad.replica.digest ignores it for the same reason)
                                "AttacherEngine"))
#: Objects every document may have that say nothing about the operation; so do the scene, lights and grid a new
#: GUI document gets by itself (PLAN-028 PF01, preference AutoScene), which a capture marks "scene".
HOUSEKEEPING_TYPES = frozenset(("App::Origin", "App::Line", "App::Plane", "App::Point"))


# ----------------------------------------------------------------------------------------------- capture (FoamApp)

def shape_signature(shape) -> dict:
    """Volume, area, topology counts, validity and bounding box of a Part shape (FoamApp side)."""
    box = shape.BoundBox
    return {"volume": round(shape.Volume, 6), "area": round(shape.Area, 6), "solids": len(shape.Solids),
            "shells": len(shape.Shells), "faces": len(shape.Faces), "edges": len(shape.Edges),
            "vertices": len(shape.Vertexes), "valid": bool(shape.isValid()),
            "bbox": [round(v, 6) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)]}


def _plain(value):
    value = getattr(value, "Value", value)  # FoamApp Quantity
    if isinstance(value, float):
        return round(value, 9)
    if isinstance(value, (bool, int, str)):
        return value
    return str(value)


def key_properties(obj) -> dict:
    out = {}
    for name in obj.PropertiesList:
        if name in IGNORED_PROPERTIES:
            continue
        try:
            if obj.getTypeIdOfProperty(name) not in PROPERTY_TYPES:
                continue
            out[name] = _plain(getattr(obj, name))
        except Exception:  # noqa: BLE001 - a property that cannot be read is simply not compared
            continue
    return out


def placement_of(obj):
    placement = getattr(obj, "Placement", None)
    if placement is None or not hasattr(placement, "Base"):
        return None
    return [round(v, 9) for v in (*placement.Base, *placement.Rotation.Q)]


def capture_document(doc, *, gui: bool = True, undo_steps=None, history_steps=None) -> dict:
    """Capture every object of ``doc``: type, label, App and view visibility, placement, key properties, shape."""
    from foamcad.scene.model import is_scene_object

    objects = {}
    for obj in doc.Objects:
        view = getattr(obj, "ViewObject", None) if gui else None
        record = {"type": obj.TypeId, "label": obj.Label,
                  "visible": bool(getattr(obj, "Visibility", True)),
                  "gui_visible": bool(view.Visibility) if view is not None and hasattr(view, "Visibility") else None,
                  "placement": placement_of(obj), "properties": key_properties(obj), "scene": is_scene_object(obj)}
        shape = getattr(obj, "Shape", None)
        record["shape"] = shape_signature(shape) if shape is not None and not shape.isNull() else None
        objects[obj.Name] = record
    return {"objects": objects, "undo_steps": undo_steps, "history_steps": history_steps}


# ----------------------------------------------------------------------------------------------- compare (pure)

_LEGACY_SHAPE_KEYS = ("volume", "area", "solids", "shells", "faces", "edges", "vertices", "valid", "bbox")


def normalise(capture) -> dict:
    """Accept a capture of this module or an older flat fingerprint ``{name: {volume, ..., visible, type}}``.

    The flat form is what the PLAN-023 lanes wrote (L1 ``doc_fp`` / ``fingerprint_file``); ``noshape`` marks an
    object without a shape. Missing fields become None and are then not compared.
    """
    if isinstance(capture, dict) and isinstance(capture.get("objects"), dict):
        return capture
    objects = {}
    for name, rec in (capture or {}).items():
        shape = None
        if not rec.get("noshape") and any(k in rec for k in _LEGACY_SHAPE_KEYS):
            shape = {k: rec[k] for k in _LEGACY_SHAPE_KEYS if k in rec}
        objects[name] = {"type": rec.get("type"), "label": rec.get("label"), "visible": rec.get("visible"),
                         "gui_visible": rec.get("gui_visible"), "placement": rec.get("placement"),
                         "properties": rec.get("properties"), "shape": shape}
    return {"objects": objects, "undo_steps": None, "history_steps": None}


def close(a, b, rel=REL_TOL, absolute=ABS_TOL) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return a == b
    return abs(a - b) <= max(absolute, rel * max(abs(a), abs(b)))


def bbox_close(a, b, absolute=BBOX_ABS, rel=BBOX_REL) -> bool:
    if a is None or b is None or len(a) != 6 or len(b) != 6:
        return a == b
    diagonal = math.dist(a[:3], a[3:])
    tol = max(absolute, rel * diagonal)
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def compare_shapes(a: dict, b: dict) -> tuple[dict, bool]:
    """(differences {key: [a, b]} except the box, box_differs) for two shape signatures."""
    differs = {}
    for key in MEASURE_KEYS:
        if key in a and key in b and not close(a[key], b[key]):
            differs[key] = [a[key], b[key]]
    for key in COUNT_KEYS + ("valid",):
        if key in a and key in b and a[key] != b[key]:
            differs[key] = [a[key], b[key]]
    box = "bbox" in a and "bbox" in b and not bbox_close(a["bbox"], b["bbox"])
    return differs, box


def _placement_close(a, b) -> bool:
    if a is None or b is None:
        return True  # not compared
    if len(a) != len(b):
        return False
    position = all(abs(x - y) <= max(PLACEMENT_TOL, PLACEMENT_TOL * abs(x)) for x, y in zip(a[:3], b[:3]))
    q, r = a[3:], b[3:]
    same = all(abs(x - y) <= 1e-6 for x, y in zip(q, r)) or all(abs(x + y) <= 1e-6 for x, y in zip(q, r))
    return position and same


def _visible(rec, key):
    value = rec.get(key)
    return None if value is None else bool(value)


def compare(gui, mcp, *, ignore=(), housekeeping: bool = False, properties: bool = True) -> dict:
    """Compare two captures (GUI first, MCP second). Returns every difference by kind and a verdict.

    ``ignore``: object names left out (fixture helpers known to differ). ``housekeeping``: also compare origin
    axes and planes and the scene. A kind that neither side recorded is reported as ``None`` (not compared), never as equal.
    """
    g, m = normalise(gui)["objects"], normalise(mcp)["objects"]
    skip = set(ignore)
    if not housekeeping:
        skip |= {n for n, r in list(g.items()) + list(m.items()) if r.get("type") in HOUSEKEEPING_TYPES or r.get("scene")}
    out = {"only_in_gui": [], "only_in_mcp": [], "type": [], "properties": [], "placement": [], "visibility": [],
           "geometry": [], "bbox_only": []}
    compared = {"properties": False, "placement": False, "visibility": False, "geometry": False}
    for name in sorted((set(g) | set(m)) - skip):
        a, b = g.get(name), m.get(name)
        if a is None or b is None:
            out["only_in_gui" if b is None else "only_in_mcp"].append(
                {"object": name, "type": (a or b).get("type")})
            continue
        if a.get("type") and b.get("type") and a["type"] != b["type"]:
            out["type"].append({"object": name, "gui": a["type"], "mcp": b["type"]})
        for key in ("visible", "gui_visible"):
            va, vb = _visible(a, key), _visible(b, key)
            if va is None or vb is None:
                continue
            compared["visibility"] = True
            if va != vb:
                out["visibility"].append({"object": name, "flag": key, "gui": va, "mcp": vb})
        if a.get("placement") is not None and b.get("placement") is not None:
            compared["placement"] = True
            if not _placement_close(a["placement"], b["placement"]):
                out["placement"].append({"object": name, "gui": a["placement"], "mcp": b["placement"]})
        if properties and a.get("properties") is not None and b.get("properties") is not None:
            compared["properties"] = True
            pa, pb = a["properties"], b["properties"]
            bad = {k: [pa.get(k), pb.get(k)] for k in sorted(set(pa) | set(pb)) if not close(pa.get(k), pb.get(k))}
            if bad:
                out["properties"].append({"object": name, "differs": bad})
        sa, sb = a.get("shape"), b.get("shape")
        if (sa is None) != (sb is None):
            out["geometry"].append({"object": name, "shape_only_in": "gui" if sb is None else "mcp"})
        elif sa is not None:
            compared["geometry"] = True
            differs, box = compare_shapes(sa, sb)
            if differs:
                out["geometry"].append({"object": name, "differs": differs})
            elif box:
                out["bbox_only"].append({"object": name, "gui": sa.get("bbox"), "mcp": sb.get("bbox")})
    gs, ms = normalise(gui).get("undo_steps"), normalise(mcp).get("history_steps")
    out["steps"] = {"gui_undo_steps": gs, "mcp_history_steps": ms,
                    "match": None if gs is None or ms is None else gs == ms == 1}
    checks = {
        "objects": not (out["only_in_gui"] or out["only_in_mcp"] or out["type"]),
        "geometry": not out["geometry"] if compared["geometry"] else None,
        "visibility": not out["visibility"] if compared["visibility"] else None,
        "placement": not out["placement"] if compared["placement"] else None,
        "properties": not out["properties"] if compared["properties"] else None,
        "steps": out["steps"]["match"],
    }
    out["checks"] = checks
    out["verdict"] = "FAIL" if any(v is False for v in checks.values()) else "PASS"
    out["failed"] = [k for k, v in checks.items() if v is False]
    out["not_compared"] = [k for k, v in checks.items() if v is None]
    return out


def round_trip(before, reopened, **options) -> dict:
    """The saved document reopened equals the document saved (same checks as ``compare``, no step count)."""
    a, b = dict(normalise(before)), dict(normalise(reopened))
    a["undo_steps"] = b["history_steps"] = None
    result = compare(a, b, **options)
    result["checks"].pop("steps", None)
    result["failed"] = [k for k, v in result["checks"].items() if v is False]
    result["verdict"] = "FAIL" if result["failed"] else "PASS"
    return result


def summary(result: dict) -> str:
    """One line for a log: the verdict, then each kind that differs with its object names."""
    parts = [result["verdict"]]
    for kind in ("only_in_gui", "only_in_mcp", "type", "geometry", "visibility", "placement", "properties",
                 "bbox_only"):
        names = [d["object"] for d in result.get(kind, [])]
        if names:
            parts.append("%s=%s" % (kind, ",".join(names)))
    steps = result.get("steps") or {}
    if steps.get("match") is False:
        parts.append("steps=%s/%s" % (steps.get("gui_undo_steps"), steps.get("mcp_history_steps")))
    return " ".join(parts)
