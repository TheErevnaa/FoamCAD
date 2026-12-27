# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-7: symmetry-plane cut, periodic sector cut, midsurface extraction.

Three handlers that reduce a fluid domain (or a thin solid) the way a CFD analyst
reduces it before meshing:

  * `CFD.SYMMETRY_CUT` keeps one side of a plane and tags the new face
    `symmetry`: XY / XZ / YZ, or `Custom` with any `normal` (BUG-970). Applied
    twice (two planes) it makes a quarter.
  * `CFD.PERIODIC_SECTOR` keeps a `360/n` degree wedge about an axis and tags its
    two radial cut faces `periodic_side`, paired as a `periodic` interface whose
    rotation is recovered and checked by the same function the publish gate uses
    (`semantic.validate.periodic_transform`).
  * `CFD.MIDSURFACE` extracts the mid-plane patches of a thin-walled solid whose
    walls are pairs of parallel planar faces, extended to meet at junctions. Curved
    walls are a declared limit (see below), not guessed.

Both cuts are parametric: the result is a `Part::MultiCommon` of the domain and a
hidden half-space box / `Part::Cylinder` sector, so an upstream edit regenerates
the cut, and one undo removes it. The domain it consumed stays in the document
as an operand; named regions follow the faces through `ctx.lineage` (the cut's
own record of which old face became which new face), and the whole-volume region
follows through the consumer graph, exactly as after `CFD.SUBTRACT_OBSTACLE`.

Symmetry is a physics claim. By default each cut verifies the domain is mirror /
rotation symmetric (the volume of the shape not covered by its own image) and
refuses an asymmetric domain with the measured asymmetry; `verify_*=False`
means the caller asserts it.

