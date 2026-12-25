# SPDX-License-Identifier: LGPL-2.1-or-later
"""PUB.CFD_GEOMETRY (CF-8): the per-region geometry set, in one step.

Boundary geometry for a downstream mesher, not meshing. From a prepared fluid
domain whose faces carry named surface regions this writes, together or not at
all:

- one STL per region (ASCII or binary, in the chosen units);
- one combined STL holding every written region as its own ``solid``;
- ``cfd_geometry.json``: region -> file, face count, B-Rep and triangle area,
  triangle count, the area tolerance and its basis, source bodies and a hash of
  each, the revision, and a SHA-256 per file.

Two presets fix the layout. ``openfoam_snappy`` writes
``constant/triSurface/<region>.stl`` in metres (what snappyHexMesh's
``geometry`` section reads); ``per_patch`` writes a flat folder in millimetres.
Either can be overridden per call.

It refuses, naming the face or body, rather than writing a set that a mesher
would read as confidently wrong: a face no region names, two regions that would
land in one file, an open shell, and a region whose triangles do not cover its
B-Rep faces within the stated deviation. A refused call leaves no file behind.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
from typing import Any

from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from ..replica.header import document_name

#: Preset -> layout and defaults. ``units`` and ``format`` are only defaults.
PRESETS: dict[str, dict[str, str]] = {
    "openfoam_snappy": {
        "subdir": "constant/triSurface", "units": "m", "format": "ascii", "combined": "geometry",
    },
    "per_patch": {"subdir": "", "units": "mm", "format": "ascii", "combined": "combined"},
}

#: Unit name -> millimetres per unit.
UNITS: dict[str, float] = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4}

FORMATS = ("ascii", "binary")

MANIFEST_NAME = "cfd_geometry.json"
SCHEMA = "foamcad.cfd_geometry/1"

#: ASCII decimals per coordinate, by unit: 1e-6 mm resolution in every unit.
_DIGITS = {"mm": 6, "cm": 7, "m": 9, "in": 7}

#: Relative area slack for a planar face (floating point only).
_PLANAR_REL = 1e-9

#: Surface kinds whose inscribed-triangle area deficit has an analytic bound.
_ROUND = ("Cylinder", "Sphere")


def area_allowance(kind: str, radius: float | None, brep_area: float, deviation_mm: float,
                   curved_edge_mm: float = 0.0):
    """``(mode, bound_mm2)``: how far the triangles' area may sit below the B-Rep's.

    A planar face with straight edges is triangulated exactly (``exact``). A planar
    face with curved edges (a disc) loses one circular segment per boundary chord,
    each at most 2/3 * chord * sag <= 2/3 * deviation * arc length, so
    ``deviation * curved_edge_mm`` bounds it with a margin of 1.5 (``bounded``).
    A cylinder or sphere is inscribed: with chordal sag d on radius R the relative
    deficit is about d/(3R) on a cylinder and below 2d/(3R) on a sphere, so
    ``brep_area * d / R`` bounds it (``bounded``). Any other surface has no closed
    form here, so it is only measured and reported (``measured``, no bound) --
    never silently passed off as checked.
    """
    if kind == "Plane":
        if curved_edge_mm > 0.0:
            return "bounded", deviation_mm * curved_edge_mm + brep_area * _PLANAR_REL
        return "exact", brep_area * _PLANAR_REL + 1e-9
    if kind in _ROUND and radius and radius > 0.0:
        return "bounded", brep_area * deviation_mm / radius
    return "measured", None


def _curved_edge_length(face) -> float:
    """Total length of the face's edges that are not straight lines."""
    total = 0.0
    for edge in getattr(face, "Edges", None) or ():
        try:
            curve = edge.Curve
        except (TypeError, AttributeError):
            continue  # a degenerated edge (a sphere pole) has no curve and no length
        if type(curve).__name__ not in ("Line", "LineSegment"):
            total += float(edge.Length)
    return total


def _triangle_area(tri) -> float:
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = tri
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


def _scaled(triangles, factor: float):
    return [tuple((x * factor, y * factor, z * factor) for x, y, z in tri) for tri in triangles]


def _fail(ctx: HandlerContext, message: str):
    from .handlers import PublishError  # noqa: PLC0415 - handlers imports this module

    return PublishError(f"{ctx.command.command_id}: {message}")


