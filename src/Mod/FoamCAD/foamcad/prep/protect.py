# SPDX-License-Identifier: LGPL-2.1-or-later
"""The protected set: faces and passages that repair must not touch (CF-2, CR-11).

A CFD model has geometry that looks like a defect to a defeaturing rule and is
the whole point of the model: a 0.8 mm bleed passage, a thin cooling slot, a
labyrinth seal. A rule that fills "holes under 2 mm" cannot tell them apart
from a cosmetic screw hole, so the user says which faces are off limits and
every repair honours it.

Identity is geometric, not an index. `Face7` of a body is a fact about one
revision: a repair renumbers faces, and a set stored as indices would silently
protect the wrong ones afterwards. An entry therefore stores a signature (surface
type, area, centroid, bounding box) taken when the face was protected. A face is
"still there" in a result when a face with the same signature exists in it, and
that is also the check a repair is held to: a result in which a protected
signature no longer exists has modified a protected entity and is refused.

The set lives on the body as a hidden JSON property, like the import record, so
it round-trips through save and reopen and an Undo takes it away with the edit
that made it. A repair copies it onto the body it creates.

Pure Python over duck-typed faces; only the property helpers touch an object.
"""

from __future__ import annotations

import json
import math
from typing import Any, Iterable

#: Hidden property holding the body's protected set as JSON.
PROPERTY = "FoamCADProtected"

#: Positional agreement (mm) and relative area agreement for "the same face".
#: Far tighter than any repair tolerance: a face that a repair moved by a
#: working tolerance is a face the repair modified.
MATCH_MM = 1.0e-5
MATCH_AREA_REL = 1.0e-6


def _surface_kind(face) -> str:
    try:
        return type(face.Surface).__name__.lower()
    except Exception:  # noqa: BLE001 - a face without a surface has no kind
        return "unknown"


def signature(face, source: str = "", label: str = "") -> dict:
    """The matching evidence for one face, JSON-ready."""
    centre = face.CenterOfMass
    box = face.BoundBox
    entry = {
        "kind": _surface_kind(face),
        "area": round(float(face.Area), 9),
        "centre": [round(float(centre.x), 7), round(float(centre.y), 7), round(float(centre.z), 7)],
        "bbox": [round(float(v), 7) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)],
        "source": source,
    }
    radius = getattr(getattr(face, "Surface", None), "Radius", None)
    if isinstance(radius, (int, float)):
        entry["radius"] = round(float(radius), 9)
    if label:
        entry["label"] = label
    return entry


def matches(entry: dict, face) -> bool:
    """Whether `face` is the face `entry` describes."""
    if _surface_kind(face) != entry.get("kind"):
        return False
    area = float(entry["area"])
    if abs(float(face.Area) - area) > MATCH_AREA_REL * max(1.0, area):
        return False
    centre = face.CenterOfMass
    offset = math.dist((centre.x, centre.y, centre.z), entry["centre"])
    return offset <= MATCH_MM


def locate(shape, entries: Iterable[dict]) -> dict[int, int | None]:
    """{entry position: 1-based face index in `shape`, or None when absent}.

    Each entry's first face (in index order) that `matches` it. BUG-2629: `matches` reads a face's area, 0.4 s for a
    large B-spline face, and a scan of the 2,172-face pavilion took 0.9-1.9 s. A face can match only when its surface
    kind is the entry's and the entry's centre lies within MATCH_MM of the face's enclosing box (a face's centre of
    mass lies inside it), so `matches` runs only on those faces; the answer is the same.
    """
    faces = list(shape.Faces)
    kinds: dict[int, str] = {}
    boxes: dict[int, tuple | None] = {}
    found: dict[int, int | None] = {}
    for position, entry in enumerate(entries):
        centre = _entry_centre(entry)
        found[position] = None
        for index, face in enumerate(faces, start=1):
            if index not in kinds:
                kinds[index] = _surface_kind(face)
            if kinds[index] != entry.get("kind"):
                continue
            if centre is not None:
                if index not in boxes:
                    boxes[index] = enclosing_box(face)
                if not near_box(centre, boxes[index], MATCH_MM):
                    continue
            if matches(entry, face):
                found[position] = index
                break
    return found


