# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared geometry-and-metadata oracle for recovered documents (PLAN-015 N9-03).

A recovered document is judged by its *content*, never by "the backup file
exists". ``snapshot(doc)`` reduces an open FoamCAD document to plain data;
``compare(expected, actual)`` returns a list of differences (empty = equal).

Per object the snapshot holds
  * metadata: ``name``, ``label``, ``type``, plain-value properties, and the
    FoamCAD tags (every property in a group starting with "FoamCAD");
  * geometry (objects with a ``Shape``): solid / shell / face / edge counts,
    volume, area, bounding box, ``null`` flag.
The document itself contributes its own FoamCAD-group properties.

Pure Python at import: FoamCAD is only touched through the document object
handed in (duck-typed) or, in ``snapshot_file``, a lazy ``import FoamApp``.
Headless, so it works under FoamCADCmd, the GUI harness and unit tests (with
fakes). ``foamcad/`` never imports ``Gui/``.

API
  snapshot(doc) -> dict
  snapshot_file(path, close=True) -> dict          # opens, snapshots, closes
  compare(expected, actual, tol=1e-6) -> list[str]  # [] when equal
  assert_recovered(expected, path_or_doc, tol=1e-6) # raises AssertionError
  save_snapshot(snap, path) / load_snapshot(path)   # JSON round trip
