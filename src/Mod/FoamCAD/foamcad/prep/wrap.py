# SPDX-License-Identifier: LGPL-2.1-or-later
"""PREP.WRAP.ENVELOPE (CF-5 / CR-13, Q18): a watertight oriented envelope of dirty geometry.

The wrap is the second stage of IB-05 (stage 1 is PREP.MESH_TO_SOLID, which repairs a mesh
that is already nearly closed). It takes bodies or meshes -- exact solids, shells, a loose
facet assembly, an STL import -- tessellates them, and `wrap_kernel.wrap_envelope` closes the
gaps, merges the overlaps, ignores facet orientation and returns one faceted envelope.

CR-13: the result is a *tessellated envelope*, not an analytic B-Rep. It is created as a
shell of triangular faces (a Mesh object above SHELL_MAX_TRIANGLES), carries `FoamCADTessellated = True` and the full report as
`FoamCADWrapReport`, and the report states resolution, deviation, retained passages, normal
orientation, manifoldness, components and the memory used. Turning it into a Part solid is a
separate step (`export_path` writes the STL that PREP.MESH_TO_SOLID reads).

Protected passages are points or boxes that must stay open to the exterior. A passage that
would close fails the whole wrap with the passage named; nothing is created.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..cad.handlers import GeometryError, _doc, _object, _record, _recompute, _require
from ..cad.units import to_mm
from ..facade.dispatch import Facade, HandlerContext
from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from ..support.open_files import model_refusal
from . import wrap_kernel
from .wrap_kernel import Passage, WrapRefused

OP = "PREP.WRAP.ENVELOPE"
PROP_FLAG = "FoamCADTessellated"
PROP_REPORT = "FoamCADWrapReport"
#: Default memory budget (MB) of one wrap.
DEFAULT_BUDGET_MB = 1024.0


def default_deviation_ceiling(resolution: float, gap_close: float) -> float:
    """The declared deviation bound of a closing wrap, from its geometry (not fitted to a run).

    Contouring the voxel field costs at most one voxel. Closing with a ball of radius
    R = (r + 1/2) voxels (r >= 1) fills concave corners to at most R (sqrt(3) - 1) from the input
    (a cube corner, the worst case), and bridging a gap `g` puts a plug up to g/2 from either wall.
    So: h + 0.73 (r + 1/2) h + g/2, and r >= 1 gives 2.1 h for a wrap with no declared gap close.
    """
    radius = max(1.0, gap_close / (2.0 * resolution))
    return resolution * (1.0 + 0.73 * (radius + 0.5)) + gap_close / 2.0


def _scalar_mm(value) -> float:
    return float(value) if isinstance(value, (int, float)) else to_mm(value)


def _point(value, what: str) -> np.ndarray:
    try:
        coords = [_scalar_mm(v) for v in value]
    except Exception as exc:  # noqa: BLE001
        raise input_error(GeometryError(f"{OP}: {what} must be three lengths, got {value!r}")) from exc
    if len(coords) != 3:
        raise input_error(GeometryError(f"{OP}: {what} must be three lengths, got {value!r}"))
    return np.array(coords, float)


def parse_passages(raw) -> list[Passage]:
    """`[{name, point}]` or `[{name, min, max}]` into Passages (mm)."""
    out = []
    for i, item in enumerate(raw or ()):
        name = str(item.get("name") or f"passage-{i + 1}")
        if item.get("point") is not None:
            p = _point(item["point"], f"passage {name!r} point")
            out.append(Passage(name, tuple(p), tuple(p)))
        elif item.get("min") is not None and item.get("max") is not None:
            lo, hi = _point(item["min"], f"passage {name!r} min"), _point(item["max"], f"passage {name!r} max")
            lo, hi = np.minimum(lo, hi), np.maximum(lo, hi)
            out.append(Passage(name, tuple(lo), tuple(hi)))
        else:
            raise input_error(GeometryError(
                f"{OP}: passage {name!r} needs either 'point' or both 'min' and 'max'."))
    names = [p.name for p in out]
    if len(set(names)) != len(names):
        raise input_error(GeometryError(f"{OP}: passage names must be unique, got {names}."))
    return out


def object_triangles(obj, resolution: float) -> np.ndarray:
    """(N, 3, 3) world-space triangles of a Part shape or a Mesh object."""
    if obj.isDerivedFrom("Mesh::Feature"):
        points, facets = obj.Mesh.Topology
        pts = np.array([[p.x, p.y, p.z] for p in points], float).reshape(-1, 3)
        tris = pts[np.array(facets, dtype=np.int64).reshape(-1, 3)] if len(facets) else np.zeros((0, 3, 3))
        placement = obj.getGlobalPlacement() if hasattr(obj, "getGlobalPlacement") else obj.Placement
        if len(tris):
            matrix = np.array(placement.toMatrix().A, float).reshape(4, 4)
            tris = tris @ matrix[:3, :3].T + matrix[:3, 3]
        return tris
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        return np.zeros((0, 3, 3))
    from ..facade.preview import _world_shape  # noqa: PLC0415

    shape = _world_shape(obj)
    if not shape.Faces:
        return np.zeros((0, 3, 3))
    points, facets = shape.tessellate(max(resolution / 10.0, 1e-4))
    if not facets:
        return np.zeros((0, 3, 3))
    pts = np.array([[p.x, p.y, p.z] for p in points], float).reshape(-1, 3)
    return pts[np.array(facets, dtype=np.int64).reshape(-1, 3)]


#: Above this many triangles the result is a Mesh object, not a Part shell. Sewing a shell from
#: triangles is superlinear (measured: 4,400 triangles 0.9 s, 19,000 triangles 67 s).
SHELL_MAX_TRIANGLES = 6000
REPRESENTATIONS = ("auto", "shell", "mesh")


def _shell_from_mesh(vertices: np.ndarray, faces: np.ndarray):
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    pts = [FoamApp.Vector(*map(float, v)) for v in vertices]
    shape = Part.Shape()
    shape.makeShapeFromMesh((pts, [tuple(int(i) for i in f) for f in faces]), 1e-7)
    return shape


def _mesh_from_triangles(vertices: np.ndarray, faces: np.ndarray):
    import Mesh  # noqa: PLC0415

    return Mesh.Mesh(vertices[faces].tolist())


def _flag(obj, report: dict) -> None:
    for prop, kind, doc in ((PROP_FLAG, "App::PropertyBool", "True: a faceted envelope, not an analytic B-Rep"),
                            (PROP_REPORT, "App::PropertyString", "Wrap report (JSON)")):
        if prop not in obj.PropertiesList:
            obj.addProperty(kind, prop, "FoamCAD", doc)
            try:
                obj.setPropertyStatus(prop, "Hidden")
            except Exception:  # noqa: BLE001 - cosmetic
                pass
    setattr(obj, PROP_FLAG, True)
    slim = {k: v for k, v in report.items() if k != "mesh"}
    slim["mesh"] = {k: v for k, v in report.get("mesh", {}).items() if k != "component_list"}
    setattr(obj, PROP_REPORT, json.dumps(slim, sort_keys=True, default=str))


def wrap_envelope(ctx: HandlerContext) -> None:
    """PREP.WRAP.ENVELOPE: wrap the targets into one faceted watertight envelope."""
    params = ctx.command.params
    raw = _require(ctx, "targets")
    names = [raw] if isinstance(raw, str) else list(raw)
    if not names:
        raise input_error(GeometryError(f"{OP}: pass at least one body or mesh in targets."))
    resolution = _scalar_mm(_require(ctx, "resolution"))
    gap_close = _scalar_mm(params["gap_close"]) if params.get("gap_close") is not None else 0.0
    budget = float(params.get("memory_budget_mb") or DEFAULT_BUDGET_MB)
    passages = parse_passages(params.get("passages"))
    if resolution <= 0:
        raise input_error(GeometryError(f"{OP}: resolution must be a positive length, got {resolution:g} mm."))

    export = params.get("export_path")
    if export:
        refused = model_refusal(export)
        if refused:
            raise input_error(GeometryError(f"{OP}: {refused}"))
        if Path(str(export)).exists() and not params.get("overwrite", False):
            raise input_error(GeometryError(f"{OP}: {export} exists; pass overwrite=true to replace it"))

    sources = [_object(ctx, str(n)) for n in names]
    chunks = []
    per_source = {}
    for src in sources:
        tris = object_triangles(src, resolution)
        per_source[src.Name] = int(len(tris))
        if len(tris):
            chunks.append(tris)
    if not chunks:
        raise GeometryError(f"{OP}: {', '.join(names)} carry no faces or facets to wrap.")
    triangles = np.concatenate(chunks)

    try:
        result = wrap_kernel.wrap_envelope(
            triangles, resolution=resolution, gap_close=gap_close, passages=passages,
            memory_budget_mb=budget)
    except WrapRefused as exc:
        if exc.report:
            exc.report["sources"] = per_source
            exc.report["refusal"] = str(exc)  # BUG-737: the panel shows the reason, not "see above"
            ctx.artifacts.append(OperationArtifact(kind="wrap_report", payload=exc.report))
        raise GeometryError(str(exc)) from exc

    report = result.report
    report["sources"] = per_source
    ceiling = (_scalar_mm(params["max_deviation"]) if params.get("max_deviation") is not None
               else default_deviation_ceiling(resolution, gap_close))
    report["max_deviation_ceiling_mm"] = ceiling
    deviation = report["deviation"]["hausdorff_mm"]
    # BUG-733: say whether the ceiling is guaranteed by the rigorous bound or only met by the sample.
    report["deviation"]["ceiling_guaranteed"] = bool(
        report["deviation"].get("upper_bound_mm", float("inf")) <= ceiling + 1e-9)
    problems = []
    if not report["watertight"]:
        problems.append("the envelope is not watertight")
    if not report["manifold"]:
        problems.append("the envelope is not manifold")
    if not report["oriented"]:
        problems.append("the envelope normals are not consistently outward")
    if deviation > ceiling + 1e-9:
        problems.append(f"the sampled deviation {deviation:.4g} mm exceeds the declared ceiling "
                        f"{ceiling:.4g} mm (lower the gap close or the resolution, or raise max_deviation)")
    if problems:
        report["refused"] = problems
        report["refusal"] = "; ".join(problems)
        ctx.artifacts.append(OperationArtifact(kind="wrap_report", payload=report))
        raise GeometryError(f"{OP}: " + "; ".join(problems) + ". Nothing was created.")

    representation = str(params.get("representation") or "auto").lower()
    if representation not in REPRESENTATIONS:
        raise input_error(GeometryError(
            f"{OP}: representation must be one of {', '.join(REPRESENTATIONS)}, got {representation!r}."))
    if representation == "auto":
        representation = "shell" if len(result.faces) <= SHELL_MAX_TRIANGLES else "mesh"
    report["representation"] = representation
    doc = _doc(ctx)
    if representation == "shell":
        obj = doc.addObject("Part::Feature", str(params.get("name") or "Envelope"))
        obj.Shape = _shell_from_mesh(result.vertices, result.faces)
    else:
        obj = doc.addObject("Mesh::Feature", str(params.get("name") or "Envelope"))
        obj.Mesh = _mesh_from_triangles(result.vertices, result.faces)
    _flag(obj, report)
    _recompute(ctx, obj)
    _record(ctx, obj)
    for src in sources:  # the originals are kept (hidden), never consumed
        try:
            src.Visibility = False  # BUG-2237: the App property, so a scheduled (headless worker) run hides it too
        except Exception:  # noqa: BLE001 - cosmetic
            pass
    report["object"] = obj.Name
    if export:
        target = Path(str(export))
        wrap_kernel.write_binary_stl(target, result.vertices, result.faces)
        report["export_path"] = str(target)
    ctx.artifacts.append(OperationArtifact(kind="wrap_report", payload=report))
    ctx.warnings.append(
        f"{OP}: the result is a tessellated envelope ({report['triangles']} triangles at "
        f"{resolution:g} mm resolution, sampled deviation {deviation:.3g} mm), not an analytic B-Rep "
        f"(CR-13). Sealed cavities are filled. Convert it to a solid as a separate step.")
    if report.get("closed_regions_total"):
        biggest = (report.get("closed_regions") or [{}])[0]
        ctx.warnings.append(
            f"{OP}: {report['closed_regions_total']} channel(s) or gap(s) narrower than the closing were "
            f"closed (widest region {biggest.get('width_mm', 0):.3g} mm wide, "
            f"{biggest.get('extent_mm', 0):.3g} mm long). Protect a passage to keep one open.")
    if report.get("sealed_cavities_total"):
        ctx.warnings.append(
            f"{OP}: {report['sealed_cavities_total']} sealed cavity(ies) were filled.")
    if report["degenerate_input_triangles"]:
        ctx.warnings.append(
            f"{OP}: {report['degenerate_input_triangles']} zero-area input facet(s) were ignored.")


HANDLERS = {OP: wrap_envelope}


def register_all(facade: Facade) -> list[str]:
    for operation_id, handler in HANDLERS.items():
        facade.register(operation_id, handler)
    return sorted(HANDLERS)