**Midsurface limits (declared, tested).** OCCT has no midsurface. What is done
exactly: every pair of opposing parallel planar faces, thin by `THIN_RATIO`
(thickness at most a quarter of the patch's linear size) or by `max_thickness`,
gives the overlap of the two faces translated onto the mid plane. Junctions are
closed (BUG-971): a straight patch edge that stops at another wall is extended
in its own plane to that wall's mid plane, when the strip it adds lies inside
the solid, so the patches of an L or T section meet on the mid-plane line. Not
done: curved walls (a tube is refused) and variable thickness. Every skin area
no patch covers is reported as `uncovered_area_mm2`.
"""

from __future__ import annotations

import math

from ..cad.handlers import GeometryError, _doc, _foamcad, _object, _record, _recompute, _require
from ..cad.partdesign import bind_operand, member_frames, world_shape
from ..cad.units import to_deg, to_mm
from ..cad.volume import material_volume  # BUG-1860: a loose face must not enter a volume
from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..semantic.region import TopologicalEntityRef
from . import derived

#: Plane name -> axis index of its normal (the plane XZ has normal Y). `Custom` takes the
#: plane's `normal` [x, y, z]; its offset is the signed distance from the origin along it.
SYMMETRY_PLANES = ("XY", "XZ", "YZ", "Custom")
_PLANE_NORMAL = {"XY": 2, "XZ": 1, "YZ": 0}
KEEP_SIDES = ("positive", "negative")
PERIODIC_AXES = ("X", "Y", "Z")
_AXIS_VECTORS = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}

#: A mirror / rotation image may miss the domain by this fraction of its volume
#: before the domain is called asymmetric (OCCT boolean noise is ~1e-9).
SYMMETRY_TOL_REL = 1e-6
#: How close a face must sit to a cut plane, in mm, to be a face of the cut.
PLANE_TOL_MM = 1e-5
#: A wall is thin when its thickness is at most this fraction of sqrt(patch area).
THIN_RATIO = 0.25
#: Two normals are opposite / perpendicular within this (cosine).
_COS_TOL = 1e-6


def _unique_name(ctx: HandlerContext, base: str) -> str:
    """`base`, or `base 2`, `base 3`... whose export name no region uses yet."""
    from ..semantic.names import NameTriple  # noqa: PLC0415

    name, k = base, 1
    while ctx.regions.find_by_export_name(NameTriple.from_display(name).export_name) is not None:
        k += 1
        name = f"{base} {k}"
    return name


def _solid_target(ctx: HandlerContext):
    """The body `object` names and its shape where the model shows it."""
    obj = _object(ctx, str(_require(ctx, "object")))
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull() or not shape.Solids:
        raise GeometryError(f"{ctx.command.command_id}: {obj.Name} is not a solid body; "
                            f"a cut needs a closed volume")
    return obj, world_shape(obj)


def _operand(ctx: HandlerContext, obj):
    """(what the cut links for `obj`, the App::Part its result and its tool stand in, or None: the top level)."""
    from .handlers import _result_home  # noqa: PLC0415

    home = _result_home(obj)
    return bind_operand(ctx, obj, home), home


def _stand(tool, home, placement) -> None:
    """Put the cutting body `tool` at the world `placement`, held by `home`, so that the cut goes there as well."""
    if home is not None:
        home.Group = home.Group + [tool]
        placement = home.getGlobalPlacement().inverse().multiply(placement)
    tool.Placement = placement


def _choice(ctx: HandlerContext, key: str, table, default: str) -> str:
    raw = str(ctx.command.params.get(key, default))
    for entry in table:
        if entry.lower() == raw.lower():
            return entry
    raise GeometryError(f"{ctx.command.command_id}: unknown {key} {raw!r}; expected one of {list(table)}")


def _stage_region(ctx, name, role, faces, result_name):
    """SEM.SURFACE.CREATE over `faces` (1-based numbers of `result_name`); returns its sem_id."""
    from ..naming.handlers import surface_create  # noqa: PLC0415
    from .extraction_workflow import _stage  # noqa: PLC0415

    _stage(ctx, "SEM.SURFACE.CREATE", {
        "name": name, "role": role,
        "members": [f"{result_name}.Face{j}" for j in faces],
    }, surface_create)
    return [a for a in ctx.artifacts if a.kind == "semantic_region"][-1].payload["sem_id"]


def _follow_faces(ctx, old, old_shape, new, skip) -> None:
    """Record which face of `old` each face of `new` (except `skip`) lies wholly on."""
    from .handlers import _host_faces  # noqa: PLC0415

    doc = _doc(ctx).Name
    for j, face in enumerate(world_shape(new).Faces, start=1):
        if j in skip:
            continue
        for i in sorted(_host_faces(old_shape, face)):
            ctx.lineage.setdefault(
                str(TopologicalEntityRef(old.Name, f"Face{i}", doc)), []
            ).append(str(TopologicalEntityRef(new.Name, f"Face{j}", doc)))


def _helper_note(tool: str, result: str) -> str:
    """M7 D-B031-4: the cut leaves its hidden cutting body in the document, because the result is built from it."""
    return (f"{result} is cut by the hidden helper body {tool}; it stays in the document because {result} is "
            f"built from it (deleting it breaks {result}).")


def _hide(*objects) -> None:
    for obj in objects:
        try:
            obj.Visibility = False
        except Exception:  # noqa: BLE001, S110 - headless objects may have no view state
            pass


def _closed_solids(ctx, obj) -> None:
    shape = obj.Shape
    if not shape.Solids:
        raise GeometryError(
            f"{ctx.command.command_id}: the cut left no solid. The previous revision is preserved.")
    if not all(s.isClosed() for s in shape.Solids):
        raise GeometryError(
            f"{ctx.command.command_id}: the cut volume is not closed, so it has no inside.")


# ------------------------------------------------------------ symmetry cut


def symmetry_cut(ctx: HandlerContext) -> None:
    """CFD.SYMMETRY_CUT (CF-7): keep one side of a plane, tag the cut face."""
    FoamApp, Part = _foamcad(), __import__("Part")
    obj, shape = _solid_target(ctx)
    params = ctx.command.params
    plane = _choice(ctx, "plane", SYMMETRY_PLANES, "XZ")
    keep = _choice(ctx, "keep", KEEP_SIDES, "positive")
    offset = to_mm(params["offset"]) if params.get("offset") is not None else 0.0
    verify = params.get("verify_symmetry", True)
    if plane == "Custom":
        return _symmetry_cut_custom(ctx, obj, shape, keep, offset, verify)
    if params.get("normal") is not None:
        raise GeometryError(f"{ctx.command.command_id}: normal is for plane Custom; plane {plane} has "
                            f"its own normal")
    k = _PLANE_NORMAL[plane]
    axis = "XYZ"[k]
    box = shape.BoundBox
    lo, hi = getattr(box, axis + "Min"), getattr(box, axis + "Max")
    if not (lo + PLANE_TOL_MM < offset < hi - PLANE_TOL_MM):
        raise GeometryError(
            f"{ctx.command.command_id}: the {plane} plane at {axis}={offset:.6g} mm does not pass "
            f"through {obj.Name}, which spans {axis} {lo:.6g} to {hi:.6g} mm. Pick an offset inside.")
    if any(_in_plane(face, k, offset) for face in shape.Faces):
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Name} already has a face on {axis}={offset:.6g} mm; "
            f"that is a boundary, not a plane to cut. Choose another offset.")

    asymmetry = None
    if verify:
        normal = FoamApp.Vector(*[1.0 if i == k else 0.0 for i in range(3)])
        point = FoamApp.Vector(*[offset if i == k else 0.0 for i in range(3)])
        mirrored = shape.mirror(point, normal)
        asymmetry = material_volume(shape) - material_volume(shape.common(mirrored))
        if asymmetry > SYMMETRY_TOL_REL * material_volume(shape):
            raise GeometryError(
                f"{ctx.command.command_id}: {obj.Name} is not symmetric about {plane} at "
                f"{axis}={offset:.6g} mm: {asymmetry:.6g} mm3 ({asymmetry / material_volume(shape):.2%}) of its "
                f"volume has no mirror image, so cutting here would solve a different geometry. "
                f"Move the plane, or untick Verify the domain is symmetric to assert the symmetry yourself (verify_symmetry=False).")

    margin = box.DiagonalLength + 1.0
    mins = [getattr(box, a + "Min") - margin for a in "XYZ"]
    maxs = [getattr(box, a + "Max") + margin for a in "XYZ"]
    if keep == "positive":
        mins[k] = offset
    else:
        maxs[k] = offset
    doc = _doc(ctx)
    operand, home = _operand(ctx, obj)
    tool = doc.addObject("Part::Box", f"{obj.Name}_{plane}Plane")
    tool.Length, tool.Width, tool.Height = (maxs[i] - mins[i] for i in range(3))
    _stand(tool, home, FoamApp.Placement(FoamApp.Vector(*mins), FoamApp.Rotation()))
    _hide(tool)
    result = doc.addObject("Part::MultiCommon", str(params.get("name", "SymmetryHalf")))
    result.Shapes = [operand, tool]
    _recompute(ctx, result)
    _closed_solids(ctx, result)

    new = world_shape(result)
    removed = material_volume(shape) - material_volume(new)
    if removed <= 0.0:
        raise GeometryError(
            f"{ctx.command.command_id}: the plane removed nothing from {obj.Name}; "
            f"check keep={keep!r} and offset.")
    cut = [j for j, face in enumerate(new.Faces, start=1) if _in_plane(face, k, offset)]
    if not cut:
        raise GeometryError(f"{ctx.command.command_id}: the cut produced no face on the plane.")

    _record(ctx, tool)
    _record(ctx, result)
    ctx.warnings.append(_helper_note(tool.Name, result.Name))  # M7 D-B031-4
    ctx.modified.append(EntityRef("object", obj.Name))
    _hide(obj)
    _follow_faces(ctx, obj, shape, result, set(cut))
    sem_id = _stage_region(ctx, _unique_name(ctx, str(params.get("region_name", "Symmetry"))),
                           "symmetry", cut, result.Name)
    ctx.artifacts.append(OperationArtifact(kind="symmetry_cut", payload={
        "source": obj.Name, "result": result.Name, "plane": plane, "axis": axis,
        "offset_mm": offset, "keep": keep, "region": sem_id,
        "faces": [f"Face{j}" for j in cut],
        "cut_area_mm2": round(sum(new.Faces[j - 1].Area for j in cut), 6),
        "kept_volume_mm3": round(material_volume(new), 6), "removed_volume_mm3": round(removed, 6),
        "asymmetry_mm3": None if asymmetry is None else round(asymmetry, 9),
        "verified": bool(verify),
    }))
    ctx.warnings.append(
        f"{len(cut)} face(s) on {axis} = {offset:.6g} mm are tagged symmetry. FoamCAD "  # M7 D-B031-3: spaced, kept in the GUI
        + (f"checked the geometry is mirror-symmetric (asymmetry {asymmetry:.3g} mm3); "
           if verify else "did NOT check the geometry is symmetric (verify_symmetry=False); ")
        + "that the flow is symmetric is the analyst's call.")


def _plane_normal(ctx):
    """The unit `normal` of a Custom symmetry plane (BUG-970)."""
    raw = ctx.command.params.get("normal")
    if raw is None:
        raise GeometryError(f"{ctx.command.command_id}: plane Custom needs normal [x, y, z]")
    vec = [float(getattr(c, "value", c)) for c in raw]
    length = math.sqrt(sum(c * c for c in vec))
    if len(vec) != 3 or length < 1e-12:
        raise GeometryError(f"{ctx.command.command_id}: the plane normal {raw!r} is not a direction")
    return [c / length for c in vec]


def _on_custom_plane(face, n, offset: float) -> bool:
    """`face` lies in the plane {p : p . n = offset}: planar, and its vertices on it."""
    if type(face.Surface).__name__ != "Plane":
        return False
    points = [v.Point for v in face.Vertexes] or [face.CenterOfMass]
    return all(abs(p.x * n[0] + p.y * n[1] + p.z * n[2] - offset) < PLANE_TOL_MM for p in points)


def _symmetry_cut_custom(ctx, obj, shape, keep, offset, verify) -> None:
    """CFD.SYMMETRY_CUT about any plane: `normal` [x, y, z] and `offset` along it (BUG-970).

    Same contract as the axis-aligned cut: the plane must pass through the domain, the domain
    is verified mirror-symmetric unless the caller asserts it, the result is a parametric
    `Part::MultiCommon` with a half-space box (rotated onto the normal), and the cut faces are
    tagged `symmetry`.
    """
    FoamApp = _foamcad()
    n = _plane_normal(ctx)
    normal = FoamApp.Vector(*n)
    box = shape.BoundBox
    reach = [FoamApp.Vector(x, y, z).dot(normal) for x in (box.XMin, box.XMax)
             for y in (box.YMin, box.YMax) for z in (box.ZMin, box.ZMax)]
    label = [round(c, 6) for c in n]
    if not (min(reach) + PLANE_TOL_MM < offset < max(reach) - PLANE_TOL_MM):
        raise GeometryError(
            f"{ctx.command.command_id}: the plane with normal {label} at offset {offset:.6g} mm does "
            f"not pass through {obj.Name}'s box, which spans {min(reach):.6g} to {max(reach):.6g} mm "
            f"along that normal. Pick an offset inside.")
    if any(_on_custom_plane(face, n, offset) for face in shape.Faces):
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Name} already has a face on that plane; that is a "
            f"boundary, not a plane to cut. Choose another offset.")
    asymmetry = None
    if verify:
        mirrored = shape.mirror(normal * offset, normal)
        asymmetry = material_volume(shape) - material_volume(shape.common(mirrored))
        if asymmetry > SYMMETRY_TOL_REL * material_volume(shape):
            raise GeometryError(
                f"{ctx.command.command_id}: {obj.Name} is not symmetric about the plane with normal "
                f"{label} at offset {offset:.6g} mm: {asymmetry:.6g} mm3 "
                f"({asymmetry / material_volume(shape):.2%}) of its volume has no mirror image, so cutting here "
                f"would solve a different geometry. Move the plane, or untick Verify the domain is symmetric to "
                f"assert the symmetry yourself (verify_symmetry=False).")

    side = normal if keep == "positive" else normal * -1.0
    size = 2.0 * (box.DiagonalLength + 1.0)
    centre = box.Center
    foot = centre + normal * (offset - centre.dot(normal))  # the box's base is centred here, on the plane
    rotation = FoamApp.Rotation(FoamApp.Vector(0, 0, 1), side)
    doc = _doc(ctx)
    operand, home = _operand(ctx, obj)
    tool = doc.addObject("Part::Box", f"{obj.Name}_CustomPlane")
    tool.Length = tool.Width = tool.Height = size
    _stand(tool, home, FoamApp.Placement(foot + rotation.multVec(FoamApp.Vector(-size / 2, -size / 2, 0)),
                                         rotation))
    _hide(tool)
    result = doc.addObject("Part::MultiCommon", str(ctx.command.params.get("name", "SymmetryHalf")))
    result.Shapes = [operand, tool]
    _recompute(ctx, result)
    _closed_solids(ctx, result)

    new = world_shape(result)
    removed = material_volume(shape) - material_volume(new)
    if removed <= 0.0:
        raise GeometryError(
            f"{ctx.command.command_id}: the plane removed nothing from {obj.Name}; "
            f"check keep={keep!r} and offset.")
    cut = [j for j, face in enumerate(new.Faces, start=1) if _on_custom_plane(face, n, offset)]
    if not cut:
        raise GeometryError(f"{ctx.command.command_id}: the cut produced no face on the plane.")

    _record(ctx, tool)
    _record(ctx, result)
    ctx.warnings.append(_helper_note(tool.Name, result.Name))  # M7 D-B031-4
    ctx.modified.append(EntityRef("object", obj.Name))
    _hide(obj)
    _follow_faces(ctx, obj, shape, result, set(cut))
    sem_id = _stage_region(ctx, _unique_name(ctx, str(ctx.command.params.get("region_name", "Symmetry"))),
                           "symmetry", cut, result.Name)
    ctx.artifacts.append(OperationArtifact(kind="symmetry_cut", payload={
        "source": obj.Name, "result": result.Name, "plane": "Custom", "axis": None,
        "normal": [round(c, 12) for c in n],
        "offset_mm": offset, "keep": keep, "region": sem_id,
        "faces": [f"Face{j}" for j in cut],
        "cut_area_mm2": round(sum(new.Faces[j - 1].Area for j in cut), 6),
        "kept_volume_mm3": round(material_volume(new), 6), "removed_volume_mm3": round(removed, 6),
        "asymmetry_mm3": None if asymmetry is None else round(asymmetry, 9),
        "verified": bool(verify),
    }))
    ctx.warnings.append(
        f"{len(cut)} face(s) on the plane with normal {label} at {offset:.6g} mm are tagged symmetry. "
        f"FoamCAD "
        + (f"checked the geometry is mirror-symmetric (asymmetry {asymmetry:.3g} mm3); "
           if verify else "did NOT check the geometry is symmetric (verify_symmetry=False); ")
        + "that the flow is symmetric is the analyst's call.")


def _in_plane(face, k: int, value: float) -> bool:
    box = face.BoundBox
    axis = "XYZ"[k]
    return (abs(getattr(box, axis + "Min") - value) < PLANE_TOL_MM
            and abs(getattr(box, axis + "Max") - value) < PLANE_TOL_MM)


# ----------------------------------------------------------- periodic sector


def _axis_vector(ctx):
    FoamApp = _foamcad()
    raw = ctx.command.params.get("axis", "Z")
    if isinstance(raw, str):
        raw = _AXIS_VECTORS[_choice(ctx, "axis", PERIODIC_AXES, "Z")]
    vec = FoamApp.Vector(*[float(x) for x in raw])
    if vec.Length < 1e-9:
        raise GeometryError(f"{ctx.command.command_id}: the axis direction is the zero vector")
    vec.normalize()
    return vec


def _wrap(angle: float) -> float:
    """`angle` folded into (-180, 180]."""
    a = math.fmod(angle, 360.0)
    return a - 360.0 if a > 180.0 else (a + 360.0 if a <= -180.0 else a)


def periodic_sector(ctx: HandlerContext) -> None:
    """CFD.PERIODIC_SECTOR (CF-7): keep one 360/n degree wedge, pair its cut faces."""
    FoamApp, Part = _foamcad(), __import__("Part")
    from ..naming.handlers import interface_create  # noqa: PLC0415
    from ..semantic.pair_checks import side_signatures  # noqa: PLC0415
    from ..semantic.validate import (  # noqa: PLC0415
        PERIODIC_LENGTH_TOLERANCE, _match_under, _rotate, periodic_transform)
    from .extraction_workflow import _stage  # noqa: PLC0415

    obj, shape = _solid_target(ctx)
    params = ctx.command.params
    angle = to_deg(_require(ctx, "angle"))
    start = to_deg(params["start"]) if params.get("start") is not None else 0.0
    n = 360.0 / angle if angle > 0.0 else 0.0
    if not (0.0 < angle < 360.0) or abs(n - round(n)) > 1e-6 or round(n) < 2:
        raise GeometryError(
            f"{ctx.command.command_id}: a {angle:.6g} degree sector cannot repeat to a full turn; "
            f"360/angle must be a whole number of at least 2 (for example 120, 90, 60).")
    n = int(round(n))
    axis = _axis_vector(ctx)
    base = FoamApp.Vector(*[to_mm(v) for v in params.get("base") or (0, 0, 0)]) \
        if params.get("base") else FoamApp.Vector(0, 0, 0)

    verify = params.get("verify_periodicity", True)
    defect = None
    if verify:
        turned = shape.copy()
        turned.rotate(base, axis, angle)
        defect = material_volume(shape) - material_volume(shape.common(turned))
        if defect > SYMMETRY_TOL_REL * material_volume(shape):
            raise GeometryError(
                f"{ctx.command.command_id}: {obj.Name} is not periodic over {angle:.6g} degrees about "
                f"the axis: {defect:.6g} mm3 ({defect / material_volume(shape):.2%}) of its volume does not map "
                f"onto itself under that rotation. A periodic pair of a non-periodic domain solves "
                f"a different problem. Check the axis and angle, or pass verify_periodicity=False.")

    box = shape.BoundBox
    centre = box.Center
    along = (centre - base).dot(axis)
    foot = base + axis * along
    radius = 2.0 * (box.DiagonalLength + (centre - foot).Length) + 1.0
    rotation = FoamApp.Rotation(FoamApp.Vector(0, 0, 1), axis)
    ex = rotation.multVec(FoamApp.Vector(1, 0, 0))
    ey = axis.cross(ex)
    spin = FoamApp.Rotation(axis, start)
    full = spin.multiply(rotation)
    doc = _doc(ctx)
    operand, home = _operand(ctx, obj)
    tool = doc.addObject("Part::Cylinder", f"{obj.Name}_Sector")
    tool.Radius, tool.Height, tool.Angle = radius, 2.0 * radius, angle
    _stand(tool, home, FoamApp.Placement(foot - axis * radius, full))
    _hide(tool)

    def side_faces(solid_shape):
        found = {"A": [], "B": []}
        for j, face in enumerate(solid_shape.Faces, start=1):
            if not isinstance(face.Surface, Part.Plane):
                continue
            c = face.CenterOfMass - base
            u0, u1, v0, v1 = face.ParameterRange
            normal = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
            radial = c - axis * c.dot(axis)
            if (abs(normal.dot(axis)) > _COS_TOL or abs(normal.dot(c)) > PLANE_TOL_MM
                    or radial.Length < PLANE_TOL_MM):
                continue
            theta = math.degrees(math.atan2(radial.dot(ey), radial.dot(ex)))
            for label, target in (("A", start), ("B", start + angle)):
                if abs(_wrap(theta - target)) < 1e-6:
                    found[label].append(j)
        return found

    if any(side_faces(shape).values()):
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Name} already has a face on a sector cut plane "
            f"(start {start:.6g} or {start + angle:.6g} degrees); that is a boundary, not a plane to cut.")

    result = doc.addObject("Part::MultiCommon", str(params.get("name", "PeriodicSector")))
    result.Shapes = [operand, tool]
    _recompute(ctx, result)
    _closed_solids(ctx, result)
    new = world_shape(result)
    sides = side_faces(new)
    if n == 2 and (not sides["A"] or not sides["B"]):
        # D-B031-2: a domain through the axis gets one cut face across the diameter; a ring keeps two (M7 integration)
        raise GeometryError(
            f"{ctx.command.command_id}: a 180 degree sector puts both cut faces in one plane through the axis, "
            f"one face that cannot be split into a periodic pair. Use 120, 90, 60... degrees, or Symmetry Cut "
            f"for a half model.")
    if not sides["A"] or not sides["B"]:
        raise GeometryError(
            f"{ctx.command.command_id}: the sector left no cut face on "
            f"{'the start' if not sides['A'] else 'the end'} plane; does the sector reach the domain?")

    _record(ctx, tool)
    _record(ctx, result)
    ctx.warnings.append(_helper_note(tool.Name, result.Name))  # M7 D-B031-4
    ctx.modified.append(EntityRef("object", obj.Name))
    _hide(obj)
    _follow_faces(ctx, obj, shape, result, set(sides["A"]) | set(sides["B"]))
    base_name = str(params.get("region_name", "Periodic"))
    label = _unique_name(ctx, base_name + " A")
    stem = label[:-2]
    id_a = _stage_region(ctx, label, "periodic_side", sides["A"], result.Name)
    id_b = _stage_region(ctx, stem + " B", "periodic_side", sides["B"], result.Name)

    rev = ctx.revision.rev_id
    from ..semantic.ids import SemanticId  # noqa: PLC0415

    frames = member_frames(doc)
    sigs = [side_signatures(ctx.regions, SemanticId.parse(i), rev, frames) for i in (id_a, id_b)]
    # FoamMesh F3/F21: the pair is a conformal cyclic with the sector's own turn as its transform, the
    # periodic gate's tolerance and the sector count.
    side_area = sum(sig.area for sig in sigs[0])
    _stage(ctx, "SEM.INTERFACE.CREATE", {
        "name": f"{stem} pair", "side_a": id_a, "side_b": id_b, "kind": "cyclic",
        "transform": {"type": "rotational", "rotationCentre": [base.x, base.y, base.z],
                      "rotationAxis": [axis.x, axis.y, axis.z], "rotationAngleDegrees": angle},
        "match_tolerance": PERIODIC_LENGTH_TOLERANCE * side_area ** 0.5 if side_area > 0.0 else None,
        "sector_count": n if n >= 2 else None,
    }, interface_create)
    pair = [a for a in ctx.artifacts if a.kind == "interface_pair"][-1].payload["interface"]
    # The sector's own transform is known: a turn of `angle` about the axis. Check that it maps
    # every A face onto a B face (type, area, centroid, normal). The publish gate recovers a
    # transform from the faces alone, which for a half turn of two rectangles is also a
    # translation, so it is recorded next to this one rather than in its place.
    area = sum(sig.area for sig in sigs[0])
    axis_t, base_t, turn = (axis.x, axis.y, axis.z), (base.x, base.y, base.z), math.radians(angle)

    def rotate_point(p):
        r = _rotate(tuple(p[i] - base_t[i] for i in range(3)), axis_t, turn)
        return tuple(base_t[i] + r[i] for i in range(3))

    worst = _match_under(sigs[0], sigs[1], rotate_point, lambda v: _rotate(v, axis_t, turn),
                         PERIODIC_LENGTH_TOLERANCE * area ** 0.5) if area > 0.0 else None
    if worst is None:
        raise GeometryError(
            f"{ctx.command.command_id}: the two cut sides are not images of each other under a "
            f"{angle:.6g} degree turn about the axis (face by face: type, area, centroid, normal), "
            f"so the solver could not pair them. The previous revision is preserved.")
    transform = {"type": "rotation", "axis_point": [round(x, 9) for x in base_t],
                 "axis_direction": [round(x, 9) for x in axis_t], "angle_deg": angle,
                 "max_deviation": round(worst, 9)}
    gate = periodic_transform(*sigs)
    ctx.artifacts.append(OperationArtifact(kind="periodic_sector", payload={
        "source": obj.Name, "result": result.Name, "angle_deg": angle, "start_deg": start,
        "sectors": n, "axis": [axis.x, axis.y, axis.z], "side_a": id_a, "side_b": id_b,
        "interface": pair, "transform": transform, "gate_transform": gate,
        "faces_a": [f"Face{j}" for j in sides["A"]], "faces_b": [f"Face{j}" for j in sides["B"]],
        "kept_volume_mm3": round(material_volume(new), 6),
        "periodicity_defect_mm3": None if defect is None else round(defect, 9),
        "verified": bool(verify),
    }))
    ctx.warnings.append(
        f"{len(sides['A'])} + {len(sides['B'])} cut face(s) tagged periodic_side and paired "
        f"({transform['type']}, deviation {transform['max_deviation']:.3g} mm). {n} sectors make "
        f"the full turn; the periodic coupling itself is the solver's.")


# ---------------------------------------------------------------- midsurface


def midsurface(ctx: HandlerContext) -> None:
    """CFD.MIDSURFACE (CF-7): mid-plane patches of a planar-walled thin solid."""
    FoamApp, Part = _foamcad(), __import__("Part")
    obj, shape = _solid_target(ctx)
    params = ctx.command.params
    cap = to_mm(params["max_thickness"]) if params.get("max_thickness") is not None else None
    if cap is not None and cap <= 0.0:
        raise GeometryError(f"{ctx.command.command_id}: max_thickness must be positive, got {cap} mm")

    pairs, strips = midsurface_pairs(shape, cap)
    if not pairs:
        curved = sum(1 for f in shape.Faces if not isinstance(f.Surface, Part.Plane))
        planar = len(shape.Faces) - curved
        raise GeometryError(
            f"{ctx.command.command_id}: no thin wall of two parallel planar faces was found in "
            f"{obj.Name} ({planar} planar and {curved} non-planar face(s)). Midsurface "
            f"extraction here covers planar walls (flat plates, ribs, boxed sheets); curved walls "
            f"such as tubes and shells are a declared limit"
            + (f", and the largest thin wall ({cap:.6g} mm) may be too small." if cap is not None else "."))  # M7 D-B031-6

    patches = [f for p in pairs for f in p["faces"]]
    doc = _doc(ctx)
    result = doc.addObject("Part::Feature", str(params.get("name", "Midsurface")))
    result.Shape = Part.Compound(patches)
    derived.remember(result, "midsurface", [obj], cap)
    _recompute(ctx, result)
    _record(ctx, result)

    paired = {p["a"] for p in pairs} | {p["b"] for p in pairs}
    unpaired = []
    uncovered = 0.0
    for i, face in enumerate(shape.Faces, start=1):
        if i in paired:
            continue
        if _is_edge_face(face, pairs):
            continue
        unpaired.append(f"Face{i}")
        uncovered += face.Area
    for idx in paired:  # F-11-13: a face can be in several pairs, each covers a part of it
        covered = sum(p["area"] for p in pairs if idx in (p["a"], p["b"]))
        uncovered += max(shape.Faces[idx - 1].Area - covered, 0.0)

    first_patch = 1
    members = []
    pair_records = []
    for p in pairs:
        count = len(p["faces"])
        nums = list(range(first_patch, first_patch + count))
        members += nums
        pair_records.append({
            "source_a": f"{obj.Name}.Face{p['a']}", "source_b": f"{obj.Name}.Face{p['b']}",
            "thickness_mm": round(p["thickness"], 9), "area_mm2": round(p["area"], 6),
            "patches": [f"{result.Name}.Face{k}" for k in nums],
        })
        first_patch += count
    region_name = _unique_name(ctx, str(params.get("region_name", "Midsurface")))
    sem_id = _stage_region(ctx, region_name, "thin_wall", members, result.Name)

    directions = {tuple(round(c, 6) + 0.0 for c in (abs(p["normal"].x), abs(p["normal"].y), abs(p["normal"].z)))
                  for p in pairs}
    note = None
    if len(directions) > 1 and not strips:
        note = ("patches meeting at an angle were not extended: no patch edge stopping at another "
                "wall was found inside the solid, so expect a gap of about half a wall thickness at "
                "each junction.")
        ctx.warnings.append(note)
    ctx.artifacts.append(OperationArtifact(kind="midsurface", payload={
        "source": obj.Name, "result": result.Name, "region": sem_id, "pairs": pair_records,
        "patch_area_mm2": round(result.Shape.Area, 6), "uncovered_area_mm2": round(uncovered, 6),
        "unpaired_faces": unpaired, "junction_note": note, "junctions_closed": strips,
        "thin_ratio": THIN_RATIO, "max_thickness_mm": cap,
    }))
    ctx.warnings.append(_midsurface_summary(obj.Name, len(pairs), len(unpaired), uncovered))


def midsurface_pairs(shape, cap) -> tuple:
    """(the pairs of faces of the thin planar walls of `shape` with their patches, the number of strips added)."""
    import Part  # noqa: PLC0415

    planar = []
    for i, face in enumerate(shape.Faces, start=1):
        if isinstance(face.Surface, Part.Plane):
            u0, u1, v0, v1 = face.ParameterRange
            n = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
            planar.append((i, face, n, face.CenterOfMass))
    pairs = []
    for a in range(len(planar)):
        for b in range(a + 1, len(planar)):
            i, fi, ni, pi_ = planar[a]
            j, fj, nj, pj = planar[b]
            if ni.dot(nj) > -1.0 + _COS_TOL:
                continue
            gap = (pj - pi_).dot(ni)  # negative when fj lies behind fi (a wall between them)
            thickness = -gap
            if thickness <= PLANE_TOL_MM:
                continue
            mid_i = fi.copy()
            mid_i.translate(ni * (-thickness / 2.0))
            mid_j = fj.copy()
            mid_j.translate(nj * (-thickness / 2.0))
            try:
                overlap = mid_i.common(mid_j)
            except Exception:  # noqa: BLE001 - no common is no pair
                continue
            area = sum(f.Area for f in overlap.Faces)
            if area <= 1e-9 * max(fi.Area, fj.Area):
                continue
            if thickness > (cap if cap is not None else THIN_RATIO * math.sqrt(area)):
                continue
            pairs.append({"a": i, "b": j, "thickness": thickness, "normal": ni, "area": area,
                          "faces": list(overlap.Faces)})

    return pairs, _close_junctions(shape, pairs) if pairs else 0


def _midsurface_summary(source: str, patches: int, unpaired: int, uncovered: float) -> str:
    """The Midsurface result line (M7 D-B031-10); M7 D-B031-9: the patches lie inside the solid, so it says how to
    see them."""
    return (f"{patches} mid-plane patch(es) from {source}; {unpaired} face(s) not covered "
            f"({uncovered:.6g} mm2 of skin). The patches lie inside {source}: hide it to see them. "
            f"Tagged thin_wall: it needs an explicit interpretation before publishing.")


def _close_junctions(shape, pairs) -> int:
    """Extend patch edges that stop at another wall to that wall's mid plane (BUG-971).

    For a straight edge of a patch, parallel to another pair's mid plane, the strip from the edge to
    that plane (in the patch's own plane, away from the patch) is added when it is no longer than
    the other wall's half thickness over the angle between them, and its centre lies inside the solid
    (`cad.inside.contains`: the strip runs through material, so it is a junction and not a gap between
    two separate walls). The patch and its strips are fused into one face. Returns the strip count.
    """
    import Part  # noqa: PLC0415

    from ..cad.inside import contains  # noqa: PLC0415

    planes = []
    for q in pairs:
        n = q["normal"]
        origin = q["faces"][0].CenterOfMass if q["faces"] else None
        if origin is not None:
            planes.append((q, n, origin.dot(n)))
    added = 0
    for p in pairs:
        np_ = p["normal"]
        rebuilt = []
        for face in p["faces"]:
            strips = []
            for edge in face.OuterWire.Edges:
                if type(edge.Curve).__name__ not in ("Line", "LineSegment") or len(edge.Vertexes) != 2:
                    continue
                a, b = edge.Vertexes[0].Point, edge.Vertexes[1].Point
                along = b - a
                if along.Length < PLANE_TOL_MM:
                    continue
                along.normalize()
                out = along.cross(np_)
                mid = (a + b) * 0.5
                probe = Part.Vertex(mid + out * max(1e-3, 1e-3 * edge.Length))
                if face.distToShape(probe)[0] < 1e-4:
                    out = out * -1.0  # it pointed into the patch
                best = None
                for q, nq, level in planes:
                    if q is p or abs(np_.dot(nq)) > 1.0 - _COS_TOL or abs(along.dot(nq)) > 1e-6:
                        continue
                    denom = out.dot(nq)
                    if abs(denom) < 1e-6:
                        continue
                    reach = (level - mid.dot(nq)) / denom
                    if not (PLANE_TOL_MM < reach <= 0.5 * q["thickness"] / abs(denom) * (1 + 1e-6) + PLANE_TOL_MM):
                        continue
                    if best is None or reach < best:
                        best = reach
                if best is None:
                    continue
                step = out * best
                strip = Part.Face(Part.makePolygon([a, b, b + step, a + step, a]))
                if strip.normalAt(0, 0).dot(np_) * face.normalAt(0, 0).dot(np_) < 0:
                    strip.reverse()  # same side as the patch, so the fuse can merge them into one face
                if not contains(shape, strip.CenterOfMass, tol=1e-7, on_surface=False):
                    continue
                strips.append(strip)
            if strips:
                fused = face.fuse(strips).removeSplitter()
                rebuilt.extend(fused.Faces)
                added += len(strips)
            else:
                rebuilt.append(face)
        p["faces"] = rebuilt  # "area" stays the overlap of the two walls: a strip is not skin it covers
    return added


def _is_edge_face(face, pairs) -> bool:
    """A face is a wall's edge (the side of a plate) when it fits inside a pair's thickness.

    Its extent along a pair's normal is no more than that pair's thickness, and it is
    perpendicular to it (every point of its boundary lies within the thickness slab).
    """
    for p in pairs:
        n = p["normal"]
        coords = [v.Point.dot(n) for v in face.Vertexes]
        if coords and max(coords) - min(coords) <= p["thickness"] + PLANE_TOL_MM:
            return True
    return False


HANDLERS = {
    "CFD.SYMMETRY_CUT": symmetry_cut,
    "CFD.PERIODIC_SECTOR": periodic_sector,
    "CFD.MIDSURFACE": midsurface,
}
