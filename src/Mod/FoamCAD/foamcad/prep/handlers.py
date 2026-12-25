# SPDX-License-Identifier: LGPL-2.1-or-later
"""Import, repair, and defeaturing handlers (Master Plan 8, 9, 10, FC5).

Every operation here goes through `policy.Tolerance.check`, which is FC5's exit
criterion 2 -- "repairs do not silently exceed tolerance policy" -- expressed
once so no handler can forget it by writing its own comparison.

3.8 requires that healing, defeaturing and simplification produce a preview, a
transaction, an operation record, before/after measurements, deviation
information, warnings, and a reversible step. The Facade supplies the
transaction and reversibility; `OperationRecord` supplies the rest, and it
travels back on every result as an artifact.

10.3 adds one rule that shapes `defeature_rule` in particular:

    Report failures individually rather than failing the complete batch without
    explanation.

Adapter layer (3.2): this module imports FoamCAD.
"""

from __future__ import annotations

from ..cad.tolerance_health import valid_in_own_frame  # noqa: E402 - BUG-2497: the one validity rule

import math
import re
from pathlib import Path

from ..cad.handlers import (
    GeometryError,
    _doc,
    _foamcad,
    _object,
    _record,
    _recompute,
    _require,
)
from ..cad.inside import contains
from ..cad.occt_threads import iges_guard
from ..cad.partdesign import to_world, world_shape
from ..cad.safe_solid import result_problem, solid_from_shell
from ..cad.shapefix_reuse import fix_small_faces
from ..cad.units import to_deg, to_mm, to_mm2, to_scalar
from ..cad.volume import report_volume
from ..facade.dispatch import Facade, HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.history import HANDLERS as _HISTORY_HANDLERS
from ..facade.params import input_error
from . import diagnose, import_record, protect, review, surface_quality
from .policy import (
    OperationRecord,
    RepairPolicy,
    Tolerance,
    ToleranceViolation,
    TopologyDelta,
    tolerance_from_params,
)


class NothingToChange(GeometryError):
    """A repair's result would be identical to its source; nothing was committed."""


class NothingToDo(GeometryError):
    """The operation found nothing it applies to (no hole, no sliver, ...)."""


class ProtectedRefusal(GeometryError):
    """A repair would modify a protected face or passage; nothing was committed."""


def _delta(before, after) -> TopologyDelta:
    return TopologyDelta(
        faces_before=len(before.Faces),
        faces_after=len(after.Faces),
        edges_before=len(before.Edges),
        edges_after=len(after.Edges),
        solids_before=len(before.Solids),
        solids_after=len(after.Solids),
    )


def _deviation(before, after) -> float:
    """Worst-case geometric deviation between two shapes, in mm.

    Uses vertex-to-shape distance, which is cheap and conservative: it catches
    a wall that moved, which is the deviation that matters.

    **Two things it structurally cannot catch**, both recorded rather than
    pretended away. A face that changed curvature without moving its vertices
    needs a sampled comparison. And filling a void moves material without
    putting any vertex anywhere new -- worse, the vertices that vanish lie
    INSIDE the result, where `distToShape` is 0 by definition, so walking the
    comparison in both directions does not help either (it was tried).

    The second gap is covered by `_volume_change` instead, which is exact.

    BUG-2625: a vertex of `after` at the exact point of a vertex of `before` lies on `before`, so its distance is
    0 without a `distToShape` (one per vertex against the whole body: 0.17 s each, 12 minutes for the 4302
    vertexes of the pavilion, where an orientation fix keeps every vertex where it was).
    """
    worst = 0.0
    kept = {tuple(v.Point) for v in before.Vertexes}
    for vertex in after.Vertexes:
        if tuple(vertex.Point) in kept:
            continue
        try:
            distance = before.distToShape(vertex)[0]
        except Exception:  # noqa: BLE001 - distToShape fails on degenerate input
            continue
        worst = max(worst, distance)
    return round(worst, 9)


def _volume_change(before, after) -> float:
    """How much material the repair added or removed, in mm3.

    `_deviation` is blind to a filled void, and a filled void is exactly what
    the defeaturing operations produce. Volume is the honest measure there: it
    is exact, it is cheap, and it cannot be fooled by a plug that happens to
    displace as much as the bore it was meant to fill -- the failure mode that
    let a broken hole fill pass a volume-only golden for as long as it did.
    """
    # Only meaningful solid-to-solid. Capping an opening turns a shell into a
    # solid, so `before.Volume` is 0 and the difference would be the whole
    # part -- reported as a deviation of its characteristic length, which would
    # refuse the operation for doing exactly what it exists to do. A shape that
    # gained or lost its solidity is a topology change, and `_delta` reports
    # that separately.
    if not before.Solids or not after.Solids:
        return 0.0
    # Compare the MATERIAL, which is |Volume|, not the signed number OCCT
    # reports. A solid whose faces are inward-oriented has a negative volume,
    # so PREP.ORIENT_FIX -- which reverses orientation and moves nothing --
    # flips -4301 to +4301. Differencing the signed values calls that a change
    # of 8602 mm3, twice the part, and the cube root of it refused the
    # operation for "moving geometry by 20.4896 mm" when not one vertex moved.
    #
    # This guard was added to catch a fill that displaces material without
    # moving a vertex. An orientation flip is the mirror case: the sign moves
    # and the material does not. Both are answered by asking how much material
    # is present, which is what 3.8 is about.
    try:
        return round(abs(abs(report_volume(after)) - abs(report_volume(before))), 9)
    except Exception:  # noqa: BLE001 - a shape without volume is not a violation
        return 0.0


def _material_body(shape):
    """The material of `shape` alone: its distinct solids, no loose faces (BUG-451).

    A loose face is no material, and a duplicate solid overlaps itself, which
    makes the booleans below fail or measure the wrong thing.
    """
    import Part  # noqa: PLC0415

    unique = []
    for solid in shape.Solids:
        c = solid.CenterOfMass
        if not any(abs(solid.Volume - u.Volume) <= 1e-9 * max(abs(u.Volume), 1.0)
                   and c.distanceToPoint(u.CenterOfMass) <= 1e-7 for u in unique):
            unique.append(solid)
    if not unique:
        return shape
    return unique[0] if len(unique) == 1 else Part.makeCompound(unique)


def _material_deviation(before, after) -> float | None:
    """How far the changed material reaches from the original surface, in mm.

    Samples the boundary of the symmetric difference (material added plus
    material removed) and measures each sample against `before`'s FACES --
    not its solid, inside which every distance is 0. A plug filling a bore of
    radius r reads ~r; a fillet of radius r replaced by its sharp corner reads
    ~0.414 r. That is the "how far did the wall move" figure a budget in mm is
    about, where the cube root of the volume change reads 11.6 mm for a
    10 x 20 mm bore. None when the booleans fail; the caller then falls back
    to the volume estimate, which is conservative.
    """
    import Part  # noqa: PLC0415

    try:
        before, after = _material_body(before), _material_body(after)
        changed = list(after.cut(before).Faces) + list(before.cut(after).Faces)
    except Exception:  # noqa: BLE001 - no difference, no measurement
        return None
    if not changed:
        # D-B049-3: a wall tilted by a fraction of a millimetre (two near-coplanar faces merged onto one plane)
        # leaves slivers the booleans do not return; when the volume moved, measure the new surface against the
        # old one and the old against the new instead of reporting 0.
        try:
            moved = abs(abs(after.Volume) - abs(before.Volume)) > 1e-9 * max(1.0, abs(before.Volume)) + 1e-7
        except Exception:  # noqa: BLE001
            moved = False
        if not moved:
            return 0.0
        return round(max(_worst_distance(after.Faces, Part.makeCompound(list(before.Faces))),
                         _worst_distance(before.Faces, Part.makeCompound(list(after.Faces)))), 9)
    return round(_worst_distance(changed, Part.makeCompound(list(before.Faces))), 9)