def _entry_centre(entry: dict):
    """The entry's stored centre as three floats, or None (then every face of its kind is a candidate)."""
    try:
        x, y, z = (float(v) for v in entry["centre"])
    except Exception:  # noqa: BLE001 - no usable centre: no box prefilter
        return None
    return x, y, z


def enclosing_box(face):
    """(xmin, ymin, zmin, xmax, ymax, zmax) enclosing `face`, or None (then the face is always a candidate).

    `optimalBoundingBox(True, False)` reads the face's triangulation enlarged by that triangulation's own deflection
    (the exact geometry when it has none), so it encloses the face; `BoundBox` drops the deflection and may not.
    """
    try:
        box = face.optimalBoundingBox(True, False)
        return (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)
    except Exception:  # noqa: BLE001 - a face without one is checked in full
        return None


def near_box(point, box, reach: float) -> bool:
    """Whether `point` lies within `reach` of `box` (None: unknown, so yes).  Pure."""
    if box is None:
        return True
    reach += 1e-7  # float noise on the box and the stored centre
    return all(box[i] - reach <= point[i] <= box[i + 3] + reach for i in range(3))


def protected_indices(shape, entries: Iterable[dict]) -> set[int]:
    """The 1-based indices of `shape`'s faces that belong to the set."""
    entries = list(entries)
    if not entries:
        return set()
    return {index for index in locate(shape, entries).values() if index is not None}


def describe(entry: dict) -> str:
    """A located, human description: kind, size and where."""
    where = ", ".join("%.4g" % c for c in entry["centre"])
    size = ""
    if "radius" in entry and entry["kind"] in ("cylinder", "sphere", "cone", "torus"):
        size = " diameter %.4g mm" % (2.0 * entry["radius"])
    name = entry.get("label") or entry.get("source") or "face"
    return "%s (%s%s, area %.4g mm^2, at (%s))" % (
        name, entry["kind"], size, entry["area"], where)


def violations(before_entries: Iterable[dict], new_shape) -> list[dict]:
    """The entries with no matching face in `new_shape`: what a repair destroyed."""
    entries = list(before_entries)
    gone = [position for position, index in locate(new_shape, entries).items() if index is None]
    return [entries[position] for position in gone]


# ----------------------------------------------------------------- storage


def read(obj: Any) -> list[dict]:
    """The protected entries stored on `obj`; [] when none."""
    if PROPERTY not in getattr(obj, "PropertiesList", ()):
        return []
    try:
        data = json.loads(getattr(obj, PROPERTY) or "")
    except (TypeError, ValueError):
        return []
    entries = data.get("entries") if isinstance(data, dict) else None
    return [e for e in (entries or []) if isinstance(e, dict) and "centre" in e and "area" in e]


def write(obj: Any, entries: list[dict]) -> None:
    """Store `entries` on `obj`, creating the hidden property if needed."""
    if PROPERTY not in getattr(obj, "PropertiesList", ()):
        obj.addProperty("App::PropertyString", PROPERTY, "FoamCAD",
                        "Faces and passages repair must not modify (do not edit)")
        try:
            obj.setPropertyStatus(PROPERTY, "Hidden")
        except Exception:  # noqa: BLE001 -- cosmetic only
            pass
    setattr(obj, PROPERTY, json.dumps({"version": 1, "entries": entries}, sort_keys=True))


def carry(source: Any, result: Any, entries: list[dict] | None = None) -> int:
    """Copy `source`'s protected set onto `result`, keeping the entries that survive.

    Returns how many were carried. An entry with no matching face in `result`
    is dropped (a repair that was allowed to remove it was told it could).
    """
    entries = read(source) if entries is None else entries
    if not entries:
        return 0
    shape = getattr(result, "Shape", None)
    kept = [e for e in entries if shape is None or shape.isNull() or
            locate(shape, [e])[0] is not None]
    if kept:
        write(result, kept)
    return len(kept)
