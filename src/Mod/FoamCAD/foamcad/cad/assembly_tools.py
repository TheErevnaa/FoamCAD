# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assembly review and layout tools on the native Assembly workbench (AS-5..AS-11).

* ``CAD.ASSEMBLY.INTERFERENCE`` -- bounding-box broadphase, exact common volume,
  ignored pairs, excluded components and sub-assemblies, hole/pin alignment.
* ``CAD.ASSEMBLY.PATTERN`` / ``CAD.ASSEMBLY.REPLACE`` -- component linear,
  circular and mirror patterns of native links; replace a component's definition
  keeping the joints whose references map, reporting the rest.
* ``CAD.ASSEMBLY.BOM`` -- flat or indented bill of materials.
* ``CAD.ASSEMBLY.EXPLODE.LINES`` / ``.STEP`` -- trail lines and the step-by-step
  progress of a stored exploded configuration (the GUI animates through it).
* ``CAD.ASSEMBLY.MOTION.CREATE`` / ``.RUN`` -- the native Assembly Simulation
  object (a driven joint and a time formula) and its frame-by-frame result.

Nothing here keeps a second assembly model: placements are native link
placements, joints are native joints, the simulation is the native solver's.
The pure helpers (``progress_placements``, ``bom_rows``, ``pattern_placements``)
take plain numbers so the unit tests run without FoamCAD.
"""

from __future__ import annotations

import csv
import math
import re
import time
from itertools import combinations
from pathlib import Path
from typing import Any

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.result_names import next_label
from . import joint_data


def _helpers():
    from .handlers import GeometryError, _doc, _object, _record, _recompute, _require
    return GeometryError, _doc, _object, _record, _recompute, _require


def _AO():
    from . import assembly_operations
    return assembly_operations


def _cfg():
    from . import assembly_configs
    return assembly_configs


def _emit(ctx: HandlerContext, operation: str, **payload: Any) -> None:
    ctx.artifacts.append(OperationArtifact(kind="assembly_operation",
                                           payload={"operation": operation, **payload}))


def _fail(ctx: HandlerContext, message: str):
    return _helpers()[0](f"{ctx.command.command_id}: {message}")


def _mm(value) -> float:
    from .units import to_mm
    return to_mm(value)


def _deg(value) -> float:
    from .units import to_deg
    return to_deg(value)


def _number(value, default=None):
    """A bare number or a dimensionless Quantity."""
    if value is None:
        return default
    from .units import to_scalar
    return float(to_scalar(value, bare_ok=True))


PATTERN_KINDS = ("linear", "circular", "mirror")
#: OD-10: CAD.ASSEMBLY.PATTERN defaults, as the Component Pattern card opens (FoamCADPatternCount ...)
PATTERN_COUNT_DEFAULTS = {"linear": 3, "circular": 4}
PATTERN_SPACING_DEFAULT_MM = 20.0
SUBASSEMBLY_MODES = ("flat", "as_components")
UNMAPPED_ACTIONS = ("suspend", "remove", "refuse")
BOM_MODES = ("flat", "indented")
MOTION_TYPES = ("Angular", "Linear")

# ====================================================================== pure helpers

_AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}


def parse_direction(raw, what="direction"):
    """'X', '+Y', '-Z' or a 3-vector of numbers/lengths -> unit tuple. Raises ValueError."""
    if isinstance(raw, str):
        text = raw.strip().upper()
        sign = -1.0 if text.startswith("-") else 1.0
        axis = text.lstrip("+-")
        if axis not in _AXES:
            raise ValueError(f"{what} {raw!r} is not X, Y, Z (optionally signed) or a vector")
        return tuple(sign * v for v in _AXES[axis])
    if isinstance(raw, (list, tuple)) and len(raw) == 3:
        vec = []
        for item in raw:
            try:
                vec.append(_number(item) if not hasattr(item, "unit") else _mm(item))
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"{what}: {exc}") from None
        length = math.sqrt(sum(v * v for v in vec))
        if length < 1e-12:
            raise ValueError(f"{what} is a zero vector")
        return tuple(v / length for v in vec)
    raise ValueError(f"{what} must be X, Y, Z, a signed axis such as -Z, or [x, y, z]")


def pattern_placements(kind: str, count: int, *, direction=None, spacing=0.0, direction2=None,
                       spacing2=0.0, count2=1, axis=None, centre=(0.0, 0.0, 0.0),
                       angle_deg=360.0) -> list[dict]:
    """Instance transforms of a pattern, excluding the original (index 0). Pure.

    Each row is ``{"index", "translation": (x, y, z)}`` for linear, or
    ``{"index", "angle_deg"}`` for circular; the caller composes them with the
    seed placement.
    """
    rows = []
    if kind == "linear":
        for j in range(max(1, count2)):
            for i in range(count):
                if i == 0 and j == 0:
                    continue
                t = [direction[k] * spacing * i for k in range(3)]
                if direction2 is not None:
                    t = [t[k] + direction2[k] * spacing2 * j for k in range(3)]
                rows.append({"index": len(rows) + 1, "grid": (i, j), "translation": tuple(t)})
    elif kind == "circular":
        step = angle_deg / count if abs(angle_deg) >= 360.0 - 1e-9 else (
            angle_deg / (count - 1) if count > 1 else 0.0)
        for i in range(1, count):
            rows.append({"index": i, "angle_deg": step * i})
    else:
        raise ValueError(f"pattern kind must be linear, circular or mirror, got {kind!r}")
    return rows


def progress_placements(base: dict, steps: list, progress: float) -> dict:
    """Placements of an exploded configuration at ``progress`` in [0, 1]. Pure.

    ``base`` maps name -> ``[x, y, z, qx, qy, qz, qw]`` (the assembled pose); each
    step is ``{"label", "offsets": {name: [dx, dy, dz]}}`` and the steps run one
    after the other, so progress k/n is "steps 1..k done". Only moved members
    are returned.
    """
    progress = max(0.0, min(1.0, float(progress)))
    count = len(steps)
    if not count:
        return {}
    position = progress * count
    full = min(int(position + 1e-12), count)
    fraction = position - full if full < count else 0.0
    moved: dict[str, list[float]] = {}
    for index, step in enumerate(steps):
        weight = 1.0 if index < full else (fraction if index == full else 0.0)
        if weight <= 0.0:
            continue
        for name, offset in step["offsets"].items():
            if name not in base:
                continue
            row = moved.setdefault(name, [0.0, 0.0, 0.0])
            for axis in range(3):
                row[axis] += float(offset[axis]) * weight
    return {name: [base[name][0] + d[0], base[name][1] + d[1], base[name][2] + d[2],
                   *base[name][3:7]] for name, d in moved.items()}


def bom_rows(nodes: list, mode: str = "indented") -> list[dict]:
    """Bill-of-materials rows from assembly manifest nodes (see assembly_export). Pure.

    ``flat``: one row per leaf definition with its total quantity (level 1, type part, as an indented part row).
    ``indented``: the structure -- sub-assemblies followed by their parts, each
    with ``level``, ``item`` (1, 1.1, 1.2...), the quantity per parent and the
    ``total_quantity`` in the whole assembly (parent multiplicity multiplied in).
    """
    from .assembly_export import occurrence_names

    children: dict[str, list] = {}
    for node in nodes:
        parent, _, _name = node["path"].rpartition("/")
        children.setdefault(parent, []).append(node)
    rows: list[dict] = []
    if mode == "flat":
        totals: dict[tuple, dict] = {}

        def walk_flat(owner_path, multiplicity):
            groups = _group(children.get(owner_path, []))
            for key, members in groups.items():
                rep = members[0]
                qty = len(members) * multiplicity
                if rep["leaf_part"]:
                    row = totals.setdefault(key, {**_row(rep), "quantity": 0})
                    row["quantity"] += qty
                else:
                    walk_flat(rep["path"], qty)

        parent = next((p for p in children if p.count("/") == 0), "")
        walk_flat(parent, 1)
        for number, row in enumerate(sorted(totals.values(),
                                            key=lambda r: r["source_label"]), 1):
            # M7 D-B054-13: the fields of an indented row: every flat row is a part at the top level
            rows.append({"item": str(number), "level": 1, **row, "total_quantity": row["quantity"], "type": "part"})
        return occurrence_names(rows, "source_label")

    def walk(owner_path, level, prefix, multiplicity):
        groups = _group(children.get(owner_path, []))
        for number, (key, members) in enumerate(groups.items(), 1):
            rep = members[0]
            item = f"{prefix}{number}"
            qty = len(members)
            rows.append({"item": item, "level": level, **_row(rep), "quantity": qty,
                         "total_quantity": qty * multiplicity,
                         "type": "assembly" if not rep["leaf_part"] else "part"})
            if not rep["leaf_part"]:
                walk(rep["path"], level + 1, item + ".", qty * multiplicity)

    owner = next((p for p in children if p.count("/") == 0), "")
    walk(owner, 1, "", 1)
    return occurrence_names(rows, "source_label")


def _group(members: list) -> dict:
    groups: dict[tuple, list] = {}
    for node in members:
        src = node["source"]
        groups.setdefault((src["document"], src["object"]), []).append(node)
    return groups


def _row(node) -> dict:
    src = node["source"]
    return {"source_label": src["label"], "source_object": src["object"], "occurrence": node.get("label", ""),
            "source_document": src["document"], **node["metadata"],
            **(node.get("material") or {})}  # PLAN-034 R4b: material_id and density_kg_m3 (not CSV columns)


BOM_COLUMNS = ("item", "level", "type", "source_label", "source_object", "source_document",
               "quantity", "total_quantity", "part_number", "revision", "description",
               "material", "fidelity", "mass_source")


# ===================================================================== occurrences

def leaf_occurrences(assembly, action="compare", stand_ins=False, suppressed=None) -> list[dict]:
    """Every leaf part occurrence below ``assembly`` with its world shape; what the user suppressed is left out (its
    Names go into the list *suppressed*, when given).

    ``chain`` lists the Names of the links from the assembly down to the part, so
    callers can match a component or a sub-assembly anywhere along the path (``names`` has those of the
    definitions of flexible sub-assemblies too).

    A component that shows a box, or whose part is gone, has no answer for *action*: refused. With *stand_ins* the
    box is given and marked ``lightweight``, and a part that is gone is passed over; the caller says so.
    """
    import Part
    from . import assembly_export as export

    GeometryError = _helpers()[0]
    if not stand_ins:
        text = export.not_exact([assembly], action)
        if text:
            raise GeometryError(text)
    out: list[dict] = []
    for item in export.occurrence_walk(assembly):
        child, source = item["object"], item["source"]
        if item["suppressed"]:
            if suppressed is not None:
                suppressed.append(child.Name)
            continue
        if source is None or export.is_assembly(source):
            continue
        try:
            shape = Part.getShape(child, "", transform=True)
        except Exception:  # noqa: BLE001
            shape = None
        if shape is None or shape.isNull():
            continue
        shape = shape.copy()
        matrix = item["owner_matrix"]
        shape.transformShape(item["owner_world"].toMatrix() if matrix is None else matrix, False, True)
        here = item["path"]
        out.append({"name": child.Name, "label": str(item["component"].Label), "chain": here, "names": item["names"],
                    "path": "/".join(here), "object": child, "shape": shape, "part": source,
                    "source": getattr(source, "Name", ""), "lightweight": item["lightweight"],
                    "group": here[1] if len(here) > 2 else None})
    return out


def _matches(entry, names) -> bool:
    return not entry["names"].isdisjoint(names)


# ================================================================== interference

def _is_hole_face(face) -> tuple[bool, dict] | None:
    """(concave, axis info) of a cylindrical or conical face (a countersink, a tapered pin).

    A cone reports its smallest radius on the face (the throat a fastener must pass).
    """
    surface = face.Surface
    kind = type(surface).__name__
    if kind not in ("Cylinder", "Cone"):
        return None
    u0, u1, v0, v1 = face.ParameterRange
    um, vm = (u0 + u1) / 2.0, (v0 + v1) / 2.0
    point, normal = face.valueAt(um, vm), face.normalAt(um, vm)
    axis, centre = surface.Axis, surface.Center
    along = (point - centre).dot(axis)
    radial = point - (centre + axis * along)
    concave = normal.dot(radial) < 0
    radius = surface.Radius
    if kind == "Cone":
        slope = math.sin(surface.SemiAngle)
        radius = max(0.0, min(surface.Radius + v0 * slope, surface.Radius + v1 * slope))
    return concave, {"axis": tuple(axis), "origin": tuple(centre), "radius": radius,
                     "surface": kind.lower()}


def cylinder_features(shape) -> list[dict]:
    rows = []
    for index, face in enumerate(shape.Faces, 1):
        found = _is_hole_face(face)
        if found is None:
            continue
        concave, info = found
        rows.append({"face": f"Face{index}", "hole": concave, **info})
    return rows


def hole_alignment(a_entry, b_entry, tolerance: float) -> list[dict]:
    """Hole-against-pin and hole-against-hole alignment for two components.

    A pair is reported when the axes are parallel and close enough that a
    fastener could be meant to pass (within twice the hole radius); ``aligned``
    is the axis offset within ``tolerance`` and, for a pin, a radius that fits.
    A convex face over ``OUTER_FACE_RATIO`` times the hole radius is an outer
    face, not a pin, and is skipped. Each face appears in one row at most: the
    best match (aligned first, then the smallest axis offset) (BUG-3841, D36).
    """
    from . import assembly_mates as mates

    out = []
    fa, fb = cylinder_features(a_entry["shape"]), cylinder_features(b_entry["shape"])
    for ca in fa:
        for cb in fb:
            if not (ca["hole"] or cb["hole"]):
                continue
            if not mates.parallel(ca["axis"], cb["axis"]):
                continue
            offset = mates.axis_to_axis({"origin": ca["origin"], "dir": ca["axis"]},
                                        {"origin": cb["origin"], "dir": cb["axis"]})
            reach = 2.0 * max(ca["radius"] if ca["hole"] else 0.0,
                              cb["radius"] if cb["hole"] else 0.0)
            if offset > reach:
                continue
            hole, other = (ca, cb) if ca["hole"] else (cb, ca)
            if not other["hole"] and other["radius"] > OUTER_FACE_RATIO * hole["radius"]:
                continue
            fits = other["hole"] or other["radius"] <= hole["radius"] + tolerance
            out.append({"a": a_entry["name"], "b": b_entry["name"],
                        "a_face": ca["face"], "b_face": cb["face"],
                        "kind": "hole-hole" if (ca["hole"] and cb["hole"]) else "hole-pin",
                        "surfaces": [ca.get("surface", "cylinder"), cb.get("surface", "cylinder")],
                        "axis_offset_mm": round(offset, 6),
                        "radius_a_mm": round(ca["radius"], 6),
                        "radius_b_mm": round(cb["radius"], 6),
                        "aligned": offset <= tolerance and fits})
    return best_hole_matches(out)


OUTER_FACE_RATIO = 1.5


def best_hole_matches(rows: list[dict]) -> list[dict]:
    """One row per hole pair: best first, each a_face and b_face used once, in face order."""
    used_a, used_b, kept = set(), set(), []
    for row in sorted(rows, key=lambda r: (not r["aligned"], r["axis_offset_mm"],
                                           abs(r["radius_a_mm"] - r["radius_b_mm"]))):
        if row["a_face"] in used_a or row["b_face"] in used_b:
            continue
        used_a.add(row["a_face"])
        used_b.add(row["b_face"])
        kept.append(row)
    order = {id(r): i for i, r in enumerate(rows)}
    return sorted(kept, key=lambda r: order[id(r)])


def interference(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.INTERFERENCE: assembly-scoped interference with a bbox broadphase."""
    from ..prep.policy import DEFAULT_TOLERANCE_MM
    from .overlap import pair_row
    from .units import to_mm3

    GeometryError = _helpers()[0]
    params = ctx.command.params
    AO = _AO()
    assembly = AO._assembly(ctx)
    tolerance = _mm(params["tolerance"]) if params.get("tolerance") is not None else DEFAULT_TOLERANCE_MM
    min_volume = to_mm3(params["min_volume"]) if params.get("min_volume") is not None else None
    hole_tol = _mm(params["hole_tolerance"]) if params.get("hole_tolerance") is not None else 0.01
    if tolerance < 0 or hole_tol < 0 or (min_volume is not None and min_volume < 0):
        raise GeometryError("CAD.ASSEMBLY.INTERFERENCE: tolerance, min_volume and "
                            "hole_tolerance must not be negative")
    scope = params.get("subassemblies", "flat")
    if scope not in ("flat", "as_components"):
        raise GeometryError("CAD.ASSEMBLY.INTERFERENCE: subassemblies must be 'flat' (every part "
                            "against every part) or 'as_components' (parts of one sub-assembly "
                            "are not compared with each other)")
    exclude = [str(n) for n in (params.get("exclude") or ())]
    ignore = []
    for pair in params.get("ignore_pairs") or ():
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise GeometryError("CAD.ASSEMBLY.INTERFERENCE: ignore_pairs entries are [a, b] "
                                "occurrence or sub-assembly names")
        ignore.append((str(pair[0]), str(pair[1])))

    started = time.perf_counter()
    entries = leaf_occurrences(assembly)
    known = {name for entry in entries for name in entry["names"]}
    unknown = sorted({n for n in exclude + [x for p in ignore for x in p] if n not in known})
    if unknown:
        raise GeometryError("CAD.ASSEMBLY.INTERFERENCE: no component named "
                            + ", ".join(unknown) + " in " + assembly.Name
                            + "; names are the occurrence Names (internal names), not labels")
    kept = [e for e in entries if not _matches(e, exclude)]
    excluded = len(entries) - len(kept)
    boxes = []
    for entry in kept:
        box = entry["shape"].BoundBox
        box.enlarge(max(tolerance, 1.0e-7))
        boxes.append(box)
    rows, candidates, ignored, same_sub, total = [], 0, 0, 0, 0
    holes: list[dict] = []
    for (i, left), (j, right) in combinations(list(enumerate(kept)), 2):
        total += 1
        if scope == "as_components" and left["group"] is not None and left["group"] == right["group"]:
            same_sub += 1
            continue
        if any((_matches(left, [a]) and _matches(right, [b])) or
               (_matches(left, [b]) and _matches(right, [a])) for a, b in ignore):
            ignored += 1
            continue
        if not boxes[i].intersect(boxes[j]):
            continue
        candidates += 1
        rows.append({
            "left": left["name"], "right": right["name"],
            "left_path": left["path"], "right_path": right["path"],
            **pair_row(left["shape"], right["shape"], tolerance, min_volume),
        })
    if params.get("hole_alignment"):
        for (i, left), (j, right) in combinations(list(enumerate(kept)), 2):
            if scope == "as_components" and left["group"] is not None and left["group"] == right["group"]:
                continue
            if boxes[i].intersect(boxes[j]) or True:
                big = left["shape"].BoundBox
                big.enlarge(max(2.0 * hole_tol, 1.0))
                if not big.intersect(right["shape"].BoundBox):
                    continue
                holes.extend(hole_alignment(left, right, hole_tol))
    elapsed = round((time.perf_counter() - started) * 1000, 3)
    ctx.artifacts.append(OperationArtifact(kind="interference_report", payload={
        "pairs": rows,
        "interference_count": sum(bool(r["interferes"]) for r in rows),
        "contact_count": sum(r["contact_only"] for r in rows),
        "noise_count": sum(r["below_threshold"] for r in rows),
        "failed_count": sum(bool(r["comparison_failed"]) for r in rows),
        "tolerance_mm": tolerance, "min_volume_mm3": min_volume,
        "assembly": assembly.Name, "parts": len(kept), "excluded_parts": excluded,
        "pairs_total": total, "pairs_bbox_candidates": candidates,
        "pairs_skipped_by_bbox": total - candidates - ignored - same_sub,
        "pairs_ignored": ignored, "pairs_within_subassembly": same_sub,
        "holes": holes, "misaligned_holes": sum(not h["aligned"] for h in holes),
        "elapsed_ms": elapsed,
    }))