"""

from __future__ import annotations

import json
import math

SCHEMA = 1

#: Property types whose value is compared (plain, order-stable, small).
_PLAIN_TYPES = (
    "App::PropertyString", "App::PropertyInteger", "App::PropertyFloat", "App::PropertyBool",
    "App::PropertyStringList", "App::PropertyIntegerList", "App::PropertyFloatList",
    "App::PropertyPercent", "App::PropertyEnumeration", "App::PropertyColor",
    "App::PropertyLength", "App::PropertyAngle", "App::PropertyQuantity",
    "App::PropertyDistance", "App::PropertyArea", "App::PropertyVolume",
)
_TAG_GROUP_PREFIX = "FoamCAD"
#: Properties that legitimately differ after a save/reopen.
_VOLATILE = {"Label2", "Visibility", "ExpressionEngine"}
#: Cap for string properties embedded in a snapshot (a 5.9M-char history blob is hashed instead).
_MAX_STRING = 4096


def _plain(value):
    """JSON-safe, comparable form of a property value."""
    if value is None or isinstance(value, (bool, int, str)):
        if isinstance(value, str) and len(value) > _MAX_STRING:
            import hashlib

            return {"len": len(value), "sha1": hashlib.sha1(value.encode("utf-8", "replace")).hexdigest()}
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else repr(value)
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if hasattr(value, "Value"):  # Quantity
        return _plain(float(value.Value))
    return repr(value)


def _properties(obj) -> tuple[dict, dict]:
    """(plain properties, FoamCAD tags) of ``obj``."""
    plain, tags = {}, {}
    names = list(getattr(obj, "PropertiesList", []) or [])
    for name in names:
        if name in _VOLATILE or name == "Shape":
            continue
        try:
            group = obj.getGroupOfProperty(name)
        except Exception:  # noqa: BLE001
            group = ""
        try:
            ptype = obj.getTypeIdOfProperty(name)
        except Exception:  # noqa: BLE001
            ptype = ""
        is_tag = str(group).startswith(_TAG_GROUP_PREFIX)
        if not is_tag and ptype not in _PLAIN_TYPES:
            continue
        try:
            value = _plain(getattr(obj, name))
        except Exception:  # noqa: BLE001
            continue
        (tags if is_tag else plain)[name] = value
    return plain, tags


def _geometry(shape) -> dict:
    if shape is None or shape.isNull():
        return {"null": True}
    box = shape.BoundBox
    return {
        "null": False,
        "solids": len(shape.Solids),
        "shells": len(shape.Shells),
        "faces": len(shape.Faces),
        "edges": len(shape.Edges),
        "volume": float(shape.Volume),
        "area": float(shape.Area),
        "bbox": [float(box.XMin), float(box.YMin), float(box.ZMin),
                 float(box.XMax), float(box.YMax), float(box.ZMax)],
    }


def snapshot(doc) -> dict:
    """Plain-data picture of the open document ``doc``."""
    objects = {}
    for obj in doc.Objects:
        plain, tags = _properties(obj)
        entry = {"label": obj.Label, "type": obj.TypeId, "properties": plain, "tags": tags}
        if hasattr(obj, "Shape"):
            try:
                entry["geometry"] = _geometry(obj.Shape)
            except Exception as exc:  # noqa: BLE001
                entry["geometry"] = {"error": repr(exc)}
        objects[obj.Name] = entry
    _, doc_tags = _properties(doc)
    return {"schema": SCHEMA, "objects": objects, "document_tags": doc_tags}


def snapshot_file(path: str, close: bool = True) -> dict:
    """Open ``path`` in FoamCAD, snapshot it, close it again."""
    import FoamApp

    doc = FoamApp.openDocument(path)
    try:
        return snapshot(doc)
    finally:
        if close:
            FoamApp.closeDocument(doc.Name)


def _close(a, b, tol) -> bool:
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def _compare_values(prefix, exp, act, tol, out):
    if isinstance(exp, float) and isinstance(act, (int, float)) and not isinstance(act, bool):
        if not _close(exp, float(act), tol):
            out.append(f"{prefix}: {exp!r} != {act!r}")
    elif isinstance(exp, list) and isinstance(act, list) and len(exp) == len(act):
        for i, (e, a) in enumerate(zip(exp, act)):
            _compare_values(f"{prefix}[{i}]", e, a, tol, out)
    elif exp != act:
        out.append(f"{prefix}: {exp!r} != {act!r}")


def compare(expected: dict, actual: dict, tol: float = 1e-6) -> list[str]:
    """Differences between two snapshots; ``[]`` means identical content."""
    out: list[str] = []
    exp_objs, act_objs = expected["objects"], actual["objects"]
    for name in sorted(set(exp_objs) - set(act_objs)):
        out.append(f"object {name}: missing in recovered document")
    for name in sorted(set(act_objs) - set(exp_objs)):
        out.append(f"object {name}: unexpected in recovered document")
    for name in sorted(set(exp_objs) & set(act_objs)):
        e, a = exp_objs[name], act_objs[name]
        for key in ("label", "type"):
            _compare_values(f"{name}.{key}", e[key], a[key], tol, out)
        for group in ("properties", "tags"):
            for prop in sorted(set(e[group]) | set(a[group])):
                if prop not in e[group] or prop not in a[group]:
                    out.append(f"{name}.{group}.{prop}: present in only one side")
                else:
                    _compare_values(f"{name}.{group}.{prop}", e[group][prop], a[group][prop], tol, out)
        eg, ag = e.get("geometry"), a.get("geometry")
        if (eg is None) != (ag is None):
            out.append(f"{name}.geometry: present in only one side")
        elif eg is not None:
            for key in sorted(set(eg) | set(ag)):
                _compare_values(f"{name}.geometry.{key}", eg.get(key), ag.get(key), tol, out)
    for tag in sorted(set(expected["document_tags"]) | set(actual["document_tags"])):
        _compare_values(f"document.tags.{tag}", expected["document_tags"].get(tag),
                        actual["document_tags"].get(tag), tol, out)
    return out


def assert_recovered(expected: dict, source, tol: float = 1e-6) -> None:
    """``source`` is a path (opened and closed) or an open document."""
    actual = snapshot_file(source) if isinstance(source, str) else snapshot(source)
    diffs = compare(expected, actual, tol)
    if diffs:
        raise AssertionError("recovered content differs: " + "; ".join(diffs[:8]))


def save_snapshot(snap: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(snap, handle, indent=1, sort_keys=True)


def load_snapshot(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)