def _choice(ctx: HandlerContext, key: str, allowed, default):
    value = ctx.command.params.get(key, default)
    if not isinstance(value, str) or value not in allowed:
        raise input_error(_fail(
            ctx, f"{key} must be one of {', '.join(allowed)}; got {value!r}"))
    return value


def _face_list(refs, limit: int = 8) -> str:
    shown = ", ".join(refs[:limit])
    return shown + (f" and {len(refs) - limit} more" if len(refs) > limit else "")


def _face_key(name: str):
    return (name.partition(".")[0], int("".join(c for c in name.rpartition(".")[2] if c.isdigit()) or 0))


def _body_hash(obj) -> str | None:
    shape = getattr(obj, "Shape", None)
    try:
        text = shape.cleaned().exportBrepToString()
    except Exception:  # noqa: BLE001 - a kernel without BREP text has no hash to give
        return None
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _surface_kind(face) -> tuple[str, float | None]:
    surface = getattr(face, "Surface", None)
    if surface is None:
        return "", None
    radius = getattr(surface, "Radius", None)
    return type(surface).__name__, (float(radius) if radius is not None else None)


def _listed_files(manifest_path: str, out: str) -> set:
    """The geometry files inside *out* that the manifest there says this command wrote."""
    try:
        with open(manifest_path, encoding="utf-8") as handle:
            manifest = json.load(handle)
        if manifest.get("schema") != SCHEMA:
            return set()
        rows = [*manifest["regions"].values(), manifest.get("combined") or {}]
        found = {os.path.normcase(os.path.abspath(os.path.join(out, row["file"]))) for row in rows if row.get("file")}
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return set()
    inside = os.path.normcase(os.path.abspath(out)) + os.sep
    return {path for path in found if path.startswith(inside)}


@contextlib.contextmanager
def replacing_set(out: str):
    """The geometry set in *out* is written anew: files that only the set before it listed are deleted (F-9-19)."""
    manifest = os.path.join(out, MANIFEST_NAME)
    before = _listed_files(manifest, out)
    yield
    for stale in before - _listed_files(manifest, out):
        if os.path.isfile(stale):
            os.remove(stale)