# ==================================================================== patterns

def _vec(values):
    import FoamApp
    return FoamApp.Vector(*values)


def _plane_frame(ctx, assembly, plane, offset):
    """(origin, unit normal) of a mirror plane given as XY/YZ/XZ or an 'Occurrence.FaceN' pick."""
    import FoamApp
    AO = _AO()
    if isinstance(plane, tuple):  # CAD.MIRROR of a component: (origin, unit normal) in the assembly's frame
        return plane
    if isinstance(plane, str) and plane.upper() in ("XY", "YZ", "XZ", "ZX", "ZY", "YX"):
        letters = "".join(sorted(plane.upper()))
        normal = {"XY": (0, 0, 1), "XZ": (0, 1, 0), "YZ": (1, 0, 0)}[letters]
        n = FoamApp.Vector(*normal)
        return n * offset, n
    if isinstance(plane, str) and "." in plane:
        from . import assembly_mates as mates
        ref = AO._joint_reference(ctx, plane, assembly)
        desc = mates.descriptor(assembly, ref)
        if desc["kind"] != "plane":
            raise _fail(ctx, f"mirror plane {plane!r} is a {desc['kind']}, not a planar face")
        n = FoamApp.Vector(*desc["dir"]).normalize()
        return FoamApp.Vector(*desc["origin"]) + n * offset, n
    raise _fail(ctx, "plane must be XY, YZ, XZ or a planar face 'Occurrence.FaceN'")


