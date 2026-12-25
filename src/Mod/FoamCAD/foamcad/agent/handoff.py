# SPDX-License-Identifier: LGPL-2.1-or-later
"""Geometry handoff: validated STEP export, JSON sidecar and checked manifest (§4, §9).

Features:
- Strict CAD-only product boundary: mesh and solver exports are refused (§1, §9).
- Pre-flight solid inspection (solids count, volume, validity).
- Safe temporary-file write before atomic publication.
- In-process STEP round-trip geometric validation (volume preservation within 2 PPM;
  freeform solids compared on meshes within 0.5 %, BUG-095).
- Checked handoff manifest with SHA-256 checksums and sidecar metadata.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any, Sequence

from .errors import CadApiError, ErrorCode


def export_document_step(document: Any, directory: str, revision: str = "",
                         names: Sequence[str] | None = None, filename: str | None = None) -> dict[str, Any]:
    """geometry_export_step: every body in `document` that holds a solid, without its operands (BUG-036).

    BUG-2308: `names` exports only those objects (a body, or a part of a multi-body document), and `filename`
    names the .step file, so one document can hand off several parts.
    """
    from ..facade.dispatch import top_level_objects  # noqa: PLC0415

    def solid(o) -> bool:
        return bool(getattr(o, "Shape", None)) and not o.Shape.isNull() and len(getattr(o.Shape, "Solids", ())) > 0

    if names is None:
        # BUG-2477: a CAD.GROUP.ASSIGN folder's Shape is its members' compound; its members are the bodies.
        objects = [o for o in top_level_objects(document) if solid(o) and not _is_folder(o)]
    else:
        wanted = [str(n) for n in ([names] if isinstance(names, str) else names)]
        if not wanted:
            raise CadApiError(ErrorCode.INVALID_INPUT, "objects is empty; name at least one body or omit it")
        # BUG-2479: a named solid is exported even when a Boolean or pattern uses it as an operand.
        candidates = [o for o in getattr(document, "Objects", []) if solid(o)]
        by_name = {getattr(o, "Label", o.Name): o for o in candidates} | {o.Name: o for o in candidates}
        missing = [n for n in wanted if n not in by_name]
        if missing:
            raise CadApiError(
                ErrorCode.INVALID_INPUT,
                f"no solid named {missing}; the solids are {sorted(o.Name for o in candidates)}")
        objects = list(dict.fromkeys(by_name[n] for n in wanted))
    kwargs = {}
    if filename:
        if not str(filename).lower().endswith((".step", ".stp")) or os.path.basename(str(filename)) != str(filename):
            raise CadApiError(ErrorCode.INVALID_INPUT, "filename must be a plain file name ending in .step or .stp")
        kwargs["filename"] = str(filename)
    return export_step(objects, directory, document=document, revision=revision, **kwargs)


def _overlapping(objects: Sequence[Any], limit: int = 5) -> list[str]:
    """BUG-2477: pairs of exported bodies whose solids share volume, as "A/B" (at most `limit`).

    Only asked after a failed round trip, to say why; boxes are checked before the Boolean common.
    """
    from ..cad import overlap  # noqa: PLC0415
    from ..prep.policy import DEFAULT_TOLERANCE_MM  # noqa: PLC0415

    pairs = []
    for i, a in enumerate(objects):
        for b in objects[i + 1:]:
            try:
                if not a.Shape.BoundBox.intersect(b.Shape.BoundBox):
                    continue
                found = overlap.measure(a.Shape, b.Shape, DEFAULT_TOLERANCE_MM, contact=False)
            except Exception:  # noqa: BLE001 - the explanation is a courtesy
                continue
            if found.exceeds(1e-6 * max(1.0, min(a.Shape.Volume, b.Shape.Volume))):
                pairs.append(f"{a.Name}/{b.Name}")
                if len(pairs) >= limit:
                    return pairs
    return pairs


def _is_folder(obj) -> bool:
    return bool(getattr(obj, "isDerivedFrom", lambda *_: False)("App::DocumentObjectGroup"))


def export_step(
    objects: Sequence[Any],
    output_directory: Path | str,
    *,
    filename: str = "model.step",
    document: Any = None,
    revision: str = "",
    generate_sidecar: bool = True,
    generate_manifest: bool = True,
) -> dict[str, Any]:
    """Export validated CAD geometry to STEP with round-trip verification and manifest (§9)."""
    # Not `import Part`: 3.2 restricts kernel imports to the adapter
    # packages, and this module is not one of them. The publish adapter
    # owns the import and the missing-runtime error that goes with it.
    from foamcad.publish.handlers import _freeform, _mesh_volume, part_module, write_xcaf
    from foamcad.publish.model_bodies import failed_rebuilds, failed_text

    Part = part_module()

    out_dir = Path(output_directory).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Enforce CAD-only boundary: reject any mesh / solver request
    if any(ext in filename.lower() for ext in (".msh", ".foam", ".cas", ".dat", ".cgns")):
        raise CadApiError(
            ErrorCode.UNSUPPORTED_OPERATION,
            f"Cannot export {filename}: FoamCAD is a CAD modeling application. "
            "Simulation meshing and solver setup are excluded (§1).",
        )

    # 2. Pre-flight solid validation
    valid_solids = []
    total_volume = 0.0
    reported_total = 0.0
    body_records = []
    # BUG-2309: the sidecar reports the volume document_inspect reports (adaptive on freeform faces), so the two
    # agree; the plain BRep volume is what the read-back is compared with.
    from .inspection import _volume_of, _volume_spent  # noqa: PLC0415

    _volume_spent[0] = 0.0

    for obj in objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or getattr(shape, "isNull", lambda: True)():
            continue
        if not shape.isValid():
            raise CadApiError(
                ErrorCode.INVALID_GEOMETRY,
                f"Object {getattr(obj, 'Name', '')} has invalid geometry; cannot export",
            )
        solids = getattr(shape, "Solids", ())
        if not solids:
            raise CadApiError(
                ErrorCode.INVALID_GEOMETRY,
                f"Object {getattr(obj, 'Name', '')} contains no solids; STEP export requires solid geometry (§9)",
            )
        vol = getattr(shape, "Volume", 0.0)
        if vol <= 1e-9:
            raise CadApiError(
                ErrorCode.INVALID_GEOMETRY,
                f"Object {getattr(obj, 'Name', '')} has zero or negative volume ({vol}); cannot export",
            )
        valid_solids.append(obj)
        total_volume += vol
        reported, approximate = _volume_of(shape)
        reported_total += reported

        bbox = getattr(shape, "BoundBox", None)
        body_records.append(
            {
                "id": getattr(obj, "Name", ""),
                "label": getattr(obj, "Label", getattr(obj, "Name", "")),
                "solids": len(solids),
                "faces_count": len(getattr(shape, "Faces", ())),
                "volume_mm3": round(reported, 6),
                **({"volume_approximate": True} if approximate else {}),
                "bbox": (
                    [
                        round(bbox.XMin, 4),
                        round(bbox.YMin, 4),
                        round(bbox.ZMin, 4),
                        round(bbox.XMax, 4),
                        round(bbox.YMax, 4),
                        round(bbox.ZMax, 4),
                    ]
                    if bbox
                    else None
                ),
            }
        )

    if not valid_solids:
        raise CadApiError(
            ErrorCode.INVALID_INPUT,
            "No valid solid objects were provided for STEP export",
        )

    warnings = [f"{failed_text(*row)}. It was written with the shape it has now." for row in failed_rebuilds(valid_solids)]

    # 3. Write to temporary pending file in target directory first (.pending.step)
    temp_step = out_dir / (Path(filename).stem + ".pending.step")
    target_step = out_dir / filename

    try:
        # XCAF, not Part.export: the latter writes anonymous products (IE-05).
        write_xcaf(valid_solids, str(temp_step))
        if not temp_step.is_file() or temp_step.stat().st_size == 0:
            raise CadApiError(
                ErrorCode.EXPORT_FAILURE,
                "STEP export produced an empty or missing file",
            )

        # 4. Round-trip validation: read back and verify volume & validity
        imported = Part.Shape()
        imported.read(str(temp_step))
        if not imported.isValid():
            # BUG-091: say which bodies came back broken, not only that one did.
            bad = [i for i, s in enumerate(imported.Solids) if not s.isValid()]
            names = [body_records[i]["id"] for i in bad if i < len(body_records)] \
                if len(imported.Solids) == len(body_records) else []
            raise CadApiError(
                ErrorCode.EXPORT_FAILURE,
                "Exported STEP failed round-trip topological validation: "
                f"{len(bad)} of {len(imported.Solids)} solids read back invalid"
                + (f" ({', '.join(names)})" if names else ""),
            )

        # STEP reparameterizes trimmed analytic cylinder intersections.
        tolerance = max(0.1, abs(total_volume) * 2e-6)
        volume_error = abs(imported.Volume - total_volume)
        volume_method = "brep"
        shapes = [obj.Shape for obj in valid_solids]
        if volume_error > tolerance:
            # The BRep Volume integral is itself off on trimmed B-spline faces,
            # so judge freeform solids on equal-deflection meshes of both sides
            # against 0.5 %, as DOC.EXPORT.STEP does (BUG-095).
            # BUG-2308: a fuse of round parts (a lever cylinder into a base cylinder) trims analytic faces along
            # an intersection STEP re-parameterises, so its integral moves by ~2e-5 of the volume too; the same
            # mesh comparison decides there, against a tighter 0.02 % because nothing freeform is involved.
            every = not _freeform(shapes)  # round parts only: tessellate them too, the BRep integral is the suspect
            mesh_volume = _mesh_volume(shapes, every)
            mesh_error = abs(_mesh_volume([imported], every) - mesh_volume)
            mesh_tolerance = max(0.1, mesh_volume * (2e-4 if every else 5e-3))
            if mesh_error <= mesh_tolerance:
                volume_error, tolerance, volume_method = mesh_error, mesh_tolerance, "mesh"
        if volume_error > tolerance:
            overlaps = _overlapping(valid_solids)
            raise CadApiError(
                ErrorCode.EXPORT_FAILURE,
                f"STEP round-trip volume drift ({volume_error:.6f} mm3) exceeded tolerance ({tolerance:.6f} mm3)"
                + (f"; the exported solids overlap ({', '.join(overlaps)}): export them with objects=[...] "
                   "or fuse them first" if overlaps else ""),
            )

        # Move temporary file to final target atomically
        os.replace(temp_step, target_step)

    finally:
        try:
            if temp_step.exists():
                temp_step.unlink()
        except Exception:
            pass

    step_bytes = target_step.read_bytes()
    step_sha256 = hashlib.sha256(step_bytes).hexdigest()

    manifest_files: dict[str, dict[str, Any]] = {
        filename: {
            "size_bytes": len(step_bytes),
            "sha256": step_sha256,
            "role": "geometry_step",
        }
    }

    # 5. Generate JSON sidecar
    sidecar_filename = filename + ".json"
    if generate_sidecar:
        sidecar_data = {
            "schema_version": 1,
            "format": "foamcad.step-sidecar",
            "source_document": getattr(document, "Name", ""),
            "source_revision": revision,
            "units": "mm",
            "total_volume_mm3": round(reported_total, 6),
            "roundtrip_volume_error_mm3": round(volume_error, 8),
            "roundtrip_volume_method": volume_method,
            "bodies": body_records,
            "step_sha256": step_sha256,
        }
        sidecar_path = out_dir / sidecar_filename
        sidecar_bytes = json.dumps(sidecar_data, indent=2).encode("utf-8")
        sidecar_path.write_bytes(sidecar_bytes)
        manifest_files[sidecar_filename] = {
            "size_bytes": len(sidecar_bytes),
            "sha256": hashlib.sha256(sidecar_bytes).hexdigest(),
            "role": "metadata_sidecar",
        }

    # 6. Generate checked handoff manifest
    manifest_data = None
    if generate_manifest:
        manifest_data = {
            "schema_version": 1,
            "format": "foamcad.handoff-manifest",
            "status": "SUCCESS",
            "cad_only": True,
            "product_boundary": "CAD modeling and assembly; meshing and solving excluded (§1)",
            "timestamp": time.time(),
            "source_revision": revision,
            "roundtrip_verified": True,
            "files": manifest_files,
        }
        manifest_path = out_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest_data, indent=2), encoding="utf-8")

    return {
        "ok": True,
        "step_file": str(target_step),
        "sha256": step_sha256,
        "volume_mm3": round(reported_total, 6),
        "roundtrip_verified": True,
        "files": list(manifest_files.keys()),
        "manifest": manifest_data,
        **({"warnings": warnings} if warnings else {}),
    }