def cfd_geometry(ctx: HandlerContext) -> None:
    """PUB.CFD_GEOMETRY (CF-8): per-region STL set + combined file + manifest."""
    from ..cad.assembly_export import check_exportable  # noqa: PLC0415
    from ..cad.partdesign import world_shape  # noqa: PLC0415
    from . import handlers as H  # noqa: PLC0415 - handlers imports this module

    params = ctx.command.params
    if "output_dir" not in params:
        raise input_error(_fail(
            ctx, f"requires parameter 'output_dir'; given: {sorted(params)}"))
    preset_name = _choice(ctx, "preset", tuple(PRESETS), "openfoam_snappy")
    preset = PRESETS[preset_name]
    units = _choice(ctx, "units", tuple(UNITS), preset["units"])
    fmt = _choice(ctx, "format", FORMATS, preset["format"])
    want_combined = bool(params.get("combined", True))
    requested = params.get("regions")
    if requested is not None:
        if isinstance(requested, str):
            requested = [requested]
        requested = [str(name) for name in requested]
    if ctx.document is None:
        raise _fail(ctx, "needs an open document to read the faces from")

    revision = ctx.revision.rev_id
    regions = [r for r in ctx.regions.published_regions(revision)
               if r.sem_id.kind.value == "surfreg"]

    # --- names: duplicates and file collisions, before any geometry is read
    seen: dict[str, int] = {}
    for region in regions:
        seen[region.export_name] = seen.get(region.export_name, 0) + 1
    duplicated = sorted(name for name, count in seen.items() if count > 1)
    if duplicated:
        raise _fail(ctx, "duplicate region export name(s): " + ", ".join(duplicated)
                    + "; rename one (SEM.RENAME.EXPORT) so each region has its own file")
    combined_stem = H.patch_name(str(params.get("combined_name", preset["combined"])), "combined")
    files_by_key: dict[str, str] = {}
    if want_combined:
        files_by_key[combined_stem.lower()] = f"{combined_stem}.stl (the combined file)"
    for region in sorted(regions, key=lambda r: r.export_name):
        stem = H.patch_name(region.export_name)
        owner = files_by_key.get(stem.lower())
        if owner is not None:
            raise _fail(ctx, f"region {region.export_name!r} would be written to {stem}.stl, "
                        f"which is already {owner}; rename the region (SEM.RENAME.EXPORT)")
        files_by_key[stem.lower()] = f"the file of region {region.export_name!r}"

    available = sorted(r.export_name for r in regions)
    if requested is not None:
        unknown = [name for name in requested if name not in available]
        if unknown:
            raise _fail(ctx, f"unknown region(s) {', '.join(map(repr, unknown))}; "
                        f"available regions: {', '.join(available) or 'none'}")
        selected = [name for name in available if name in requested]
    else:
        selected = available
    if not selected:
        raise _fail(ctx, "no named surface region to export; name the boundary faces first "
                    "(Name Surface), then export")

    # --- lightweight or missing parts: their faces are not those of the model
    face_map, _bodies, _colours = H._region_names(ctx, published_only=True)
    check_exportable([o for o in map(ctx.document.getObject, sorted(face_map)) if o is not None], ctx.command.command_id)

    # --- unnamed faces, located
    named = {f"{obj}.{face}" for obj, faces in face_map.items() for face in faces}
    external = sorted((f"{r.object_name}.{r.subelement}" for r in H._external_faces(ctx)),
                      key=_face_key)
    unnamed = [face for face in external if face not in named]
    if unnamed:
        raise _fail(ctx, f"{len(unnamed)} face(s) belong to no surface region: "
                    f"{_face_list(unnamed)}. Name them (Named Regions > Find Unassigned) "
                    "before exporting; a mesher would read them as an unnamed default patch")

    # --- open shells, located
    objects = []
    for name in sorted(face_map):
        obj = ctx.document.getObject(name)
        if obj is None:
            raise _fail(ctx, f"a region refers to {name!r}, which is not in the document")
        shape = getattr(obj, "Shape", None)
        shells = getattr(shape, "Shells", None)
        if shells is not None:
            open_shells = [i for i, shell in enumerate(shells, 1) if not shell.isClosed()]
            if not shells or open_shells:
                raise _fail(ctx, f"{name} has an open shell"
                            + (f" (shell {open_shells[0]} of {len(shells)})" if shells else " (loose faces)")
                            + "; close it with Repair > Close Gaps or build the solid, then export")
        objects.append(obj)

    # --- the standing publication gate (Contract E.4) for everything else
    report, faces, categories = H._validate(ctx)
    H._refuse_if_unpublishable(ctx, report, faces, categories)

    tolerance = H._deviation_mm(ctx, objects)
    scale = 1.0 / UNITS[units]
    export_by_face = {(obj, face): name for obj, faces_ in face_map.items()
                      for face, name in faces_.items()}
    body_hashes = {obj.Name: _body_hash(obj) for obj in objects}

    # --- tessellate once, per face, measuring as we go
    per_region: dict[str, dict[str, Any]] = {
        name: {"triangles": [], "faces": [], "bodies": [], "brep": 0.0, "bound": 0.0,
               "modes": set()} for name in selected}
    for obj in objects:
        shape = world_shape(obj)
        H._tessellate(ctx, shape, obj.Name, tolerance)  # clears the cached triangulation
        for index, face in enumerate(shape.Faces, start=1):
            name = export_by_face.get((obj.Name, f"Face{index}"))
            if name not in per_region:
                continue
            entry = per_region[name]
            entry["triangles"].extend(H._triangles(*face.tessellate(tolerance)))
            entry["faces"].append(f"{obj.Name}.Face{index}")
            if obj.Name not in entry["bodies"]:
                entry["bodies"].append(obj.Name)
            kind, radius = _surface_kind(face)
            brep = float(face.Area)
            mode, bound = area_allowance(kind, radius, brep, tolerance, _curved_edge_length(face))
            entry["brep"] += brep
            entry["modes"].add(mode)
            entry["bound"] = None if (bound is None or entry["bound"] is None) else entry["bound"] + bound

    patches = []
    for name in selected:
        entry = per_region[name]
        entry["scaled"] = _scaled(entry["triangles"], scale)
        # Area of the triangles that will be written, taken back to mm2.
        entry["mesh"] = sum(_triangle_area(t) for t in entry["scaled"]) / (scale * scale)
        entry["error"] = entry["brep"] - entry["mesh"]
        mode = ("measured" if "measured" in entry["modes"]
                else "bounded" if "bounded" in entry["modes"] else "exact")
        entry["mode"] = mode
        if mode != "measured":
            allowed = entry["bound"]
            if abs(entry["error"]) > allowed:
                raise _fail(ctx, f"region {name!r}: the exported triangles cover "
                            f"{entry['mesh']:.6g} mm2 but its B-Rep faces ({_face_list(entry['faces'], 4)}) "
                            f"are {entry['brep']:.6g} mm2 -- the area differs by {entry['error']:.3g} mm2, "
                            f"beyond the {allowed:.3g} mm2 the {tolerance:g} mm deviation allows. "
                            "Lower the deviation or repair the face")
        patches.append((name, entry["scaled"]))

    # --- write everything staged, then move into place
    out = os.path.abspath(str(params["output_dir"]))
    folder = os.path.join(out, *preset["subdir"].split("/")) if preset["subdir"] else out
    os.makedirs(folder, exist_ok=True)
    writer = H.write_stl if fmt == "ascii" else H.write_stl_binary
    extra = {"digits": _DIGITS[units]} if fmt == "ascii" else {}
    staged: list[tuple[str, str]] = []

    def stage(final: str, content) -> None:
        pending = final + ".part"
        staged.append((pending, final))
        writer(pending, content, **extra)

    manifest_path = os.path.join(out, MANIFEST_NAME)
    try:
        written: dict[str, str] = {}
        for name, triangles in patches:
            final = os.path.join(folder, f"{H.patch_name(name)}.stl")
            written[name] = final
            stage(final, [(name, triangles)])
        combined_final = None
        if want_combined:
            combined_final = os.path.join(folder, f"{combined_stem}.stl")
            stage(combined_final, patches)

        def relative(path: str) -> str:
            return os.path.relpath(path, out).replace(os.sep, "/")

        region_rows = {}
        # D2 / R4-m55: a region's size and curvature hints travel as intent for the mesher (absent: no hint).
        hint_tags = {r.export_name: r.tags for r in regions}
        for name, _triangles in patches:
            entry = per_region[name]
            region_rows[name] = {
                "file": relative(written[name]),
                "face_count": len(entry["faces"]),
                "faces": entry["faces"],
                "source_bodies": entry["bodies"],
                "triangle_count": len(entry["triangles"]),
                "brep_area_mm2": entry["brep"],
                "mesh_area_mm2": entry["mesh"],
                "area_error_mm2": entry["error"],
                "area_bound_mm2": entry["bound"] if entry["mode"] != "measured" else None,
                "area_check": entry["mode"],
                "deviation_mm": tolerance,
                "sha256": None,
            }
            for key, prefix in (("size_hint_mm", "size_hint_mm:"), ("curvature_points", "curvature_points:")):
                found = [t.split(":", 1)[1] for t in hint_tags.get(name, ()) if t.startswith(prefix)]
                if found:
                    region_rows[name][key] = float(found[0])
        for pending, final in staged:
            region = next((row for row in region_rows.values() if row["file"] == relative(final)), None)
            if region is not None:
                region["sha256"] = H._sha256(pending)
        manifest = {
            "schema": SCHEMA,
            "preset": preset_name,
            "format": fmt,
            "units": units,
            "scale_to_mm": UNITS[units],
            "deviation_mm": tolerance,
            "angular_deflection_rad": H.angular_deflection_rad(tolerance),
            "deviation_is_upper_bound": True,
            "revision": str(revision),
            "document": document_name(ctx.document),  # BUG-2804
            "bodies": [{"name": obj.Name, "hash": body_hashes[obj.Name]} for obj in objects],
            "regions": region_rows,
            "excluded_regions": [name for name in available if name not in selected],
            "combined": None,
        }
        if combined_final is not None:
            manifest["combined"] = {
                "file": relative(combined_final),
                "solids": [name for name, _t in patches],
                "triangle_count": sum(len(t) for _n, t in patches),
                "sha256": H._sha256(staged[-1][0]),
            }
        manifest_pending = manifest_path + ".part"
        staged.append((manifest_pending, manifest_path))
        with open(manifest_pending, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(manifest, handle, indent=2, sort_keys=True)
            handle.write("\n")
        with replacing_set(out):
            H.put_in_place({final: pending for pending, final in staged})
    except BaseException:
        for pending, _final in staged:
            if os.path.exists(pending):
                os.remove(pending)
        raise
    ctx.artifacts.append(OperationArtifact(kind="cfd_geometry", path=manifest_path, payload=manifest))


__all__ = ["PRESETS", "UNITS", "FORMATS", "MANIFEST_NAME", "area_allowance", "cfd_geometry"]