def _new_link(assembly, original, name):
    from .assembly_scale import link_same

    link = assembly.newObject(original.TypeId, name)
    link_same(link, original)
    if hasattr(original, "Rigid") and hasattr(link, "Rigid"):
        link.Rigid = original.Rigid
    if tuple(getattr(original, "ScaleVector", (1, 1, 1))) != (1, 1, 1):  # BUG-4884: a mirrored component stays mirrored
        link.LinkTransform, link.ScaleVector = False, original.ScaleVector
    return link


def copy_components(ctx, assembly, rows) -> list:
    """Components that show what the *rows* ``(original, name, placement, label or None)`` show, at their placements
    in *assembly*. A flexible sub-assembly's parts stand in its copy as they do in the original (F-7-8)."""
    made = []
    for original, name, placement, label in rows:
        link = _new_link(assembly, original, name)
        link.Label = label or next_label(assembly.Document, original.Label)
        link.Placement = placement
        made.append(link)
    _helpers()[4](ctx, assembly)
    flexible = [(row[0], link, row[2]) for row, link in zip(rows, made) if _is_flexible(row[0])]
    for original, link, placement in flexible:
        _place_members(original, link, placement)
    if flexible:
        _helpers()[4](ctx, assembly)
    return made


def _is_flexible(obj) -> bool:
    from .assembly_export import _flexible
    return _flexible(obj)


def _place_members(original, copy, placement) -> None:
    """A flexible instance stands at the origin and its members carry their places."""
    import FoamApp
    copy.Placement = FoamApp.Placement()
    left = list(copy.Group)
    for member in original.Group:
        if not hasattr(member, "LinkedObject"):
            continue
        twin = next((o for o in left if getattr(o, "LinkedObject", None) is member.LinkedObject
                     and o.TypeId == member.TypeId), None)
        if twin is None:
            continue
        left.remove(twin)
        if _is_flexible(member):
            _place_members(member, twin, placement * member.Placement)
        elif getattr(member, "ElementCount", 0):  # a link group: its elements carry the places
            for element, other in zip(member.ElementList, twin.ElementList):
                other.Placement = placement * element.Placement
        else:
            twin.Placement = placement * member.Placement


def _new_plain_link(assembly, original, name):
    """A plain App::Link to a sub-assembly's definition: one rigid component that can mirror."""
    link = assembly.newObject("App::Link", name)
    link.LinkedObject = original.LinkedObject
    return link