def _worst_distance(faces, reference) -> float:
    """The largest distance from sample points of *faces* (vertices, tessellation, a UV grid) to *reference*."""
    import Part  # noqa: PLC0415

    samples = []
    for face in faces:
        points = [v.Point for v in face.Vertexes]
        try:
            deflection = max(face.BoundBox.DiagonalLength * 0.1, 1e-3)
            mesh = list(face.tessellate(deflection)[0])
            points += mesh[:: max(1, len(mesh) // 64)]
        except Exception:  # noqa: BLE001 - vertices alone still bound it
            pass
        # A planar cap tessellates to its boundary only, which lies on the old
        # surface; its interior is where the wall moved. Sample a UV grid.
        try:
            u0, u1, v0, v1 = face.ParameterRange
            for i in range(1, 8):
                for j in range(1, 8):
                    u, v = u0 + (u1 - u0) * i / 8.0, v0 + (v1 - v0) * j / 8.0
                    if face.isPartOfDomain(u, v):
                        points.append(face.valueAt(u, v))
        except Exception:  # noqa: BLE001 - boundary samples still bound it
            pass
        samples += points
    return review.farthest(samples, reference, review.points_on(reference, Part.makeCompound(list(faces)).BoundBox))


def _surface_deviation(before, after) -> float:
    """How far the faces a merge replaced lie from the faces that replace them, in mm (D-B049-3).

    A merge within an angle and a distance snaps nearby faces onto one surface. The result carries face
    tolerances as wide as that distance, so the booleans of `_material_deviation` see the thin wedge as
    coincident and measure nothing, and no vertex need move. Sample each face that is in only one of the
    two shapes (vertices, its tessellation and a UV grid) against the other shape's faces; the worst
    distance either way is how far the wall moved.
    """
    import Part  # noqa: PLC0415

    def only_in(a, b):
        return [f for f in a.Faces if not any(f.isSame(g) for g in b.Faces)]

    worst = 0.0
    for faces, other in ((only_in(before, after), after), (only_in(after, before), before)):
        if not faces:
            continue
        worst = max(worst, _worst_distance(faces, Part.makeCompound(list(other.Faces))))
    return round(worst, 9)


#: The link that says "this result replaces that body".
SUPERSEDES_PROPERTY = "FoamCADSupersedes"


def _supersede(result, base) -> None:
    """Record that `result` replaces `base`, so the document stops counting both.

    A repair writes a NEW `Part::Feature` and assigns a shape copy to it. That
    copy carries no link, so as far as FoamCAD is concerned the superseded body
    is still an independent top-level object -- and `top_level_objects` decides
    exactly that question from `InList`, FoamCAD's own "does anything depend on
    me".

    The consequence was silent and serious. After PREP.DEFEATURE.HOLE and
    .FILLET, a named region still resolved to the PRE-repair body's face and
    round-tripped through save/reload that way: the reconciler saw the stale
    face as an exact-signature candidate, matched it, and nobody was told. A
    name that points at superseded geometry is worse than a name that broke,
    because it keeps answering. Two separate end-to-end journeys found it
    independently -- 18.1's defeaturing step and 18.3's, which also had the
    pre-repair body block publication as unassigned boundary.

    `base.Visibility = False` did not help and could not: visibility is a GUI
    property, and this has to hold in a Worker with no GUI at all (19.5).

    So the dependency is stated the way `Part::Cut` states it, with a link
    property. Any link populates the target's `InList`, which is an App-level
    fact. Deliberately NOT reusing Base/Tool or a Part::Refine: those carry
    recompute semantics that would re-derive the shape, and a repair's result is
    a measured, tolerance-checked artifact that must not be silently rebuilt.
    """
    try:
        if not hasattr(result, SUPERSEDES_PROPERTY):
            result.addProperty(
                "App::PropertyLink", SUPERSEDES_PROPERTY, "FoamCAD",
                "the body this repaired result replaces",
            )
        setattr(result, SUPERSEDES_PROPERTY, base)
    except Exception as exc:  # noqa: BLE001
        # Reported, never fatal: the repair itself succeeded and is governed.
        # A missing link costs correct provenance, not the geometry.
        ctx_warn = getattr(result, "Document", None)
        if ctx_warn is not None:
            import FoamApp as _FC  # noqa: PLC0415

            _FC.Console.PrintWarning(
                "[FoamCAD] could not link %s to the body it supersedes: %s\n"
                % (getattr(result, "Name", "?"), exc)
            )


def _unchanged(before, after) -> bool:
    """True when a repair's result is the source shape over again (TD-L5-008).

    Same shape type, same topology counts, same validity, and the same signed
    volume, area and bounding box within the kernel's resolution. Signed volume
    on purpose: an orientation flip moves no point but is a real repair.
    """
    def counts(shape):
        return (shape.ShapeType, len(shape.Solids), len(shape.Shells), len(shape.Faces),
                len(shape.Edges), len(shape.Vertexes), shape.isValid())

    def close(a, b, scale):
        return abs(a - b) <= 1e-9 * max(1.0, abs(scale)) + 1e-7

    try:
        if counts(before) != counts(after):
            return False
        if not close(before.Volume, after.Volume, before.Volume):
            return False
        if not close(before.Area, after.Area, before.Area):
            return False
        a, b = before.BoundBox, after.BoundBox
        size = a.DiagonalLength
        return all(close(x, y, size) for x, y in zip(
            (a.XMin, a.YMin, a.ZMin, a.XMax, a.YMax, a.ZMax),
            (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax),
        ))
    except Exception:  # noqa: BLE001 - a shape we cannot measure is not "unchanged"
        return False


def _emit(ctx: HandlerContext, record: OperationRecord) -> None:
    """Attach the 9.3 record to the result and surface its warnings."""
    ctx.artifacts.append(OperationArtifact(kind="operation_record", payload=record.to_dict()))
    for warning in record.warnings:
        ctx.warnings.append(warning)


def _measured_deviation(before, new_shape, deviation: float | None = None) -> float:
    """The deviation `_governed` reports and checks against the budget, in mm."""
    volume_moved = _volume_change(before, new_shape)

    # The reported deviation is the WORSE of two measures, because each is
    # blind where the other sees.
    #
    # `_deviation` measures how far a surface moved. It cannot see a filled
    # void: the plug adds no vertex outside the original solid, and the
    # vertices it removes end up interior, where distToShape is 0. So a hole
    # fill measured 0.0 mm -- and 3.8 requires the deviation to be REPORTED,
    # not to read as "nothing happened" for an operation that moved material
    # across an entire bore.
    #
    # `_volume_change` is exact but cubic, so its characteristic length is used
    # to keep the figure in millimetres and comparable with the budget.
    if deviation is None:
        deviation = round(volume_moved ** (1.0 / 3.0), 9) if volume_moved > 0.0 else 0.0
    return max(_deviation(before, new_shape), deviation)


def _governed(
    ctx: HandlerContext,
    base,
    new_shape,
    tolerance: Tolerance,
    operation: str,
    *,
    name: str,
    deleted: list[str] | None = None,
    deviation: float | None = None,
    make=None,
    findings: list | None = None,
    notes: list | None = None,
    exact: bool = False,
) -> OperationRecord:
    """Apply a repaired shape under the tolerance policy (9.3, 3.8).

    `exact`: the caller measured `deviation` exactly and knows the shape changed (PREP.FIX_INEXACT_EDGES
    changes tolerances and vertex positions only, which neither the vertex/volume estimate nor the unchanged
    test can see; on a 2000-face body the vertex sweep alone takes minutes).

    `deviation`, when the caller measured one (`_material_deviation`), replaces
    the cube-root-of-volume estimate below, which badly overstates a plug or a
    fillet wedge. The vertex measure still applies on top of it.

    The tolerance is checked BEFORE the document is touched. A repair that
    exceeds its budget must leave the geometry unchanged, not change it and
    then complain -- FC5's exit criterion is about silence, and a warning
    beside an altered model is still a model the user did not consent to.

    `make(doc, name)`, when given, creates the result object (a parametric
    feature); the default is a plain `Part::Feature`.
    """
    before = base.Shape
    # A fitted patch may bulge a little out of the box of an open body; a tenth of its size is far more than that.
    reach = None if tolerance.ceiling_mm is None else tolerance.ceiling_mm + 0.1 * before.BoundBox.DiagonalLength
    problem = result_problem(before, new_shape, reach_mm=reach)
    if problem:
        raise GeometryError(f"{operation}: the result for {base.Label} would be {problem}, so nothing was changed.")
    deviation = deviation if exact else _measured_deviation(before, new_shape, deviation)

    # `deleted` is an input, not an afterthought: _emit serialises the record,
    # so anything set on it afterwards is invisible to whoever reads the
    # artifact. An earlier version set record.deleted after the return and
    # emitted evidence claiming nothing was removed while three faces had been.
    record = OperationRecord(
        operation=operation,
        input_revision=str(ctx.revision.rev_id),
        entities=[base.Name],
        tolerance=tolerance,
        max_deviation_mm=deviation,
        topology=_delta(before, new_shape),
        deleted=list(deleted or []),
        volume_before_mm3=round(report_volume(before), 9) if before.Solids else None,
        volume_after_mm3=round(report_volume(new_shape), 9) if new_shape.Solids else None,
    )
    record.changed_entity_count = abs(record.topology.faces_changed)

    # A repair that changed nothing must not replace the source with a copy of
    # itself: that hides the original, drops its parametric type and costs an
    # undo step for nothing (TD-L5-008). Refused like any other refusal, so
    # the transaction is rolled back and the document is untouched.
    if not exact and _unchanged(before, new_shape):
        record.validation = "unchanged"
        _emit(ctx, record)
        raise NothingToChange(
            f"{operation}: nothing to change -- the result would be identical to "
            f"{base.Label} (same topology, volume, area and bounding box), so "
            f"nothing was committed." + _spline_note(operation, before)
        )

    # III.4(3): the review travels with every verdict, refusals included, so a
    # person who is told "no" is also told by how much and what is left.
    # The places in it are world points: `before` and `new_shape` are in the frame of the Part or Body holding `base`.
    held = not base.Shape.isNull() and not world_shape(base).isPartner(base.Shape)
    summary = review.build(
        operation=operation, target=base.Name, before=to_world(base, before) if held else before,
        after=to_world(base, new_shape) if held else new_shape,
        deviation_mm=deviation, budget_mm=tolerance.ceiling_mm,
        topology_changed=record.topology.changed, findings=findings, notes=notes,
    )
    entries = protect.read(base)
    summary["protected"] = {"entries": len(entries), "violations": []}

    def finish(verdict: str, result=None) -> None:
        summary["verdict"] = verdict
        summary["result"] = result
        summary["committed"] = result is not None and not ctx.dry_run
        ctx.artifacts.append(OperationArtifact(kind="prep_review", payload=summary))

    # CF-2/CR-11: a repair may not modify a protected face or passage. Checked
    # on the RESULT, by geometry, so it holds for every operation however it
    # renumbers faces, and before the document is touched.
    broken = protect.violations(entries, new_shape) if entries else []
    if broken:
        summary["protected"]["violations"] = [protect.describe(e) for e in broken]
        record.validation = "rejected_protected"
        _emit(ctx, record)
        finish("rejected_protected")
        raise ProtectedRefusal(
            f"{operation}: refused -- it would modify protected geometry of "
            f"{base.Label}: " + "; ".join(protect.describe(e) for e in broken)
            + ". Nothing was changed. Take the face out of the protected set "
            "(PREP.PROTECT action=remove) or exclude it from this edit."
        )

    try:
        tolerance.check(deviation, what=operation)
    except ToleranceViolation as exc:
        record.validation = "rejected_tolerance"
        _emit(ctx, record)
        finish("rejected_tolerance")
        raise GeometryError(str(exc)) from exc

    if record.topology.changed:
        record.warnings.append(
            f"{operation} changed the topology: {record.topology.describe()}. "  # D-B050-3: what changed
            f"Any named region on the affected faces needs review."  # BUG-4182: no spec clause
        )

    if deviation > 0:
        record.warnings.append(
            f"{operation} moved geometry by up to {deviation:.6g} mm "
            f"(budget {tolerance.ceiling_mm} mm)"
        )

    doc = _doc(ctx)
    label = ctx.command.params.get("name", name)
    obj = make(doc, label) if make else doc.addObject("Part::Feature", label)
    obj.Shape = new_shape
    # The result belongs where the source was: a body repaired inside an
    # App::Part (e.g. an imported STEP assembly) stays in that container,
    # in the container's coordinates (TD-L5-002).
    parent = base.getParentGeoFeatureGroup() or base.getParentGroup()
    if parent is not None and parent.isDerivedFrom("PartDesign::Body"):
        # A Body holds only PartDesign features; its own container is next.
        parent = parent.getParentGeoFeatureGroup() or parent.getParentGroup()
    if parent is not None:
        parent.addObject(obj)
    _supersede(obj, base)
    protect.carry(base, obj, entries)
    if make:
        # The shape just measured is the result; recomputing now would only
        # derive it a second time.
        obj.purgeTouched()
    _recompute(ctx, obj)
    base.Visibility = False

    _record(ctx, obj)
    ctx.modified.append(EntityRef("object", base.Name))
    record.created = [obj.Name]
    from ..direct import stack  # noqa: PLC0415
    record.validation = "valid" if stack.known_valid(new_shape) or new_shape.isValid() else "invalid"  # BUG-3222

    # 9.3: if a repair affects named geometry, semantic remapping must run
    # before it can be committed as publishable. Nothing is named at FC5, so
    # this records the impact rather than resolving it.
    for region in ctx.regions.regions.values():
        record.semantic_impacts.append(str(region.sem_id))

    _emit(ctx, record)
    finish("within_budget", obj.Name)
    return record


# ------------------------------------------------------------------ import


_IMPORT_FORMATS = {
    "DOC.IMPORT.STEP": (".step", ".stp"),
    "DOC.IMPORT.IGES": (".iges", ".igs"),
    "DOC.IMPORT.BREP": (".brep", ".brp"),
    "DOC.IMPORT.STL": (".stl",),
    "DOC.IMPORT.OBJ": (".obj",),
    "DOC.IMPORT.GLTF": (".glb", ".gltf"),
    "DOC.IMPORT.MESH": (".ply", ".3mf"),  # BUG-3752: the mesh formats FoamCAD exports, read back
}

#: The formats `Part.insert` cannot read, because they carry a triangle mesh
#: rather than a B-rep. All are tessellated and none yields an exact solid.
_MESH_FORMATS = {"DOC.IMPORT.STL", "DOC.IMPORT.OBJ", "DOC.IMPORT.GLTF", "DOC.IMPORT.MESH"}

#: What a mesh format cannot carry, said on every import (8.1). `_import` adds
#: these before it writes the import record, so a reopened document shows them.
_FORMAT_WARNINGS = {
    "DOC.IMPORT.STL": (
        "STL is tessellated, not exact: the import is a triangle mesh with no "
        "analytic surfaces, so an STL cannot be the basis of a published package.",
    ),
    "DOC.IMPORT.OBJ": (
        "OBJ is tessellated, not exact: the import is a triangle mesh with no "
        "analytic surfaces, so it is a shell and not a solid, and an OBJ cannot "
        "be the basis of a published package.",
        "OBJ material, group and object records (usemtl / g / o) and any "
        "companion .mtl are not read: they carry no geometry, and an imported "
        "string is not a semantic region.",
    ),
    "DOC.IMPORT.GLTF": (
        "glTF is tessellated, not exact: the import is a triangle mesh with no "
        "analytic surfaces, so a glTF cannot be the basis of a published package.",
    ),
    "DOC.IMPORT.MESH": (
        "PLY and 3MF are tessellated, not exact: the import is a triangle mesh "
        "with no analytic surfaces, so a PLY or 3MF cannot be the basis of a published package.",
        "Colours, materials and 3MF build items beyond the triangles are not read.",
    ),
}


def _obj_polygon_faces(path: Path) -> dict:
    """Count the OBJ `f` records, and how many arrive with more than 3 corners.

    Wavefront OBJ permits a face of any arity, and the mesh reader triangulates
    an n-gon into n-2 triangles on the way in. The volume is unchanged, but the
    topology is not the topology on disk -- so 3.8 requires it be reported
    rather than absorbed. A user who exported quads and is told nothing has no
    way to know why the face count they get back is double what they wrote.

    Counted from the file's own text, not from the loaded mesh, so the report
    describes the source rather than the reader's opinion of it. Malformed `f`
    records are counted as faces but not as polygons: this is a disclosure, not
    a validator, and the reader below is the authority on whether the file
    loads at all.
    """
    faces = polygons = extra_triangles = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("f "):
            continue
        faces += 1
        corners = len(line.split()) - 1
        if corners > 3:
            polygons += 1
            extra_triangles += corners - 3
    return {
        "obj_faces": faces,
        "polygon_faces": polygons,
        "triangles_added_by_triangulation": extra_triangles,
    }


def _insert_mesh(doc, path: Path, operation_id: str) -> dict:
    """Load a triangle mesh (STL or OBJ) and sew it into a Part shell.

    Neither format carries exact geometry (8.1): they carry tessellation.
    `Part.Shape.makeShapeFromMesh` builds a shell from the triangle topology;
    the sewing tolerance closes coincident triangle edges so a closed mesh
    (e.g. an exported box) yields a watertight shell with a measurable volume.
    The result is intentionally a shell, not an exact solid -- 3.7 keeps exact
    geometry as the authoring authority.

    Returns what the translation did to the file's topology, for the import
    report (3.8).
    """
    if operation_id == "DOC.IMPORT.GLTF":
        return _insert_gltf(doc, path, operation_id)
    import Mesh  # noqa: PLC0415
    import Part  # noqa: PLC0415

    mesh = Mesh.Mesh(str(path))
    # Points and facets both, because a vertex cloud is not geometry: without
    # the facet test a points-only file would sail through and land in the
    # document as an empty shape that measures zero and explains nothing.
    if not mesh.Topology[0] or not mesh.Topology[1]:
        raise GeometryError(f"{operation_id}: {path.name} contains no triangles")
    shape = Part.Shape()
    # Sewing tolerance in mm: large enough to merge shared triangle edges,
    # small enough not to collapse real detail.
    shape.makeShapeFromMesh(mesh.Topology, 0.1)
    obj = doc.addObject("Part::Feature", path.stem or "ImportedMesh")
    obj.Shape = shape

    notes = {"triangles": len(mesh.Topology[1]), "vertices": len(mesh.Topology[0])}
    if operation_id == "DOC.IMPORT.OBJ":
        notes.update(_obj_polygon_faces(path))
    return notes


def _gltf_body_names(gltf: dict, stem: str) -> list:
    """The name of each body of a glTF file in the order the reader makes them (children first, then the node's own
    mesh): the node's, or the mesh's when the node has none (F-9-21)."""
    nodes, meshes, names = gltf.get("nodes") or [], gltf.get("meshes") or [], []

    def walk(index):
        node = nodes[index]
        for child in node.get("children") or []:
            walk(child)
        if "mesh" in node and any(p.get("mode", 4) == 4 for p in meshes[node["mesh"]]["primitives"]):
            names.append(next((n for n in (node.get("name"), meshes[node["mesh"]].get("name")) if n and n.strip()), stem))

    for root in gltf["scenes"][gltf.get("scene", 0)].get("nodes") or []:
        walk(root)
    return names


def _marked_gltf(path: Path, folder: str) -> tuple:
    """(file to read, {mark: mesh name}, names of the bodies, notice) of a glTF file (F-9-11, F-9-21).

    The reader makes a body of each primitive of a mesh, and leaves out those without a material beside others with
    one. For a file with such a mesh the file to read is a copy in *folder* in which its primitives all have a
    material and accessors of their own (the reader makes one body of data that two meshes share), and its name is a
    mark, so that the pieces can be told from bodies grouped in the file; else the file itself. A .bin beside the file
    is put into the copy; the reader does not find one whose name is written with %20 or the like, so such a file is
    read through a copy too.
    """
    import base64  # noqa: PLC0415
    import shutil  # noqa: PLC0415

    from ..publish.handlers import _edit_gltf  # noqa: PLC0415

    copy, marks = Path(folder) / f"marked{path.suffix.lower()}", {}

    def unquote(uri):
        return re.sub(rb"%([0-9A-Fa-f]{2})", lambda m: bytes.fromhex(m[1].decode()), uri.encode()).decode()

    def in_pieces(gltf):
        return [(n, mesh) for n, mesh in enumerate(gltf.get("meshes") or []) if len(mesh["primitives"]) > 1]

    try:
        gltf = _edit_gltf(str(path))
        names = _gltf_body_names(gltf, path.stem)
        beside = {n: b["uri"] for n, b in enumerate(gltf.get("buffers") or [])
                  if not b.get("uri", "data:").startswith("data:")}
        if not in_pieces(gltf) and not any("%" in uri for uri in beside.values()):
            return path, {}, names, ""
        data = {n: (path.parent / unquote(uri)).read_bytes() for n, uri in beside.items()}
    except Exception:  # noqa: BLE001 - not glTF, or a part of it is missing: the reader says so
        return path, {}, [], ""

    def mark(gltf):
        plain = {"pbrMetallicRoughness": {"baseColorFactor": [0.6038, 0.6038, 0.6038, 1.0]}}  # 0.8 grey, linear

        def own(accessor):
            gltf["accessors"].append(dict(gltf["accessors"][accessor]))
            return len(gltf["accessors"]) - 1

        for n, mesh in in_pieces(gltf):
            marks[f"mesh{n}_"] = mesh.get("name") or path.stem
            mesh["name"] = f"mesh{n}_"
            for primitive in mesh["primitives"]:
                primitive["attributes"] = {kind: own(a) for kind, a in primitive["attributes"].items()}
                if "indices" in primitive:
                    primitive["indices"] = own(primitive["indices"])
            if not any("material" in p for p in mesh["primitives"]):
                continue
            for primitive in mesh["primitives"]:
                if "material" not in primitive:
                    if plain not in gltf["materials"]:
                        gltf["materials"].append(plain)
                    primitive["material"] = gltf["materials"].index(plain)
        for n, content in data.items():
            gltf["buffers"][n]["uri"] = ("data:application/octet-stream;base64,"
                                         + base64.b64encode(content).decode("ascii"))

    try:
        shutil.copyfile(path, copy)
        _edit_gltf(str(copy), mark)
    except OSError:
        return path, {}, names, ("There was no room for a temporary copy of the file: bodies can come in pieces, with "
                                 "the names of their meshes")
    return copy, marks, names, ""


def _insert_gltf(doc, path: Path, operation_id: str) -> dict:
    """Load a glTF (.glb/.gltf) file as one sewn triangle shell per mesh node.

    FoamCAD's glTF reader (Import, RWGltf_CafReader) builds planar faces from
    the file's triangles. It reads into a hidden scratch document -- it would
    otherwise add its App::Part tree and origin -- and each shaped leaf is
    copied here as a flat body at its global placement, named after its node,
    like an STL body. The pieces of one mesh are joined, with their colours on
    the faces. Tessellated, not exact (8.1).
    """
    import tempfile  # noqa: PLC0415

    import FoamApp  # noqa: PLC0415
    import Import  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from ..cad.appearance_style import show_file_colours  # noqa: PLC0415

    def in_origin(shape):
        shape = Part.Shape(shape)  # the same geometry, no copy of it
        shape.Placement = FoamApp.Placement()
        return shape

    scratch = FoamApp.newDocument("FoamCADGltfImport", hidden=True, temp=True)
    notes = {"bodies": 0, "faces": 0}
    try:
        with tempfile.TemporaryDirectory(prefix="foamcad-gltf-") as folder:
            source, marks, names, notice = _marked_gltf(path, folder)
            # said in full: the import preferences would join all meshes into one body (merge is on in the window)
            read = Import.insert(str(source), scratch.Name, merge=False, useLinkGroup=False, mode=0)
        scratch.recompute()
        colour_of = {leaf.Name: colours[0] for leaf, colours in read or () if colours}
        found: dict = {}  # the reader's body, or its group of a mesh in pieces: [the name it gave, the leaves]
        counts: dict = {}  # the faces of a shape: counted once for all nodes that share a mesh
        for leaf in scratch.Objects:
            shape = getattr(leaf, "Shape", None)
            if not leaf.isDerivedFrom("Part::Feature") or shape is None or shape.isNull():
                continue
            shape = in_origin(shape)
            if shape.hashCode() not in counts:
                counts[shape.hashCode()] = len(shape.Faces)
            if not counts[shape.hashCode()]:
                continue
            group = leaf.getParentGeoFeatureGroup()
            mark = re.match(r"mesh\d+_", leaf.Label) if marks and group is not None else None
            if mark and mark.group() in marks and group.Label.startswith(mark.group()):
                key, name = group.Name, marks[mark.group()]
            else:
                key, name = leaf.Name, leaf.Label or path.stem
            found.setdefault(key, [name]).append(leaf)
        if len(names) != len(found):
            notice = notice or "The bodies have the names of their meshes: they do not match the nodes of the file"
            names = [name for name, *_leaves in found.values()]
        if notice and any(names):
            notes["notice"] = notice
        # D-B026-4: named after its node, as Import STEP names a body after its product
        joined: dict = {}  # the pieces of a mesh: (their one shape, its colours, its faces)
        for name, (_name, *leaves) in zip(names, found.values()):
            pieces = [in_origin(leaf.Shape) for leaf in leaves]
            colours = [colour_of.get(leaf.Name) for leaf in leaves]
            key = tuple((piece.hashCode(), str(colour)) for piece, colour in zip(pieces, colours))
            if key not in joined:
                shape, faces = pieces[0], counts[pieces[0].hashCode()]
                if len(pieces) > 1:
                    shape = Part.makeCompound(pieces)
                    shape.sewShape()
                    shape = shape.Shells[0] if len(shape.Shells) == 1 else shape
                    colour_at = {_face_key(f): colour for piece, colour in zip(pieces, colours) for f in piece.Faces}
                    colours = [colour_at.get(_face_key(f)) for f in shape.Faces]
                    faces = len(colours)
                joined[key] = shape, colours, faces
            # nodes that share a mesh share its shape, each in its own place: a copy each took minutes and gigabytes
            shape, colours, faces = joined[key]
            shape = Part.Shape(shape)
            shape.Placement = leaves[0].getGlobalPlacement()
            obj = doc.addObject("Part::Feature", name or "ImportedMesh")
            obj.Shape = shape
            obj.Label = name
            if all(colours):
                set_file_colours(obj, colours)
                show_file_colours(obj)
            notes["bodies"] += 1
            notes["faces"] += faces
    finally:
        FoamApp.closeDocument(scratch.Name)
    if not notes["bodies"]:
        raise GeometryError(f"{operation_id}: {path.name} contains no triangles")
    return notes


def _face_key(face) -> tuple:
    """A face's identity across a re-sew: centroid and area."""
    c = face.CenterOfMass
    return (round(c.x, 3), round(c.y, 3), round(c.z, 3), round(face.Area, 2))


def _edge_key(edge) -> tuple:
    """An edge's identity across two reads of one file: centroid and length."""
    c = edge.CenterOfMass
    return (round(c.x, 3), round(c.y, 3), round(c.z, 3), round(edge.Length, 3))


#: Sewing tolerances (mm) tried in turn on an IGES face soup; None is OCCT's own default (1e-6). A tilted pattern
#: instance whose trimmed faces met only to about 1e-4 mm stayed an open compound with no volume (BUG-3747).
IGES_SEW_TOLERANCES = (None, 1e-4, 1e-3, 1e-2)


def _closed_shells(shape):
    """The shells of *shape* sewn at the first tolerance of `IGES_SEW_TOLERANCES` that closes every one, or None."""
    for tolerance in IGES_SEW_TOLERANCES:
        sewn = shape.copy()
        if tolerance is None:
            sewn.sewShape()
        else:
            sewn.sewShape(tolerance)
        shells = list(sewn.Shells)
        if shells and all(shell.isClosed() for shell in shells):
            return shells
    return None


def _solidify_iges(doc, objects) -> dict:
    """Sew IGES face soups into one solid body per closed shell.

    IGES commonly carries trimmed faces rather than solids, and `Part.insert`
    hands them back as one compound of loose faces: two boxes arrive as one
    open "body" with no volume. Sewing is how every IGES reader forms solids.
    It is applied only when *every* sewn shell closes; an object that would
    stay partly open is left exactly as read, for the healing proposal.
    """
    import Part  # noqa: PLC0415

    formed = left_open = 0
    for obj in objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or shape.Solids or not shape.Faces:
            continue
        shells = _closed_shells(shape)
        if shells is None:
            left_open += 1
            continue
        solids = []
        for shell in shells:
            solid = solid_from_shell(shell)
            if solid.Volume < 0:
                solid.reverse()
            solids.append(solid)
        if not all(_valid_solid(solid) for solid in solids):
            left_open += 1
            continue
        # Sewing keeps each face's geometry but not its order: carry the file
        # colours across by face centroid and area (ISSUE-22).
        colours = list(getattr(obj, "FileColours", ()) or ())
        by_face = {}
        if len(colours) == len(shape.Faces) > 1:
            by_face = {_face_key(f): c for f, c in zip(shape.Faces, colours)}
        edge_colours = list(getattr(obj, "FileEdgeColours", ()) or ())
        by_edge = {_edge_key(e): c for e, c in zip(shape.Edges, edge_colours)}
        parent = obj.getParentGeoFeatureGroup()
        obj.Shape = solids[0]
        pieces = [obj]
        for solid in solids[1:]:
            piece = doc.addObject("Part::Feature", obj.Name)
            piece.Shape = solid
            if parent is not None:
                parent.addObject(piece)
            pieces.append(piece)
        for piece in pieces:
            if by_face:
                found = [by_face.get(_face_key(f)) for f in piece.Shape.Faces]
                known = [c for c in found if c is not None] or colours
                set_file_colours(piece, [c if c is not None else known[0] for c in found])
            elif colours:
                set_file_colours(piece, colours[:1])
            if by_edge:
                found = [by_edge.get(_edge_key(e)) for e in piece.Shape.Edges]
                set_file_edge_colours(piece, [c if c is not None else _plain_edge_colour() for c in found])
        formed += len(solids)
    return {"solids_formed": formed, "objects_left_open": left_open} if formed or left_open else {}


#: OCCT's Precision::Confusion (mm), the tolerance a sewn IGES solid's sub-shapes are raised to when it reads invalid.
IGES_CONFUSION = 1e-6


def _valid_solid(solid) -> bool:
    """Whether *solid* is valid, after raising its sub-shape tolerances to `IGES_CONFUSION` when it is not.

    BUG-3747: a tilted pattern instance read from IGES sewed closed at the default tolerance, but its revolved face
    carried edge tolerances (4.4e-7 mm) above its face tolerance (1e-7 mm); BRepCheck called the face
    "Unorientable" and the body was left an open compound with no volume. `fixTolerance` changes no geometry.
    """
    if solid.isValid():
        return True
    solid.fixTolerance(IGES_CONFUSION)
    return solid.isValid()


def _apply_import_options(doc, objects, *, scale: float = 1.0, merge: bool = False, name: str = "") -> dict:
    """Apply the requested import scale and merge (TI-D-005); report what was done.

    The scale is a units correction about the origin (a file written in metres
    or inches that was read as millimetres). Merge replaces the imported
    objects with one Part::Feature holding a compound of their shapes.
    """
    import Part  # noqa: PLC0415

    if scale <= 0:
        raise GeometryError(f"import scale must be positive, got {scale:g}")
    shaped = [o for o in objects if getattr(o, "Shape", None) is not None and not o.Shape.isNull()]
    done: dict = {}
    if scale != 1.0:
        for obj in shaped:
            scaled = obj.Shape.copy()
            scaled.scale(scale)
            obj.Shape = scaled
        done["scale"] = scale
    if merge and len(shaped) > 1:
        compound = Part.makeCompound([o.Shape for o in shaped])
        for obj in shaped:
            doc.removeObject(obj.Name)
        doc.addObject("Part::Feature", name or "Imported").Shape = compound
        done["merged"] = len(shaped)
    if done:
        doc.recompute()
    return done


#: Names an exporter writes when the product had none (ISSUE-22): OCCT's
#: translator banner, or a bare shape type. They are replaced by the file name.
_PLACEHOLDER_NAME = re.compile(
    r"^(|open cascade (step|iges) (translator|processor).*|compound|compsolid|solid|shell|face)$",
    re.IGNORECASE,
)


def _product_name(label: str, stem: str) -> str:
    """The product name, or the file name for an exporter placeholder."""
    label = str(label or "").strip()
    return stem if _PLACEHOLDER_NAME.match(label) else label


def set_file_colours(obj, colours) -> None:
    """Keep the file's face colours on the object itself (ISSUE-22).

    Colour is view state in FoamCAD, so a headless import had nowhere to put
    it. `FileColours` is document data: it is saved with the model, read by
    DOC.EXPORT.* and applied by the GUI (one colour per face, or one colour for
    the whole body).
    """
    if not colours:
        return
    if "FileColours" not in obj.PropertiesList:
        obj.addProperty("App::PropertyColorList", "FileColours", "Import",
                        "Face colours read from the imported file")
    obj.FileColours = [tuple(c) for c in colours]


def set_file_face_names(obj, names) -> None:
    """Keep the file's per-face names on the object, like `set_file_colours`.

    STEP files FoamCAD writes name each region's faces. The names are the
    file's strings, kept as document data and reported; they do not become
    semantic regions (12.x names those from FoamCAD's own table).
    """
    if not any(names):
        return
    if "FileFaceNames" not in obj.PropertiesList:
        obj.addProperty("App::PropertyStringList", "FileFaceNames", "Import",
                        "Face names read from the imported file ('' = none)")
    obj.FileFaceNames = list(names)


def set_file_edge_colours(obj, colours) -> None:
    """Keep the file's per-edge colours on the object, like `set_file_colours`.

    One colour per edge of the shape, in `Shape.Edges` order; an edge the file
    leaves uncoloured has the default line colour. Applied by the GUI.
    """
    if not colours:
        return
    if "FileEdgeColours" not in obj.PropertiesList:
        obj.addProperty("App::PropertyColorList", "FileEdgeColours", "Import",
                        "Edge colours read from the imported file")
    obj.FileEdgeColours = [tuple(c) for c in colours]


def _plain_edge_colour() -> tuple:
    """The default line colour, which an edge the file does not colour keeps."""
    import FoamApp  # noqa: PLC0415

    packed = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetUnsigned(
        "DefaultShapeLineColor", 421075455)
    return tuple(((packed >> shift) & 0xFF) / 255.0 for shift in (24, 16, 8)) + (1.0,)


#: A STEP file with a named face, or with any curve style (an edge colour).
_STEP_FACE_NAME = re.compile(r"ADVANCED_FACE\s*\(\s*'[^']")
_STEP_CURVE_STYLE = re.compile(r"CURVE_STYLE\s*\(")


def _flat_step_face_data(doc, path: Path, bodies, file_shape=None) -> None:
    """Face names and edge colours for a flat STEP import (ISSUE-22).

    The flat `Part.insert` read keeps neither. When the file has either, it is
    read again through `Import.insert` into a hidden scratch document, and
    each face's name and each edge's colour is matched onto *bodies* by
    position (centroid and area or length), as the GUI matches face colours.
    *file_shape* is the one body's shape as the file has it, when the body is scaled or was moved since.
    """
    try:
        text = path.read_text(encoding="latin-1")
    except OSError:
        return
    if not (_STEP_FACE_NAME.search(text) or _STEP_CURVE_STYLE.search(text)):
        return
    import FoamApp  # noqa: PLC0415
    import Import  # noqa: PLC0415

    names: dict = {}
    edge_colours: dict = {}
    scratch = FoamApp.newDocument("FoamCADImportNames", hidden=True, temp=True)
    try:
        for item in Import.insert(str(path), scratch.Name, merge=False, useLinkGroup=False,
                                  mode=0, faceNames=True) or []:
            shape = item[0].Shape.copy()
            shape.Placement = item[0].getGlobalPlacement()
            names.update((_face_key(f), n) for f, n in zip(shape.Faces, item[2]) if n)
            if len(item) > 3 and len(item[3]) == len(shape.Edges):
                edge_colours.update((_edge_key(e), tuple(c)) for e, c in zip(shape.Edges, item[3]))
    finally:
        FoamApp.closeDocument(scratch.Name)
        FoamApp.setActiveDocument(doc.Name)
    for obj in bodies:
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            continue
        shape = (file_shape or shape).copy()
        if file_shape is None:
            shape.Placement = obj.getGlobalPlacement()
        set_file_face_names(obj, [names.get(_face_key(f), "") for f in shape.Faces])
        found = [edge_colours.get(_edge_key(e)) for e in shape.Edges]
        if any(c is not None for c in found):
            set_file_edge_colours(obj, [c if c is not None else _plain_edge_colour() for c in found])


def _step_string(text: str) -> str:
    """A STEP string as the name it stands for: the escapes of ISO 10303-21 (\\X2\\, \\X4\\, \\X\\, \\S\\) read."""
    def wide(match):
        width = 4 if match.group(1) == "2" else 8
        digits = match.group(2)
        try:
            return bytes.fromhex(digits).decode("utf-16-be" if width == 4 else "utf-32-be")
        except ValueError:
            return match.group(0)

    text = re.sub(r"\\X([24])\\([0-9A-Fa-f]*)\\X0\\", wide, text.replace("''", "'"))
    text = re.sub(r"\\X\\([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), text)
    return re.sub(r"\\S\\([\x20-\x7e])", lambda m: chr(ord(m.group(1)) + 128), text)


def _step_layers(path: Path) -> dict:
    """Layer name -> product names, from the STEP's layer assignments (ISSUE-22).

    OCCT keeps STEP layers in XCAF, which FoamCAD's importer does not read. A
    `PRESENTATION_LAYER_ASSIGNMENT` names the representation items on a layer;
    each item is traced to the shape representation that holds it and from
    there to its product. A file without layers, or one this cannot trace,
    gives an empty map rather than an error: layers are supplementary.
    """
    try:
        raw = path.read_bytes()
    except OSError:
        return {}
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    if "PRESENTATION_LAYER_ASSIGNMENT" not in text:
        return {}
    entities = {int(m.group(1)): (m.group(2).upper(), m.group(3)) for m in re.finditer(
        r"#(\d+)\s*=\s*([A-Z_0-9]+)\s*\((.*?)\)\s*;", text.split("DATA;", 1)[-1], re.S)}
    refs = {key: [int(r) for r in re.findall(r"#(\d+)", args)] for key, (_t, args) in entities.items()}

    def string(key):
        found = re.match(r"\s*'((?:[^']|'')*)'", entities.get(key, ("", ""))[1])
        return _step_string(found.group(1)) if found else ""

    # Representation -> product, through SHAPE_DEFINITION_REPRESENTATION and
    # the product definition chain; representation relationships pass it down.
    product_of = {}
    for key, (kind, _a) in entities.items():
        if kind == "SHAPE_DEFINITION_REPRESENTATION" and len(refs[key]) >= 2:
            pds, rep = refs[key][:2]
            chain = pds
            for _ in range(3):  # PDS -> PRODUCT_DEFINITION -> FORMATION -> PRODUCT
                nxt = next((r for r in refs.get(chain, ()) if entities.get(r, ("",))[0].startswith("PRODUCT")), None)
                if nxt is None:
                    break
                chain = nxt
            if entities.get(chain, ("",))[0] == "PRODUCT":
                product_of[rep] = string(chain)
    for key, (kind, _a) in entities.items():
        if kind == "SHAPE_REPRESENTATION_RELATIONSHIP" and len(refs[key]) >= 2:
            first, second = refs[key][:2]
            for a, b in ((first, second), (second, first)):
                if a in product_of and b not in product_of:
                    product_of[b] = product_of[a]
    holder = {}
    for rep, product in product_of.items():
        for item in refs.get(rep, ()):
            holder.setdefault(item, product)

    layers: dict = {}
    for key, (kind, _a) in entities.items():
        if kind != "PRESENTATION_LAYER_ASSIGNMENT":
            continue
        names = layers.setdefault(string(key), [])
        for item in refs[key]:
            if entities.get(item, ("",))[0] == "STYLED_ITEM":
                item = refs[item][-1]
            product = holder.get(item)
            if product and product not in names:
                names.append(product)
    return layers


def _iges_records(text: str):
    """The D and P sections of an IGES file as ``{de: (type, form, label, params)}``.

    *params* is the entity's parameter record split into tokens, with
    Hollerith strings (``5HFrame``) read as the string they spell.
    """
    lines = text.splitlines()
    directory = [line for line in lines if line[72:73] == "D"]
    params: dict = {}
    for line in lines:
        if line[72:73] == "P":
            de = int(line[64:72])
            params[de] = params.get(de, "") + line[:64]
    records = {}
    for i in range(0, len(directory) - 1, 2):
        de = i + 1
        record, tokens, pos = params.get(de, ""), [], 0
        while pos < len(record) and record[pos] != ";":
            end = pos
            while end < len(record) and record[end] in " 0123456789":
                end += 1
            if end < len(record) and record[end] == "H" and record[pos:end].strip():
                start = end + 1
                end = start + int(record[pos:end])
                tokens.append(record[start:end])
            else:
                while end < len(record) and record[end] not in ",;":
                    end += 1
                tokens.append(record[pos:end].strip())
            pos = end + 1 if end < len(record) and record[end] == "," else end
        form = directory[i + 1][32:40].strip()
        records[de] = (directory[i][:8].strip(), int(form) if form else 0,
                       directory[i + 1][56:64].strip(), tokens)
    return records


def _iges_groups(text: str):
    """IGES groups (402) and subfigures (308) as ``({de: name}, {de: [member de]})``.

    A group's name is its name property (406 form 15, which OCCT's writer
    uses), else the subfigure's own name, else the entity label; exporter
    placeholders (``=>[0:1:1...``) are no name.
    """
    records = _iges_records(text)
    names, members = {}, {}
    for de, (kind, _form, label, tokens) in records.items():
        if kind not in ("402", "308"):
            continue
        start = 2 if kind == "402" else 4
        count = int(tokens[start - 1])
        members[de] = [int(t) for t in tokens[start:start + count]]
        rest = tokens[start + count:]
        found = []
        if rest:  # NA associativity pointers, then NP property pointers
            na = int(rest[0] or 0)
            if len(rest) > na + 1:
                np_ = int(rest[na + 1] or 0)
                for ptr in rest[na + 2:na + 2 + np_]:
                    prop = records.get(int(ptr))
                    if prop and prop[0] == "406" and prop[1] == 15 and len(prop[3]) > 2:
                        found.append(prop[3][2].strip())
        if kind == "308":
            found.append(tokens[2].strip())
        found.append(label)
        names[de] = next((n for n in found if n and not n.startswith("=>")), "")
    return names, members


def _read_iges_tree(path: Path, shape, stem: str):
    """The IGES group tree over the read *shape*, named from the file (ISSUE-22).

    OCCT reads IGES associativity groups (entity 402) and subfigures (308) as
    nested compounds but keeps none of their names, and drops empty groups.
    Each compound is matched to the group with the same content fingerprint --
    its nesting of sub-groups and the number of entities at each level -- so a
    group missing from the read, or read in another order, does not shift the
    names of the others. Compounds no group matches are still grouped, under
    generic names. Returns ``(name, shape, children)``, children empty for a body.
    """
    try:
        names, members = _iges_groups(path.read_text(encoding="latin-1"))
    except (OSError, ValueError, IndexError):
        names, members = {}, {}
    dependent = {c for children in members.values() for c in children if c in members}
    roots = [n for n in members if n not in dependent]
    if len(roots) > 1:
        members[0] = roots   # the file's top-level groups, under one root
        root = 0
    else:
        root = roots[0] if roots else None

    def node_print(node):
        children = members.get(node, ())
        groups = sorted(p for p in (node_print(c) for c in children if c in members) if p[0] or p[1])
        return (sum(1 for c in children if c not in members), tuple(groups))

    def shape_print(compound):
        children = compound.childShapes(False, False)
        groups = sorted(shape_print(c) for c in children if c.ShapeType == "Compound")
        return (sum(1 for c in children if c.ShapeType != "Compound"), tuple(groups))

    def leaves(fingerprint):
        return fingerprint[0] + sum(leaves(g) for g in fingerprint[1])

    def build(compound, name, node):
        children = compound.childShapes(False, False)
        groups = [c for c in children if c.ShapeType == "Compound"]
        if not groups:
            return (name, compound, [])
        own = [c for c in members.get(node, ()) if c in members] if node is not None else []
        own = [c for c in own if node_print(c) != (0, ())]   # OCCT drops empty groups
        matched = [None] * len(groups)
        free = list(own)
        # Exact fingerprint, then same leaf count, then what is left in order.
        for same in (lambda a, b: a == b, lambda a, b: leaves(a) == leaves(b)):
            for i, group in enumerate(groups):
                if matched[i] is None:
                    hit = next((n for n in free if same(node_print(n), shape_print(group))), None)
                    if hit is not None:
                        matched[i] = hit
                        free.remove(hit)
        unmatched = [i for i, m in enumerate(matched) if m is None]
        if len(unmatched) == len(free):
            for i, n in zip(unmatched, free):
                matched[i] = n
        built = [build(c, names.get(n) or "%s %d" % (name, i + 1), n)
                 for i, (c, n) in enumerate(zip(groups, matched))]
        loose = [c for c in children if c.ShapeType != "Compound"]
        if loose:
            import Part  # noqa: PLC0415
            built.append((name, Part.makeCompound(loose), []))
        return (name, compound, built)

    return build(shape, _product_name(names.get(root, ""), stem), root)


def _usage_labels(path: Path, roots) -> dict:
    """{scratch object name: label} from the file's assembly-usage names (see `instance_labels`)."""
    from ..cad import step_compare  # noqa: PLC0415

    try:
        graph = step_compare.parse_step_text(path.read_text(encoding="latin-1"))["assembly"]
    except OSError:
        return {}
    return step_compare.instance_labels(roots, graph)


def _insert_structure(doc, path: Path, iges: bool = False) -> dict:
    """Read a STEP or IGES file with its assembly tree and colours (TI-D-005).

    The file is read through `Import.insert` (ImportOCAF2) into a hidden scratch
    document, which keeps the product tree, the product names and the face
    colours. The tree is rebuilt in *doc* (ISSUE-22):

    - each assembly is an `App::Part` carrying the file's placement, and each
      part a `Part::Feature` placed in it, so moving a group is the file's
      assembly move; `getGlobalPlacement()` gives the world pose;
    - a part (or a whole sub-assembly) that the file instances again is
      created once; every further occurrence is an `App::Link` to it with its
      own placement, and with its own colour when the file overrides one;
    - face colours are kept on the objects as `FileColours` (document data),
      STEP face names as `FileFaceNames`, STEP edge colours as
      `FileEdgeColours`, and exporter placeholder names are
      replaced by the file name;
    - STEP layers are recorded per layer and on the bodies as `Layer`.

    IGES has no product tree: its groups and subfigures become the groups.
    """
    import FoamApp  # noqa: PLC0415
    import Import  # noqa: PLC0415

    stem = path.stem
    scratch = FoamApp.newDocument("FoamCADImportRead", hidden=True, temp=True)
    try:
        # The legacy (non link-group) reader expands the file into one
        # Part::Feature per occurrence, each with its own colours, local
        # placement and a TShape shared with its other occurrences.
        with iges_guard(path):  # OCCT 8 IGES is not thread-safe
            read = Import.insert(str(path), scratch.Name, merge=False,
                                 useLinkGroup=iges, mode=0, faceNames=not iges) or []
        colours = {item[0].Name: [tuple(c) for c in item[1]] for item in read}
        face_names = {} if iges else {item[0].Name: list(item[2]) for item in read}
        edge_colours = {} if iges else {item[0].Name: [tuple(c) for c in item[3]]
                                         for item in read if len(item) > 3}
        scratch.recompute()
        roots = list(scratch.RootObjects)
        # An App::Link's label travels as the assembly-usage name; the reader names the
        # repeat after its product ("Fastener001"), so read the file's name back (BUG-441).
        usage = {} if iges else _usage_labels(path, roots)
        by_face: dict = {}
        if iges:
            import Part  # noqa: PLC0415
            # Face colours keyed by face position, so they survive the regrouping.
            for feature, cols in read:
                faces = Part.getShape(feature).Faces
                cols = [tuple(c) for c in cols]
                cols = cols * len(faces) if len(cols) == 1 else cols
                if len(cols) == len(faces):
                    by_face.update((_face_key(f), c) for f, c in zip(faces, cols))
            roots = [_read_iges_tree(path, shape, stem)
                     for shape in (Part.getShape(r) for r in roots) if not shape.isNull()]
        tree: list = []
        out_colours: dict = {}
        links: list = []
        protos: list = []   # (shape, colours, body) of each part created once
        groups: dict = {}   # signature -> the group created for it
        shapes: list = []   # one shape per distinct part, for signatures

        def key(placement):
            return tuple(round(v, 9) for v in (*placement.Base, *placement.Rotation.Q))

        def signature(obj):
            """What an occurrence is, independent of where it sits."""
            if obj.hasExtension("App::GroupExtension"):
                return ("group", tuple((signature(c), key(c.Placement)) for c in obj.Group
                                       if signature(c) is not None))
            if not obj.isDerivedFrom("Part::Feature") or obj.Shape.isNull():
                return None
            index = next((i for i, shape in enumerate(shapes) if obj.Shape.isPartner(shape)), None)
            if index is None:
                index = len(shapes)
                shapes.append(obj.Shape)
            return ("body", index, tuple(colours.get(obj.Name, [])))

        def attach(obj, parent, siblings, node):
            if parent is not None:
                parent.addObject(obj)
            node.update(label=obj.Label, name=obj.Name)
            siblings.append(node)

        def link(target, label, placement, parent, siblings, cols=None):
            new = doc.addObject("App::Link", label)
            new.Label = label
            new.LinkedObject = target
            new.Placement = placement
            if cols:
                set_file_colours(new, cols)
                out_colours[new.Name] = list(cols)
            attach(new, parent, siblings, {"link": target.Name})
            links.append(new.Name)

        def body(name, shape, cols, parent, siblings, names=(), edges=()):
            new = doc.addObject("Part::Feature", name)
            new.Label = name
            new.Shape = shape
            set_file_colours(new, cols)
            set_file_face_names(new, names)
            set_file_edge_colours(new, edges)
            if cols:
                out_colours[new.Name] = list(cols)
            attach(new, parent, siblings, {})
            return new

        def place(obj, parent, siblings):
            label = _product_name(obj.Label, stem)
            if obj.hasExtension("App::GroupExtension"):
                sig = signature(obj)
                if sig in groups:
                    link(groups[sig], usage.get(obj.Name, label), obj.Placement, parent, siblings)
                    return
                group = doc.addObject("App::Part", label)
                group.Label = label
                group.Placement = obj.Placement
                node = {"children": []}
                attach(group, parent, siblings, node)
                for child in obj.Group:
                    place(child, group, node["children"])
                groups[sig] = group
                return
            if not obj.isDerivedFrom("Part::Feature") or obj.Shape.isNull():
                return
            cols = colours.get(obj.Name, [])
            for shape, proto_cols, proto in protos:
                if obj.Shape.isPartner(shape):
                    link(proto, usage.get(obj.Name, label), obj.Placement, parent, siblings,
                         cols if cols != proto_cols else None)
                    return
            protos.append((obj.Shape, cols, body(label, obj.Shape, cols, parent, siblings,
                                                 face_names.get(obj.Name, ()),
                                                 edge_colours.get(obj.Name, ()))))

        def place_iges(item, by_face, parent, siblings):
            name, shape, children = item
            if not children:
                cols = [by_face.get(_face_key(f)) for f in shape.Faces]
                known = [c for c in cols if c is not None]
                body(name, shape, [c if c is not None else known[0] for c in cols] if known else [],
                     parent, siblings)
                return
            group = doc.addObject("App::Part", name)
            group.Label = name
            node = {"children": []}
            attach(group, parent, siblings, node)
            for child in children:
                place_iges(child, by_face, group, node["children"])

        for root in roots:
            if iges:
                place_iges(root, by_face, None, tree)
            else:
                place(root, None, tree)
    finally:
        FoamApp.closeDocument(scratch.Name)
        FoamApp.setActiveDocument(doc.Name)

    layers = {} if iges else _step_layers(path)
    for layer, products in layers.items():
        for obj in doc.Objects:
            if obj.Label in products and obj.isDerivedFrom("Part::Feature"):
                if "Layer" not in obj.PropertiesList:
                    obj.addProperty("App::PropertyString", "Layer", "Import", "Layer in the imported file")
                obj.Layer = layer
    return {"tree": tree, "colours": out_colours, "links": links, "layers": layers}


def _format_name(command_id: str) -> str:
    """'a BREP file' for DOC.IMPORT.BREP: the format named in an import refusal."""
    return f"a {command_id.rsplit('.', 1)[-1]} file"


def _empty_body(obj) -> bool:
    """Whether an imported object carries no geometry at all (a null shape, or one with no vertex)."""
    shape = getattr(obj, "Shape", None)
    try:
        return shape is None or shape.isNull() or not shape.Vertexes
    except Exception:  # noqa: BLE001 - a shape that cannot even be read is empty to the user
        return True


def structure_default(command_id: str) -> bool:
    """Whether *command_id* keeps the file's assembly structure unless told not to.

    STEP does (G1, IO-4): its product tree, names and colours are the file's
    content. IGES stays flat by default: its groups are a heuristic, and its
    open faces need sewing first.
    """
    return command_id == "DOC.IMPORT.STEP"


def _import(ctx: HandlerContext) -> None:
    """DOC.IMPORT.* (8.2).

    8.2's workflow in the order it specifies: inspect the file, identify the
    translator, check units and scale, inventory the bodies, check validity,
    and offer a healing proposal. The proposal is *offered*, never applied --
    3.8 forbids silent modification, and an import that quietly healed would be
    the most silent modification of all.
    """
    import Part  # noqa: PLC0415

    doc = _doc(ctx)
    path = Path(str(_require(ctx, "path")))

    # 8.2 step 1: file inspection.
    if not path.exists():
        raise GeometryError(f"{ctx.command.command_id}: no such file: {path}")
    if not path.stat().st_size:
        raise GeometryError(f"{ctx.command.command_id}: {path.name} is empty")

    # 8.2 step 2: format and translator identification.
    expected = _IMPORT_FORMATS[ctx.command.command_id]
    if path.suffix.lower() not in expected:
        raise GeometryError(
            f"{ctx.command.command_id} expects {' or '.join(expected)}, got "
            f"{path.suffix or '<no extension>'}. Use the command matching the "
            f"file's format so the right translator is used."
        )

    before = set(doc.Objects)
    translation = {}
    params = ctx.command.params
    # TI-D-005 "Keep assembly structure": STEP and IGES, and not when every
    # body is to be merged into one anyway. On by default for STEP (G1, IO-4);
    # `structure=False` selects the flat `Part.insert` read.
    wants_structure = bool(params.get("structure", structure_default(ctx.command.command_id)))
    structured = (
        ctx.command.command_id in ("DOC.IMPORT.STEP", "DOC.IMPORT.IGES")
        and wants_structure
        and not params.get("merge", False)
    )
    # ISSUE-22: merge and structure conflict -- a merge leaves one body, so
    # there is no tree to keep. Merge wins, and the report says so.
    structure_dropped = (
        ctx.command.command_id in ("DOC.IMPORT.STEP", "DOC.IMPORT.IGES")
        and bool(params.get("structure", False)) and bool(params.get("merge", False))
    )
    structure = {}
    try:
        if structured:
            try:
                structure = _insert_structure(doc, path, iges=ctx.command.command_id == "DOC.IMPORT.IGES")
            except Exception as exc:
                if "structure" in params:
                    raise
                # The structure was a default, not a request: a file the XDE
                # reader cannot take apart still imports flat, and says so.
                for stale in [o for o in doc.Objects if o not in before]:
                    doc.removeObject(stale.Name)
                structured, structure = False, {}
                ctx.warnings.append(
                    f"{ctx.command.command_id}: {path.name} could not be read with its assembly "
                    f"structure ({exc}); it was imported flat. Pass structure=false to skip the attempt.")
                with iges_guard(path):
                    Part.insert(str(path), doc.Name)
                _flat_step_face_data(doc, path, [o for o in doc.Objects if o not in before])
        elif ctx.command.command_id in _MESH_FORMATS:
            # A mesh format: Part.insert cannot read it. Load the triangle mesh
            # and sew it into a Part shell so the rest of the pipeline
            # (inventory, validity, measurement) has real geometry. The result
            # is tessellated, not exact -- the per-format handler says so (8.1).
            translation = _insert_mesh(doc, path, ctx.command.command_id)
        else:
            with iges_guard(path):
                Part.insert(str(path), doc.Name)
            if ctx.command.command_id == "DOC.IMPORT.STEP" and not params.get("merge", False):
                _flat_step_face_data(doc, path, [o for o in doc.Objects if o not in before])
    except GeometryError:
        raise
    except Exception as exc:
        # BUG-3321 (W7-X7): the reader's own words ("Access violation") say nothing about the file; name the
        # format the file failed to be.
        raise GeometryError(f"{ctx.command.command_id}: {path.name} failed to import: it could not be read as "
                            f"{_format_name(ctx.command.command_id)} (the file is damaged or is not "
                            f"{_format_name(ctx.command.command_id)}; reader: {exc})") from exc
    doc.recompute()

    def new_bodies():
        # With the structure kept, the new App::Part containers (and their
        # origins) only group the bodies; options and inventory are per body.
        return [o for o in doc.Objects if o not in before
                and (not structured or o.isDerivedFrom("Part::Feature"))]

    if new_bodies() and all(_empty_body(o) for o in new_bodies()):
        # BUG-3318 (W7-X7): a text file named .brep "imported" as an empty Part::Feature and reported done.
        raise GeometryError(
            f"{ctx.command.command_id}: {path.name} holds no readable geometry: the reader made only empty "
            f"shapes, so the file is damaged or is not {_format_name(ctx.command.command_id)}. Nothing was imported.")

    # TI-D-005 import options. Every default reproduces the pre-option import
    # exactly: IGES is sewn, nothing else is; no scaling; no merge.
    solidified = {}
    sew = bool(params.get("sew", ctx.command.command_id == "DOC.IMPORT.IGES"))
    if sew and ctx.command.command_id not in _MESH_FORMATS:
        solidified = _solidify_iges(doc, new_bodies())
        doc.recompute()
    options = _apply_import_options(
        doc,
        new_bodies(),
        scale=to_scalar(params["scale"], bare_ok=True) if params.get("scale") is not None else 1.0,
        merge=bool(params.get("merge", False)),
        name=path.stem,
    )
    if structured and "scale" in options:
        # The bodies scaled about the origin of their group; the groups' and
        # links' own offsets scale with them, so the assembly stays together.
        for obj in doc.Objects:
            if obj not in before and not obj.isDerivedFrom("Part::Feature") and hasattr(obj, "Placement"):
                placement = obj.Placement
                placement.Base = placement.Base * options["scale"]
                body = getattr(obj, "LinkedObject", None)
                if body is not None and body.isDerivedFrom("Part::Feature") and not obj.LinkTransform:
                    # the body scaled about its group's origin, not its own, and a link does not have its placement
                    placement.Base += placement.Rotation.multVec(body.Placement.inverse().Base) * (options["scale"] - 1)
                obj.Placement = placement
        doc.recompute()

    imported = new_bodies()
    if not imported:
        raise GeometryError(
            f"{ctx.command.command_id}: {path.name} imported no objects. The "
            f"file may be valid but contain no geometry."
        )

    # Wave D1 (R4-B18): "prepare after import" repairs the bodies in this same command, so the
    # inventory below measures the repaired shapes and one Undo removes import and repair together.
    prepared = None
    if params.get("prepare"):
        from . import repair_extra  # noqa: PLC0415

        prepared = repair_extra.prepare_bodies(imported)
        doc.recompute()

    # 8.2 steps 6-9: inventory, validity, scale sanity.
    inventory = []
    findings = []
    if structured:
        # The groups and links first, so the last created entity is still a body.
        for obj in doc.Objects:
            if obj not in before and (obj.isDerivedFrom("App::Part") or obj.isDerivedFrom("App::Link")):
                _record(ctx, obj)
    for obj in imported:
        _record(ctx, obj)
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            continue
        result = diagnose.analyze(shape, obj.Name)
        findings.extend(result.findings)
        findings.extend(diagnose.scale_sanity(shape, obj.Name))
        inventory.append(result.to_dict())

    payload = {
        "path": path.name,
        "size_bytes": path.stat().st_size,
        "objects": [o.Name for o in imported],
        "inventory": inventory,
        # 8.2 step 10: a healing proposal, offered not applied.
        "healing_proposal": [
            f.finding_id for f in findings if f.auto_repair_available
        ],
    }
    payload["import_mode"] = "structure" if structured else "flat"
    if prepared is not None:
        payload["prepare"] = prepared
        fixed = [r for r in prepared if r["status"] == "repaired"]
        if fixed:
            ctx.warnings.append(
                f"{ctx.command.command_id}: prepare after import repaired {len(fixed)} of "
                f"{len(prepared)} body(ies) in place ({', '.join(r['object'] for r in fixed)}); "
                f"the file is unchanged and the repair is in the import report.")
    if ctx.command.command_id == "DOC.IMPORT.STEP":
        from foamcad.cad.step_compare import step_length_unit  # noqa: PLC0415

        unit = step_length_unit(path)
        if unit:
            payload["file_unit"] = unit
            if unit != "mm":
                # OCCT's reader converts to millimetres; say that it did (3.8).
                ctx.warnings.append(
                    f"{ctx.command.command_id}: {path.name} declares its length unit as {unit}; "
                    f"the reader converted it to millimetres, so sizes are as modelled. "
                    f"Use the scale option only if the file's unit is wrong.")
    if structured:
        # The file's product tree and face colours (TI-D-005), for the model
        # tree and the GUI's colour pass.
        payload["structure"] = structure["tree"]
        # Read back from the objects: sewing may have re-ordered the faces.
        payload["colours"] = {
            o.Name: [tuple(c) for c in o.FileColours] for o in doc.Objects
            if o not in before and "FileColours" in o.PropertiesList
        }
        payload["links"] = [n for n in structure["links"] if doc.getObject(n)]
        # `created` lists the App::Part groups and App::Link repeats too. A group's Shape is
        # its children's compound, so summing Shape over `created` counts every solid twice
        # (BUG-445): `containers` names the entries to skip; `objects` is the bodies alone.
        payload["containers"] = [
            o.Name for o in doc.Objects
            if o not in before and (o.isDerivedFrom("App::Part") or o.isDerivedFrom("App::Link"))
        ]
        if structure["layers"]:
            payload["layers"] = structure["layers"]
    # The file's face names and edge colours, structured or flat (ISSUE-22).
    for key, prop in (("face_names", "FileFaceNames"), ("edge_colours", "FileEdgeColours")):
        found = {
            o.Name: [tuple(v) if prop == "FileEdgeColours" else v for v in getattr(o, prop)]
            for o in doc.Objects if o not in before and prop in o.PropertiesList
        }
        if found:
            payload[key] = found
    if translation:
        # What the mesh reader did to the file's topology on the way in (3.8).
        payload["mesh_translation"] = translation
    if solidified:
        iges = ctx.command.command_id == "DOC.IMPORT.IGES"
        payload["iges_translation" if iges else "sew_translation"] = solidified
        if solidified["solids_formed"]:
            # 3.8: forming solids is a change to what the file literally holds.
            ctx.warnings.append(
                f"{ctx.command.command_id}: {path.name} carries "
                f"{'trimmed faces' if iges else 'open faces'}, not "
                f"solids; {solidified['solids_formed']} closed shell(s) were sewn "
                f"into solid bodies on import."
            )
    if structure_dropped:
        options["structure_ignored"] = "merge"
        ctx.warnings.append(
            f"{ctx.command.command_id}: Keep assembly structure was ignored: "
            f"Merge into one body leaves one body, so there is no assembly to keep."
        )
    if options:
        # 3.8: scaling or merging changes what the file literally holds.
        payload["import_options"] = options
        if "scale" in options:
            ctx.warnings.append(
                f"{ctx.command.command_id}: {path.name} was scaled by "
                f"{options['scale']:g} on import, as requested."
            )
        if "merged" in options:
            ctx.warnings.append(
                f"{ctx.command.command_id}: {options['merged']} imported objects "
                f"were merged into one body on import, as requested."
            )
    ctx.artifacts.append(OperationArtifact(kind="import_report", payload=payload))

    # 3.8: an n-gon that arrives as n-2 triangles was modified, and a report
    # nobody reads is not a disclosure -- so it also becomes a warning.
    if translation.get("notice"):
        ctx.warnings.append(translation["notice"])
    if translation.get("polygon_faces"):
        ctx.warnings.append(
            f"{ctx.command.command_id}: {translation['polygon_faces']} of "
            f"{translation['obj_faces']} face records in {path.name} have more "
            f"than three corners and were triangulated on read, adding "
            f"{translation['triangles_added_by_triangulation']} triangle(s). "
            f"The volume is unchanged; the topology is not the file's."
        )

    for finding in findings:
        if finding.severity.value in ("warning", "blocking_error"):
            ctx.warnings.append(f"{finding.finding_id}: {finding.explanation}")

    ctx.revision.source_assets.append(
        __import__("foamcad.revision.model", fromlist=["SourceAsset"]).SourceAsset.from_file(path)
    )

    # 8.1: the format's own limits, before the record so they travel with it.
    ctx.warnings.extend(_FORMAT_WARNINGS.get(ctx.command.command_id, ()))

    # L5-016: the report travels with the document, so Import Report can show
    # it for a reopened document. On the first imported body, inside this
    # transaction, so a rollback or Undo removes it with the geometry.
    if ctx.command.command_id == "DOC.IMPORT.STEP":
        from foamcad.publish.reimport import remember_source, step_settings  # noqa: PLC0415
        for obj in imported:  # D-B027-7: Update from File starts from the file each body came from
            if getattr(obj, "TypeId", "") == "Part::Feature":
                remember_source(obj, path, step_settings(options.get("scale", 1.0), obj.Placement.inverse().Base,
                                                         obj.getGlobalPlacement()))
    if imported:
        import_record.attach(imported[0], {
            "operation_id": ctx.command.command_id,
            "path": str(path),
            "import_report": payload,
            "warnings": list(ctx.warnings),
        })


def import_step(ctx: HandlerContext) -> None:
    _import(ctx)


def import_iges(ctx: HandlerContext) -> None:
    _import(ctx)


def import_brep(ctx: HandlerContext) -> None:
    _import(ctx)


def import_stl(ctx: HandlerContext) -> None:
    """DOC.IMPORT.STL (8.1).

    Artifact 1 records the limitation: STL carries no exact geometry, only
    tessellation. 2.4 makes recovering a feature tree from it a non-goal, so
    the warning is not an apology -- it is the contract.
    """
    _import(ctx)


def import_obj(ctx: HandlerContext) -> None:
    """DOC.IMPORT.OBJ (8.1, 8.2).

    The matrix row says `No exact geometry`, and it means it in the same way
    the STL row does: Wavefront OBJ is a tessellated mesh format, so there is
    no B-rep to recover. The import is a sewn triangle shell -- `solids == 0`
    -- and the warning says so on every invocation rather than leaving the
    user to infer it from a face count.

    Two things separate this row from STL, and neither is a defect to hide:

    * The row is `post_v1` with `automation_safety: review_required`, so the
      registry does not answer "automation safe" for it and tells an agent
      asking permission which class it is getting (15.5). Note it does *not*
      land in REQUIRES_REVIEW -- in this codebase that is what
      `human_review_required` does, and `review_required` only carries the
      disclosure. The distinction is recorded rather than smoothed over,
      because the disclosure's own wording promises a review queue the
      dispatcher does not put it in.
    * OBJ carries material and group records (`usemtl`, `g`, `o`) and an
      optional companion `.mtl` file. None of it is geometry and none of it is
      read here, so nothing in it can reach the model -- but a user who
      exported named groups expecting them to become named regions would be
      wrong, and 12.x names semantic regions from FoamCAD's own table, never
      from an imported file's strings.
    """
    _import(ctx)


def import_mesh(ctx: HandlerContext) -> None:
    """DOC.IMPORT.MESH (BUG-3752): .ply/.3mf, read like STL through the Mesh reader.

    FoamCAD exports both (DOC.EXPORT.* 3MF / PLY), so they can be read back: one sewn triangle shell,
    tessellated, not exact.
    """
    _import(ctx)


def import_gltf(ctx: HandlerContext) -> None:
    """DOC.IMPORT.GLTF (ISSUE-26): .glb/.gltf, read like STL.

    glTF carries triangles, so the import is one tessellated shell per mesh
    node, named after the node; materials and textures are not geometry and
    are not read.
    """
    _import(ctx)


#: Holes with up to this many boundary edges are filled by PREP.MESH_TO_SOLID
#: unless `max_hole_edges` says otherwise; a bigger opening is a real opening.
MESH_HOLE_EDGES = 20


def mesh_to_solid(ctx: HandlerContext) -> None:
    """PREP.MESH_TO_SOLID (IB-05 stage 1): an STL/scan to a watertight solid.

    Reads the triangle mesh, repairs it with the Mesh module's own tools
    (duplicates, invalid points, degenerate facets, non-manifolds, self-
    intersections, holes of up to `max_hole_edges` edges, facet orientation),
    and only if the result is closed builds a Part solid from it: one face per
    triangle, sewn, `Part.Solid`, reversed if inside out, and -- with `refine`
    (default) -- coplanar triangles merged. A mesh that is still open is
    refused, not handed on as a shell: the point of this operation is a solid.

    The result is tessellated, not exact, and every repair is counted in the
    `mesh_repair` artifact. This is repair of a mesh, not meshing, and not a
    wrapper: a dirty assembly needs stage 2 (an envelope wrap).
    """
    import Mesh  # noqa: PLC0415
    import Part  # noqa: PLC0415

    params = ctx.command.params
    path = Path(str(_require(ctx, "path")))
    if not path.exists() or not path.stat().st_size:
        raise GeometryError(f"PREP.MESH_TO_SOLID: no such file, or empty: {path}")
    try:
        mesh = Mesh.Mesh(str(path))
    except Exception as exc:
        raise GeometryError(f"PREP.MESH_TO_SOLID: {path.name} failed to read: {exc}") from exc
    if not mesh.CountFacets:
        raise GeometryError(f"PREP.MESH_TO_SOLID: {path.name} contains no triangles")

    tolerance = tolerance_from_params(params)
    hole_edges = int(params.get("max_hole_edges", MESH_HOLE_EDGES))
    counts = {"facets_before": mesh.CountFacets, "points_before": mesh.CountPoints}
    steps = (
        ("duplicate_points", mesh.removeDuplicatedPoints),
        ("duplicate_facets", mesh.removeDuplicatedFacets),
        ("invalid_points", mesh.removeInvalidPoints),
        ("degenerate_facets", mesh.fixDegenerations),
        ("non_manifolds", mesh.removeNonManifolds),
        ("non_manifold_points", mesh.removeNonManifoldPoints),
        ("self_intersections", mesh.fixSelfIntersections),
        ("holes", lambda: mesh.fillupHoles(hole_edges)),
        ("orientation", mesh.harmonizeNormals),
    )
    changed = {}
    for label, step in steps:
        facets, points = mesh.CountFacets, mesh.CountPoints
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - reported; the closure test decides
            changed[label] = f"failed: {exc}"
            continue
        if (mesh.CountFacets, mesh.CountPoints) != (facets, points):
            changed[label] = {
                "facets": mesh.CountFacets - facets, "points": mesh.CountPoints - points,
            }
    counts.update(facets_after=mesh.CountFacets, points_after=mesh.CountPoints)
    report = {"path": path.name, "max_hole_edges": hole_edges, "repairs": changed, **counts}

    problems = []
    if not mesh.isSolid():
        problems.append("the mesh is still open (holes larger than max_hole_edges remain)")
    if mesh.hasNonManifolds():
        problems.append("non-manifold edges remain")
    if mesh.hasSelfIntersections():
        problems.append("self-intersections remain")
    if problems:
        report["refused"] = problems
        ctx.artifacts.append(OperationArtifact(kind="mesh_repair", payload=report))
        raise GeometryError(
            f"PREP.MESH_TO_SOLID: {path.name} cannot become a solid: "
            + "; ".join(problems) + ". Raise max_hole_edges, or repair the scan."
        )

    shape = Part.Shape()
    shape.makeShapeFromMesh(mesh.Topology, max(tolerance.working_mm, 1e-7))
    shell = Part.Shell(shape.Faces) if shape.ShapeType != "Shell" else shape
    shell.sewShape(max(tolerance.working_mm, 1e-7))
    shells = list(shell.Shells) or [shell]
    if len(shells) != 1 or not shells[0].isClosed():
        report["refused"] = ["the sewn triangles do not form one closed shell"]
        ctx.artifacts.append(OperationArtifact(kind="mesh_repair", payload=report))
        raise GeometryError(
            f"PREP.MESH_TO_SOLID: {path.name}: the sewn triangles do not form "
            f"one closed shell ({len(shells)} shell(s))."
        )
    solid = solid_from_shell(shells[0])
    if solid.Volume < 0:
        solid.reverse()
    if params.get("refine", True):
        try:
            refined = solid.removeSplitter()
            if refined.isValid() and refined.Solids:
                solid = refined.Solids[0]
        except Exception:  # noqa: BLE001 - unrefined is still a solid
            pass
    if not solid.isValid() or not solid.isClosed() or solid.Volume <= 0:
        report["refused"] = ["the built solid is not valid and closed"]
        ctx.artifacts.append(OperationArtifact(kind="mesh_repair", payload=report))
        raise GeometryError(f"PREP.MESH_TO_SOLID: {path.name}: the built solid is not valid")

    doc = _doc(ctx)
    obj = doc.addObject("Part::Feature", str(params.get("name", path.stem or "MeshSolid")))
    obj.Shape = solid
    _recompute(ctx, obj)
    _record(ctx, obj)
    report.update(faces=len(solid.Faces), volume_mm3=round(solid.Volume, 9))
    ctx.artifacts.append(OperationArtifact(kind="mesh_repair", payload=report))
    if changed:
        ctx.warnings.append(
            f"PREP.MESH_TO_SOLID: the mesh was repaired before conversion "
            f"({', '.join(sorted(changed))}); see the mesh_repair artifact."
        )
    ctx.warnings.append(
        "PREP.MESH_TO_SOLID: the solid is tessellated, not exact geometry (8.1)."
    )
    ctx.revision.source_assets.append(
        __import__("foamcad.revision.model", fromlist=["SourceAsset"]).SourceAsset.from_file(path)
    )


# ---------------------------------------------------------------- analyze


def analyze(ctx: HandlerContext) -> None:
    """PREP.ANALYZE (9.1). Read-only.

    Thresholds are size-relative (IB-03): `target_size`, the cell size the
    model will be meshed at, when declared, else the bounding diagonal. The
    IB-06 checks (self-intersection, overlap, thin gap between the target's
    solids; `gap` overrides the thin-gap threshold) run here, and the free-edge
    loops are listed as `openings` (IB-07).
    """
    params = ctx.command.params
    base = _object(ctx, str(_require(ctx, "target")))
    target_size = to_mm(params["target_size"]) if params.get("target_size") is not None else None
    shape = world_shape(base)
    result = diagnose.analyze(
        shape, base.Name,
        target_size_mm=target_size,
        interference=bool(params.get("interference", True)),
        gap_mm=to_mm(params["gap"]) if params.get("gap") is not None else None,
        min_feature_mm=to_mm(params["min_feature"]) if params.get("min_feature") is not None else None,
    )
    findings = list(result.findings) + diagnose.scale_sanity(shape, base.Name)

    payload = result.to_dict()
    payload["scale_findings"] = [f.finding_id for f in findings if f.finding_id.startswith("SCALE.")]
    payload["openings"] = diagnose.openings(shape)
    from ..cad.handlers import refine_off_surface  # noqa: PLC0415

    off_surface = refine_off_surface(base)  # BUG-252: a stored BUG-219 refine merge
    if off_surface:
        payload["refine_off_surface"] = [f"Face{i}" for i in off_surface]
        ctx.warnings.append(
            f"GEOM.REFINE_OFF_SURFACE: refining {base.Name} merged freeform faces across a surface seam "
            f"into {len(off_surface)} face(s) off their surface ({', '.join(payload['refine_off_surface'])}), "
            f"so its volume is wrong; set its Refine to false (CAD.FEATURE.SET property=Refine value=false).")
    ctx.artifacts.append(OperationArtifact(kind="diagnosis", payload=payload))
    from . import checkfix  # noqa: PLC0415

    ctx.artifacts.append(OperationArtifact(kind="export_scorecard", payload=checkfix.scorecard(
        payload, [{"id": f.finding_id, "severity": f.severity.value}
                  for f in findings if f.finding_id.startswith("SCALE.")])))
    _surface_quality(ctx, base)

    for finding in findings:
        if finding.severity.value in ("warning", "blocking_error"):
            ctx.warnings.append(f"{finding.finding_id}: {finding.explanation}")


def _surface_quality(ctx: HandlerContext, base) -> None:
    """PREP.ANALYZE surface_quality=[...] (IA-A-12): one read-only artifact each.

    `curvature`, `draft` (needs `pull_direction`; `min_draft` an angle,
    default 1 deg) and `deviation` (needs `reference`, another object);
    `samples` is the UV grid per face side.
    """
    params = ctx.command.params
    kinds = params.get("surface_quality")
    if not kinds:
        return
    kinds = [str(k).lower() for k in kinds]
    unknown = sorted(set(kinds) - set(surface_quality.KINDS))
    if unknown:
        raise GeometryError(
            f"PREP.ANALYZE: unknown surface_quality {unknown}; use {list(surface_quality.KINDS)}"
        )
    samples = int(params.get("samples", surface_quality.DEFAULT_SAMPLES))
    if not 1 <= samples <= 64:
        raise GeometryError(f"PREP.ANALYZE: samples must be 1..64 per face side; got {samples}")
    shape = world_shape(base)
    try:
        if "curvature" in kinds:
            result = surface_quality.curvature(shape, samples)
            ctx.artifacts.append(OperationArtifact(kind="curvature", payload=result))
        if "draft" in kinds:
            pull = params.get("pull_direction")
            if pull is None or len(pull) != 3:
                raise GeometryError("PREP.ANALYZE: draft needs pull_direction=(x, y, z)")
            minimum = (to_deg(params["min_draft"]) if params.get("min_draft") is not None
                       else surface_quality.DEFAULT_MIN_DRAFT_DEG)
            result = surface_quality.draft(shape, pull, minimum, samples)
            ctx.artifacts.append(OperationArtifact(kind="draft", payload=result))
        if "deviation" in kinds:
            reference = _object(ctx, str(_require(ctx, "reference")))
            result = surface_quality.deviation(shape, world_shape(reference), samples)
            result["reference"] = reference.Name
            ctx.artifacts.append(OperationArtifact(kind="deviation", payload=result))
    except ValueError as exc:
        raise GeometryError(f"PREP.ANALYZE: {exc}") from None


# ------------------------------------------------------------------ heal


def too_coarse(shape, working_mm: float) -> float | None:
    """The thinnest measure of `shape` in mm when a repair at `working_mm` would take the body itself for a gap (F-5-2).

    A solid: the smallest side of its box, or twice its volume over its area where it lies askew. An open skin: the
    smallest side of its box, unless it is as good as flat.
    """
    thinnest = []
    for part in shape.Solids or [shape]:
        box = part.BoundBox
        sides = sorted((box.XLength, box.YLength, box.ZLength))
        if part.Solids:
            thinnest.append(min(sides[0], 2.0 * abs(part.Volume) / part.Area) if part.Area else 0.0)
        elif part.Area > 1.01 * sides[1] * sides[2]:
            thinnest.append(sides[0])
    size = min(thinnest, default=math.inf)
    return size if working_mm >= size else None


def _heal_result(shape, tolerance: Tolerance, label: str = "the body"):
    """Heal a copy of `shape`; (healed, deviation) or GeometryError.

    `deviation` is the wall measure `_governed` should use, None to let it
    estimate one.
    """
    from ..cad.tolerance_health import repair  # noqa: PLC0415

    size = too_coarse(shape, tolerance.working_mm)
    if size is not None:
        raise GeometryError(
            f"PREP.HEAL: the working tolerance ({tolerance.working_mm:g} mm) is not smaller than the thinnest part of "
            f"{label} ({size:.3g} mm). Nothing was changed. Use a smaller tolerance.")
    try:
        # D-B049-4: inherited tolerance damage is repaired in the healed copy, not in the source (HEAL_EXEMPT).
        healed = _heal_shape(repair(shape)[0].copy(), tolerance)
    except Exception as exc:
        raise GeometryError(f"PREP.HEAL: {exc}") from exc

    if healed is None or healed.isNull() or not healed.isValid():
        raise GeometryError(
            f"PREP.HEAL: the shape is still invalid at a working tolerance of "
            f"{tolerance.working_mm} mm. 2.4 makes healing every damaged model "
            f"a non-goal; raise the tolerance deliberately, or repair the "
            f"source CAD."
        )
    problem = result_problem(shape, healed, same_solids=True)
    if problem:
        raise GeometryError(f"PREP.HEAL: the result for {label} would be {problem}, so nothing was changed.")

    # Collapsing a sliver moves material without moving many vertices, and the
    # cube-root-of-volume fallback overstates that badly; measure the wall.
    # Both measures run against boundaries (faces), not solids, so a collapsed
    # sliver's vanished vertices are still measured against the new surface.
    deviation = (
        max(_material_deviation(shape, healed) or 0.0,
            _boundary_deviation(shape, healed))
        if shape.Solids and healed.Solids else None
    )
    return healed, deviation


class HealedFeature:
    """FeaturePython proxy: `Source` healed at the stored tolerance.

    PREP.HEAL used to write a plain Part::Feature, so the result forgot where
    it came from and how. This keeps the link and the budget, and `execute`
    re-heals from `Source` whenever it changes. A re-heal is governed like the
    first one: a result that is invalid or exceeds the budget fails the
    recompute (the previous shape stays) instead of being taken silently.
    Lives App-side so a document reopens under FoamCADCmd.
    """

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, tolerance: Tolerance):
        group = "FoamCAD Healed"
        obj.addProperty("App::PropertyLink", "Source", group, "the body this heals")
        obj.addProperty("App::PropertyEnumeration", "Policy", group, "repair policy (9.3)")
        obj.addProperty("App::PropertyFloat", "WorkingTolerance", group, "working tolerance, mm")
        obj.addProperty("App::PropertyFloat", "MaximumDeviation", group,
                        "declared maximum deviation, mm; negative = the policy's budget")
        obj.Source = source
        obj.Policy = [p.value for p in RepairPolicy]
        obj.Policy = tolerance.policy.value
        obj.WorkingTolerance = float(tolerance.working_mm)
        obj.MaximumDeviation = -1.0 if tolerance.maximum_mm is None else float(tolerance.maximum_mm)
        HealedFeature(obj)

    @staticmethod
    def tolerance(obj) -> Tolerance:
        maximum = float(obj.MaximumDeviation)
        return Tolerance(
            policy=RepairPolicy(str(obj.Policy)),
            working_mm=float(obj.WorkingTolerance),
            maximum_mm=None if maximum < 0 else maximum,
        )

    def execute(self, obj):
        source = obj.Source
        if source is None or getattr(source, "Shape", None) is None or source.Shape.isNull():
            raise GeometryError(f"{obj.Name}: no source shape to heal")
        tolerance = self.tolerance(obj)
        healed, deviation = _heal_result(source.Shape, tolerance, source.Label)
        tolerance.check(_measured_deviation(source.Shape, healed, deviation),
                        what=f"PREP.HEAL recompute of {obj.Name}")
        obj.Shape = healed

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def _make_healed(source, tolerance: Tolerance):
    def make(doc, name):
        obj = doc.addObject("Part::FeaturePython", name)
        HealedFeature.setup(obj, source, tolerance)
        return obj
    return make


def heal(ctx: HandlerContext) -> None:
    """PREP.HEAL (9.2): shape healing within a declared budget.

    The result is a `HealedFeature`: it links its source and keeps the budget,
    so it is traceable and re-heals when the source changes.
    """
    base = _object(ctx, str(_require(ctx, "target")))
    tolerance = tolerance_from_params(ctx.command.params)

    if tolerance.requires_confirmation and ctx.command.confirmation is None:
        raise GeometryError(
            "PREP.HEAL with an unbounded policy requires explicit confirmation "
            "(15.5): it may move geometry by any amount."
        )

    healed, deviation = _heal_result(base.Shape, tolerance, base.Label)
    _governed(ctx, base, healed, tolerance, "PREP.HEAL", name="Healed",
              deviation=deviation, make=_make_healed(base, tolerance))
    # Healing validity is not closure: report what is still open (TI-E-014).
    remaining = len(diagnose._free_edges(healed))
    if remaining:
        ctx.warnings.append(
            f"PREP.HEAL: the healed shape is still open -- {remaining} free "
            f"edge(s) remain. Use Missing Faces or Stitch to close it."
        )


def _boundary_deviation(before, after) -> float:
    """Worst vertex-to-surface distance, both ways, between two boundaries in mm."""
    import Part  # noqa: PLC0415

    worst = 0.0
    for source, target in ((before, after), (after, before)):
        faces = Part.makeCompound(list(target.Faces))
        for vertex in source.Vertexes:
            try:
                worst = max(worst, faces.distToShape(vertex)[0])
            except Exception:  # noqa: BLE001 - distToShape fails on degenerate input
                continue
    return round(worst, 9)


def _solid_from_closed_shells(shells):
    """One solid per closed shell, outward-oriented; None if any is open."""
    import Part  # noqa: PLC0415

    if not shells or not all(s.isClosed() for s in shells):
        return None
    solids = []
    for shell in shells:
        solid = solid_from_shell(shell)
        if solid.Volume < 0:
            solid.reverse()
        solids.append(solid)
    return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


def _heal_shape(shape, tolerance: Tolerance):
    """ShapeFix at the declared budget: small faces, small edges, gaps, sewing.

    The previous heal ran `Shape.fix`, whose wire fixer never modifies topology,
    so a 7e-5 mm edge or a 2e-8 mm2 sliver survived every heal (TD-L5-002).
    Here the working tolerance is the size below which a face or edge is
    "small", and the maximum is the tolerance ShapeFix may grow to.
    """
    import Part  # noqa: PLC0415

    precision = tolerance.working_mm
    ceiling = tolerance.ceiling_mm
    maximum = precision if ceiling is None else max(precision, ceiling)

    shape = fix_small_faces(shape, precision, maximum)

    wireframe = Part.ShapeFix.Wireframe(shape)
    wireframe.Precision = precision
    wireframe.MaxTolerance = maximum
    wireframe.ModeDropSmallEdges = True
    wireframe.fixSmallEdges()
    wireframe.fixWireGaps()
    shape = wireframe.shape()

    fixer = Part.ShapeFix.Shape(shape)
    fixer.Precision = precision
    fixer.MinTolerance = precision
    fixer.MaxTolerance = maximum
    fixer.perform()
    shape = fixer.shape()

    # Sew only what is open and not already solid: sewing a solid returns its
    # shell, which is the TD-L5-001 defect, not a repair.
    if not shape.Solids and diagnose._free_edges(shape):
        shape.sewShape(precision)
        solid = _solid_from_closed_shells(shape.Shells)
        if solid is not None:
            shape = solid

    return shape.removeSplitter()


def _gap_tolerance(params) -> Tolerance:
    """PREP.SEW's budget: ``close_gaps`` (one number, "close gaps up to X") when given, else tolerance/policy.

    The gap is both the stitching distance and the declared ceiling on how far a face may move to
    close it, so the one field is the whole decision; ``max_deviation`` still overrides the ceiling.
    """
    base = tolerance_from_params(params)
    if params.get("close_gaps") is None:
        return base
    gap = to_mm(params["close_gaps"])
    ceiling = base.maximum_mm if base.maximum_mm is not None else gap
    return Tolerance(policy=base.policy, working_mm=gap, maximum_mm=max(ceiling, gap))


def sew(ctx: HandlerContext) -> None:
    """PREP.SEW (9.2): stitch faces into a shell; a closed shell becomes a solid.

    `solid=True` additionally demands closure: an open result is refused
    rather than committed as a shell.
    """
    base = _object(ctx, str(_require(ctx, "target")))
    tolerance = _gap_tolerance(ctx.command.params)

    before_free = len(diagnose._free_edges(base.Shape))

    # Sewing a closed solid returns its shell: the clean F03 box became a
    # Shell with 0 solids (TD-L5-001). A valid watertight solid has nothing
    # to stitch.
    if base.Shape.Solids and before_free == 0 and valid_in_own_frame(base.Shape):
        raise GeometryError(
            f"PREP.SEW: nothing to stitch -- {base.Label} is already a valid "
            f"closed solid with no free edges."
        )

    shape = base.Shape.copy()
    shape.sewShape(tolerance.working_mm)

    solid = _solid_from_closed_shells(shape.Shells)
    if solid is not None:
        shape = solid
    elif ctx.command.params.get("solid", False):
        if not shape.Shells:
            raise GeometryError("PREP.SEW: sewing produced no shell to solidify")
        raise GeometryError(
            f"PREP.SEW: cannot make a solid because the sewn shell is still "
            f"open at {tolerance.working_mm} mm. Gaps remain; raise the "
            f"tolerance deliberately, or fill them first."
        )

    after_free = len(diagnose._free_edges(shape))
    # Sewing that closed nothing is not a repair: committing it would hide the
    # source behind a regrouped copy of the same open faces (TD-L5-005).
    if after_free and after_free >= before_free:
        raise GeometryError(
            f"PREP.SEW: nothing stitched at {tolerance.working_mm} mm -- "
            f"{after_free} free edge(s) remain (was {before_free}). The gaps are "
            f"wider than the working tolerance; raise it deliberately, or fill "
            f"them first."
        )

    record = _governed(ctx, base, shape, tolerance, "PREP.SEW", name="Sewn")

    record.to_dict()  # ensure the record is materialised before we amend it
    ctx.artifacts.append(
        OperationArtifact(
            kind="sew_report",
            payload={
                "free_edges_before": before_free,
                "free_edges_after": after_free,
                "closed": bool(shape.Solids),
                "tolerance_mm": tolerance.working_mm,
            },
        )
    )
    if after_free:
        ctx.warnings.append(
            f"PREP.SEW: {after_free} free edge(s) remain (was {before_free}); "
            f"the shell is still open"
        )


def orient_fix(ctx: HandlerContext) -> None:
    """PREP.ORIENT_FIX (9.2): face orientation correction.

    Orientation carries no geometry, so this is STRUCTURAL_ONLY by construction
    -- the deviation is zero and the policy says so rather than relying on the
    operation to behave.
    """
    base = _object(ctx, str(_require(ctx, "target")))
    tolerance = Tolerance(policy=RepairPolicy.STRUCTURAL_ONLY, working_mm=0.0)

    shape = _orient_shape(base.Shape.copy())

    # BUG-2625: no material moves, so the review's added/removed pieces are known to be none without
    # `review.change_regions`, whose two booleans of a body against itself ran for more than 7 minutes on the
    # pavilion. Only when the measures agree: every vertex kept and |volume| equal within the integrator's
    # resolution (the pavilion: 524 mm3 of 8.9e11, 5.9e-10, after removeSplitter merged 13 faces -- which the
    # cube-root estimate called an 8 mm deviation and refused). Otherwise the full measures and booleans run.
    findings = deviation = None
    volume = abs(report_volume(base.Shape)) if base.Shape.Solids else 0.0
    if _deviation(base.Shape, shape) == 0.0 and _volume_change(base.Shape, shape) <= 1e-9 * max(1.0, volume) + 1e-7:
        findings, deviation = review.summarize([], _delta(base.Shape, shape).changed), 0.0
    _governed(ctx, base, shape, tolerance, "PREP.ORIENT_FIX", name="Oriented", findings=findings,
              deviation=deviation)


def _same_domain_repair(
    ctx: HandlerContext,
    *,
    operation: str,
    name: str,
    description: str,
) -> None:
    """Run OCCT same-domain refinement under a zero-deviation budget.

    ``removeSplitter`` is the kernel operation behind duplicate-boundary
    removal, extra-edge cleanup, face merging, and topology simplification.
    The requested intent remains distinct in the operation ID and artifact;
    the geometry implementation is shared so those five buttons cannot drift
    into subtly different notions of an equivalent boundary.
    """
    base = _object(ctx, str(_require(ctx, "target")))
    params = ctx.command.params
    tolerance = Tolerance(
        policy=RepairPolicy.STRUCTURAL_ONLY, working_mm=0.0
    )
    angular = to_deg(params["angular_tolerance"]) if params.get("angular_tolerance") is not None else 0.0
    if angular > 0.0 or params.get("tolerance") is not None:
        # Wave D1 (R4-B7): faces within an angle (and a distance) of one geometry merge too.  That
        # can move a wall, so the budget is declared: the distance given, or the measured
        # deviation must stay within `max_deviation` (default: the distance, 0.01 mm).
        from . import repair_extra  # noqa: PLC0415

        description = "merge faces within the angle and distance given onto one surface (a wall can move)"
        tolerance = tolerance_from_params(params)
        if tolerance.policy is RepairPolicy.DECLARED_TOLERANCE and tolerance.maximum_mm is None:
            tolerance = Tolerance(policy=tolerance.policy, working_mm=tolerance.working_mm,
                                  maximum_mm=tolerance.working_mm)
        try:
            result = repair_extra.unify_same_domain(
                base.Shape, math.radians(angular), max(tolerance.working_mm, 1e-7))
        except Exception as exc:
            raise GeometryError(f"{operation}: same-domain refinement failed: {exc}") from exc
    else:
        try:
            result = base.Shape.copy().removeSplitter()
        except Exception as exc:
            raise GeometryError(f"{operation}: same-domain refinement failed: {exc}") from exc
    if result is None or result.isNull() or not result.isValid():
        raise GeometryError(f"{operation}: refinement produced no valid shape")
    before = {"faces": len(base.Shape.Faces), "edges": len(base.Shape.Edges)}
    # The preview (DRY_RUN) and a refusal both carry the before -> after face count.
    ctx.artifacts.append(
        OperationArtifact(
            kind="repair_intent",
            payload={
                "operation": operation,
                "description": description,
                "before": before,
                "after": {"faces": len(result.Faces), "edges": len(result.Edges)},
                "changed": _delta(base.Shape, result).changed,
            },
        )
    )
    measured = None
    if tolerance.policy is not RepairPolicy.STRUCTURAL_ONLY:
        # D-B049-3: the booleans miss a wall a merge moved by less than the result's own tolerance.
        material, surface = _material_deviation(base.Shape, result), _surface_deviation(base.Shape, result)
        measured = surface if material is None and surface > 0.0 else (
            None if material is None else max(material, surface))
    _governed(ctx, base, result, tolerance, operation, name=name, deviation=measured)


def _leaves(shape) -> list:
    """The non-compound parts of `shape`, flattened."""
    if shape.ShapeType == "Compound":
        out = []
        for child in shape.childShapes():
            out.extend(_leaves(child))
        return out
    return [shape]


def _close(a: float, b: float, scale: float = 1.0) -> bool:
    return abs(a - b) <= 1e-9 * max(1.0, abs(scale)) + 1e-9


def _same_part(a, b) -> bool:
    """Whether two solids, shells or faces are the same piece of geometry twice.

    A cheap fingerprint first (type, area, volume, centre, box), then a
    geometric confirmation, so two different parts that merely share a
    fingerprint are never merged.
    """
    if a.ShapeType != b.ShapeType:
        return False
    try:
        ba, bb = a.BoundBox, b.BoundBox
        size = ba.DiagonalLength
        if not all(_close(x, y, size) for x, y in zip(
                (ba.XMin, ba.YMin, ba.ZMin, ba.XMax, ba.YMax, ba.ZMax),
                (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax))):
            return False
        if not _close(a.Area, b.Area, a.Area):
            return False
        ca, cb = a.CenterOfMass, b.CenterOfMass
        if (ca - cb).Length > 1e-7 * max(1.0, size):
            return False
        if a.ShapeType == "Solid":
            if not _close(abs(a.Volume), abs(b.Volume), a.Volume):
                return False
            common = a.common(b)
            return abs(abs(common.Volume) - abs(a.Volume)) <= 1e-6 * max(1.0, abs(a.Volume))
        if a.ShapeType == "Face":
            if _surface_name(a) != _surface_name(b):
                return False
            import Part  # noqa: PLC0415

            points = [v.Point for v in a.Vertexes]
            points.append(ca)
            return all(b.distToShape(Part.Vertex(p))[0] <= 1e-7 * max(1.0, size)
                       for p in points)
        return len(a.Faces) == len(b.Faces)
    except Exception:  # noqa: BLE001 - a part that cannot be compared is kept
        return False


def _surface_name(face) -> str:
    try:
        return type(face.Surface).__name__
    except Exception:  # noqa: BLE001
        return ""


def _drop_duplicates(shape):
    """`shape` without repeated solids, shells and loose faces; (shape, findings).

    A STEP assembly that references one part twice at the same place, or an
    export that writes a face both loose and as part of a solid, is a defect
    a mesher turns into overlapping or coincident cells. Only an exact repeat
    is dropped: the survivor is geometrically the part that was removed, so
    this moves nothing (deviation 0) however much the summed volume changes.
    Returns (None, []) when there is no repeat or the shape is not a compound.
    """
    import Part  # noqa: PLC0415

    if shape.ShapeType != "Compound":
        return None, []
    leaves = _leaves(shape)
    bodies = [x for x in leaves if x.ShapeType in ("Solid", "Shell", "CompSolid")]
    loose = [x for x in leaves if x.ShapeType == "Face"]
    other = [x for x in leaves if x not in bodies and x not in loose]
    kept_bodies, findings = [], []

    def note(kind, part, of):
        findings.append({
            "kind": kind,
            "deviation_mm": 0.0,
            "volume_change_mm3": -round(abs(part.Volume), 9) if part.ShapeType == "Solid" else 0.0,
            "area_mm2": round(part.Area, 9),
            "centre": [round(c, 6) for c in (part.CenterOfMass.x, part.CenterOfMass.y, part.CenterOfMass.z)],
            "duplicate_of": of,
        })

    for index, part in enumerate(bodies):
        twin = next((k for k in kept_bodies if _same_part(k[1], part)), None)
        if twin is not None:
            note("duplicate_" + part.ShapeType.lower(), part, twin[0])
        else:
            kept_bodies.append((index, part))
    kept_faces = []
    reference_faces = [f for _i, b in kept_bodies for f in b.Faces]
    for index, face in enumerate(loose):
        twin = next((r for r in reference_faces + [k for _i, k in kept_faces] if _same_part(r, face)), None)
        if twin is not None:
            note("duplicate_face", face, "a face of a kept body or an earlier loose face")
        else:
            kept_faces.append((index, face))
    if not findings:
        return None, []
    kept = [b for _i, b in kept_bodies] + [f for _i, f in kept_faces] + other
    return Part.makeCompound(kept), findings


def remove_duplicates(ctx: HandlerContext) -> None:
    """PREP.REMOVE_DUPLICATES: exact repeated parts, then same-domain boundaries."""
    base = _object(ctx, str(_require(ctx, "target")))
    shape, findings = _drop_duplicates(base.Shape)
    if not findings:
        _same_domain_repair(
            ctx,
            operation="PREP.REMOVE_DUPLICATES",
            name="DuplicatesRemoved",
            description="remove duplicate same-domain boundaries",
        )
        return
    try:
        refined = shape.removeSplitter()
    except Exception:  # noqa: BLE001 - the dropped repeats are the repair; refining is a bonus
        refined = shape
    if refined is not None and not refined.isNull() and refined.isValid():
        shape = refined
    tolerance = Tolerance(policy=RepairPolicy.STRUCTURAL_ONLY, working_mm=0.0)
    ctx.artifacts.append(OperationArtifact(kind="repair_intent", payload={
        "operation": "PREP.REMOVE_DUPLICATES",
        "description": "drop exact repeated solids, shells and loose faces",
        "duplicates": findings,
        "before": {"faces": len(base.Shape.Faces), "solids": len(base.Shape.Solids)},
        "after": {"faces": len(shape.Faces), "solids": len(shape.Solids)},
    }))
    _governed(
        ctx, base, shape, tolerance, "PREP.REMOVE_DUPLICATES", name="DuplicatesRemoved",
        deleted=[f"{f['kind']}@{f['centre']}" for f in findings], deviation=0.0,
        findings=[dict(f, id="F%d" % n) for n, f in enumerate(findings, start=1)],
        notes=["exact repeats only; the survivor is geometrically the removed part"],
    )


def remove_extra_edges(ctx: HandlerContext) -> None:
    _same_domain_repair(
        ctx,
        operation="PREP.REMOVE_EXTRA_EDGES",
        name="ExtraEdgesRemoved",
        description="merge redundant same-domain edge splits",
    )


def spline_face_count(shape) -> int:
    """How many faces of *shape* lie on a B-spline or Bezier surface (BUG-2850)."""
    return sum(type(getattr(face, "Surface", None)).__name__ in ("BSplineSurface", "BezierSurface")
               for face in getattr(shape, "Faces", ()) or ())


def _spline_note(operation: str, shape) -> str:
    """BUG-2850: why Simplify left a NURBS body as it was: it merges same-domain faces, it does not convert."""
    count = spline_face_count(shape) if operation == "PREP.SIMPLIFY" else 0
    if not count:
        return ""
    return (f" {count} of its faces are spline (NURBS) surfaces: Simplify merges faces that share one plane, "
            f"cylinder or other analytic surface; it does not turn spline faces into planes or cylinders.")


def simplify(ctx: HandlerContext) -> None:
    _same_domain_repair(
        ctx,
        operation="PREP.SIMPLIFY",
        name="Simplified",
        description="simplify same-domain topology without feature inference",
    )


def merge_faces(ctx: HandlerContext) -> None:
    _same_domain_repair(
        ctx,
        operation="PREP.MERGE_FACES",
        name="FacesMerged",
        description="merge same-domain faces without geometric deviation",
    )


def fix_inexact_edges(ctx: HandlerContext) -> None:
    """Give a body back the tolerances its geometry needs (BUG-2473).

    `tolerance_health.retolerance`: every vertex wider than the body's limit goes back to where its edges end,
    over-wide edges get their pcurves refit, and every tolerance is recomputed from the geometry. The record's
    notes carry the largest tolerance before and after and how many edges/vertices changed. Refused, with
    nothing changed, when the body is already exact, when edges still do not meet after the repair (a real
    gap: PREP.SEW closes it; or faces refine united past their surface's end), or when the result is invalid.
    The deviation checked against the budget is how far a moved vertex lies from the edge ends that define it.
    """
    from ..cad.tolerance_health import retolerance, vertex_gap  # noqa: PLC0415

    base = _object(ctx, str(_require(ctx, "target")))
    tolerance = tolerance_from_params(ctx.command.params)
    if tolerance.requires_confirmation and ctx.command.confirmation is None:
        raise GeometryError(
            "PREP.FIX_INEXACT_EDGES with an unbounded policy requires explicit confirmation"
        )
    before = base.Shape
    try:
        result, report = retolerance(before)
    except Exception as exc:
        raise GeometryError(f"PREP.FIX_INEXACT_EDGES: {exc}") from exc
    numbers = (f"largest tolerance {report['max_tolerance_before_mm']:.4g} mm -> "
               f"{report['max_tolerance_after_mm']:.4g} mm; {report['edges_changed']} edge(s) and "
               f"{report['vertices_changed']} vertex tolerance(s) changed, {report['edges_refit']} edge(s) refit, "
               f"{len(report['vertices_moved'])} vertex(es) moved onto their edges")
    if report["faces_past_surface"]:
        raise GeometryError(
            f"PREP.FIX_INEXACT_EDGES: {', '.join(report['faces_past_surface'][:5])} of {base.Label} run past the end "
            f"of their surface: refine united the faces on both sides of a closed surface's seam, and that part "
            f"lies on extrapolated geometry. Rebuild the feature without refine; nothing was changed.")
    if report["wide_vertices"]:
        gaps = "; ".join(f"{w['vertex']} at {w['at']}: an edge ends {w['gap_mm']:g} mm away"
                         for w in report["wide_vertices"][:5])
        raise GeometryError(
            f"PREP.FIX_INEXACT_EDGES: edges of {base.Label} do not meet ({gaps}): a real gap, not an inexact "
            f"edge. Close it with PREP.SEW, or rebuild the feature that made it; nothing was changed.")
    if result is None or result.isNull() or not valid_in_own_frame(result):
        raise GeometryError(
            f"PREP.FIX_INEXACT_EDGES: recomputing the tolerances of {base.Label} does not leave a valid "
            f"shape ({numbers}); nothing was changed.")
    from ..direct import stack  # noqa: PLC0415
    stack.mark_valid(result)  # BUG-3222: the review, _recompute and the record read this gate (13 s each on vents50)
    if (not report["vertices_moved"] and report["max_tolerance_after_mm"] >= report["max_tolerance_before_mm"] * 0.5
            and valid_in_own_frame(before)):
        raise NothingToChange(
            f"PREP.FIX_INEXACT_EDGES: nothing to change -- the tolerances of {base.Label} are already what its "
            f"geometry needs ({numbers}); nothing was committed.")
    # No curve or surface moves; a moved vertex now sits on the edge ends that define it, and how far it is
    # from the farthest of them is the deviation (the source's own edges, not its corrupt vertex, are the truth).
    deviation = 0.0
    for move in report["vertices_moved"]:
        moved = result.Vertexes[int(move["vertex"][len("Vertex"):]) - 1]
        deviation = max(deviation, vertex_gap(result, moved))
    ctx.warnings.append(f"PREP.FIX_INEXACT_EDGES: {numbers}")
    _governed(
        ctx,
        base,
        result,
        tolerance,
        "PREP.FIX_INEXACT_EDGES",
        name="ExactEdges",
        deviation=round(deviation, 9),
        findings=[],
        notes=[numbers],
        exact=True,
    )


def _orient_shape(shape):
    """Make face orientation consistent and outward.

    The previous implementation called ``shape.fixSolid()``, which is not a
    method of ``Part.Shape`` -- so every input carrying a solid raised
    ``AttributeError`` and the operation could not correct anything. It also
    never addressed orientation at all: ``removeSplitter`` merges coplanar
    faces and leaves normals exactly as it found them.

    Two things actually have to happen:

    1. ``fix`` runs OCCT's ``ShapeFix_Shape``, which repairs per-face
       orientation within a shell.
    2. A boundary can still be *consistently* inside-out, which ``fix`` will
       not touch because nothing about it is locally inconsistent. OCCT's
       convention is outward normals, so a closed boundary enclosing a
       negative volume is exactly that case and is reversed wholesale.

    Both steps are structural: the point set is untouched, which is why the
    caller may declare ``STRUCTURAL_ONLY`` with zero deviation.
    """
    try:
        shape.fix(0.0, 0.0, 0.0)
    except Exception as exc:  # noqa: BLE001 - reported, not swallowed
        raise GeometryError(f"PREP.ORIENT_FIX: {exc}") from exc

    # Only meaningful for a closed boundary; an open shell's volume is not a
    # quantity you can take the sign of.
    try:
        closed = bool(shape.Solids) or bool(
            shape.Shells and all(s.isClosed() for s in shape.Shells)
        )
        if closed and shape.Volume < 0:
            shape.reverse()
    except Exception:  # noqa: BLE001 - orientation stays as ShapeFix left it
        pass

    try:
        return shape.removeSplitter()
    except Exception:  # noqa: BLE001 - merging is optional, orientation is not
        return shape


# ------------------------------------------------------------ defeaturing


def _same_cylinder(a, b) -> bool:
    """Whether two cylindrical faces lie on one cylinder (same axis line and radius)."""
    sa, sb = a.Surface, b.Surface
    if abs(sa.Radius - sb.Radius) > 1e-6 or abs(abs(sa.Axis.dot(sb.Axis)) - 1.0) > 1e-9:
        return False
    offset = sb.Center - sa.Center
    return (offset - sa.Axis * offset.dot(sa.Axis)).Length < 1e-6


def _full_turn(shape, face) -> bool:
    """Whether `face`, with its coaxial same-radius siblings, closes 360 degrees.

    That is what makes a cylinder a bore or a boss rather than a round: a blend
    spans less than a half turn between its two supports. A bore split into two
    half faces (common in STEP) still closes, so siblings are summed.
    """
    turn = 0.0
    for other in shape.Faces:
        if type(other.Surface).__name__ == "Cylinder" and _same_cylinder(face, other):
            u0, u1, _v0, _v1 = other.ParameterRange
            turn += u1 - u0
    return turn >= 2.0 * math.pi - 1e-6


def _hole_kind(shape, face) -> str:
    """"blind" or "through": is there material beyond either end of the bore?

    Probed on the axis at 0.25r, 0.5r, r and 2r past each end, so a drill-point
    cone (~0.6r deep) still reads as a closed end. Limitation: a through hole
    whose exit faces another wall of the same body within 2r reads as blind.
    """
    surface = face.Surface
    axis, centre, radius = surface.Axis, surface.Center, surface.Radius
    positions = [(v.Point - centre).dot(axis) for v in face.Vertexes] or [0.0]
    ends = ((min(positions), -1.0), (max(positions), 1.0))
    for position, sign in ends:
        for step in (0.25, 0.5, 1.0, 2.0):
            point = centre + axis * (position + sign * step * radius)
            try:
                if contains(shape, point, 1e-6, True):
                    return "blind"
            except Exception:  # noqa: BLE001 - an unclassifiable end is open
                continue
    return "through"


def _cylindrical_holes(
    shape, max_diameter_mm: float | None = None, *, keep_through: bool = False,
    hole_type: str = "any",
) -> list[int]:
    """Holes (10.1, 10.2): concave cylinders that close a full turn (IB-03).

    Concavity alone used to decide it, so a concave round (an inside-corner
    fillet, a slot end) was "filled" as if it were a hole. A partial cylinder
    is a round, and PREP.DEFEATURE.FILLET's to remove. `keep_through` leaves
    through passages -- bores that can carry flow -- in place.
    """
    from ..direct.stack import _is_internal  # noqa: PLC0415

    if hole_type not in HOLE_TYPES:
        raise input_error(GeometryError(f"hole_type must be one of {HOLE_TYPES}, got {hole_type!r}"))
    if keep_through and hole_type == "any":
        hole_type = "blind"  # keep_through is the older spelling of "blind holes only"
    found = []
    for index, face in enumerate(shape.Faces, start=1):
        surface = face.Surface
        if type(surface).__name__ != "Cylinder":
            continue
        if not _is_internal(face) or not _full_turn(shape, face):
            continue
        if max_diameter_mm is not None and surface.Radius * 2.0 > max_diameter_mm:
            continue
        if hole_type != "any" and _hole_kind(shape, face) != hole_type:
            continue
        found.append(index)
    return found


#: Which holes a defeature selects: all of them, blind ones only, or through ones only.
HOLE_TYPES = ("any", "blind", "through")


#: How "similar holes" are found: same diameter and kind anywhere, or only the picked hole's pattern.
SIMILAR_BY = ("size", "pattern")
#: Two hole axes closer than this (mm) are one hole position when matching a pattern.
_PATTERN_TOL_MM = 1e-5


def _pattern_holes(shape, indices: list[int]) -> list[int]:
    """`indices` plus the other holes of each picked hole's pattern (BUG-1021).

    A pattern is a bolt circle (`direct.relations`: equal holes equally spaced on one circle) or a
    lattice: a row of equal steps, or a grid of two, among holes of the same diameter, kind and axis
    direction, grown from the picked hole one step at a time. A picked hole in no pattern stays
    alone. Holes of the same size elsewhere on the part are not taken, unlike similar_by=size.
    """
    from ..direct import relations as rel  # noqa: PLC0415

    def key(face):
        surface = face.Surface
        return (round(surface.Radius, 6), _hole_kind(shape, face))

    def foot(face):
        surface = face.Surface
        a, c = surface.Axis, surface.Center
        return c - a * c.dot(a)

    candidates = _similar_holes(shape, indices)
    model = rel.model_of_shape(shape)
    out = set(indices)
    for index in indices:
        face = shape.Faces[index - 1]
        if type(face.Surface).__name__ != "Cylinder":
            continue
        cyl = model.cyl(index)
        pattern = model.pattern_of(cyl.id) if cyl is not None else None
        if pattern is not None:
            out.update(f for m in pattern.members for f in model.cylinders[m].faces)
            continue
        axis = face.Surface.Axis
        mine = key(face)
        holes: list = []  # [(foot, [face indices])] of the same size, kind and axis direction
        for j in candidates:
            other = shape.Faces[j - 1]
            if key(other) != mine or abs(abs(other.Surface.Axis.dot(axis)) - 1.0) > 1e-9:
                continue
            f = foot(other)
            for entry in holes:
                if (entry[0] - f).Length <= _PATTERN_TOL_MM:
                    entry[1].append(j)
                    break
            else:
                holes.append((f, [j]))

        def at(point):
            return next((h for h in holes if (h[0] - point).Length <= _PATTERN_TOL_MM), None)

        start = at(foot(face))
        if start is None:
            continue
        steps = []  # primitive steps from the picked hole with their row length
        for h in holes:
            if h is start:
                continue
            d = h[0] - start[0]
            if at(start[0] + d * 0.5) is not None:
                continue  # not a primitive step: a hole sits halfway
            count, k = 1, 1
            while at(start[0] + d * k) is not None:
                count, k = count + 1, k + 1
            k = 1
            while at(start[0] - d * k) is not None:
                count, k = count + 1, k + 1
            steps.append((count, d))
        steps = [st for st in steps if st[0] >= 3]
        if not steps:
            continue
        steps.sort(key=lambda st: (-st[0], st[1].Length))
        lattice = [steps[0][1]]
        for count, d in steps[1:]:
            if d.cross(lattice[0]).Length > 1e-9 * d.Length * lattice[0].Length:
                lattice.append(d)
                break
        seen, todo = {id(start)}, [start]
        while todo:
            h = todo.pop()
            out.update(h[1])
            for d in lattice:
                for sign in (1.0, -1.0):
                    n = at(h[0] + d * sign)
                    if n is not None and id(n) not in seen:
                        seen.add(id(n))
                        todo.append(n)
    return sorted(out)


def _similar_holes(shape, indices: list[int]) -> list[int]:
    """`indices` plus every other full-turn hole of the same diameter and kind (blind/through)."""
    from ..direct.stack import _is_internal  # noqa: PLC0415

    wanted = set()
    for i in indices:
        face = shape.Faces[i - 1]
        if type(face.Surface).__name__ == "Cylinder" and _full_turn(shape, face):
            wanted.add((round(face.Surface.Radius, 6), _hole_kind(shape, face)))
    out = set(indices)
    for index, face in enumerate(shape.Faces, start=1):
        if type(face.Surface).__name__ != "Cylinder" or not _is_internal(face) or not _full_turn(shape, face):
            continue
        if (round(face.Surface.Radius, 6), _hole_kind(shape, face)) in wanted:
            out.add(index)
    return sorted(out)


def _hole_features(shape, indices: list[int]) -> list[dict]:
    """What each selected hole face is, for the record (IB-03)."""
    features = []
    for index in indices:
        face = shape.Faces[index - 1]
        if type(face.Surface).__name__ != "Cylinder":
            features.append({"face": index, "kind": type(face.Surface).__name__.lower()})
            continue
        features.append(
            {
                "face": index,
                "kind": _hole_kind(shape, face) if _full_turn(shape, face) else "partial_cylinder",
                "diameter_mm": round(face.Surface.Radius * 2.0, 9),
            }
        )
    return features


def _defeature_tolerance(params, size_mm: float) -> tuple[Tolerance, str]:
    """The budget a defeature runs under, and where it came from (IB-03).

    The default is DECLARED_TOLERANCE, no longer UNBOUNDED. Removing a feature
    of size s legitimately moves the wall by up to s (a plug of radius r reads
    ~r), so with no `max_deviation` the declared ceiling is that size -- the
    threshold the user gave (`max_diameter`/2, `max_radius`), else the largest
    selected feature -- plus the working tolerance. What exceeds it is refused
    with the geometry unchanged. `policy=unbounded` remains the explicit way
    past it; `structural_only` still refuses any movement.
    """
    tolerance = tolerance_from_params(params)
    if tolerance.policy is not RepairPolicy.DECLARED_TOLERANCE:
        return tolerance, "policy"
    if tolerance.maximum_mm is not None:
        return tolerance, "max_deviation"
    return (
        Tolerance(
            policy=tolerance.policy,
            working_mm=tolerance.working_mm,
            maximum_mm=round(size_mm + tolerance.working_mm, 9),
        ),
        "feature_size",
    )


def _defeature_report(ctx, base, operation, features, tolerance, source, deviation, **extra) -> None:
    """Attach what was classified and removed, and under which budget."""
    ctx.artifacts.append(
        OperationArtifact(
            kind="defeature_features",
            payload={
                "operation": operation,
                "target": base.Name,
                "features": features,
                "deviation_mm": deviation,
                "deviation_method": "material_difference" if deviation is not None else "volume_cube_root",
                "budget_source": source,
                "ceiling_mm": tolerance.ceiling_mm,
                **extra,
            },
        )
    )
    through = [f for f in features if f.get("kind") == "through"]
    if through:
        ctx.warnings.append(
            f"{operation}: {len(through)} selected hole(s) are through passages "
            f"(faces {', '.join(str(f['face']) for f in through)}); filling them "
            f"closes a path flow could take. Pass keep_through=true to keep them."
        )


def _remove_faces(shape, indices: list[int]):
    """Rebuild a solid without the listed faces, letting OCCT close it.

    Two strategies, in this order:

    1. **Sew the remainder.** Cheap and exact whenever the surrounding faces
       already meet once the feature is gone -- a through hole, a removable
       boss. It cannot *extend* a trimmed neighbour, so it is not sufficient
       in general.
    2. **Defeature.** ``Shape.defeaturing`` does extend trimmed neighbours,
       which is the only way a fillet can be removed at all: dropping a blend
       face leaves two surfaces that stop short of each other, and no amount
       of sewing closes that. This is why 9.2 lists "surface extension and
       trimming" as a repair capability.

    Sewing is tried first so that every case which already passed keeps its
    existing result; defeaturing only runs where sewing failed.

    The defeaturing guard matters: ``defeaturing`` does not raise on a feature
    it cannot recognise, it silently returns the input. Accepting that would
    report a removal that removed nothing, so the result is taken only when it
    is a valid solid with strictly fewer faces.
    """
    import Part  # noqa: PLC0415

    faces = [shape.Faces[i - 1] for i in indices]
    drop = {f.hashCode() for f in faces}
    keep = [f for f in shape.Faces if f.hashCode() not in drop]
    if not keep:
        raise GeometryError("removing every face would leave nothing")

    shell = Part.Shell(keep)
    shell.sewShape()
    if shell.isClosed():
        return solid_from_shell(shell)

    try:
        healed = shape.defeaturing(faces)
    except Exception:  # noqa: BLE001 - unsupported feature; fall through
        healed = None
    if (
        healed is not None
        and not healed.isNull()
        and healed.isValid()
        and healed.Solids
        and len(healed.Faces) < len(shape.Faces)
    ):
        return healed.Solids[0] if len(healed.Solids) == 1 else healed

    raise GeometryError(
        "the surrounding faces cannot extend to close the opening. 10.3 "
        "permits reporting failure; try removing fewer features."
    )


def _flatten_step(shape, index: int):
    """Remove the thin planar wall `index` of a step by levelling the step (BUG-452).

    A step wall joins two parallel terraces; there is no extension of the terraces
    that closes it, so one terrace is moved onto the other: the raised terrace
    is cut down (the step was a ledge) or the lower one is built up (it was a
    notch), whichever moves less material. The result must be one valid solid
    with fewer faces; otherwise the step is reported as not removable.
    """
    face = shape.Faces[index - 1]
    if type(face.Surface).__name__ != "Plane":
        raise GeometryError("the face is not a flat step wall")
    wall = face.normalAt(*[(a + b) / 2.0 for a, b in zip(face.ParameterRange[::2], face.ParameterRange[1::2])])
    terraces = [f for f in shape.Faces
                if not f.isSame(face) and type(f.Surface).__name__ == "Plane"
                and any(e.isSame(g) for e in f.Edges for g in face.Edges)]
    options = []
    for i, upper in enumerate(terraces):
        for lower in terraces[i + 1:]:
            nu = upper.normalAt(*[(a + b) / 2.0 for a, b in zip(upper.ParameterRange[::2], upper.ParameterRange[1::2])])
            nl = lower.normalAt(*[(a + b) / 2.0 for a, b in zip(lower.ParameterRange[::2], lower.ParameterRange[1::2])])
            if abs(nu.dot(nl) - 1.0) > 1e-9 or abs(nu.dot(wall)) > 1e-6:
                continue
            drop = (lower.CenterOfMass - upper.CenterOfMass).dot(nu)
            if abs(drop) < 1e-12:
                continue
            # `upper` stands proud of `lower` when `lower` lies below it along its outward normal.
            high, low = (upper, lower) if drop < 0.0 else (lower, upper)
            n = nu
            height = abs(drop)
            options.append((high, low, n, height))
    candidates = []
    for high, low, n, height in options:
        try:
            candidates.append(shape.cut(high.extrude(n * (-height))))   # level the raised terrace down
        except Exception:  # noqa: BLE001 - try the other way
            pass
        try:
            candidates.append(shape.fuse(low.extrude(n * height)))      # build the lower terrace up
        except Exception:  # noqa: BLE001
            pass
    best = None
    for cand in candidates:
        cand = cand.removeSplitter()
        if not cand.isValid() or len(cand.Solids) != len(shape.Solids) or len(cand.Faces) >= len(shape.Faces):
            continue
        moved = abs(cand.Volume - shape.Volume)
        if best is None or moved < best[0]:
            best = (moved, cand)
    if best is None:
        raise GeometryError("the step cannot be levelled: no terrace pair on either side of it "
                            "could be moved onto the other")
    return best[1]


def _remove_or_flatten(shape, indices: list[int]):
    """`_remove_faces`; step walls it cannot remove are levelled instead (BUG-452)."""
    try:
        return _remove_faces(shape, indices).removeSplitter()
    except GeometryError as first:
        keys = [(shape.Faces[i - 1].CenterOfMass, shape.Faces[i - 1].Area) for i in indices]
        current = shape
        for centre, area in keys:
            hit = next((n for n, f in enumerate(current.Faces, start=1)
                        if abs(f.Area - area) <= 1e-9 * max(area, 1.0)
                        and f.CenterOfMass.distanceToPoint(centre) <= 1e-7), None)
            if hit is None:
                continue  # merged away by an earlier level
            try:
                current = _flatten_step(current, hit)
            except GeometryError:
                raise first from None
        return current


def _plug_for(face):
    """Build the solid that fills one cylindrical hole face.

    The plug spans the face's own extent along the cylinder axis. Flush, not
    padded: an overlong plug protrudes and becomes a boss.
    """
    import Part  # noqa: PLC0415

    surface = face.Surface
    axis = surface.Axis
    centre = surface.Center
    positions = [(v.Point - centre).dot(axis) for v in face.Vertexes] or [0.0]
    low, high = min(positions), max(positions)
    # `Vector.multiply` mutates IN PLACE and returns self, so `axis.multiply(low)`
    # used to destroy `axis` before it was handed to makeCylinder as the plug's
    # direction. For a bore drilled downwards -- which is every hole CAD.HOLE
    # produces, since it places its tool at origin - axis*depth/2 -- `low` is
    # negative, so the direction flipped and the plug was built outside the
    # part entirely.
    #
    # That failure was invisible to a volume check: the misplaced plug displaces
    # exactly as much as the bore removed, so V matched the golden while the
    # hole was still there and the result had two solids. `axis * low` leaves
    # `axis` alone.
    base = centre + axis * low
    height = high - low
    if height <= 1e-9:
        raise GeometryError(
            f"the hole face has no extent along its axis ({height:.3g} mm); "
            f"it may be degenerate"
        )
    return Part.makeCylinder(surface.Radius, height, base, axis)


def _same_hole_patch(a, b, tol: float = 1e-6) -> bool:
    """True when two faces are the same cylindrical patch (the hole of an identical duplicate solid)."""
    try:
        if type(b.Surface).__name__ != "Cylinder":
            return False
        return (abs(a.Surface.Radius - b.Surface.Radius) <= tol
                and abs(a.Area - b.Area) <= 1e-6 * max(a.Area, 1.0)
                and a.CenterOfMass.distanceToPoint(b.CenterOfMass) <= tol)
    except Exception:  # noqa: BLE001 - a face that cannot be compared is not a duplicate
        return False


def _fill_holes(shape, indices: list[int]):
    """Fill cylindrical holes by fusing their plugs.

    Returns the healed shape. Raises if a named face is not a cylinder, because
    a plug is only meaningful for one.
    """
    import Part  # noqa: PLC0415

    result = shape.copy()
    # BUG-610: a compound of touching solids must stay that many bodies. Fusing a plug into the
    # whole compound welds the touching solids into one, so each plug is fused into the solid that
    # owns the hole face and the solids are rebuilt as a compound.
    # BUG-451: a loose face beside a solid (an unreferenced duplicate face) makes the same
    # whole-compound fuse fail with "Null shape", so it is carried through untouched.
    in_solid = [sf for s in shape.Solids for sf in s.Faces]
    loose = [f.copy() for f in shape.Faces if not any(f.isSame(sf) for sf in in_solid)]
    multi = len(shape.Solids) > 1 or bool(loose)
    solids = [s.copy() for s in shape.Solids] if multi else []
    for index in indices:
        face = shape.Faces[index - 1]
        if type(face.Surface).__name__ != "Cylinder":
            raise GeometryError(
                f"Face{index} is a {type(face.Surface).__name__}, not a "
                f"cylinder; only cylindrical holes can be filled by plugging. "
                f"Use DIRECT.FILL.FACE_SET for other faces."
            )
        if multi:
            owner = next((k for k, s in enumerate(shape.Solids)
                          if any(f.isSame(face) for f in s.Faces)), None)
            if owner is None:
                raise GeometryError(
                    f"Face{index} belongs to none of the {len(solids)} solids; "
                    f"nothing was filled.")
            plug = _plug_for(face)
            solids[owner] = solids[owner].fuse(plug)
            # BUG-781: an identical duplicate solid carries the same hole; each solid that has a
            # coincident cylindrical face is plugged too (Auto-Prep removes true duplicates first).
            for k, other in enumerate(shape.Solids):
                if k != owner and any(_same_hole_patch(face, f) for f in other.Faces):
                    solids[k] = solids[k].fuse(plug)
        else:
            result = result.fuse(_plug_for(face))

    if multi:
        solids = [s.removeSplitter() for s in solids]
        if sum(len(s.Solids) for s in solids) != len(shape.Solids):
            raise GeometryError(
                f"filling the hole(s) changed the body count of {len(shape.Solids)} solids; "
                f"the plug may collide with a neighbouring body. Nothing was changed.")
        result = Part.makeCompound(solids + loose)
    else:
        result = result.removeSplitter()
    if not result.isValid() or not result.Solids:
        raise GeometryError(
            "filling the hole(s) produced an invalid solid; the plug may "
            "collide with adjacent geometry"
        )
    return result


def _protected_faces(base, shape=None) -> tuple[list[dict], set[int]]:
    """The body's protected entries and which of `shape`'s faces they are."""
    entries = protect.read(base)
    return entries, protect.protected_indices(base.Shape if shape is None else shape, entries)


def _refuse_protected_faces(operation: str, base, indices, entries, protected) -> None:
    """An explicit face list that names a protected face is refused, located."""
    hit = sorted(set(int(i) for i in indices) & protected)
    if not hit:
        return
    shape = base.Shape
    where = "; ".join(
        f"Face{i} = " + protect.describe(protect.signature(shape.Faces[i - 1], f"Face{i}"))
        for i in hit)
    raise ProtectedRefusal(
        f"{operation}: refused -- {where} of {base.Label} is in the protected set, so it "
        f"cannot be edited. Nothing was changed. Remove it from the set "
        f"(PREP.PROTECT action=remove) or leave it out of this edit."
    )


def _drop_protected(indices, protected, ctx, operation: str) -> tuple[list[int], list[int]]:
    """Implicitly selected faces minus the protected ones, and what was held back."""
    kept = [i for i in indices if i not in protected]
    held = [i for i in indices if i in protected]
    if held:
        ctx.warnings.append(
            f"{operation}: {len(held)} matching face(s) left alone because they are protected "
            f"(faces {', '.join(str(i) for i in held)})."
        )
    return kept, held


def defeature_hole(ctx: HandlerContext) -> None:
    """PREP.DEFEATURE.HOLE (10.1).

    Selects holes (full-turn concave cylinders) by `max_diameter`, or takes
    explicit `faces`; `keep_through=true` keeps through passages. Runs under a
    declared budget (`_defeature_tolerance`), not an unbounded one.
    """
    base = _object(ctx, str(_require(ctx, "target")))
    params = ctx.command.params

    faces = params.get("faces")
    limit = params.get("max_diameter")
    if faces:
        indices = [int(f) for f in faces]
        missing = [f for f in indices if not 1 <= f <= len(base.Shape.Faces)]
        if missing:  # BUG-264 NEW-3: Face999999 leaked an IndexError
            raise input_error(GeometryError(
                f"PREP.DEFEATURE.HOLE: {base.Name} has {len(base.Shape.Faces)} faces; no face {missing}"))
    else:
        indices = _cylindrical_holes(
            base.Shape, to_mm(limit) if limit else None,
            keep_through=bool(params.get("keep_through", False)),
            hole_type=str(params.get("hole_type") or "any"),
        )
    if faces and params.get("similar"):
        similar_by = str(params.get("similar_by") or "size")
        if similar_by not in SIMILAR_BY:
            raise input_error(GeometryError(f"similar_by must be one of {SIMILAR_BY}, got {similar_by!r}"))
        if similar_by == "pattern":  # BUG-1021: only the picked hole's bolt circle / row / grid
            indices = _pattern_holes(base.Shape, indices)
        else:
            indices = _similar_holes(base.Shape, indices)  # R4-B4: every like hole

    entries, protected = _protected_faces(base)
    held: list[int] = []
    if faces:
        _refuse_protected_faces("PREP.DEFEATURE.HOLE", base, indices, entries, protected)
    else:
        indices, held = _drop_protected(indices, protected, ctx, "PREP.DEFEATURE.HOLE")

    if not indices:
        raise NothingToDo(
            "PREP.DEFEATURE.HOLE: no holes matched"
            + (f" ({len(held)} protected hole(s) were left alone)" if held else "")
            + ". Pass faces=[n, ...], or max_diameter to select by size."
        )

    result = _fill_holes(base.Shape, indices)
    features = _hole_features(base.Shape, indices)
    size = to_mm(limit) / 2.0 if limit and not faces else max(
        [f.get("diameter_mm", 0.0) / 2.0 for f in features] or [0.0]
    )
    tolerance, source = _defeature_tolerance(params, size)
    deviation = _material_deviation(base.Shape, result)
    _defeature_report(ctx, base, "PREP.DEFEATURE.HOLE", features, tolerance, source, deviation,
                      protected_skipped=held)
    _governed(
        ctx, base, result, tolerance, "PREP.DEFEATURE.HOLE", name="Defeatured",
        deleted=[f"Face{i}" for i in indices], deviation=deviation,
    )


def _blend_radius(face) -> float | None:
    """The constant cross-section radius of a candidate round face."""
    surface = face.Surface
    kind = type(surface).__name__
    if kind in ("Cylinder", "Sphere"):
        return float(surface.Radius)
    if kind == "Toroid":
        return float(surface.MinorRadius)
    return None


def _tangent_neighbours(shape, index: int, face_index: dict) -> set[int]:
    """Faces meeting face `index` tangentially (G1) along a shared edge."""
    import Part  # noqa: PLC0415

    face = shape.Faces[index - 1]
    found: set[int] = set()
    for edge in face.Edges:
        if getattr(edge, "Degenerated", False):
            continue
        point = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
        for other in shape.ancestorsOfType(edge, Part.Face):
            other_index = face_index.get(other.hashCode())
            if other_index is None or other_index == index:
                continue
            try:
                n1 = face.normalAt(*face.Surface.parameter(point))
                n2 = other.normalAt(*other.Surface.parameter(point))
            except Exception:  # noqa: BLE001 - no normal, no tangency claim
                continue
            if abs(n1.dot(n2)) > 0.999:
                found.add(other_index)
    return found


def _blend_chains(shape) -> list[list[int]]:
    """Round faces, grouped into chains of connected blends (IB-03).

    A blend has a constant cross-section (cylinder, torus, sphere), is tangent
    to at least two neighbours (its supports), and -- for a cylinder -- spans
    less than a half turn. A full-turn cylinder is a bore or a boss and is
    never a blend, which is what stopped "remove rounds up to r" deleting a
    bore of radius r. Blends that share an edge form one chain.
    """
    faces = list(shape.Faces)
    face_index = {face.hashCode(): i for i, face in enumerate(faces, start=1)}
    blends = []
    for index, face in enumerate(faces, start=1):
        if _blend_radius(face) is None:
            continue
        if type(face.Surface).__name__ == "Cylinder":
            u0, u1, _v0, _v1 = face.ParameterRange
            if u1 - u0 >= math.pi - 1e-6 or _full_turn(shape, face):
                continue
        if len(_tangent_neighbours(shape, index, face_index)) >= 2:
            blends.append(index)

    # Union blends that share an edge.
    edges = {i: {e.hashCode() for e in faces[i - 1].Edges} for i in blends}
    chains: list[list[int]] = []
    unassigned = list(blends)
    while unassigned:
        chain = [unassigned.pop(0)]
        grown = True
        while grown:
            grown = False
            for other in list(unassigned):
                if any(edges[other] & edges[member] for member in chain):
                    chain.append(other)
                    unassigned.remove(other)
                    grown = True
        chains.append(sorted(chain))
    return chains


def defeature_fillet(ctx: HandlerContext) -> None:
    """PREP.DEFEATURE.FILLET (10.1).

    By `max_radius`, whole blend chains are removed when every member is within
    the radius; a chain with any larger member is kept and reported, because
    removing half a chain leaves a step. Explicit `faces` that are a full-turn
    cylinder (a bore or boss) are refused: that is not a round.
    """
    base = _object(ctx, str(_require(ctx, "target")))
    params = ctx.command.params
    shape = base.Shape

    faces = params.get("faces")
    limit = params.get("max_radius")
    skipped: list[dict] = []
    if faces:
        faces = [int(f) for f in faces]
        missing = [f for f in faces if not 1 <= f <= len(shape.Faces)]
        if missing:  # BUG-264 NEW-3: Face999999 leaked an IndexError
            raise input_error(GeometryError(
                f"PREP.DEFEATURE.FILLET: {base.Name} has {len(shape.Faces)} faces; no face {missing}"))
        _refuse_protected_faces("PREP.DEFEATURE.FILLET", base, faces, *_protected_faces(base))
        for index in faces:
            face = shape.Faces[index - 1]
            if type(face.Surface).__name__ == "Cylinder" and _full_turn(shape, face):
                raise GeometryError(
                    f"PREP.DEFEATURE.FILLET: Face{index} is a full cylindrical "
                    f"bore or boss, not a round. Use PREP.DEFEATURE.HOLE for holes."
                )
    else:
        if limit is None:
            raise GeometryError(
                "PREP.DEFEATURE.FILLET: pass faces=[n, ...] or max_radius. "
                "Artifact 1 records that chain detection is incomplete on "
                "variable blends, so the faces are not guessed."
            )
        radius_mm = to_mm(limit)
        faces = []
        _entries, protected = _protected_faces(base)
        for chain in _blend_chains(shape):
            radii = [_blend_radius(shape.Faces[i - 1]) for i in chain]
            if protected & set(chain):
                skipped.append({"chain": chain, "radii_mm": radii, "reason": "chain touches a protected face"})
            elif all(r <= radius_mm + 1e-9 for r in radii):
                faces.extend(chain)
            elif any(r <= radius_mm + 1e-9 for r in radii):
                skipped.append({"chain": chain, "radii_mm": radii, "reason": "chain has a larger member"})

    if not faces:
        raise NothingToDo("PREP.DEFEATURE.FILLET: no fillet faces matched")

    result = _remove_faces(shape, faces)
    features = [
        {"face": i, "kind": "blend", "radius_mm": _blend_radius(shape.Faces[i - 1])}
        for i in faces
    ]
    size = to_mm(limit) if limit is not None and not params.get("faces") else max(
        [f["radius_mm"] or 0.0 for f in features] or [0.0]
    )
    tolerance, source = _defeature_tolerance(params, size)
    deviation = _material_deviation(shape, result)
    _defeature_report(
        ctx, base, "PREP.DEFEATURE.FILLET", features, tolerance, source, deviation,
        skipped_chains=skipped,
    )
    if skipped:
        ctx.warnings.append(
            f"PREP.DEFEATURE.FILLET: {len(skipped)} blend chain(s) kept because a "
            f"member exceeds the radius; removing part of a chain leaves a step."
        )
    _governed(
        ctx, base, result, tolerance, "PREP.DEFEATURE.FILLET", name="FilletRemoved",
        deleted=[f"Face{f}" for f in faces], deviation=deviation,
    )


def _area_mm2(quantity) -> float:
    """An area Quantity in mm²; a dimensionless value has always been read as mm²."""
    return to_mm2(quantity)


def default_small_area_mm2(shape) -> float:
    """PREP.REMOVE_SMALL's default ``min_area`` for this shape, in mm^2 (BUG-357).

    ``diagnose.RELATIVE_SHORT_EDGE`` x diagonal x diagonal: the area of a face as
    long as the model and as thin as the short-edge threshold, so what Check
    Geometry reports as a short edge is what this removes.  The old absolute
    1e-6 mm^2 is the floor; no real model has a face under it.  This only picks
    the default -- an explicit ``min_area`` is used as given, and the deviation
    budget still bounds what removing a face may move.
    """
    try:
        diagonal = float(shape.BoundBox.DiagonalLength) if shape.Faces else 0.0
    except Exception:  # noqa: BLE001 - an empty shape has no box
        diagonal = 0.0
    return max(diagnose.SLIVER_AREA_MM2, diagnose.RELATIVE_SHORT_EDGE * diagonal * diagonal)


def remove_small(ctx: HandlerContext) -> None:
    """PREP.REMOVE_SMALL (10.1, 10.2): drop sliver faces.

    Faces by ``min_area``; short edges by ``min_edge`` (collapsed to a vertex); ``min_feature``
    is the one number that sets both (area = its square, edge = itself).  The old docstring
    claimed short edges before anything here handled them; since wave D1 ``min_edge`` does,
    through `repair_extra.collapse_short_edges`, and ``min_edge`` alone leaves faces untouched.
    """
    base = _object(ctx, str(_require(ctx, "target")))
    params = ctx.command.params
    tolerance = tolerance_from_params(params)

    # Wave D1 (R4-B6, R4-m3, R4-m16, R4-m59): one "minimum feature" number sets both the face-area
    # and the edge-length criterion; `min_edge` alone collapses short edges and leaves faces alone.
    feature_mm = to_mm(params["min_feature"]) if params.get("min_feature") is not None else None
    edge_mm = to_mm(params["min_edge"]) if params.get("min_edge") is not None else feature_mm
    area_limit = params.get("min_area")
    if area_limit is not None:
        limit_mm2 = _area_mm2(area_limit)
    elif feature_mm is not None:
        limit_mm2 = feature_mm * feature_mm
    elif edge_mm is not None:
        limit_mm2 = None  # the edge path only
    else:
        limit_mm2 = default_small_area_mm2(base.Shape)

    # BUG-1330: obj.Shape wraps a new TopoShape on every read, so `source is not base.Shape` was
    # always true and a no-sliver run fell through to the generic "nothing to change" refusal.
    original = source = base.Shape
    # A2-08: `faces` limits the face pass to these faces of the target (PREP.FIX's per-instance fix);
    # the other small faces are left alone, so a merge that would swallow one of them is not taken.
    only_keys = None
    if params.get("faces") is not None:
        only = params["faces"]
        only = [int(i) for i in (only if isinstance(only, (list, tuple)) else [only])]
        bad = [i for i in only if not 1 <= i <= len(original.Faces)]
        if bad:
            raise input_error(GeometryError(
                f"PREP.REMOVE_SMALL: {base.Name} has faces 1..{len(original.Faces)}; no face {bad[0]}"))
        only_keys = _face_keys(original, only)
    edge_measured = None
    if edge_mm is not None:
        from . import repair_extra  # noqa: PLC0415

        if tolerance.policy is RepairPolicy.DECLARED_TOLERANCE and tolerance.maximum_mm is None:
            # Collapsing an edge of length L moves a vertex by at most L: that is the budget.
            tolerance = Tolerance(policy=tolerance.policy, working_mm=tolerance.working_mm,
                                  maximum_mm=max(tolerance.working_mm, edge_mm))
        collapsed = repair_extra.collapse_short_edges(base.Shape, edge_mm)
        short_before = sum(1 for e in base.Shape.Edges if e.Length < edge_mm
                           and not getattr(e, "Degenerated", False))
        if collapsed.isNull() or not collapsed.isValid():
            if params.get("min_edge") is not None or limit_mm2 is None:
                raise GeometryError(f"PREP.REMOVE_SMALL: collapsing edges shorter than {edge_mm} mm "
                                    f"left an invalid shape; nothing was changed")
            # min_feature drives both criteria: the face pass below still runs.
            ctx.warnings.append(
                f"PREP.REMOVE_SMALL: edges shorter than {edge_mm} mm could not be collapsed "
                f"without invalidating the shape; the small faces are removed instead.")
        else:
            if len(collapsed.Edges) < len(base.Shape.Edges):
                source = collapsed
            elif limit_mm2 is None:
                raise NothingToDo(
                    f"PREP.REMOVE_SMALL: no edge of {base.Name} can be collapsed at {edge_mm} mm"
                    + (f" ({short_before} short edge(s) are structural)" if short_before else ""))
            ctx.artifacts.append(OperationArtifact(kind="short_edge_report", payload={
                "min_edge_mm": edge_mm, "edges_before": len(base.Shape.Edges),
                "edges_after": len(source.Edges), "short_edges_before": short_before,
                "collapsed": len(base.Shape.Edges) - len(source.Edges)}))
            edge_measured = _material_deviation(base.Shape, source) if source is not original else None
            if limit_mm2 is None:
                _governed(ctx, base, source, tolerance, "PREP.REMOVE_SMALL", name="Simplified",
                          deviation=edge_measured)
                return

    slivers = [
        index
        for index, face in enumerate(source.Faces, start=1)
        if face.Area < limit_mm2
    ]
    outside_keys = []
    if only_keys is not None:
        allowed = set(_locate_faces(source, only_keys))
        outside_keys = _face_keys(source, [i for i in slivers if i not in allowed])
        slivers = [i for i in slivers if i in allowed]
    entries, protected = _protected_faces(base, source)
    held = [i for i in slivers if i in protected]
    slivers = [i for i in slivers if i not in protected]
    if held:
        ctx.warnings.append(
            f"PREP.REMOVE_SMALL: {len(held)} small face(s) left alone because they are "
            f"protected (faces {', '.join(str(i) for i in held)})."
        )
    if not slivers:
        if source is not original:  # the edge collapse already changed the shape
            _governed(ctx, base, source, tolerance, "PREP.REMOVE_SMALL", name="Simplified",
                      deviation=edge_measured)
            return
        raise NothingToDo(
            f"PREP.REMOVE_SMALL: no faces smaller than {limit_mm2} mm^2 in "
            f"{base.Name}" + (f" outside the protected set ({len(held)} left alone)" if held else "")
        )

    # Coplanar slivers merge into their neighbours structurally. A sliver that
    # is not coplanar (a thin step) survives that, so it is removed as a face
    # set and its neighbours extended, within the deviation budget. What cannot
    # be removed is reported, never claimed (TI-E-006): with no merge either,
    # the operation refuses.
    split = source.copy().removeSplitter()
    if outside_keys and len(_locate_faces(split, outside_keys)) < len(outside_keys):
        split = source.copy()  # the merge would swallow a small face left alone (A2-08)
    shape = split
    measured = edge_measured if source is not original else None
    split_protected = protect.protected_indices(split, entries) | set(_locate_faces(split, outside_keys))
    remaining = [
        index
        for index, face in enumerate(split.Faces, start=1)
        if face.Area < limit_mm2 and index not in split_protected
    ]
    if remaining:
        try:
            candidate = _remove_or_flatten(split, remaining)
            candidate_protected = (protect.protected_indices(candidate, entries)
                                   | set(_locate_faces(candidate, outside_keys)))
            if any(face.Area < limit_mm2 and index not in candidate_protected
                   for index, face in enumerate(candidate.Faces, start=1)):
                raise GeometryError("faces below the threshold remain after removal")
            if outside_keys and len(_locate_faces(candidate, outside_keys)) < len(outside_keys):
                raise GeometryError("removing them would also remove or change a small face left alone")
            # BUG-452: how far the wall moved, measured; the cube root of the volume change
            # (the fallback when the booleans fail) badly overstates a thin step.
            moved_measured = _material_deviation(split, candidate)
            moved = (moved_measured if moved_measured is not None
                     else abs(candidate.Volume - split.Volume) ** (1.0 / 3.0))
            ceiling = tolerance.ceiling_mm
            if ceiling is not None and moved > ceiling + 1e-12:
                raise GeometryError(
                    f"removing them moves geometry by about {moved:.3g} mm, over "
                    f"the {ceiling:.3g} mm maximum deviation"
                )
            shape = candidate
            measured = (moved_measured if edge_measured is None or moved_measured is None
                        else max(moved_measured, edge_measured))
        except GeometryError as exc:
            if len(split.Faces) == len(source.Faces):
                raise GeometryError(
                    f"PREP.REMOVE_SMALL: {len(remaining)} face(s) below "
                    f"{limit_mm2} mm^2 could not be removed: {exc}"
                ) from exc
            ctx.warnings.append(
                f"PREP.REMOVE_SMALL: coplanar slivers merged, but {len(remaining)} "
                f"face(s) below {limit_mm2} mm^2 were kept: {exc}"
            )
    _governed(
        ctx, base, shape, tolerance, "PREP.REMOVE_SMALL", name="Simplified",
        deleted=[f"Face{i}" for i in slivers], deviation=measured,
    )


_RULE_PARAMS = (
    ("hole_mm", "max_hole_diameter"), ("round_mm", "max_round_radius"),
    ("chamfer_mm", "max_chamfer_width"), ("step_mm", "max_step_height"),
    ("boss_mm", "max_boss_diameter"), ("protrusion_mm", "max_protrusion_height"),
    ("emboss_mm", "max_emboss_depth"),
)


def defeature_rules_from_params(params) -> dict:
    """The matcher's `rules` dict (mm / mm^2) from PREP.DEFEATURE.RULE's params."""
    rules: dict = {"sense": params.get("feature_sense") or "any",
                   "keep_through": bool(params.get("keep_through", False)),
                   "hole_type": params.get("hole_type") or "any"}
    if params.get("size") is not None:
        # R4-C4: one size for every feature type (a diameter for holes and bosses, half of it as a
        # radius for rounds, a width/height/depth for the rest); an explicit rule below wins.
        size = to_mm(params["size"])
        rules.update(hole_mm=size, round_mm=size / 2.0, chamfer_mm=size, step_mm=size,
                     boss_mm=size, protrusion_mm=size, emboss_mm=size)
    for key, name in _RULE_PARAMS:
        if params.get(name) is not None:
            rules[key] = to_mm(params[name])
    if params.get("min_face_area") is not None:
        rules["area_mm2"] = to_mm2(params["min_face_area"])  # BUG-264 NEW-6: an area unit, or mm^2
    if params.get("min_aspect_ratio") is not None:
        rules["aspect"] = float(params["min_aspect_ratio"])
    return rules


def _face_keys(shape, indices) -> list[tuple]:
    return [(shape.Faces[i - 1].CenterOfMass, shape.Faces[i - 1].Area) for i in indices]


def _locate_faces(shape, keys) -> list[int]:
    """Indices in `shape` of the faces earlier steps recorded by centre and area (merged ones drop out)."""
    found = []
    for centre, area in keys:
        hit = next((n for n, f in enumerate(shape.Faces, start=1)
                    if abs(f.Area - area) <= 1e-9 * max(area, 1.0)
                    and f.CenterOfMass.distanceToPoint(centre) <= 1e-7), None)
        if hit is not None:
            found.append(hit)
    return found


def defeature_rule(ctx: HandlerContext) -> None:
    """PREP.DEFEATURE.RULE (10.2, 10.3; CF-3).

    One tool, many rule types: holes, rounds, chamfers, steps, bosses, protrusions
    (height), emboss (depth), aspect and area, optionally convex- or concave-only
    (`feature_sense`).  `plan_only` stops after the plan -- the matched features and the
    face count they would remove -- without touching the model.

    10.3 is explicit that automatic defeaturing must "report failures
    individually rather than failing the complete batch without explanation."
    So each rule is applied and reported separately: one failing rule does not
    discard the rest, and the user learns which one failed and why.
    """
    from . import defeature_rules  # noqa: PLC0415

    base = _object(ctx, str(_require(ctx, "target")))
    shape = base.Shape
    params = ctx.command.params
    rules = defeature_rules_from_params(params)
    if not any(k in rules for k in ("hole_mm", "round_mm", "chamfer_mm", "step_mm", "boss_mm",
                                    "protrusion_mm", "emboss_mm", "aspect", "area_mm2")):
        raise GeometryError(
            "PREP.DEFEATURE.RULE: no rules given. Pass size (one number for every feature type), max_hole_diameter, max_round_radius, "
            "max_chamfer_width, max_step_height, max_boss_diameter, max_protrusion_height, "
            "max_emboss_depth, min_aspect_ratio and/or min_face_area."
        )
    try:
        rows = defeature_rules.plan(shape, rules)
    except ValueError as exc:
        raise GeometryError(f"PREP.DEFEATURE.RULE: {exc}") from exc

    # R4-m7: every candidate feature, so a pick list can show and highlight them; the ones whose
    # faces are in `exclude_faces` are left alone.
    exclude = {int(i) for i in (params.get("exclude_faces") or [])}
    candidates = [
        {"id": n, "rule": row["rule"], "faces": list(group), "excluded": bool(set(group) & exclude)}
        for n, (row, group) in enumerate(((r, g) for r in rows for g in r["groups"]), start=1)
    ]
    if exclude:
        for row in rows:
            row["groups"] = [g for g in row["groups"] if not set(g) & exclude]
            row["faces"] = sorted({f for g in row["groups"] for f in g})
            row["matched"] = len(row["groups"])
    outcomes = [{k: v for k, v in row.items() if k != "groups"} for row in rows]
    matched_faces = sorted({f for row in rows for f in row["faces"]})
    entries, protected = _protected_faces(base)
    held: set[int] = set()
    for row in rows:
        kept = []
        for group in row["groups"]:
            if set(group) & protected:
                held |= set(group) & protected
            else:
                kept.append(group)
        row["groups"] = kept
    if held:
        ctx.warnings.append(
            f"PREP.DEFEATURE.RULE: {len(held)} matching face(s) left alone because they are protected "
            f"(faces {', '.join(str(i) for i in sorted(held))})."
        )
    removable = sorted({f for row in rows for g in row["groups"] for f in g})

    # 10.3: preview affected features and allow per-feature exclusion. In
    # dry-run the plan is the whole result -- nothing is removed.
    ctx.artifacts.append(
        OperationArtifact(
            kind="defeature_plan",
            payload={
                "target": base.Name,
                "rules": outcomes,
                "total_faces": len(matched_faces),
                "faces_to_remove": len(removable),
                "faces_before": len(shape.Faces),
                "protected_held": sorted(held),
                "candidates": candidates,
                "plan_only": bool(params.get("plan_only", False)),
            },
        )
    )
    if params.get("plan_only"):
        return  # the plan is the answer; nothing is applied
    # A dry run used to stop at the plan. The Facade rolls a dry run back
    # whole, so running on measures what the rule would really do (deviation,
    # volume, what is left over) -- the review III.4(3) asks for.
    if not matched_faces:
        raise NothingToDo(
            "PREP.DEFEATURE.RULE: no features matched any rule; nothing to do"
        )
    if not removable:
        raise NothingToDo(
            "PREP.DEFEATURE.RULE: every matched feature is protected "
            f"({len(held)} left alone); nothing to do"
        )

    current = shape
    removed_faces: list[int] = []
    failures: list[dict] = []
    for row in rows:
        is_hole = row["rule"] == "hole_diameter_below_threshold"

        def apply(on, faces):
            return _fill_holes(on, faces) if is_hole else _remove_or_flatten(on, faces)

        groups = [g for g in row["groups"] if g]
        if not groups:
            continue
        located = [(g, _locate_faces(current, _face_keys(shape, g))) for g in groups]
        located = [(g, loc) for g, loc in located if loc]
        if not located:
            continue
        try:
            current = apply(current, sorted({i for _g, loc in located for i in loc}))
            removed_faces.extend(f for g, _loc in located for f in g)
            continue
        except GeometryError as whole:
            reason = str(whole)
        if len(located) == 1:
            failures.append({"rule": row["rule"], "faces": located[0][0], "reason": reason})
            continue
        for group, _loc in located:  # one bad feature must not discard the rest (10.3)
            now = _locate_faces(current, _face_keys(shape, group))
            if not now:
                continue
            try:
                current = apply(current, now)
                removed_faces.extend(group)
            except GeometryError as exc:
                failures.append({"rule": row["rule"], "faces": group, "reason": str(exc)})
    if not removed_faces:
        if ctx.dry_run:
            return  # the plan above is the preview; there is no result to review
        # 10.3: explain, per rule, rather than failing the batch silently.
        raise GeometryError(
            f"PREP.DEFEATURE.RULE: {failures[0]['reason'] if failures else 'nothing could be removed'} "
            f"Rules matched: " + "; ".join(f"{o['rule']}={o['matched']}" for o in outcomes)
        )

    done = set(removed_faces)
    hole_faces = sorted({f for row in rows if row["rule"] == "hole_diameter_below_threshold"
                         for g in row["groups"] for f in g if f in done})
    features = _hole_features(shape, hole_faces)
    for row in rows:
        if row["rule"] == "hole_diameter_below_threshold":
            continue
        for g in row["groups"]:
            features.extend({"face": f, "kind": row["rule"].split("_")[0]} for f in g if f in done)
    size = max([rules.get("hole_mm", 0.0) / 2.0, rules.get("boss_mm", 0.0) / 2.0]
               + [rules.get(k, 0.0) for k in ("round_mm", "chamfer_mm", "step_mm", "protrusion_mm", "emboss_mm")]
               + [f.get("diameter_mm", 0.0) / 2.0 for f in features])
    tolerance, source = _defeature_tolerance(params, size)
    deviation = _material_deviation(shape, current)
    _defeature_report(ctx, base, "PREP.DEFEATURE.RULE", features, tolerance, source, deviation,
                      protected_skipped=sorted(held), failed=failures,
                      faces_before=len(shape.Faces), faces_after=len(current.Faces),
                      faces_removed=len(shape.Faces) - len(current.Faces))
    if failures:
        ctx.warnings.append(
            f"PREP.DEFEATURE.RULE: {len(failures)} feature group(s) could not be removed and were kept: "
            + "; ".join(f"{f['rule']} faces {f['faces']} ({f['reason'][:60]})" for f in failures[:3])
        )
    _governed(
        ctx, base, current, tolerance, "PREP.DEFEATURE.RULE", name="RuleDefeatured",
        deleted=[f"Face{i}" for i in sorted(done)], deviation=deviation,
    )


def _signature_payload(signature) -> dict:
    """Serialise the same stable face evidence used by reconciliation.

    A raw ``FaceN`` is only an address inside one revision.  It is useful to a
    naming command running immediately after this operation, but it is not
    identity evidence by itself: OCCT is free to reorder faces while sewing a
    shell or constructing a solid.  Pair the address with FoamCAD's persisted
    geometric signature so the artifact states both *where* the cap is in this
    revision and *why* that address was selected.
    """
    from ..semantic.region import signature_hash  # noqa: PLC0415

    return {
        "content_hash": signature_hash(signature),
        "surface_type": signature.surface_type.value,
        "area_mm2": signature.area,
        "centroid_mm": list(signature.centroid),
        "normal": list(signature.normal) if signature.normal is not None else None,
        "radius_mm": signature.radius,
        "loop_count": signature.loop_count,
        "edge_count": signature.edge_count,
        "edge_lengths_mm": list(signature.edge_lengths),
        "parent_body": signature.parent_body,
        "neighbor_hashes": list(signature.neighbor_hashes),
    }


def _opening_cap_artifact(ctx: HandlerContext, result_obj, cap_faces, tolerance: Tolerance):
    """Record the created caps without assuming that OCCT appended them.

    ``Part.Shell``/``sewShape`` may return the same geometry in a different
    topological order.  Match each constructed cap back to the final result by
    exact coincident area, require a unique result face, and attach the same
    stable signature that semantic reconciliation persists.  Ambiguity is
    reported in the artifact rather than guessed; the GUI refuses automatic
    cap naming unless every cap has this evidence.
    """
    from ..facade.dispatch import document_signatures  # noqa: PLC0415

    document = _doc(ctx)
    signatures = document_signatures(document) or {}
    result_faces = list(result_obj.Shape.Faces)
    used: set[int] = set()
    resolved = []
    unresolved = []

    for source_index, cap_face in enumerate(cap_faces, start=1):
        cap_area = float(cap_face.Area)
        # The common operation is exact for coincident planar faces.  The
        # small numerical allowance covers OCCT's area reporting, not a fuzzy
        # spatial search: a partial overlap or a larger coplanar wall cannot
        # pass both equal-area checks.
        area_tolerance = max(1.0e-7, abs(cap_area) * 1.0e-9)
        # A filled (BSpline) cap is re-trimmed when sewn, so the result face's
        # own area drifts slightly; the exact common-area check still applies.
        candidate_tolerance = area_tolerance
        if type(cap_face.Surface).__name__ != "Plane":
            candidate_tolerance = max(area_tolerance, abs(cap_area) * 1.0e-5)
        matches = []
        for result_index, candidate in enumerate(result_faces, start=1):
            if result_index in used:
                continue
            candidate_area = float(candidate.Area)
            if abs(candidate_area - cap_area) > candidate_tolerance:
                continue
            try:
                common_area = float(cap_face.common(candidate).Area)
            except Exception:  # noqa: BLE001 - failure is unresolved evidence
                continue
            if abs(common_area - cap_area) <= area_tolerance:
                matches.append((result_index, common_area))

        if len(matches) != 1:
            unresolved.append(
                {
                    "source_opening": source_index,
                    "area_mm2": round(cap_area, 9),
                    "reason": (
                        "no exact result-face match"
                        if not matches
                        else f"ambiguous: {len(matches)} exact result-face matches"
                    ),
                }
            )
            continue

        result_index, common_area = matches[0]
        reference = f"Face{result_index}"
        member = f"{document.Name}#{result_obj.Name}.{reference}"
        signature = signatures.get(member)
        if signature is None:
            unresolved.append(
                {
                    "source_opening": source_index,
                    "area_mm2": round(cap_area, 9),
                    "reason": "result face has no stable geometric signature",
                }
            )
            continue

        used.add(result_index)
        resolved.append(
            {
                "source_opening": source_index,
                "object": result_obj.Name,
                "subelement": reference,
                "member": member,
                "signature": _signature_payload(signature),
                "evidence": {
                    "method": "unique_exact_coincident_area",
                    "common_area_mm2": round(common_area, 9),
                    "area_tolerance_mm2": area_tolerance,
                    "working_tolerance_mm": tolerance.working_mm,
                },
            }
        )

    # Name numbering must not inherit OCCT's face order or Part.sortEdges'
    # iteration order.  Geometry supplies a deterministic order instead.
    resolved.sort(
        key=lambda item: (
            tuple(item["signature"]["centroid_mm"]),
            item["signature"]["area_mm2"],
            item["signature"]["content_hash"],
        )
    )
    for ordinal, item in enumerate(resolved, start=1):
        item["ordinal"] = ordinal

    complete = len(resolved) == len(cap_faces) and not unresolved
    ctx.artifacts.append(
        OperationArtifact(
            kind="opening_caps",
            payload={
                "schema": "foamcad.opening-caps.v1",
                "target": result_obj.Name,
                "expected_count": len(cap_faces),
                "resolved_count": len(resolved),
                "complete": complete,
                "caps": resolved,
                "unresolved": unresolved,
                "identity_policy": (
                    "unique exact coincident geometry plus persisted geometric signature; "
                    "raw face order is never identity"
                ),
            },
        )
    )


def _filled_cap(edges, wire, tolerance: Tolerance):
    """A filled surface spanning a non-planar loop, or None if it is not sound.

    Valid, with area, and with every loop vertex on the cap's boundary within
    the working tolerance -- a patch that drifted off the opening would leave
    a gap the sewing below would then close silently.
    """
    import Part  # noqa: PLC0415

    try:
        face = Part.makeFilledFace(list(edges))
    except Exception:  # noqa: BLE001 - GeomPlate could not fit it
        return None
    if face.isNull() or not face.isValid() or face.Area <= 0.0:
        return None
    boundary = Part.makeCompound(face.Edges)
    allowance = max(tolerance.working_mm, 1e-6)
    for vertex in wire.Vertexes:
        if boundary.distToShape(vertex)[0] > allowance:
            return None
    return face


def cap_opening(ctx: HandlerContext) -> None:
    """PREP.CAP_OPENING (11.2): cap an opening with a planar face, or a
    filled surface where the loop is not planar (IB-07).

    16.4: a cap is construction geometry. It must not reach the mesher as a wall,
    so the record marks it and the object's intent says so.
    """
    import Part  # noqa: PLC0415

    base = _object(ctx, str(_require(ctx, "target")))
    tolerance = tolerance_from_params(ctx.command.params)

    free = diagnose._free_edges(base.Shape)
    if not free:
        raise GeometryError(
            f"PREP.CAP_OPENING: {base.Name} has no free edges, so it has no "
            f"opening to cap"
        )

    shape = base.Shape.copy()
    shape.sewShape(tolerance.working_mm)
    if shape.ShapeType == "Face":  # sewing a one-face shell returns the face
        shape = Part.Shell([shape])

    # Cap only the *opening* loops -- the wires formed by the free (naked) edges.
    # Iterating shape.Wires would also cap every existing face's own boundary,
    # producing overlapping faces and an invalid shell.
    # A hollow imported enclosure can be a compound of an open outer shell
    # and a closed inner shell. Compound has no getFreeEdges() method in the
    # native API, but its child shells do. Keep both shells: once the outer
    # opening is capped, Part.Solid accepts the closed multi-shell compound
    # and retains the internal void for CFD extraction.
    cap_faces, cap_kinds, report = _repair_extra.close_loops(shape, tolerance)
    rejected = report["unfittable"]

    if not cap_faces:
        raise GeometryError(
            "PREP.CAP_OPENING: no closed loop could be capped: planar faces and "
            f"filled surfaces both failed ({rejected} filled cap(s) rejected). "
            "The fallback is a manual patch."
        )

    shell = Part.Shell(list(shape.Faces) + cap_faces)
    shell.sewShape(tolerance.working_mm)
    result = solid_from_shell(shell) if shell.isClosed() else shell
    if _repair_extra.caps_clash(result, cap_faces, tolerance.working_mm):
        raise GeometryError("PREP.CAP_OPENING: the result would cut through itself, so nothing was changed. "
                            "Fill the openings one by one.")

    record = _governed(ctx, base, result, tolerance, "PREP.CAP_OPENING", name="Capped")
    result_obj = _doc(ctx).getObject(record.created[0])
    _opening_cap_artifact(ctx, result_obj, cap_faces, tolerance)
    ctx.artifacts[-1].payload["cap_kinds"] = cap_kinds
    filled = cap_kinds.count("filled")
    if filled:
        ctx.warnings.append(
            f"PREP.CAP_OPENING: {filled} opening(s) are not planar and were capped "
            f"with a filled (fitted) surface, not a plane."
        )
    warning = (
        f"{len(cap_faces)} cap face(s) created. Caps are construction geometry (16.4) and "
        f"must be named as inlets/outlets or excluded before publishing, not "
        f"published as walls."
    )
    # `_governed` has already emitted the operation record; keep both the
    # in-memory record and the command-result warning truthful.
    record.warnings.append(warning)
    ctx.warnings.append(warning)


# ------------------------------------------------------- document lifecycle
#
# 15.3's project and document command family. These are the only operations
# whose subject is the document itself rather than geometry in it.


def doc_create(ctx: HandlerContext) -> None:
    """DOC.CREATE (15.3): record the bound document as a project.

    The handler is handed its document; it never creates one, so it never renames one either (BUG-2969: over a
    session `name=X` relabelled whatever document the session was bound to). The document is created first --
    New Project in the GUI, `document_create name=X` over MCP -- and `name` must then be that document's display
    name (its Label, or its internal Name). Any other name is refused, not silently ignored (BUG-264 NEW-9).
    """
    doc = _doc(ctx)
    label = ctx.command.params.get("name")
    if label is not None and str(label) not in (doc.Label, doc.Name):
        raise input_error(GeometryError(
            f"DOC.CREATE records the document it runs on ({doc.Label!r}) as a project; it does not create or "
            f"rename a document, so name={str(label)!r} is refused and {doc.Label!r} is unchanged. To make a new "
            f"project named {str(label)!r}: document_create name={str(label)!r}, session_attach its session_id, "
            f"then DOC.CREATE (the GUI's New Project does the same)."))
    ctx.artifacts.append(
        OperationArtifact(
            kind="document",
            payload={"name": doc.Name, "label": doc.Label, "objects": len(doc.Objects)},
        )
    )


def revision_create(ctx: HandlerContext) -> None:
    """DOC.REVISION.CREATE (15.3, 16.5).

    The Facade already branches a child revision for every command, so this
    command's job is only to record an explicit, user-meaningful checkpoint --
    not to invent a second branching mechanism beside 16.5's.

    A checkpoint is also where the inherited body inventory is squared with
    the live document: bodies made by native tools never passed through a
    facade handler, and bodies removed natively are no longer there.
    """
    doc = ctx.document
    if doc is not None:
        from ..facade.dispatch import top_level_objects  # noqa: PLC0415

        present = {obj.Name for obj in getattr(doc, "Objects", ())}
        for name in [n for n in ctx.revision.body_inventory if n not in present]:
            del ctx.revision.body_inventory[name]
        for obj in top_level_objects(doc):
            shape = getattr(obj, "Shape", None)
            if (obj.Name not in ctx.revision.body_inventory and shape is not None
                    and not shape.isNull() and (shape.Solids or shape.Faces)):
                ctx.revision.body_inventory[obj.Name] = {
                    "type_id": obj.TypeId, "label": obj.Label,
                }
    ctx.artifacts.append(
        OperationArtifact(
            kind="revision",
            payload={
                "revision": str(ctx.revision.rev_id),
                "parent": str(ctx.revision.parent) if ctx.revision.parent else None,
                "label": str(ctx.command.params.get("label", "")),
            },
        )
    )


def revision_compare(ctx: HandlerContext) -> None:
    """DOC.REVISION.COMPARE (15.3, 16.2). Read-only.

    Compares body inventories and measurements, which is what 16.2 records per
    revision. A geometric diff needs the evaluated shapes of both revisions and
    is FC8's problem (14.3 step 9), not this command's.
    """
    ctx.artifacts.append(
        OperationArtifact(
            kind="revision_comparison",
            payload={
                "revision": str(ctx.revision.rev_id),
                "parent": str(ctx.revision.parent) if ctx.revision.parent else None,
                "bodies": sorted(ctx.revision.body_inventory),
                "measurements": dict(sorted(ctx.revision.measurements.items())),
            },
        )
    )


def doc_recompute(ctx: HandlerContext) -> None:
    """DOC.RECOMPUTE (Std_Refresh, MCP plan P3): rebuild what is marked for recompute.

    Nothing touched, nothing reported: a read-only call with no revision
    (READ_ONLY_OPERATIONS). Objects still invalid afterwards are listed, not
    refused -- a broken feature is the model's state, not this command's.
    """
    doc = _doc(ctx)
    stale = [obj.Name for obj in doc.Objects if "Touched" in obj.State or "Invalid" in obj.State]
    if stale:
        doc.recompute()
        ctx.modified.extend(EntityRef("object", name) for name in stale)
    from ..cad.handlers import _follow_derived  # noqa: PLC0415

    # BUG-523/524: derived profiles and limits follow a native edit, even when the document
    # was already recomputed before this command ran (nothing is stale by then).
    _follow_derived(ctx, doc)
    from ..cad.feature_repair import heal_lost_attachments, heal_lost_edges  # noqa: PLC0415

    for name, old, new, how in heal_lost_attachments(doc):  # BUG-4088: a sketch whose support face merged
        if EntityRef("object", name) not in ctx.modified:
            ctx.modified.append(EntityRef("object", name))
        ctx.warnings.append(f"{name}: its support face could not be found by name after the edit; re-attached to "
                            f"{how}: {', '.join(old)} -> {', '.join(new)}. Check the result, or re-attach it")
    for name, old, new, how in heal_lost_edges(doc):  # BUG-3612: a sketcher edit follows fillets as the facade does
        if EntityRef("object", name) not in ctx.modified:
            ctx.modified.append(EntityRef("object", name))
        ctx.warnings.append(f"{name}: its edges could not be found by name after the edit; re-attached by {how}: "
                            f"{', '.join(old)} -> {', '.join(new)}. Check the result, or re-pick its edges")
    invalid = [obj.Name for obj in doc.Objects if "Invalid" in obj.State]
    ctx.artifacts.append(OperationArtifact(kind="recompute", payload={"recomputed": stale, "invalid": invalid}))


HANDLERS = {
    "DOC.CREATE": doc_create,
    "DOC.RECOMPUTE": doc_recompute,
    # Validated here, run by foamcad.facade.history (ADR-MCP-002).
    **_HISTORY_HANDLERS,
    "DOC.REVISION.CREATE": revision_create,
    "DOC.REVISION.COMPARE": revision_compare,
    "DOC.IMPORT.STEP": import_step,
    "DOC.IMPORT.IGES": import_iges,
    "DOC.IMPORT.BREP": import_brep,
    "DOC.IMPORT.STL": import_stl,
    "DOC.IMPORT.OBJ": import_obj,
    "DOC.IMPORT.GLTF": import_gltf,
    "DOC.IMPORT.MESH": import_mesh,
    "PREP.ANALYZE": analyze,
    "PREP.HEAL": heal,
    "PREP.SEW": sew,
    "PREP.ORIENT_FIX": orient_fix,
    "PREP.REMOVE_DUPLICATES": remove_duplicates,
    "PREP.REMOVE_EXTRA_EDGES": remove_extra_edges,
    "PREP.FIX_INEXACT_EDGES": fix_inexact_edges,
    "PREP.SIMPLIFY": simplify,
    "PREP.MERGE_FACES": merge_faces,
    "PREP.REMOVE_SMALL": remove_small,
    "PREP.DEFEATURE.HOLE": defeature_hole,
    "PREP.DEFEATURE.FILLET": defeature_fillet,
    "PREP.DEFEATURE.RULE": defeature_rule,
    "PREP.CAP_OPENING": cap_opening,
    "PREP.MESH_TO_SOLID": mesh_to_solid,
}


def register_all(facade: Facade) -> list[str]:
    for operation_id, handler in HANDLERS.items():
        facade.register(operation_id, handler)
    return sorted(HANDLERS)


# Auto-Prep and the protected set are built from the handlers above, so they
# register last; `register_all` reads HANDLERS when it is called.
from . import auto as _auto  # noqa: E402

HANDLERS.update(_auto.HANDLERS)

# PREP.FILL_HOLES and PREP.FIX_TOPOLOGY (wave D1) live in repair_extra.py.
from . import repair_extra as _repair_extra  # noqa: E402

HANDLERS.update(_repair_extra.HANDLERS)

# PREP.WRAP.ENVELOPE (CF-5 / CR-13) lives in wrap.py; it needs the handlers' helpers above.
from . import wrap as _wrap  # noqa: E402

HANDLERS.update(_wrap.HANDLERS)