def pattern(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.PATTERN: linear / circular / mirror copies of occurrences (shared definitions)."""
    import FoamApp
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    from .assembly_scale import definition, part_file_text
    AO = _AO()
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    kind = str(params.get("kind", "")).lower()
    if kind not in PATTERN_KINDS:
        raise GeometryError("CAD.ASSEMBLY.PATTERN: kind must be linear, circular or mirror")
    seeds = AO._occurrences(ctx, assembly)
    for seed in seeds:
        if AO._parent_assembly(ctx, seed) is not assembly:
            raise _fail(ctx, f"{seed.Name} is not a direct occurrence of {assembly.Name}")
        if definition(seed) is None:
            raise _fail(ctx, part_file_text(seed))
        if kind == "mirror" and _is_flexible(seed):
            raise _fail(ctx, f"{seed.Label} is a flexible sub-assembly and cannot be mirrored; make it rigid first")
    # OD-10: the defaults the Component Pattern card opens with (linear 3 at 20 mm, circular 4)
    count = int(params["count"]) if params.get("count") is not None else PATTERN_COUNT_DEFAULTS.get(kind, 2)
    if kind != "mirror" and count < 2:
        raise _fail(ctx, "count includes the original and must be at least 2")
    made: list[tuple] = []
    try:
        if kind == "linear":
            direction = parse_direction(params.get("direction", "X"))
            spacing = _mm(params["spacing"]) if params.get("spacing") is not None else PATTERN_SPACING_DEFAULT_MM
            if not spacing or spacing <= 0:
                raise ValueError("spacing must be a positive length")
            direction2 = (parse_direction(params["direction2"], "direction2")
                          if params.get("direction2") is not None else None)
            spacing2 = _mm(params["spacing2"]) if params.get("spacing2") is not None else 0.0
            count2 = int(params.get("count2", 1) or 1)
            if direction2 is not None and (spacing2 <= 0 or count2 < 1):
                raise ValueError("direction2 needs a positive spacing2 and count2 >= 1")
            rows = pattern_placements("linear", count, direction=direction, spacing=spacing,
                                      direction2=direction2, spacing2=spacing2, count2=count2)
        elif kind == "circular":
            axis = parse_direction(params.get("axis", "Z"), "axis")
            centre = _vec([_mm(v) for v in params["center"]]) if params.get("center") is not None \
                else FoamApp.Vector()
            angle = _deg(params["angle"]) if params.get("angle") is not None else 360.0
            if abs(angle) < 1e-9:
                raise ValueError("angle must not be zero")
            rows = pattern_placements("circular", count, axis=axis, centre=centre, angle_deg=angle)
        else:
            offset = _mm(params["offset"]) if params.get("offset") is not None else 0.0
            origin, normal = _plane_frame(ctx, assembly, params.get("plane", "YZ"), offset)
            rows = [{"index": 1}]
    except ValueError as exc:
        raise GeometryError(f"CAD.ASSEMBLY.PATTERN: {exc}") from exc

    copies = []
    for seed in seeds:
        base = seed.Placement
        # BUG-883: a sub-assembly mirrors as one rigid App::Link to its definition (an
        # AssemblyLink cannot carry a negative ScaleVector); its parts keep one shared source
        sub_mirror = kind == "mirror" and getattr(seed, "TypeId", "") == "Assembly::AssemblyLink"
        for row in rows:
            name, label = f"{seed.Name}_{kind[:3]}{row['index']}", f"{seed.Label} {kind} {row['index']}"
            if kind == "linear":
                shift = FoamApp.Placement(_vec(row["translation"]), FoamApp.Rotation())
                copies.append((seed, name, shift.multiply(base), label))
            elif kind == "circular":
                rot = FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(_vec(axis), row["angle_deg"]),
                                        centre)
                copies.append((seed, name, rot.multiply(base), label))
            else:
                link = (_new_plain_link if sub_mirror else _new_link)(assembly, seed, name)
                link.Label = f"{label} (rigid)" if sub_mirror else label
                _mirror_link(link, base, getattr(seed, "ScaleVector", None), origin, normal)
                made.append((seed, link))
    if copies:
        made = list(zip([row[0] for row in copies], copy_components(ctx, assembly, copies)))
    else:
        _recompute(ctx, assembly)
    for seed, link in made:
        _record(ctx, link)
    _emit(ctx, "pattern", assembly=assembly.Name, kind=kind,
          seeds=[s.Name for s in seeds], created=[l.Name for _s, l in made],
          rigid_mirrors=[l.Name for s, l in made if kind == "mirror" and
                         getattr(s, "TypeId", "") == "Assembly::AssemblyLink"],
          instances=len(made))


def _mirror_link(link, base, scale, origin, normal) -> None:
    """Place ``link`` so its geometry is the reflection of the seed's through the plane.

    A link cannot carry an improper rotation in its Placement, so the reflection
    is split as ``R * S`` where ``S`` is a unit scale with one negative axis (the
    link's own ScaleVector) and ``R`` a proper rotation.
    """
    import FoamApp
    n = FoamApp.Vector(normal).normalize()
    # reflection matrix of the linear part: M = I - 2 n n^T
    def reflect_vec(v):
        return v - n * (2.0 * v.dot(n))
    rot = base.Rotation
    local_n = rot.inverted().multVec(n)
    axis = max(range(3), key=lambda i: abs((local_n.x, local_n.y, local_n.z)[i]))
    sx = [1.0, 1.0, 1.0]
    if scale is not None:
        sx = [scale.x, scale.y, scale.z]
    sx[axis] = -sx[axis]
    # columns of the new rotation: M * R_seed * columns, divided by the scale
    cols = []
    for i, unit in enumerate((FoamApp.Vector(1, 0, 0), FoamApp.Vector(0, 1, 0), FoamApp.Vector(0, 0, 1))):
        c = reflect_vec(rot.multVec(unit))
        cols.append(c * (1.0 / (1.0 if abs(sx[i]) < 1e-12 else (sx[i] / abs(sx[i])))))
    matrix = FoamApp.Matrix(cols[0].x, cols[1].x, cols[2].x, 0,
                            cols[0].y, cols[1].y, cols[2].y, 0,
                            cols[0].z, cols[1].z, cols[2].z, 0, 0, 0, 0, 1)
    new_rot = FoamApp.Rotation(matrix)
    position = reflect_vec(base.Base - origin) + origin
    link.LinkTransform = False
    link.ScaleVector = FoamApp.Vector(*sx)
    link.Placement = FoamApp.Placement(position, new_rot)


# =================================================================== replace

def _connector_signature(assembly, ref):
    from . import assembly_mates as mates
    shape = mates.reference_shape(assembly, ref)
    return mates.classify_shape(shape) if shape is not None else None


def replace(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.REPLACE: swap an occurrence's definition, keeping joints whose faces map. A lightweight component
    comes back exact, so that its joints are read from the part and not from the box (F-6-5)."""
    from . import assembly_joint_repair as joint_repair
    from . import assembly_mates as mates
    from .assembly_scale import box_of, definition, forget_box, restore_exact
    from .occurrence_config import _keep_transaction
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    AO = _AO()
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    target = AO._component(ctx, assembly, _require(ctx, "target"))
    old_source = definition(target)  # None: its file is gone, and a new part is the way out (F-6-3)
    source = AO._source(ctx, {"object": _require(ctx, "source"),
                              "document": params.get("source_document")})
    if source is old_source:
        raise GeometryError("CAD.ASSEMBLY.REPLACE: the new source is the one already linked")
    if AO._is_assembly(source) != (target.TypeId == "Assembly::AssemblyLink" if old_source is None
                                   else AO._is_assembly(old_source)):
        raise GeometryError("CAD.ASSEMBLY.REPLACE: replace a part with a part and a "
                            "sub-assembly with a sub-assembly")
    on_unmapped = params.get("unmapped", "suspend")
    if on_unmapped not in ("suspend", "remove", "refuse"):
        raise GeometryError("CAD.ASSEMBLY.REPLACE: unmapped must be suspend, remove or refuse")
    tolerance = _mm(params["tolerance"]) if params.get("tolerance") is not None else 0.01
    _keep_transaction(_doc(ctx), ctx.command.command_id)  # the part's file may have been opened for it
    gone = restore_exact(ctx, assembly, [target]) or old_source is None
    box = box_of(target)
    work, local_before = _gather_connectors(assembly, [target], mates, [target] if gone else ())
    held = hold_joints(work)
    target.LinkedObject = source
    _recompute(ctx, assembly)
    kept, remapped, unmapped, ambiguous = _remap_connectors(
        ctx, assembly, work, local_before, old_source, tolerance, mates, joint_repair)
    doomed = sorted({row["joint"] for row in unmapped})
    release_joints(held, doomed)
    if doomed:
        if on_unmapped == "refuse":
            target.LinkedObject = box if gone else old_source
            raise GeometryError(
                "CAD.ASSEMBLY.REPLACE: these joints have no matching face on the new part: "
                + ", ".join(doomed) + "; use unmapped='suspend' to keep them suppressed, or "
                "'remove' to delete them")
        apply_unmapped_joints(ctx, doomed, on_unmapped)
    if gone:
        forget_box(ctx, target, box, doomed)
    _recompute(ctx, assembly)
    _record(ctx, target, created=False)
    if unmapped:
        ctx.warnings.append(f"{target.Label}: no matching face on {source.Label} for {', '.join(doomed)}; "
                            + ("removed" if on_unmapped == "remove"
                               else "suppressed. Edit the joint and pick a face of the new part"))
    _emit(ctx, "replace", assembly=assembly.Name, target=target.Name,
          old_source=old_source.Name if old_source is not None else "", new_source=source.Name, kept=kept, remapped=remapped,
          unmapped=unmapped, ambiguous=ambiguous, unmapped_action=on_unmapped if unmapped else None)


def hold_joints(work) -> list:
    """Keep the joints of ``work`` out of the solve, with their frames where they are, while the part changes:
    a face number the new part does not have fails the recompute ("Shape index 6 out of bound 3", BUG-3692)."""
    held = {joint.Name: (joint, joint.Suppressed, joint.Detach1, joint.Detach2) for joint, *_rest in work}
    for joint, *_flags in held.values():
        joint.Suppressed = joint.Detach1 = joint.Detach2 = True
    return list(held.values())


def release_joints(held, doomed) -> None:
    """Put the joints back as they were. A connector that found no face keeps its frame (detached) until the user
    picks a new one."""
    for joint, suppressed, detach1, detach2 in held:
        joint.Suppressed = suppressed
        if joint.Name not in doomed:
            joint.Detach1, joint.Detach2 = detach1, detach2


def _gather_connectors(assembly, occurrences, mates, gone=()):
    """Connectors of the assembly's joints that touch any of ``occurrences``, with their geometry in
    the occurrence's own frame. Taken BEFORE the part changes (replace and reimport share this). Those on one of
    ``gone``, whose part no longer exists, have no geometry and find no face on the new part."""
    from . import assembly_operations as AO
    group = AO._existing_joint_group(assembly)
    work = []
    for joint in list(getattr(group, "Group", ()) or ()):
        for number in (1, 2):
            ref = getattr(joint, f"Reference{number}", None)
            if not ref or len(ref) != 2 or not any(ref[0] is occ for occ in occurrences):
                continue
            subs = list(ref[1])
            first = subs[0] if subs else ""
            if not first or first.endswith("."):
                work.append((joint, number, ref, None, first))
                continue
            sig = {"kind": "lost part"} if any(ref[0] is occ for occ in gone) else _connector_signature(assembly, ref)
            work.append((joint, number, ref, sig, first))
    local_before = {}
    for joint, number, ref, sig, first in work:
        local_before[(joint.Name, number)] = _localise(sig if sig and "origin" in sig else None, ref[0].Placement.inverse())
    return work, local_before


def _remap_connectors(ctx, assembly, work, local_before, old_source, tolerance, mates, joint_repair):
    """Re-attach each gathered connector on the NEW geometry of its occurrence's definition.

    Returns (kept, remapped, unmapped, ambiguous). A connector that fits several faces is taken only when
    the C3 durable-reference rules say it is the same face; otherwise it is listed, never guessed.
    ``old_source`` is the previous definition object or ``(old_shape, owner_name)``.
    """
    kept, remapped, unmapped, ambiguous = [], [], [], []
    for joint, number, ref, sig, first in work:
        target = ref[0]
        element = first.rsplit(".", 1)[-1]
        if sig is None:  # whole-component connector: nothing element-specific to map
            if joint.Detach1 and joint.Detach2:
                joint_data.rebind(joint, number, ref)
            kept.append({"joint": joint.Name, "connector": number, "element": first})
            continue
        before_local = local_before[(joint.Name, number)]
        matches = _matching_elements(assembly, target, element, before_local, tolerance, mates) if before_local else []
        new_name = matches[0][0] if len(matches) == 1 else None
        if len(matches) > 1:
            # N9-17 / C3-identity: several faces fit (a split, a symmetric pair). Take one only when the
            # durable-reference rules say it is the same face; otherwise block and name the candidates.
            before = old_source[target.Name] if isinstance(old_source, dict) else old_source
            new_name = _c3_pick(target, before, element, [m[0] for m in matches])
            if new_name is None:
                row = {"joint": joint.Name, "connector": number, "element": element, "kind": sig["kind"],
                       "ambiguous": True,
                       "candidates": [{"element": n, "distance_mm": round(d, 6)} for n, d in matches]}
                unmapped.append(row)
                ambiguous.append(row)
                continue
        if not matches:
            before = old_source[target.Name] if isinstance(old_source, dict) else old_source
            new_name = _moved_element(target, before, element, tolerance, mates)  # the parts go along with it
        if new_name is None:
            unmapped.append({"joint": joint.Name, "connector": number, "element": element,
                             "kind": sig["kind"]})
            continue
        prefix = first[: len(first) - len(element)]
        mine = [target, [prefix + new_name, prefix + new_name]]
        # BUG-3692: the native connect snaps the parts together again and turned or moved the replaced part
        joint_data.rebind(joint, number, mine, keep=bool(matches))
        joint_data.refresh_ref(joint, number)
        if new_name == element:
            kept.append({"joint": joint.Name, "connector": number, "element": element})
            continue
        joint_repair.store_identity(joint, number, mine)
        remapped.append({"joint": joint.Name, "connector": number, "from": element, "to": new_name})
    return kept, remapped, unmapped, ambiguous


def apply_unmapped_joints(ctx, doomed, on_unmapped) -> None:
    """Suspend (default) or remove the joints whose connector found no single face."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    for name in doomed:
        joint = _doc(ctx).getObject(name)
        if on_unmapped == "remove":
            _doc(ctx).removeObject(name)
            ctx.deleted.append(EntityRef("object", name))
        elif hasattr(joint, "Suppressed"):
            joint.Suppressed = True
            _record(ctx, joint, created=False)


def _localise(sig, inverse):
    if sig is None:
        return None
    import FoamApp
    out = dict(sig)
    out["origin"] = tuple(inverse.multVec(FoamApp.Vector(*sig["origin"]))) if sig["origin"] else None
    if sig["dir"] is not None:
        out["dir"] = tuple(inverse.Rotation.multVec(FoamApp.Vector(*sig["dir"])))
    return out


def _moved_element(target, old_source, element, tolerance, mates):
    """F-6-26: the same face at another place (a higher box). Taken only when the old part and the new one each have
    just one element of its kind, direction and radius; else None (never a guess)."""
    import Part
    prefix = element.rstrip("0123456789")
    live = getattr(target, "LinkedObject", None) or target
    try:
        shapes = [old_source[0] if isinstance(old_source, tuple) else Part.getShape(old_source, "", transform=False),
                  Part.getShape(live, "", transform=False)]
        was = mates.classify_shape(shapes[0].getElement(element))
    except Exception:  # noqa: BLE001 - nothing to compare with
        return None
    if was["dir"] is None:
        return None

    def alike(item):
        now = mates.classify_shape(item)
        return (now["kind"] == was["kind"] and now["dir"] is not None and now.get("concave") == was.get("concave")
                and mates.angle_between(now["dir"], was["dir"], directed=was["kind"] == "plane") <= 1e-3
                and abs((now.get("radius") or 0.0) - (was.get("radius") or 0.0)) <= tolerance)

    found = [[f"{prefix}{number}" for number, item in enumerate(getattr(shape, {"Face": "Faces", "Edge": "Edges"}.get(
        prefix, "Vertexes")), 1) if alike(item)] for shape in shapes]
    return found[1][0] if [len(names) for names in found] == [1, 1] else None


def _matching_elements(assembly, target, old_name, old_local, tolerance, mates):
    import Part
    source = getattr(target, "LinkedObject", None) or target
    try:
        shape = Part.getShape(source, "", transform=False)
    except Exception:  # noqa: BLE001
        return []
    prefix = old_name.rstrip("0123456789")  # Face / Edge / Vertex
    items = {"Face": shape.Faces, "Edge": shape.Edges, "Vertex": shape.Vertexes}.get(prefix)
    if not items:
        return []
    found = []
    for index, item in enumerate(items, 1):
        cand = mates.classify_shape(item)
        if cand["kind"] != old_local["kind"]:
            continue
        centroid = math_dist(cand["origin"], old_local["origin"]) if cand["origin"] and old_local["origin"] else 0.0
        if cand["dir"] is not None and old_local["dir"] is not None and                 mates.angle_between(cand["dir"], old_local["dir"]) > 1e-3:
            continue
        if cand.get("radius") and old_local.get("radius") and                 abs(cand["radius"] - old_local["radius"]) > tolerance:
            continue
        if cand["kind"] in ("plane", "cylinder", "line", "circle", "cone"):
            # a plane/axis matches by its supporting position, not by its centroid
            fit = _support_distance(cand, old_local, mates)
        else:
            fit = centroid
        if fit <= tolerance:
            found.append((f"{prefix}{index}", centroid))
    return sorted(found, key=lambda row: row[1])


def _face_signatures(shape, owner):
    """{FaceN: GeometricSignature} of *shape*, the same description the facade stores for regions."""
    from ..direct.handlers import all_face_info
    from ..semantic.identity import face_extras
    from ..semantic.region import GeometricSignature, SurfaceType
    known = {s.value for s in SurfaceType}
    out = {}
    for info in all_face_info(shape):
        kind = info.surface_type.lower()
        bbox, mapped = face_extras(shape, info.reference)
        out[info.reference] = GeometricSignature(
            surface_type=SurfaceType(kind) if kind in known else SurfaceType.OTHER, area=info.area,
            centroid=info.centroid, normal=info.normal, radius=info.radius, parent_body=owner,
            bbox=bbox, mapped_name=mapped)
    return out


def _c3_pick(target, old_source, element, names):
    """The one candidate the C3 durable-reference rules accept as the same face, else None (never a guess)."""
    if not element.startswith("Face"):
        return None
    import Part
    from ..semantic.identity import DurableRef, resolve_faces
    try:
        if isinstance(old_source, tuple):
            old = _face_signatures(old_source[0], old_source[1])
            old_name = old_source[1]
        else:
            old = _face_signatures(Part.getShape(old_source, "", transform=False), old_source.Name)
            old_name = old_source.Name
        live = getattr(target, "LinkedObject", None) or target
        new = _face_signatures(Part.getShape(live, "", transform=False), live.Name)
        if element not in old:
            return None
        ref = DurableRef.capture_face(old_name, old[element], old.values())
        outcome = resolve_faces([ref], new)[0]
    except Exception:  # noqa: BLE001 - no evidence means no automatic pick
        return None
    return outcome.target if outcome.usable and outcome.target in names else None


def math_dist(a, b) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _support_distance(a, b, mates) -> float:
    if a["kind"] == "plane":
        return abs(mates.point_to_plane(b["origin"], a["origin"], a["dir"]))
    return mates.point_to_axis(b["origin"], a["origin"], a["dir"])


# ========================================================================== BOM

def bom(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.BOM: flat or indented bill of materials, optionally written as CSV."""
    from . import assembly_export as export
    GeometryError = _helpers()[0]
    AO = _AO()
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    mode = params.get("mode", "indented")
    if mode not in ("flat", "indented"):
        raise GeometryError("CAD.ASSEMBLY.BOM: mode must be flat or indented")
    missing: list = []
    try:
        manifest = export.assembly_manifest(assembly, missing=missing)
    except ValueError as exc:
        raise GeometryError(f"CAD.ASSEMBLY.BOM: {exc}") from exc
    rows = bom_rows(manifest["nodes"], mode)
    if missing:  # BUG-3696 (R13-C2): listed by the component, said, not a refusal of the whole table
        ctx.warnings.append("CAD.ASSEMBLY.BOM: the part of %s is not loaded (its file was not found or was "
                            "closed); the row names the component. Reopen the assembly with its part files "
                            "beside it" % ", ".join(path.rpartition("/")[2] for path in missing))
    written = None
    if params.get("path"):
        path = Path(str(params["path"])).resolve()
        if path.suffix.lower() != ".csv":
            raise GeometryError("CAD.ASSEMBLY.BOM: path must end in .csv")
        if path.exists() and not params.get("overwrite"):
            raise GeometryError(f"CAD.ASSEMBLY.BOM: {path.name} exists; pass overwrite=true")
        if not path.parent.is_dir():
            raise GeometryError("CAD.ASSEMBLY.BOM: the output directory does not exist")
        with path.open("w", encoding="utf-8", newline="") as stream:
            table = csv.DictWriter(stream, fieldnames=BOM_COLUMNS, extrasaction="ignore")
            table.writeheader()
            table.writerows(rows)
        written = str(path)
    unassigned = [r["source_label"] for r in rows if r.get("type", "part") == "part"
                  and not r.get("part_number")]
    if unassigned:
        ctx.warnings.append("CAD.ASSEMBLY.BOM: %d row(s) have no part number; set them "
                            "with CAD.PART.METADATA.SET (Part Properties in the GUI)" % len(unassigned))
    _emit(ctx, "bom", assembly=assembly.Name, mode=mode, rows=rows, columns=list(BOM_COLUMNS),
          path=written, missing=[path.rpartition("/")[2] for path in missing],
          total_parts=sum(r["total_quantity"] for r in rows
                          if r.get("type", "part") == "part"))


# ================================================================ explode steps

def _config_row(ctx, assembly, name):
    cfg = _cfg()
    data = cfg.stored(assembly)
    row = cfg._find(data, name)
    if row is None:
        known = ", ".join(repr(n) for n in cfg.configuration_names(assembly)) or "none"
        raise _fail(ctx, f"no exploded configuration {name!r} on {assembly.Name} (stored: {known})")
    if not row.get("placements"):
        raise _fail(ctx, f"configuration {name!r} stores no positions; create it with "
                         "CAD.ASSEMBLY.EXPLODE")
    return data, row


def row_steps(assembly, row) -> tuple[dict, list]:
    """(assembled placements, steps) of a stored exploded configuration."""
    base = _cfg().assembled_pose(assembly)  # F-7-6: never the row's own positions, which are exploded already
    placements = row["placements"]
    steps = row.get("steps")
    if not steps:  # stored before steps: one step, the whole displacement
        offsets = {}
        for name, packed in placements.items():
            ref = base.get(name)
            if ref is None:
                continue
            delta = [packed[i] - ref[i] for i in range(3)]
            if any(abs(v) > 1e-9 for v in delta):
                offsets[name] = delta
        steps = [{"label": "Explode", "offsets": offsets}] if offsets else []
    return base, steps


def step_placements(assembly, name, progress):
    """Placements at ``progress`` of configuration ``name`` (read-only), plus step info."""
    cfg = _cfg()
    data = cfg.stored(assembly)
    row = cfg._find(data, name)
    if row is None or not row.get("placements"):
        raise ValueError(f"no exploded configuration {name!r}")
    base, steps = row_steps(assembly, row)
    return progress_placements(base, steps, progress), steps


def explode_step(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.EXPLODE.STEP: show a stored exploded state at a step / progress."""
    cfg = _cfg()
    AO = _AO()
    GeometryError = _helpers()[0]
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    name = str(_helpers()[5](ctx, "name"))
    data, row = _config_row(ctx, assembly, name)
    _base, steps = row_steps(assembly, row)
    if not steps:
        raise GeometryError(f"CAD.ASSEMBLY.EXPLODE.STEP: {name!r} moves nothing")
    if params.get("step") is not None and params.get("progress") is not None:
        raise GeometryError("CAD.ASSEMBLY.EXPLODE.STEP: give step or progress, not both")
    if params.get("step") is not None:
        step = int(params["step"])
        if not 0 <= step <= len(steps):
            raise GeometryError(f"CAD.ASSEMBLY.EXPLODE.STEP: step must be 0..{len(steps)} "
                                f"({name!r} has {len(steps)} step(s); 0 is assembled)")
        progress = step / len(steps)
    else:
        progress = _number(params.get("progress"), 1.0)
        if not 0.0 <= progress <= 1.0:
            raise GeometryError("CAD.ASSEMBLY.EXPLODE.STEP: progress must be between 0 and 1")
    pending = cfg._touched(assembly)
    assembled = cfg._kept_pose(assembly, data)
    target = progress_placements(assembled, steps, progress)
    moved = []
    if progress <= 0.0 and data.get("assembled"):
        moved = cfg._apply_placements(assembly, assembled)
        cfg._forget(data)
        data["active"] = None
    elif target:
        data.update(assembled=assembled, exploded={**assembled, **target}, active=name, solved=True)
        moved = cfg._apply_placements(assembly, data["exploded"])
    cfg._write(assembly, data)
    if not pending:
        cfg._untouch(assembly)
    record = _helpers()[3]
    for obj in moved:
        record(ctx, obj, created=False)
    record(ctx, assembly, created=False)
    _emit(ctx, "explode_step", assembly=assembly.Name, name=name, progress=progress,
          steps=len(steps), moved=[o.Name for o in moved])


def _line_objects(document, assembly, name) -> list:
    """The explode lines of view *name* of *assembly* and their folder. Before F-7-12 neither carried the assembly and
    the folder not the view either: those are told by the member a line is named after and by the folder's label."""
    members = tuple(f"ExplodeLine_{obj.Name}" for obj in _cfg().movable(assembly))

    def owned(obj):
        owner = getattr(obj, "FoamCADExplodeAssembly", "")
        if owner:
            return owner == assembly.Name and obj.FoamCADExplodeLines == name
        if obj.Name.startswith("ExplodeLine_"):
            return getattr(obj, "FoamCADExplodeLines", "") == name and obj.Name.startswith(members)
        return obj.Name.startswith("ExplodeLines_") and obj.Label == f"ExplodeLines_{name}" \
            and all(owned(line) for line in obj.Group)

    found = [obj for obj in document.Objects if obj.Name.startswith(("ExplodeLine_", "ExplodeLines_"))]
    return [obj for obj in found if owned(obj)]


def remove_lines(ctx: HandlerContext, assembly, name) -> int:
    """Delete the explode lines of a view with their folder; how many objects went."""
    names = [obj.Name for obj in _line_objects(ctx.document, assembly, name)]
    for obj_name in names:
        ctx.deleted.append(EntityRef("object", obj_name))
        ctx.document.removeObject(obj_name)
    return len(names)


def _mark_lines(obj, assembly, name) -> None:
    obj.addProperty("App::PropertyString", "FoamCADExplodeLines", "FoamCAD", "Explode configuration")
    obj.addProperty("App::PropertyString", "FoamCADExplodeAssembly", "FoamCAD", "Assembly of the explode configuration")
    obj.FoamCADExplodeLines = name
    obj.FoamCADExplodeAssembly = assembly.Name


def explode_lines(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.EXPLODE.LINES: trail lines from each member's assembled to exploded centre."""
    import FoamApp
    import Part
    cfg = _cfg()
    AO = _AO()
    from . import assembly_export as export
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    name = str(_require(ctx, "name"))
    doc = _doc(ctx)
    if params.get("clear"):
        cleared = remove_lines(ctx, assembly, name)
        _emit(ctx, "explode_lines", assembly=assembly.Name, name=name, cleared=cleared, created=[])
        return
    _data, row = _config_row(ctx, assembly, name)
    base, steps = row_steps(assembly, row)
    if not steps:
        raise GeometryError(f"CAD.ASSEMBLY.EXPLODE.LINES: {name!r} moves nothing")
    members = {obj.Name: obj for obj in cfg.movable(assembly)}
    world = export._assembly_world(assembly)
    paths: dict[str, list] = {}
    for name_, packed in base.items():
        if name_ not in members:
            continue
        local = cfg._local_centre(members[name_])
        if local is None:
            continue
        paths[name_] = [cfg.unpack(packed).multVec(local)]
    waypoint_progress = [(i + 1) / len(steps) for i in range(len(steps))]
    for progress in waypoint_progress:
        placed = progress_placements(base, steps, progress)
        for name_, packed in placed.items():
            if name_ in paths:
                local = cfg._local_centre(members[name_])
                point = cfg.unpack(packed).multVec(local)
                if (point - paths[name_][-1]).Length > 1e-9:
                    paths[name_].append(point)
    cleared = remove_lines(ctx, assembly, name)
    folder = doc.addObject("App::DocumentObjectGroup", f"ExplodeLines_{name}")
    _mark_lines(folder, assembly, name)
    created = []
    for name_, pts in sorted(paths.items()):
        if len(pts) < 2:
            continue
        line = doc.addObject("Part::Feature", f"ExplodeLine_{name_}")
        line.Shape = Part.makePolygon(pts)
        line.Placement = world
        _mark_lines(line, assembly, name)
        line.Label = f"Explode line {members[name_].Label}"
        folder.addObject(line)
        view = getattr(line, "ViewObject", None)
        if view is not None:
            try:
                view.LineColor = (1.0, 0.2, 0.2)
                view.LineWidth = 2.0
                view.PointSize = 5.0
            except Exception:  # noqa: BLE001 - display only
                pass
        created.append(line.Name)
    if not created:
        doc.removeObject(folder.Name)
        raise GeometryError("CAD.ASSEMBLY.EXPLODE.LINES: no member moves, so there is no line to draw")
    _recompute(ctx, folder)
    _record(ctx, folder)
    for line_name in created:
        _record(ctx, doc.getObject(line_name))
    _emit(ctx, "explode_lines", assembly=assembly.Name, name=name, group=folder.Name,
          created=created, cleared=cleared)


# ======================================================================== motion

_MOTION_JOINTS = {"Angular": ("Revolute", "Cylindrical"), "Linear": ("Slider", "Cylindrical")}


def _simulation(assembly, create: bool):
    import UtilsAssembly  # type: ignore[import-not-found]
    group = next((c for c in assembly.OutList if c.TypeId == "Assembly::SimulationGroup"), None)
    if group is None and not create:
        return None
    group = UtilsAssembly.getSimulationGroup(assembly) if group is None else group
    sim = next((c for c in group.Group if hasattr(c, "bTimeEnd")), None)
    if sim is None and create:
        sim = group.newObject("App::FeaturePython", "Simulation")
        sim.addExtension("App::GroupExtensionPython")
        for kind, prop, value in (("App::PropertyTime", "aTimeStart", 0.0),
                                  ("App::PropertyTime", "bTimeEnd", 1.0),
                                  ("App::PropertyTime", "cTimeStepOutput", 0.1),
                                  ("App::PropertyFloat", "fGlobalErrorTolerance", 1.0e-6),
                                  ("App::PropertyInteger", "jFramesPerSecond", 30)):
            sim.addProperty(kind, prop, "Simulation", "")
            setattr(sim, prop, value)
    return sim


#: BUG-2995: the default driver is the Motion card's: "90*time" typed in deg (angular) or mm (linear), as the
#: native solver reads it (angular formulas are radians).
DEFAULT_MOTION_FORMULA = {"Angular": "(90*time)*pi/180", "Linear": "90*time"}


def motion_create(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.MOTION.CREATE: drive one joint with a time formula (native Motion object)."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    AO = _AO()
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    joint = _object(ctx, str(_require(ctx, "joint")))
    group = AO._existing_joint_group(assembly)
    if group is None or joint not in group.Group:
        raise GeometryError(f"CAD.ASSEMBLY.MOTION.CREATE: {joint.Name} is not a joint of {assembly.Name}")
    motion_type = str(params.get("motion_type", "Angular"))
    if motion_type not in _MOTION_JOINTS:
        raise GeometryError("CAD.ASSEMBLY.MOTION.CREATE: motion_type must be Angular or Linear")
    joint_type = str(getattr(joint, "JointType", ""))
    if joint_type not in _MOTION_JOINTS[motion_type]:
        raise GeometryError(
            f"CAD.ASSEMBLY.MOTION.CREATE: {motion_type} motion drives a "
            f"{' or '.join(_MOTION_JOINTS[motion_type])} joint; {joint.Name} is {joint_type}. "
            "Angular drives a Hinge/Revolute, Linear a Slider; Cylindrical takes either.")
    formula = str(params.get("formula", DEFAULT_MOTION_FORMULA[motion_type])).strip()
    if not formula or "time" not in formula:
        raise GeometryError("CAD.ASSEMBLY.MOTION.CREATE: the formula must use 'time' "
                            "(for example 30*time, in degrees... see Limits: angular formulas are "
                            "radians per second in the native solver)")
    start = _number(params.get("start"), 0.0)
    end = _number(params.get("end"), 1.0)
    step = _number(params.get("step"), 0.1)
    if end <= start or step <= 0 or step > (end - start):
        raise GeometryError("CAD.ASSEMBLY.MOTION.CREATE: need start < end and 0 < step <= end - start")
    if int(round((end - start) / step)) > 2000:
        raise GeometryError("CAD.ASSEMBLY.MOTION.CREATE: more than 2000 frames; increase step")
    sim = _simulation(assembly, create=True)
    sim.aTimeStart, sim.bTimeEnd, sim.cTimeStepOutput = start, end, step
    motion = sim.newObject("App::FeaturePython", params.get("name") or "Motion")
    motion.addProperty("App::PropertyXLinkSubHidden", "Joint", "Motion", "")
    motion.addProperty("App::PropertyString", "Formula", "Motion", "")
    motion.addProperty("App::PropertyEnumeration", "MotionType", "Motion", "")
    motion.MotionType = ["Angular", "Linear"]
    motion.MotionType = motion_type
    motion.Joint = joint
    motion.Formula = formula
    motion.Label = str(params.get("name") or "").strip() or f"{joint.Label} ({motion_type})"  # BUG-2995: name= shows
    _recompute(ctx, assembly)
    _record(ctx, motion)
    _emit(ctx, "motion.create", assembly=assembly.Name, simulation=sim.Name, motion=motion.Name,
          joint=joint.Name, motion_type=motion_type, formula=formula,
          start=start, end=end, step=step)
    if params.get("run"):  # BUG-3464: the Motion card's Create and run, in this one undo step
        motion_run(ctx)


def unwrap(angles_deg: list[float]) -> list[float]:
    """Remove the 360 degree jumps of a sampled angle (pure)."""
    out, offset, last = [], 0.0, None
    for angle in angles_deg:
        if last is not None:
            while angle + offset - last > 180.0:
                offset -= 360.0
            while angle + offset - last < -180.0:
                offset += 360.0
        value = angle + offset
        out.append(value)
        last = value
    return out


#: M7 D-B055-5: member placements per frame are reported up to this many (members x frames); past it, None.
MOTION_POSE_LIMIT = 20000


def frame_moves(poses):
    """Each frame's placements of the members that are not where frame 0 has them (pure): what a frame preview
    draws; None stays None (too many to report)."""
    if not poses:
        return poses
    first = poses[0]
    return [{name: row for name, row in frame.items()
             if any(abs(a - b) > 1e-9 for a, b in zip(row, first.get(name, ())))} for frame in poses]


#: The driver's angle (deg) shown after the last run, with its full turns, which the pose does not show.
SHOWN = "FoamCADShown"
#: The native run follows a driver in steps of 45 deg and lands beside it from 90 on.
START_STEP_DEG = 30.0


def driver_values(motions, last) -> dict:
    """{motion name: where its joint stands (deg or mm)}; an angle with the full turns that bring it nearest to ``last``."""
    from . import assembly_couplings as couplings
    out = {}
    for motion in motions:
        joint = motion.Joint[0] if isinstance(motion.Joint, tuple) else motion.Joint
        if joint is None:
            continue
        found = couplings.connector_values(joint)
        out[motion.Name] = found["length"] if motion.MotionType == "Linear" else \
            couplings.near(found["angle"], last.get(motion.Name, found["angle"]))
    return out


def go_to_start(assembly, sim, motions) -> dict:
    """PLAN-038 F-6-25: bring the driven joints from the pose on screen to their formulas' values at the start time; the run
    itself takes them there in one jump. The native run keeps the couplings, so it is used for this too, with every value
    reached evenly from the present one. Returns the drivers' values at the start."""
    from . import assembly_couplings as couplings
    now = driver_values(motions, {})
    for motion in motions:
        shown = getattr(motion, SHOWN, None)
        if shown is not None and motion.Name in now and motion.MotionType == "Angular" \
                and abs(couplings.near(now[motion.Name], shown) - shown) < 0.01:
            now[motion.Name] = shown
    lead = max([0.0, *(abs(s["k"][0] / s["k"][1]) for s in couplings.states(assembly).values() if s["units"][0] == "mm")])
    turns = {motion.Name: lead if motion.MotionType == "Linear" else 1.0 for motion in motions}  # deg for a deg or a mm
    times = sim.aTimeStart, sim.bTimeEnd, sim.cTimeStepOutput
    formulas = [(motion, motion.Formula) for motion in motions if motion.Name in now]
    place = _cfg()._capture_placements(assembly)
    try:
        for motion, formula in formulas:
            here = now[motion.Name] if motion.MotionType == "Linear" else math.radians(now[motion.Name])
            aim = re.sub(r"\btime\b", f"({float(times[0])!r})", formula)
            motion.Formula = f"({here!r})+time*(({aim})-({here!r}))"
        for count in (4, 16, 64, 256):
            _cfg()._apply_placements(assembly, place)
            sim.aTimeStart, sim.bTimeEnd, sim.cTimeStepOutput = 0.0, 1.0, 1.0 / count
            if int(assembly.generateSimulation(sim)) or int(assembly.numberOfFrames()) < 2:
                continue
            seen = [now]
            for index in range(1, int(assembly.numberOfFrames())):
                assembly.updateForFrame(index)
                seen.append(driver_values(motions, seen[-1]))
            ways = {name: [b[name] - a[name] for a, b in zip(seen[1:], seen[2:])] for name in now}
            if all(max(way) - min(way) < 0.01 and max(map(abs, way)) * turns[name] <= START_STEP_DEG
                   for name, way in ways.items() if way):
                return seen[-1]
        _cfg()._apply_placements(assembly, place)
        raise _helpers()[0]("CAD.ASSEMBLY.MOTION.RUN: the native solver produced no frames "
                            "(check the joint is connected to a grounded part and the formula)")
    finally:
        for motion, formula in formulas:
            motion.Formula = formula
        sim.aTimeStart, sim.bTimeEnd, sim.cTimeStepOutput = times
        for obj in (sim, *motions):  # as they were: a recompute would solve the assembly, and the frames would be gone
            obj.purgeTouched()


def motion_run(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.MOTION.RUN: run the native simulation; return the driver-vs-time series."""
    GeometryError = _helpers()[0]
    AO = _AO()
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    sim = _simulation(assembly, create=False)
    motions = [m for m in (sim.Group if sim is not None else ()) if hasattr(m, "Formula")]
    if not motions:
        raise GeometryError("CAD.ASSEMBLY.MOTION.RUN: the assembly has no motion; create one "
                            "with CAD.ASSEMBLY.MOTION.CREATE (Assembly > Motion)")
    if not hasattr(assembly, "generateSimulation"):
        raise GeometryError("CAD.ASSEMBLY.MOTION.RUN: the native simulation API is unavailable")
    driven = [m.Joint[0] if isinstance(m.Joint, tuple) else m.Joint for m in motions]
    if any(joint is not None and AO._loose(assembly, [joint]) for joint in driven):
        raise GeometryError("CAD.ASSEMBLY.MOTION.RUN: nothing fixes the parts of the driven joint, so nothing would move. "
                            "Fix one component first")
    from . import assembly_couplings as couplings
    held = AO.relation_errors(assembly)
    bounds, crossed = couplings.limits(assembly), {}
    started = time.perf_counter()
    values = go_to_start(assembly, sim, motions)
    turned, shown = {}, []
    code = int(assembly.generateSimulation(sim))
    frames = int(assembly.numberOfFrames())
    if code or frames < 2:
        raise GeometryError("CAD.ASSEMBLY.MOTION.RUN: the native solver produced no frames "
                            "(check the joint is connected to a grounded part and the formula)")
    # the driven component of the first motion: the joint's moving side
    joint = motions[0].Joint[0] if motions[0].Joint else None
    moving = None
    if joint is not None and getattr(joint, "Reference2", None):
        moving = joint.Reference2[0]
    series = []
    angles, origin = [], None
    start, step = float(sim.aTimeStart), float(sim.cTimeStepOutput)
    # M7 D-B055-5: each frame's member placements, so the card shows a frame as a preview (no undo step)
    members = _cfg().movable(assembly)
    poses = [] if len(members) * frames <= MOTION_POSE_LIMIT else None
    for index in range(frames):
        assembly.updateForFrame(index)
        values = driver_values(motions, values)
        shown.append(values)
        for row in couplings.past_limits(assembly, bounds, turned) if bounds else ():
            first = crossed.setdefault((row["joint"], row["kind"]), [index, row])
            if abs(row["value"] - row["limit"]) > abs(first[1]["value"] - first[1]["limit"]):
                first[1] = row
        if index % max(1, frames // 8) == 0 or index == frames - 1:
            # the native solver drops a relation the motion runs against, as its solve does (BUG-5005)
            lost = [assembly.Document.getObject(name).Label for name, error in AO.relation_errors(assembly).items()
                    if error > held.get(name, 0.0) + 1.0e-3]
            if lost:
                raise GeometryError(f"CAD.ASSEMBLY.MOTION.RUN: the motion cannot run, because it breaks "
                                    f"{', '.join(lost)}. Suppress what stands against it, or drive another joint")
        if poses is not None:
            poses.append({obj.Name: _cfg().pack(obj.Placement) for obj in members})
        if moving is None:
            continue
        place = moving.Placement
        angles.append(math.degrees(place.Rotation.Angle) * (1 if place.Rotation.Axis.z >= 0 else 1))
        series.append({"frame": index, "position": list(place.Base),
                       "rotation_deg": math.degrees(place.Rotation.Angle),
                       "axis": list(place.Rotation.Axis)})
    # frame 0 is the start of the motion (reported apart as initial_pose); native frames
    # 1..n are the simulated times start, start + step, ... and give one sample each (BUG-883)
    samples, initial_pose = [], None
    if series:
        initial_pose = series[0]
        timed = series[1:] if len(series) > 1 else series
        origin = _pt(timed[0]["position"])
        axis_angles = unwrap([s["rotation_deg"] * (1 if s["axis"][2] >= 0 else -1) for s in timed])
        for k, row in enumerate(timed):
            t = start + k * step
            travel = math.sqrt(sum((a - b) ** 2 for a, b in zip(row["position"], origin)))
            samples.append({"frame": row["frame"], "time": round(t, 9),
                            "angle_deg": round(axis_angles[k], 6),
                            "travel_mm": round(travel, 6)})
    final = int(params["frame"]) if params.get("frame") is not None else 0
    final = max(0, min(frames - 1, final))
    for index, row in crossed.values():  # the native run leaves limits out
        ctx.warnings.append(f"CAD.ASSEMBLY.MOTION.RUN: the motion takes {row['label']} to {couplings.limit_text(row, 'value')}, "
                            f"outside its limit of {couplings.limit_text(row)}, from {start + max(0, index - 1) * step:.4g} s on. "
                            "Change the formula or the end time, or give the joint another limit")
    assembly.updateForFrame(final)
    for motion in motions:
        if motion.Name in shown[final] and motion.MotionType == "Angular":
            if SHOWN not in motion.PropertiesList:
                motion.addProperty("App::PropertyFloat", SHOWN, "FoamCAD", "The angle shown after the last run (deg)", 4 | 8)
            setattr(motion, SHOWN, shown[final][motion.Name])
            motion.purgeTouched()
    _helpers()[4](ctx, assembly)
    for component in getattr(assembly, "Group", ()):
        if hasattr(component, "Placement") and component.TypeId != "Assembly::JointGroup":
            _helpers()[3](ctx, component, created=False)
    _emit(ctx, "motion.run", assembly=assembly.Name, simulation=sim.Name, frames=frames,
          samples=samples, initial_pose=initial_pose, motions=[m.Name for m in motions],
          driven=getattr(moving, "Name", None), shown_frame=final, poses=frame_moves(poses),
          elapsed_ms=round((time.perf_counter() - started) * 1000, 3))


def _pt(values):
    return tuple(values)


HANDLERS = {
    "CAD.ASSEMBLY.INTERFERENCE": interference,
    "CAD.ASSEMBLY.PATTERN": pattern,
    "CAD.ASSEMBLY.REPLACE": replace,
    "CAD.ASSEMBLY.BOM": bom,
    "CAD.ASSEMBLY.EXPLODE.LINES": explode_lines,
    "CAD.ASSEMBLY.EXPLODE.STEP": explode_step,
    "CAD.ASSEMBLY.MOTION.CREATE": motion_create,
    "CAD.ASSEMBLY.MOTION.RUN": motion_run,
}

__all__ = ["HANDLERS", "parse_direction", "pattern_placements", "progress_placements",
           "bom_rows", "leaf_occurrences", "cylinder_features", "hole_alignment", "unwrap",
           "step_placements", "row_steps", "BOM_COLUMNS"]
