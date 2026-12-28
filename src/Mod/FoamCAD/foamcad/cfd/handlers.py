# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fluid-domain handlers (Master Plan FC6, §11).

The adapter half of `cfd`: turns `domain.py`'s numbers into solids. It does no
arithmetic of its own -- every dimension comes from there, so the decisions that
can silently ruin a case stay testable without a kernel.

Like `cad`, `direct`, and `prep`, this module imports FoamCAD and is therefore
part of the 3.2 adapter boundary (see `Test/test_layering.py`).

**Scope.** Nine of artifact 1's ten V1 `cfd_domain` rows: enclosures, obstacle
subtraction, refinement volumes, rotating and porous zones, CHT contact, and
baffles. Two `post_v1` rows join them, each with its own corpus evidence:
`CFD.ENCLOSURE.CUSTOM` (a domain the analyst dimensioned, where containment
stops being guaranteed by construction) and `CFD.OVERSET_REGION` (a component
region that overlaps the background rather than cutting it).

The tenth is `CFD.EXTRACT_INTERNAL`. RG4 has been run and closed (ADR-RG4-001);
the handler is registered to the boundary the gate returned -- enclosed
cavities exact, ducts guided via supplied caps, and leaks refused with
locations. Its evidence is verified in `Test/cfd_corpus_check.py`.

Everything else here is `review_required` in artifact 1, and the handlers say
why in their warnings rather than leaving a user to discover it at publish
time. A rotating zone, a porous zone, a CHT pairing and a baffle all encode a
physics decision that geometry alone cannot confirm.
"""

from __future__ import annotations

import math
import re
from functools import wraps

from ..cad.handlers import (
    GeometryError,
    _doc,
    _foamcad,
    _object,
    _record,
    _recompute,
    _require,
    objects_tagged,
)
from ..cad.partdesign import bind_operand, container_frame, from_world, join_container, world_shape
from ..cad.units import Quantity, to_mm
from ..cad.volume import centre_of_mass, material_volume, report_volume
from ..facade.dispatch import Facade, HandlerContext, document_signatures
from ..facade.envelope import EntityRef, OperationArtifact, SemanticImpact
from ..facade.params import input_error
from ..semantic.ids import new_surface_region_id, new_volume_region_id
from ..semantic.names import NameTriple
from ..semantic.region import (
    PublishIntent,
    SemanticRegion,
    SemanticRole,
    TopologicalEntityRef,
)
from .domain import (
    Bounds,
    Margins,
    box_enclosure,
    custom_enclosure,
    cylinder_enclosure,
    extended_padding,
    face_padding,
    flow_faces,
    overset_bounds,
    padded_box,
    parse_axis,
    snap_axis,
    sphere_enclosure,
)
from .broadphase import box_of, candidate_pairs
# Missing until FC6's internal-duct workflow was actually driven through the
# Facade: `extract_internal` called both names and neither was imported, so
# every CFD.EXTRACT_INTERNAL command rolled back with a NameError -- and the
# NameError for `extract` was then masked by the NameError for
# `ExtractionError` in its own except clause. RG4's evidence called the engine
# directly and never went through the handler, which is how a registered,
# certified-on-paper operation stayed uninvocable. Found by
# fc6_domain_check.py section [8], the first caller on the governed path.
from . import derived, interface_report, volume_review
from .internal import ExtractionError, extract, opening_plug, outward_caps
from ..cad.inside import contains

#: How close a face has to sit to a source shape to be called part of it.
#:
#: A boolean's output faces are rebuilt, not copied, so they land within kernel
#: tolerance of the surface they came from rather than exactly on it. This is
#: the "same surface" bar, not a modelling tolerance: 1 micron is far below any
#: feature a mesh will resolve and far above OCCT's noise.
PROVENANCE_TOL_MM = 1e-3


def _part():
    """Import Part lazily, as `cad.handlers` imports FoamCAD.

    Keeps `foamcad.cfd` importable without a kernel, which is what lets
    `domain.py`'s arithmetic be tested on a bare interpreter.
    """
    try:
        import Part  # noqa: PLC0415

        return Part
    except ImportError as exc:  # pragma: no cover - only outside FoamCAD
        raise GeometryError(
            "this operation requires a FoamCAD runtime; foamcad.cfd.handlers "
            "cannot execute geometry outside one"
        ) from exc


def _margins(ctx: HandlerContext) -> Margins:
    """Read the flow-named clearances, converting units at the boundary."""
    given = ctx.command.params.get("margins") or {}
    if not isinstance(given, dict):
        raise GeometryError(
            f"{ctx.command.command_id}: margins must be a mapping like "
            f"{{'upstream': Quantity(2, 'm'), 'downstream': ...}}, got "
            f"{type(given).__name__}"
        )
    unknown = set(given) - {"upstream", "downstream", "side", "top", "bottom"}
    if unknown:
        # Silently ignoring 'downsteam' would size the wake at zero and the
        # case would run.
        raise GeometryError(
            f"{ctx.command.command_id}: unknown margin(s) {sorted(unknown)}; "
            f"expected upstream, downstream, side, top, bottom"
        )
    return Margins(**{name: to_mm(value) for name, value in given.items()})


def _targets(ctx: HandlerContext) -> list:
    """The objects the domain is built around."""
    names = ctx.command.params.get("around")
    if names is None:
        raise input_error(GeometryError(
            f"{ctx.command.command_id} requires around=[<object name>, ...]: "
            f"the model the domain encloses"
        ))
    if isinstance(names, str):
        names = [names]
    objects = [_object(ctx, str(name)) for name in names]
    if not objects:
        raise GeometryError(f"{ctx.command.command_id}: around=[] encloses nothing")
    return objects


def _bounds_of(ctx: HandlerContext, objects) -> Bounds:
    """The combined bounding box, in mm."""
    box = None
    for obj in objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            raise GeometryError(
                f"{ctx.command.command_id}: {obj.Name} has no shape to enclose"
            )
        shape = world_shape(obj)
        box = shape.BoundBox if box is None else box.united(shape.BoundBox)
    return Bounds.of(box)


def _place(obj, position) -> None:
    FoamApp = _foamcad()
    obj.Placement.Base = FoamApp.Vector(*position)


# ------------------------------------------------------------- enclosures


#: M7 D-B029-9: how see-through a new enclosure is drawn (percent), so the model and a cavity cut in it show.
ENCLOSURE_TRANSPARENCY = 70


def _see_through(obj) -> None:
    """Draw a new enclosure see-through, kept as its stored appearance (saved with the file; a Subtract Obstacle
    result made from it carries it, BUG-3550), in the colour a new body gets. In the commit worker there is no view:
    the stored values are shown when the result is merged into the GUI document (sched.executors)."""
    try:
        if not hasattr(obj, "FoamCADEnclosure"):  # BUG-5144: what a Pull leaves alone
            obj.addProperty("App::PropertyBool", "FoamCADEnclosure", "FoamCAD", "A flow enclosure", 4 | 8 | 16)
            obj.FoamCADEnclosure = True
        from ..cad.assembly_operations import (  # noqa: PLC0415
            _OUTPUT_NO_RECOMPUTE, COLOR_PROPERTY, TRANSPARENCY_PROPERTY, _default_shape_color, apply_appearance)

        vobj = getattr(obj, "ViewObject", None)
        colour = tuple(vobj.ShapeColor)[:3] if hasattr(vobj, "ShapeColor") else _default_shape_color()

        if not hasattr(obj, COLOR_PROPERTY):
            obj.addProperty("App::PropertyColor", COLOR_PROPERTY, "FoamCAD",
                            "Display colour set by CAD.APPEARANCE.SET", _OUTPUT_NO_RECOMPUTE)
            obj.addProperty("App::PropertyPercent", TRANSPARENCY_PROPERTY, "FoamCAD",
                            "Display transparency set by CAD.APPEARANCE.SET", _OUTPUT_NO_RECOMPUTE)
            setattr(obj, COLOR_PROPERTY, tuple(colour))
        setattr(obj, TRANSPARENCY_PROPERTY, ENCLOSURE_TRANSPARENCY)
        apply_appearance([obj], force=True)
    except Exception:  # noqa: BLE001 - display state never fails an edit
        pass


def _subtract_obstacles(ctx: HandlerContext, enclosure) -> None:
    """`subtract_obstacles=True` (IB-13): cut the `around` bodies out of the new
    enclosure in this same command, so the GUI's Done is one undo step."""
    flag = ctx.command.params.get("subtract_obstacles", False)
    if not isinstance(flag, bool):
        raise GeometryError(f"{ctx.command.command_id}: subtract_obstacles must be true or false")
    walls = ctx.command.params.get("obstacle_surface")
    if not flag:
        if walls:
            raise input_error(GeometryError(
                f"{ctx.command.command_id}: obstacle_surface names the walls of the cut; it needs "
                f"subtract_obstacles=true"))
        return
    from .extraction_workflow import _stage  # noqa: PLC0415
    from .solver_prep import subtract_with_naming  # noqa: PLC0415

    _stage(ctx, "CFD.SUBTRACT_OBSTACLE", {
        "enclosure": enclosure.Name, "obstacles": [o.Name for o in _targets(ctx)],
        **({"name_walls": "combined", "wall_prefix": walls} if walls else {}),
    }, subtract_with_naming)


def _telling_unnamed_faces(handler):
    """BUG-5238: *handler* cuts a fluid domain; when it is done (its own naming included) a warning says how many
    faces of the fluid body no surface names, which FoamMesh refuses, and which call names them."""

    @wraps(handler)
    def run(ctx: HandlerContext) -> None:
        from ..naming.handlers import _assigned_subelements  # noqa: PLC0415

        handler(ctx)
        cut = next((a.payload for a in reversed(ctx.artifacts) if a.kind == "face_provenance"
                    and a.payload.get("operation") == "CFD.SUBTRACT_OBSTACLE"), None)
        if cut is None:
            return
        name = cut["result"]
        named = _assigned_subelements(ctx, name)
        count = sum(f"Face{i}" not in named for i in range(1, len(_object(ctx, name).Shape.Faces) + 1))
        if count:
            walls = sum(face not in named for face in cut["faces"]["wall"])
            ctx.warnings.append(
                f"{count} face(s) of {name} belong to no surface, {walls} of them on the obstacle; FoamMesh refuses "
                f"a body with unnamed faces. SEM.SURFACE.CREATE with remainder_of={name} names all that are left.")

    return run


def _template_margins(ctx: HandlerContext, bounds: Bounds):
    """CF-6: the clearances for CFD.ENCLOSURE.BOX, and what a `template` contributed.

    `template` names a set of flow-length multiples (cfd.enclosure_templates); a `margins` entry
    given alongside overrides that one clearance, so a template is a default, never a lock.
    Returns (Margins, None) without a template, else (Margins, a disclosure dict).
    """
    template = ctx.command.params.get("template")
    if template in (None, "", "none", "custom"):
        return _margins(ctx), None
    from . import enclosure_templates  # noqa: PLC0415

    flow_axis = str(ctx.command.params.get("flow_axis", "+x"))
    try:
        length = enclosure_templates.flow_length(bounds.minimum, bounds.maximum, flow_axis)
        base = enclosure_templates.margins_for(template, length)
    except ValueError as exc:
        raise input_error(GeometryError(f"{ctx.command.command_id}: {exc}"))
    given = _margins(ctx)
    explicit = ctx.command.params.get("margins") or {}
    merged = {name: (getattr(given, name) if name in explicit else base[name]) for name in base}
    info = {
        "name": str(template), "flow_length_mm": length,
        "multiples": dict(enclosure_templates.TEMPLATES[str(template).strip().lower().replace(" ", "_")]),
        "margins_mm": merged, "overridden": sorted(explicit),
    }
    return Margins(**merged), info


def enclosure_box(ctx: HandlerContext) -> None:
    """CFD.ENCLOSURE.BOX (§11): the far-field box around a model.

    `margins` (flow-named) or `padding` (one clearance per box face, IB-13),
    not both: two clearance specs for one face would have to be reconciled
    by a rule nobody chose.
    """
    doc = _doc(ctx)
    bounds = _bounds_of(ctx, _targets(ctx))

    padding = ctx.command.params.get("padding")
    if padding is not None:
        if ctx.command.params.get("margins"):
            raise GeometryError(
                f"{ctx.command.command_id}: give margins (flow-named) or padding "
                f"(per face), not both"
            )
        if not isinstance(padding, dict):
            raise GeometryError(
                f"{ctx.command.command_id}: padding must be a mapping like "
                f"{{'-x': Quantity(1, 'm'), '+x': ...}}, got {type(padding).__name__}"
            )
        enclosure = padded_box(bounds, {str(k).lower(): to_mm(v) for k, v in padding.items()})
        template_info = None
    else:
        margins, template_info = _template_margins(ctx, bounds)
        enclosure = box_enclosure(
            bounds,
            margins,
            flow_axis=str(ctx.command.params.get("flow_axis", "+x")),
            up_axis=str(ctx.command.params.get("up_axis", "+z")),
        )

    obj = doc.addObject("Part::Box", ctx.command.params.get("name", "Enclosure"))
    obj.Length, obj.Width, obj.Height = enclosure.lengths
    _place(obj, enclosure.minimum)

    _recompute(ctx, obj)
    _record(ctx, obj)
    _see_through(obj)  # M7 D-B029-9
    ctx.artifacts.append(
        OperationArtifact(
            kind="enclosure",
            payload={
                "shape": "box",
                "model_bounds": bounds.to_dict(),
                "enclosure_bounds": enclosure.to_dict(),
                "flow_axis": str(ctx.command.params.get("flow_axis", "+x")),
                "template": template_info,
                "padding_mm": (
                    None if padding is None
                    else {str(k).lower(): to_mm(v) for k, v in padding.items()}
                ),
            },
        )
    )
    _subtract_obstacles(ctx, obj)


def enclosure_cylinder(ctx: HandlerContext) -> None:
    """CFD.ENCLOSURE.CYLINDER (§11): a tube aligned to the flow."""
    doc = _doc(ctx)
    FoamApp = _foamcad()
    bounds = _bounds_of(ctx, _targets(ctx))

    cylinder = cylinder_enclosure(
        bounds,
        _margins(ctx),
        flow_axis=str(ctx.command.params.get("flow_axis", "+x")),
    )

    obj = doc.addObject("Part::Cylinder", ctx.command.params.get("name", "Enclosure"))
    obj.Radius = cylinder.radius
    obj.Height = cylinder.length
    obj.Placement = FoamApp.Placement(
        FoamApp.Vector(*cylinder.base),
        # Part::Cylinder is built along +Z; rotate that onto the flow axis.
        FoamApp.Rotation(FoamApp.Vector(0, 0, 1), FoamApp.Vector(*cylinder.axis)),
    )

    _recompute(ctx, obj)
    _record(ctx, obj)
    _see_through(obj)  # M7 D-B029-9
    ctx.artifacts.append(
        OperationArtifact(
            kind="enclosure",
            payload={
                "shape": "cylinder",
                "model_bounds": bounds.to_dict(),
                "cylinder": cylinder.to_dict(),
            },
        )
    )
    _subtract_obstacles(ctx, obj)


def enclosure_sphere(ctx: HandlerContext) -> None:
    """CFD.ENCLOSURE.SPHERE (§11): an omnidirectional far field."""
    doc = _doc(ctx)
    bounds = _bounds_of(ctx, _targets(ctx))

    # BUG-264 NEW-1: a radius or a clearance (none: the circumscribing
    # sphere). The bare 0.0 default made every call without clearance a
    # UnitError, and a clearance next to a radius was silently ignored.
    radius = ctx.command.params.get("radius")
    clearance = ctx.command.params.get("clearance")
    if radius is not None and clearance is not None:
        raise input_error(GeometryError(
            "CFD.ENCLOSURE.SPHERE: give radius or clearance, not both; a radius "
            "fixes the sphere, a clearance is added to the model's circumscribing radius"))
    sphere = sphere_enclosure(
        bounds,
        clearance=to_mm(clearance) if clearance is not None else 0.0,
        radius=to_mm(radius) if radius is not None else None,
    )

    obj = doc.addObject("Part::Sphere", ctx.command.params.get("name", "Enclosure"))
    obj.Radius = sphere.radius
    _place(obj, sphere.centre)

    _recompute(ctx, obj)
    _record(ctx, obj)
    _see_through(obj)  # M7 D-B029-9
    ctx.artifacts.append(
        OperationArtifact(
            kind="enclosure",
            payload={
                "shape": "sphere",
                "model_bounds": bounds.to_dict(),
                "sphere": sphere.to_dict(),
            },
        )
    )
    _subtract_obstacles(ctx, obj)


#: How much of the model may sit outside the enclosure before containment is
#: called broken, as a fraction of the model's own volume.
#:
#: Not a modelling tolerance. Cutting a solid by another solid it lies exactly
#: inside should leave nothing, and on an axis-aligned pair it does; on a curved
#: wall OCCT can leave a sliver of a few cubic microns from the surface
#: intersection alone. 1e-9 of the model is far below that class of noise's
#: significance and far above the noise itself, so a real protrusion -- which is
#: a fraction of a *percent* at the smallest anyone would draw -- cannot hide
#: under it.
CONTAINMENT_TOL_REL = 1e-9


def _given_bounds(ctx: HandlerContext, targets) -> tuple[Bounds, object, str]:
    """Where CFD.ENCLOSURE.CUSTOM's walls come from: `bounds=` or `shape=`.

    Returns the extent, the source shape whose solid becomes the enclosure (or
    None for explicit bounds, which build their own box), and a mode label.
    """
    explicit = ctx.command.params.get("bounds")
    named = ctx.command.params.get("shape")
    if (explicit is None) == (named is None):
        raise GeometryError(
            f"{ctx.command.command_id} takes exactly one of bounds="
            f"{{'min': (x, y, z), 'max': (x, y, z)}} or shape=<object name>; "
            f"got {'both' if explicit is not None else 'neither'}. Two sources "
            f"for the same six walls is a question about which one won."
        )

    if explicit is not None:
        if not isinstance(explicit, dict) or not {"min", "max"} <= set(explicit):
            raise GeometryError(
                f"{ctx.command.command_id}: bounds must be a mapping with 'min' "
                f"and 'max', each three Quantities; got {explicit!r}"
            )
        corners = {}
        for key in ("min", "max"):
            values = list(explicit[key])
            if len(values) != 3:
                raise GeometryError(
                    f"{ctx.command.command_id}: bounds[{key!r}] needs three "
                    f"coordinates, got {len(values)}"
                )
            corners[key] = [to_mm(v) for v in values]
        return (
            Bounds(
                xmin=corners["min"][0], ymin=corners["min"][1], zmin=corners["min"][2],
                xmax=corners["max"][0], ymax=corners["max"][1], zmax=corners["max"][2],
            ),
            None,
            "bounds",
        )

    source = _object(ctx, str(named))
    shape = getattr(source, "Shape", None)
    if shape is None or shape.isNull():
        raise GeometryError(
            f"{ctx.command.command_id}: {source.Name} has no shape to use as an "
            f"enclosure"
        )
    if not shape.Solids:
        raise GeometryError(
            f"{ctx.command.command_id}: {source.Name} is not a solid. An "
            f"enclosure has an inside, and a surface or a wire has none -- "
            f"there would be no fluid for CFD.SUBTRACT_OBSTACLE to leave."
        )
    shape = world_shape(source)
    if source.Name in {obj.Name for obj in targets}:
        raise GeometryError(
            f"{ctx.command.command_id}: {source.Name} is both the enclosure and "
            f"the model it encloses"
        )
    return Bounds.of(shape.BoundBox), source, "shape"


def _protruding_volume(ctx: HandlerContext, targets, enclosure_shape) -> float:
    """How much model material sits outside the enclosure solid, in mm^3.

    The exact containment test, and the one `domain.custom_enclosure` cannot
    make: bounding boxes agree that a cube fits inside a sphere's box while the
    cube's corners are outside the sphere. Cutting the model by the enclosure
    leaves precisely what protrudes.

    `abs` on every volume, deliberately. OCCT reports a *signed* volume and a
    reversed orientation flips the sign, so differencing raw values once read an
    orientation flip as a material change of twice the part. What is being asked
    here is how much material there is, which is the magnitude.
    """
    outside = 0.0
    for obj in targets:
        remainder = world_shape(obj).cut(enclosure_shape)
        outside += abs(material_volume(remainder))  # BUG-1860: solids only
    return outside


def enclosure_custom(ctx: HandlerContext) -> None:
    """CFD.ENCLOSURE.CUSTOM (§11): a domain the analyst dimensioned.

    The primitive enclosures derive their walls from clearances and cannot fail
    to contain the model. This one is given its walls -- as six coordinates, or
    as a solid the analyst already modelled -- and containment stops being a
    guarantee and becomes the thing to check. `domain.custom_enclosure` checks
    it on bounding boxes without a kernel; here the kernel answers it exactly,
    because a bounding box says a cube fits in a sphere's box and says nothing
    about its corners.

    Artifact 1 marks the row `review_required` with `primitive enclosure` as the
    fallback, and that is the right reading: geometry can confirm the model is
    inside the domain, and cannot confirm the domain is big enough for the flow.
    """
    doc = _doc(ctx)
    targets = _targets(ctx)
    bounds = _bounds_of(ctx, targets)
    given, source, mode = _given_bounds(ctx, targets)

    enclosure = custom_enclosure(bounds, given)

    obj = doc.addObject(
        "Part::Feature" if source is not None else "Part::Box",
        ctx.command.params.get("name", "Enclosure"),
    )
    if source is not None:
        # A copy, not the object itself: the analyst's solid stays theirs, and
        # CFD.SUBTRACT_OBSTACLE consuming the enclosure must not consume it.
        obj.Shape = world_shape(source).copy()
    else:
        obj.Length, obj.Width, obj.Height = enclosure.bounds.lengths
        _place(obj, enclosure.bounds.minimum)

    _recompute(ctx, obj)

    if source is not None:
        # §3.8: copying moves no material. Signed volumes would read an
        # orientation flip as a change of twice the part, so compare magnitudes.
        moved = abs(abs(report_volume(obj.Shape)) - abs(report_volume(source.Shape)))
        if moved > CONTAINMENT_TOL_REL * abs(report_volume(source.Shape)):
            raise GeometryError(
                f"{ctx.command.command_id}: copying {source.Name} changed its "
                f"material by {moved:.6g} mm^3. The enclosure is not the solid "
                f"that was supplied, and §3.8 forbids letting that pass silently."
            )

    protruding = _protruding_volume(ctx, targets, obj.Shape)
    model_volume = sum(abs(report_volume(t.Shape)) for t in targets)
    if protruding > CONTAINMENT_TOL_REL * model_volume:
        raise GeometryError(
            f"{ctx.command.command_id}: {protruding:.6g} mm^3 of the model lies "
            f"outside the enclosure ({protruding / model_volume:.4%} of it). "
            f"The bounding boxes agreed -- this is the exact test. An obstacle "
            f"outside its own far field is valid geometry and meaningless "
            f"physics."
        )

    _record(ctx, obj)
    _see_through(obj)  # M7 D-B029-9
    if source is not None:
        ctx.artifacts.append(
            OperationArtifact(
                kind="provenance",
                payload={
                    "operation": ctx.command.command_id,
                    "result": obj.Name,
                    "copied_from": source.Name,
                    "source_volume_mm3": round(abs(report_volume(source.Shape)), 6),
                    "result_volume_mm3": round(abs(report_volume(obj.Shape)), 6),
                },
            )
        )

    ctx.artifacts.append(
        OperationArtifact(
            kind="enclosure",
            payload={
                "shape": "custom",
                "mode": mode,
                "model_bounds": bounds.to_dict(),
                "custom": enclosure.to_dict(),
                "enclosure_volume_mm3": round(abs(report_volume(obj.Shape)), 6),
                # Reported even at zero: "the model is inside" is a measurement
                # here, not an assumption, and the number is what says so.
                "model_outside_mm3": round(protruding, 9),
                "source": source.Name if source is not None else None,
            },
        )
    )

    if enclosure.flush_walls:
        ctx.warnings.append(
            f"the model is flush with the {', '.join(enclosure.flush_walls)} "
            f"wall(s) of the enclosure: clearance there is exactly zero. That is "
            f"a symmetry plane or a ground plane if it was meant, and a "
            f"far-field condition applied to the model if it was not."
        )
    ctx.warnings.append(
        f"the enclosure was given, not sized: its walls are where they were "
        f"asked to be, and the model is inside them "
        f"({min(enclosure.clearances.values()):.6g} mm at the closest wall). "
        f"Whether that is far enough for the flow is a physics judgement "
        f"geometry cannot make, which is why artifact 1 marks this row "
        f"review_required with a primitive enclosure as the fallback."
    )
    _subtract_obstacles(ctx, obj)


# --------------------------------------------------- obstacle subtraction


def _surface_of(shape):
    """The source's skin, as a compound of its faces.

    Measuring against the *solid* does not work: `distToShape` reports 0 for a
    point anywhere inside a solid, not just on it, so every wall face of the cut
    reads as lying on the enclosure -- it is inside it -- and everything comes
    out ambiguous. The skin is the thing provenance is actually asking about.
    """
    Part = _part()
    return Part.Compound(shape.Faces)


def _on_skin(faces, skin_faces) -> list[bool]:
    """Does each face lie on that source's skin (a list of its faces)?

    Distance from a point inside the face, not from the whole face: a
    boolean's output faces are trimmed, so a wall face's *edges* may sit on the
    enclosure while its interior belongs to the obstacle. The interior is the
    part that says which surface the face is.

    Each point is measured only against the skin faces whose boxes it falls in
    (IB-10). One `distToShape` against the whole skin made the cut quadratic:
    125 obstacles took 15 s, 1000 would take a quarter of an hour. A point on
    a face lies in that face's box, so the filter drops nothing it needs.

    No broad `except` here, deliberately. An earlier version caught everything
    and returned False, which turned a plain API error -- `Vector.toShape()`
    does not exist -- into "this face is on neither source", i.e. silently
    ambiguous, for every face of every model. It looked like a conservative
    default and was actually a total misclassification that only a count
    assertion caught. If the kernel cannot measure this, the operation should
    fail and roll back, not quietly report a domain nobody can name.
    """
    Part = _part()
    points = [_point_on(face) for face in faces]
    count = len(points)
    boxes = [(p.x, p.y, p.z, p.x, p.y, p.z) for p in points] + [box_of(f) for f in skin_faces]
    near: list[list[int]] = [[] for _ in points]
    for i, j in candidate_pairs(boxes, PROVENANCE_TOL_MM):
        if i < count <= j:
            near[i].append(j - count)
    return [
        any(skin_faces[k].distToShape(Part.Vertex(point))[0] <= PROVENANCE_TOL_MM for k in ks)
        for point, ks in zip(points, near)
    ]


def _point_on(face):
    """A point in the face's interior: its centre of mass when that lies on it.

    A curved face's centre does not: a cylinder's lateral face has it on the
    axis, which is on neither source, so every cylindrical wall came out
    ambiguous. Then take the centroid of the face's largest mesh triangle --
    inside the trimmed face, away from its edges -- projected back onto it.
    """
    Part = _part()
    com = face.CenterOfMass
    if face.distToShape(Part.Vertex(com))[0] <= PROVENANCE_TOL_MM:
        return com
    points, triangles = face.tessellate(0.1)
    if not triangles:
        return com

    def area(t):
        return (points[t[1]] - points[t[0]]).cross(points[t[2]] - points[t[0]]).Length

    a, b, c = (points[i] for i in max(triangles, key=area))
    centroid = (a + b + c) * (1.0 / 3.0)
    return face.distToShape(Part.Vertex(centroid))[1][0][0]


def _classify(result, enclosure_shape, obstacle_shape) -> dict[str, list[str]]:
    """Which source each face of the cut came from -- FC6's lineage criterion.

    Returns `{"farfield": [...], "wall": [...], "ambiguous": [...]}`.

    A face touching both sources is ambiguous and is reported as such rather
    than assigned. That happens when the obstacle intersects the enclosure
    boundary -- a half-body against a symmetry plane, say -- and guessing there
    would put a far-field condition on a wall, which is §20.4's "incorrect
    automatic mapping is more dangerous than asking for review" in its most
    literal form.
    """
    provenance: dict[str, list[str]] = {"farfield": [], "wall": [], "ambiguous": []}
    faces = result.Faces
    on_enclosures = _on_skin(faces, enclosure_shape.Faces)
    on_obstacles = _on_skin(faces, obstacle_shape.Faces)
    for index, (on_enclosure, on_obstacle) in enumerate(zip(on_enclosures, on_obstacles), start=1):
        reference = f"Face{index}"
        if on_enclosure and not on_obstacle:
            provenance["farfield"].append(reference)
        elif on_obstacle and not on_enclosure:
            provenance["wall"].append(reference)
        else:
            provenance["ambiguous"].append(reference)
    return provenance


def _result_home(obj):
    """The App::Part a result built from `obj` goes to (`join_container`), or None: the top level."""
    home = obj.getParentGeoFeatureGroup()
    return home if home is not None and home.isDerivedFrom("App::Part") else None


def _whole_object_volume_region(ctx: HandlerContext, obj):
    """The published volume region `obj` is, as (region, this revision's membership), or None."""
    for (sem_id, revision), membership in list(ctx.regions.memberships.items()):
        region = ctx.regions.regions.get(sem_id)
        if (revision == ctx.revision.rev_id and region is not None
                and region.intent is PublishIntent.FLUID_VOLUME
                and any(r.object_name == obj.Name and not r.subelement for r in membership.members)):
            return region, membership
    return None


def subtract_obstacle(ctx: HandlerContext) -> None:
    """CFD.SUBTRACT_OBSTACLE (§11): the fluid is what is left over.

    The enclosure minus the model. Everything interesting is in the checks
    afterwards: the result must be one closed solid, or it is not a fluid
    domain, and it must know which of its faces came from where, or it cannot
    be named.

    `obstacles=[...]` (IB-13) cuts several bodies in one step, through one
    Part::MultiFuse tool. Obstacles that overlap each other are refused first:
    the fuse would quietly take their union, and an interference between two
    parts of an assembly is a CAD defect to fix, not to mesh around.
    """
    doc = _doc(ctx)
    enclosure = _object(ctx, str(_require(ctx, "enclosure")))
    many = ctx.command.params.get("obstacles")
    if many is not None and ctx.command.params.get("obstacle") is not None:
        raise GeometryError(
            f"{ctx.command.command_id}: give obstacle or obstacles, not both"
        )
    if many is not None:
        obstacles = _targets_named(ctx, "obstacles")
        if not obstacles or len({o.Name for o in obstacles}) != len(obstacles):
            raise GeometryError(
                f"{ctx.command.command_id}: obstacles must name distinct bodies; got {many!r}"
            )
    else:
        obstacles = [_object(ctx, str(_require(ctx, "obstacle")))]

    if any(enclosure.Name == o.Name for o in obstacles):
        raise GeometryError(
            f"{ctx.command.command_id}: the enclosure and the obstacle are the "
            f"same object ({enclosure.Name}); the result would be empty"
        )
    from ..cad.overlap import measure  # noqa: PLC0415
    from ..prep.policy import DEFAULT_TOLERANCE_MM  # noqa: PLC0415

    shapes = [world_shape(o) for o in obstacles]
    for i, j in candidate_pairs([box_of(s) for s in shapes], 0.0):
        found = measure(shapes[i], shapes[j], DEFAULT_TOLERANCE_MM, contact=False)
        pair = f"{obstacles[i].Name} and {obstacles[j].Name}"
        if found.failed:  # BUG-4909: not known to be clear of each other
            ctx.warnings.append(f"obstacles {pair} could not be compared for an overlap ({found.failed}); "
                                f"check them before you use the fluid domain.")
        elif found.exceeds(1e-9 * min(material_volume(shapes[i]), material_volume(shapes[j]))):
            by = "" if found.volume is None else f" by {found.volume:.6g} mm^3"
            raise GeometryError(
                f"{ctx.command.command_id}: obstacles {pair} overlap{by}. Fix the "
                f"interference (or combine them deliberately) before subtracting."
            )

    # Read the operand shapes before the boolean consumes them into itself.
    enclosure_shape = world_shape(enclosure).copy()
    obstacle_shape = (
        shapes[0].copy() if len(obstacles) == 1
        else _part().Compound([s.copy() for s in shapes])
    )
    home = _result_home(enclosure)
    inputs = [bind_operand(ctx, o, home) for o in (enclosure, *obstacles)]
    if len(obstacles) == 1:
        obstacle, tool = obstacles[0], inputs[1]
    else:
        obstacle = tool = doc.addObject("Part::MultiFuse", "Obstacles")
        tool.Shapes = inputs[1:]
        join_container(ctx, tool)

    obj = doc.addObject("Part::Cut", ctx.command.params.get("name", "FluidDomain"))
    obj.Base = inputs[0]
    obj.Tool = tool
    _recompute(ctx, obj)
    for source, used in zip((enclosure, *obstacles), inputs):
        if used is not source:  # the cut hides what it links, here the copy in place
            source.Visibility = False

    solids = obj.Shape.Solids
    if not solids:
        raise GeometryError(
            f"{ctx.command.command_id}: the subtraction left no solid. The "
            f"obstacle may fill the enclosure, or may not intersect it at all. "
            f"The previous revision is preserved."
        )
    if len(solids) > 1:
        # Not an error: a multi-body obstacle legitimately splits the fluid.
        # But it is never what an external-aero case wants, and finding out at
        # the mesher is worse than finding out here.
        ctx.warnings.append(
            f"the fluid domain is {len(solids)} disconnected solids, not one. "
            f"Each is a separate fluid region and they do not communicate; if "
            f"that is not intended, the obstacle probably touches the "
            f"enclosure boundary."
        )
    if not obj.Shape.isClosed():
        raise GeometryError(
            f"{ctx.command.command_id}: the fluid volume is not closed, so it "
            f"has no inside. This is a leak, not a domain."
        )

    provenance = _classify(world_shape(obj), enclosure_shape, obstacle_shape)

    if len(obstacles) > 1:
        _record(ctx, obstacle)
    _record(ctx, obj)
    for operand in (enclosure, *obstacles):
        ctx.modified.append(EntityRef("object", operand.Name))

    # FC6: "resulting volumes are valid and nameable". A volume region is what
    # makes it nameable -- identity by sem_id, never by "FluidDomain" (§12.18).
    # An enclosure that is already a named fluid (an extracted bore) keeps its
    # region: the obstacle changes the volume, not what it is. A second region
    # on the same result published "fluid" twice (BUG-024).
    kept = _whole_object_volume_region(ctx, enclosure)
    if kept is not None:
        region, membership = kept
        membership.remove(next(r for r in membership.members if r.object_name == enclosure.Name
                               and not r.subelement))
    else:
        region = SemanticRegion(
            sem_id=new_volume_region_id(),
            names=NameTriple.from_display(_region_name(ctx, "region_name", "Fluid")),
            role=SemanticRole.FLUID_VOLUME,
            intent=PublishIntent.FLUID_VOLUME,
        )
        ctx.regions.add_region(region)
        membership = ctx.regions.membership(region.sem_id, ctx.revision.rev_id)
    membership.add(TopologicalEntityRef(obj.Name, "", doc.Name))
    ctx.impacts.append(
        SemanticImpact(
            sem_id=region.sem_id,
            effect="modified" if kept is not None else "created",
            note=(
                f"fluid volume from {enclosure.Name} minus {obstacle.Name}: "
                f"{len(provenance['farfield'])} far-field face(s), "
                f"{len(provenance['wall'])} wall face(s)"
            ),
        )
    )

    # FC6: "created faces retain source and operation lineage". This is that
    # record -- which face came from the far field, which from the model.
    ctx.artifacts.append(
        OperationArtifact(
            kind="face_provenance",
            payload={
                "operation": "CFD.SUBTRACT_OBSTACLE",
                "result": obj.Name,
                "enclosure": enclosure.Name,
                "obstacle": obstacle.Name,
                "obstacles": [o.Name for o in obstacles],
                "faces": provenance,
                "solids": len(solids),
            },
        )
    )

    if provenance["ambiguous"]:
        ctx.warnings.append(
            f"{len(provenance['ambiguous'])} face(s) touch both the enclosure "
            f"and the obstacle and were not assigned a source: "
            f"{', '.join(provenance['ambiguous'][:8])}. A far-field condition "
            f"on a wall is a silently wrong case, so these are left for review "
            f"rather than guessed (§20.4)."
        )


# ------------------------------------------------------ auxiliary regions


def refinement_volume(ctx: HandlerContext) -> None:
    """CFD.REFINEMENT_VOLUME (§11): a mesh-density region.

    Not a fluid region: it carries no boundary and does not take part in the
    boolean. It is a volume the mesher is asked to resolve more finely, so it
    is authoring geometry until something downstream claims it (§12.18's
    PublishIntent).
    """
    doc = _doc(ctx)
    # BUG-264 NEW-5: the spec types level as an integer 1..20 (the options
    # dock's range); a spin box's 3.0 is recorded as 3.
    level = ctx.command.params.get("level")
    level = None if level is None else int(level)
    around = _targets(ctx)
    bounds = _bounds_of(ctx, around)
    margins, flow, upstream, downstream = _refinement_margins(ctx, bounds)
    enclosure = padded_box(bounds, extended_padding(margins, flow, upstream, downstream))

    obj = doc.addObject("Part::Box", ctx.command.params.get("name", "Refinement"))
    obj.Length, obj.Width, obj.Height = enclosure.lengths
    _place(obj, enclosure.minimum)
    _refinement_parameters(obj, bounds, margins, flow, upstream, downstream)
    if level is not None:
        # FC-2: the level is kept on the box, where the FoamMesh section's measurer reads it and a saved
        # document keeps it; the artifact alone was lost to both.
        obj.addProperty("App::PropertyInteger", "RefinementLevel", "Refinement",
                        "Refinement level the mesher is asked for inside this box")
        obj.RefinementLevel = level

    derived.remember(obj, "refinement", around)
    _recompute(ctx, obj)
    _record(ctx, obj)
    ctx.artifacts.append(
        OperationArtifact(
            kind="refinement_volume",
            payload={
                "bounds": enclosure.to_dict(),
                "level": level,
                "margins_mm": margins,
                "flow_axis": flow,
                "extension_mm": {"upstream": upstream, "downstream": downstream},
            },
        )
    )


#: Refinement-volume face -> the box property holding its margin.
_REFINEMENT_FACES = {
    "-x": "MarginXMin", "+x": "MarginXMax",
    "-y": "MarginYMin", "+y": "MarginYMax",
    "-z": "MarginZMin", "+z": "MarginZMax",
}


def _refinement_margins(ctx: HandlerContext, bounds: Bounds):
    """``(per-face margins mm, flow axis or None, upstream mm, downstream mm)``.

    Two ways to size the box: the flow-named `margins` (with flow_axis and
    up_axis), as before; or a uniform `margin` overridden face by face by
    `padding` (+X/-X/...), with an optional `extend` of the upstream and
    downstream (wake) faces along a flow direction from `flow_axis` or the
    normal/direction of a picked `flow_ref` face or edge.
    """
    params = ctx.command.params
    cid = ctx.command.command_id
    per_side = any(params.get(k) is not None for k in ("margin", "padding", "extend", "flow_ref"))
    if params.get("margins") and per_side:
        raise GeometryError(
            f"{cid}: give margins (flow-named) or margin/padding/extend/flow_ref (per side), "
            f"not both"
        )
    if not per_side:  # the flow-named margins, exactly as before
        enclosure = box_enclosure(
            bounds, _margins(ctx),
            flow_axis=str(params.get("flow_axis", "+x")),
            up_axis=str(params.get("up_axis", "+z")),
        )
        margins = {
            "-x": bounds.xmin - enclosure.xmin, "+x": enclosure.xmax - bounds.xmax,
            "-y": bounds.ymin - enclosure.ymin, "+y": enclosure.ymax - bounds.ymax,
            "-z": bounds.zmin - enclosure.zmin, "+z": enclosure.zmax - bounds.zmax,
        }
        return {face: max(0.0, value) for face, value in margins.items()}, None, 0.0, 0.0
    if params.get("up_axis") is not None:
        # Per-side margins name every face already; an ignored up axis would
        # read as if it had done something.
        raise GeometryError(f"{cid}: up_axis applies to the flow-named margins only")

    padding = params.get("padding") or {}
    if not isinstance(padding, dict):
        raise GeometryError(
            f"{cid}: padding must be a mapping like {{'-x': Quantity(1, 'm'), '+x': ...}}, "
            f"got {type(padding).__name__}"
        )
    margin = params.get("margin")
    margins = face_padding(
        {str(k).lower(): to_mm(v) for k, v in padding.items()},
        default=0.0 if margin is None else to_mm(margin),
    )

    flow = None
    if params.get("flow_ref") is not None:
        if params.get("flow_axis") is not None:
            raise GeometryError(f"{cid}: give flow_axis or flow_ref, not both")
        from ..direct.pull_result import resolve_direction  # noqa: PLC0415

        reference = str(params["flow_ref"]).strip()
        # A leading "-" reverses it: a face's outward normal often points
        # against the flow (the face the flow meets).
        sign = -1.0 if reference.startswith("-") else 1.0
        try:
            vector = resolve_direction(_doc(ctx), reference.lstrip("+-"))
        except Exception as exc:  # noqa: BLE001 - the reason is the resolver's
            raise GeometryError(
                f"{cid}: flow_ref {reference!r} gives no direction ({exc}); use a "
                f"planar face (its normal) or a straight edge"
            ) from exc
        if vector is None:
            raise GeometryError(f"{cid}: flow_ref {reference!r} gives no direction")
        flow, off = snap_axis((sign * vector.x, sign * vector.y, sign * vector.z))
        if off > 0.5:
            ctx.warnings.append(
                f"the flow direction from {reference} is {off:.1f} deg off {flow}; the "
                f"refinement box is axis-aligned, so the extension runs along {flow}"
            )
    elif params.get("flow_axis") is not None:
        index, sign = parse_axis(str(params["flow_axis"]))
        flow = ("+" if sign > 0 else "-") + "xyz"[index]

    extend = params.get("extend") or {}
    if not isinstance(extend, dict) or set(extend) - {"upstream", "downstream"}:
        raise GeometryError(
            f"{cid}: extend must be a mapping with upstream and/or downstream lengths, "
            f"got {extend!r}"
        )
    upstream = to_mm(extend["upstream"]) if extend.get("upstream") is not None else 0.0
    downstream = to_mm(extend["downstream"]) if extend.get("downstream") is not None else 0.0
    return margins, flow, upstream, downstream


def _refinement_parameters(obj, bounds: Bounds, margins: dict, flow, upstream: float,
                           downstream: float) -> None:
    """Keep the box editable by its margins (Feature Browser, CAD.FEATURE.SET).

    Each side's margin, and the upstream/downstream extension when a flow
    direction was given, become length properties; the box's size and
    position are expressions of them over the selection's bounds at creation.
    """
    for face, prop in _REFINEMENT_FACES.items():
        obj.addProperty("App::PropertyLength", prop, "Refinement",
                        f"Clearance beyond the selection on the {face.upper()} side")
        setattr(obj, prop, margins[face])
    if flow:
        obj.addProperty("App::PropertyString", "FlowDirection", "Refinement",
                        "Flow direction the upstream/downstream extensions follow")
        obj.FlowDirection = flow
        obj.setEditorMode("FlowDirection", 1)
        obj.addProperty("App::PropertyLength", "UpstreamExtension", "Refinement",
                        "Extra length on the face the flow enters through")
        obj.addProperty("App::PropertyLength", "DownstreamExtension", "Refinement",
                        "Extra wake length on the face the flow leaves by")
        obj.UpstreamExtension = upstream
        obj.DownstreamExtension = downstream
    refinement_expressions(obj, bounds, flow)


def refinement_expressions(obj, bounds: Bounds, flow) -> None:
    """The size and place of a refinement box around `bounds`, by the clearances it has."""
    up_face, down_face = flow_faces(flow) if flow else (None, None)
    for axis, size in zip("xyz", ("Length", "Width", "Height")):
        low, high = getattr(bounds, axis + "min"), getattr(bounds, axis + "max")
        low_terms = [_REFINEMENT_FACES["-" + axis]]
        size_terms = [_REFINEMENT_FACES["-" + axis], _REFINEMENT_FACES["+" + axis]]
        for face, prop in ((up_face, "UpstreamExtension"), (down_face, "DownstreamExtension")):
            if face and face[1] == axis:
                size_terms.append(prop)
                if face[0] == "-":
                    low_terms.append(prop)
        obj.setExpression(size, f"{high - low!r} mm + " + " + ".join(size_terms))
        obj.setExpression(f".Placement.Base.{axis}", f"{low!r} mm - " + " - ".join(low_terms))


#: What CFD.OVERSET_REGION accepts. An allowlist rather than a blocklist:
#: `refinment_level` silently ignored would publish no intent at all and the
#: case would mesh at the background's density, which is the same class of
#: failure `_margins` guards against for `downsteam`.
_OVERSET_PARAMS = frozenset(
    {
        "around",
        "background",
        "margins",
        "flow_axis",
        "up_axis",
        "name",
        "region_name",
        "refinement_level",
        "target_size",
    }
)

#: Parameters that name a concern §17.5 puts on someone else's side of the
#: line. They are refused by name rather than by the generic message, because
#: "unknown parameter" reads as a typo and the real answer is that FoamCAD does
#: not own the thing being asked for.
_NOT_OURS = {
    "fringe_layers": "mesher",
    "donor_search": "mesher",
    "hole_cutting": "mesher",
    "interpolation_scheme": "solver",
    "interpolation_order": "solver",
    "motion": "solver",
    "motion_solver": "solver",
    "velocity": "solver",
}


def _mesh_intent(ctx: HandlerContext) -> dict:
    """The meshing parameters an overset region carries -- as intent (§17.5).

    §17.5 gives FoamCAD "exact refinement-volume geometry and stable ID" and
    gives the mesher "refinement level, target size, distance bands", with
    FoamCAD marked *publishes intent only*. So these are carried, named as
    intent, and never acted on: nothing here changes the geometry, and the
    region is exactly the same solid whether a level was asked for or not.
    """
    intent: dict = {"owner": "mesher", "note": "§17.5: published as intent, not owned"}
    level = ctx.command.params.get("refinement_level")
    if level is not None:
        try:
            intent["refinement_level"] = int(level)
        except (TypeError, ValueError):
            raise GeometryError(
                f"{ctx.command.command_id}: refinement_level must be a whole "
                f"number of levels, got {level!r}"
            ) from None
    size = ctx.command.params.get("target_size")
    if size is not None:
        intent["target_size_mm"] = to_mm(size)
    return intent


def overset_region(ctx: HandlerContext) -> None:
    """CFD.OVERSET_REGION (§11, §17.5): a component region over the background.

    Unlike every other auxiliary region here, this one **does not cut anything**.
    A rotating or porous zone splits the fluid into disjoint halves that meet at
    an interface; an overset region deliberately *overlaps* the background,
    because the overlap is where the two grids exchange their solution. The
    background comes out of this operation byte-for-byte the shape it went in
    as, and that is checked rather than assumed (§3.8).

    What it does own is what §17.5 gives it: exact region geometry and a stable
    semantic ID. What it does not own is everything that decides how the overlap
    is resolved -- fringe layers, donor search and hole cutting are the mesher's,
    interpolation and motion are the solver's -- so those are refused by name
    rather than accepted and ignored. Refinement level and target size are
    carried as *intent*, which is the row §17.5 gives FoamCAD for them.

    Two geometric findings, and only geometric ones:

      * a region that misses the background is refused -- it has no donor cells;
      * a region that leaves the background is measured and reported, because a
        component grid reaching a domain boundary may be intended and §2.4 does
        not make FoamCAD the judge of that.
    """
    doc = _doc(ctx)
    unknown = set(ctx.command.params) - _OVERSET_PARAMS
    if unknown:
        misplaced = {k: _NOT_OURS[k] for k in sorted(unknown) if k in _NOT_OURS}
        if misplaced:
            raise GeometryError(
                f"{ctx.command.command_id}: "
                + "; ".join(
                    f"{key} is the {owner}'s to decide (§17.5)"
                    for key, owner in misplaced.items()
                )
                + ". FoamCAD owns the region's geometry and its stable ID, and "
                "publishes meshing intent; accepting these and ignoring them "
                "would let a solver setting look like it had been applied."
            )
        raise GeometryError(
            f"{ctx.command.command_id}: unknown parameter(s) "
            f"{sorted(unknown)}; expected {sorted(_OVERSET_PARAMS)}"
        )

    background = _object(ctx, str(_require(ctx, "background")))
    background_shape = getattr(background, "Shape", None)
    if background_shape is None or background_shape.isNull() or not background_shape.Solids:
        raise GeometryError(
            f"{ctx.command.command_id}: {background.Name} is not a solid "
            f"background domain. An overset region overlaps a volume; there is "
            f"nothing here to overlap."
        )
    background_shape = world_shape(background)
    # Read before the region exists, so "unchanged" is measured against the
    # shape as it was and not against a value this operation could have moved.
    background_before = abs(material_volume(background_shape))  # BUG-1860: solids only

    targets = _targets(ctx)
    if background.Name in {obj.Name for obj in targets}:
        raise GeometryError(
            f"{ctx.command.command_id}: {background.Name} is both the background "
            f"and the body the region follows"
        )

    bounds = _bounds_of(ctx, targets)
    overset = overset_bounds(
        bounds,
        _margins(ctx),
        Bounds.of(background_shape.BoundBox),
        flow_axis=str(ctx.command.params.get("flow_axis", "+x")),
        up_axis=str(ctx.command.params.get("up_axis", "+z")),
    )

    obj = doc.addObject("Part::Box", ctx.command.params.get("name", "Overset"))
    obj.Length, obj.Width, obj.Height = overset.region.lengths
    _place(obj, overset.region.minimum)
    _recompute(ctx, obj)

    # The exact overlap. `overset_bounds` answered on bounding boxes, which is
    # conclusive only for a box background: a region well inside a cylinder's
    # bounding box can still hang outside the cylinder, with its cells left
    # without donors. The kernel settles it.
    shared = obj.Shape.common(background_shape)
    overlap_mm3 = abs(material_volume(shared))
    outside_mm3 = abs(material_volume(obj.Shape.cut(background_shape)))
    region_mm3 = abs(obj.Shape.Volume)

    if overlap_mm3 <= CONTAINMENT_TOL_REL * region_mm3:
        raise GeometryError(
            f"{ctx.command.command_id}: the region and {background.Name} share "
            f"{overlap_mm3:.6g} mm^3. Their bounding boxes overlap but the "
            f"solids do not, so the component grid has no donor cells and "
            f"nothing to interpolate from."
        )

    # §3.8: this operation adds a solid and moves no material. Magnitudes, not
    # signed volumes -- an orientation flip would otherwise read as a change of
    # twice the background.
    background_after = abs(material_volume(background.Shape))
    drift = abs(background_after - background_before)
    if drift > CONTAINMENT_TOL_REL * background_before:
        raise GeometryError(
            f"{ctx.command.command_id}: {background.Name} changed by "
            f"{drift:.6g} mm^3. An overset region overlaps the background and "
            f"must not modify it; the previous revision is preserved."
        )

    _record(ctx, obj)

    # §17.5: FoamCAD owns the stable ID. Identity by sem_id, never by the
    # object's name (§12.18) -- a component region is exactly the thing a
    # downstream product must be able to find again after the body moves.
    region = _volume_region(
        ctx,
        obj,
        _region_name(ctx, "region_name", "Overset"),
        SemanticRole.OVERSET_VOLUME,
    )

    payload = overset.to_dict()
    payload.update(
        {
            "operation": ctx.command.command_id,
            "object": obj.Name,
            "region": str(region.sem_id),
            "role": SemanticRole.OVERSET_VOLUME.value,
            "background": background.Name,
            "background_volume_mm3": round(background_after, 6),
            "background_unchanged": True,
            # The kernel's answers, kept beside the bounding-box ones rather
            # than replacing them: where they differ, the background is not a
            # box, and that difference is the finding.
            "exact": {
                "region_volume_mm3": round(region_mm3, 6),
                "overlap_volume_mm3": round(overlap_mm3, 6),
                "outside_volume_mm3": round(outside_mm3, 6),
                "contained": outside_mm3 <= CONTAINMENT_TOL_REL * region_mm3,
            },
            "mesh_intent": _mesh_intent(ctx),
        }
    )
    ctx.artifacts.append(OperationArtifact(kind="overset_region", payload=payload))
    ctx.impacts.append(
        SemanticImpact(
            sem_id=region.sem_id,
            effect="created",
            note=(
                f"overset region over {background.Name}: "
                f"{overlap_mm3:.6g} mm^3 of overlap, {outside_mm3:.6g} mm^3 "
                f"outside"
            ),
        )
    )

    if outside_mm3 > CONTAINMENT_TOL_REL * region_mm3:
        ctx.warnings.append(
            f"{outside_mm3:.6g} mm^3 of the overset region "
            f"({outside_mm3 / region_mm3:.2%}) lies outside {background.Name}. "
            f"Those cells have no background behind them to interpolate from. "
            f"That is intended where a component grid reaches a domain "
            f"boundary and is a hole in the interpolation where it is not -- "
            f"geometry cannot tell which, so it is reported rather than "
            f"decided (§2.4)."
        )
    ctx.warnings.append(
        f"the region overlaps {background.Name} by {overlap_mm3:.6g} mm^3 "
        f"({overlap_mm3 / region_mm3:.2%} of the region). Whether that is "
        f"enough overlap depends on cell size, which §17.5 gives the mesher, not "
        f"FoamCAD: what is published here is the exact geometry, the region ID "
        f"and the meshing intent. Artifact 1 marks this row review_required."
    )


# ------------------------------------------------------- zone splitting
#
# Rotating and porous regions are the same act: carve a zone out of the fluid
# and make the two halves separate volumes that meet at an interface. Only the
# role differs, and the role is what the solver reads. Writing them twice would
# be two chances to get the interface wrong.


#: The parametric zone shapes (any other `zone` names a solid body; the spec's enum reads this).
ZONE_SHAPES = ("cylinder", "box")


def _zone_solid(ctx: HandlerContext):
    """Build the zone the fluid is split by, from `zone=` params."""
    FoamApp = _foamcad()
    Part = _part()
    shape = str(ctx.command.params.get("zone", "cylinder")).lower()

    # IB-12: any solid body in the document can be the zone (a rotor's swept
    # envelope, an imported porous insert). Looked up first, by exact name, so
    # a body called "Cylinder" is the body, not the parametric keyword.
    raw = str(ctx.command.params.get("zone", "cylinder"))
    body = _doc(ctx).getObject(raw) if raw not in ZONE_SHAPES else None
    if body is not None and getattr(body, "Shape", None) is not None and body.Shape.Solids:
        return world_shape(body)

    if shape == "cylinder":
        radius = to_mm(_require(ctx, "radius"))
        height = to_mm(_require(ctx, "height"))
        base = [to_mm(v) for v in ctx.command.params.get("base") or ()] or [0.0, 0.0, 0.0]
        axis = list(ctx.command.params.get("axis") or (0.0, 0.0, 1.0))
        if radius <= 0.0 or height <= 0.0:
            raise GeometryError(
                f"{ctx.command.command_id}: a zone cylinder needs a positive "
                f"radius and height, got {radius} and {height}"
            )
        return Part.makeCylinder(
            radius, height, FoamApp.Vector(*base), FoamApp.Vector(*axis)
        )

    if shape == "box":
        lengths = [to_mm(v) for v in _require(ctx, "lengths")]
        position = [to_mm(v) for v in ctx.command.params.get("position") or ()] or [
            0.0,
            0.0,
            0.0,
        ]
        if len(lengths) != 3 or any(length <= 0.0 for length in lengths):
            raise GeometryError(
                f"{ctx.command.command_id}: a zone box needs three positive "
                f"lengths, got {lengths}"
            )
        return Part.makeBox(*lengths, FoamApp.Vector(*position))

    raise GeometryError(
        f"{ctx.command.command_id}: unknown zone {shape!r}; expected 'cylinder', "
        f"'box' or the name of a solid body"
    )


def _fuse_groups(shapes, fuzzy: float = 0.0, merge: dict | None = None) -> list:
    """generalFuse (IB-02): each input's solids, imprinted where inputs meet.

    Where two inputs touch, their pieces carry the *same* face -- one
    topological entity, split identically on both sides -- which is what makes
    an interface conformal. (Stored on separate document objects the faces
    stay geometrically identical, edge for edge, but each object's recompute
    gives it its own location, so they stop being the same face; the
    SharedTopology compound below keeps them one.) Where they overlap, the overlap is one piece listed
    under both inputs. An input the fuse left unmodified (a zone wholly
    inside the fluid) gets an empty map entry; its pieces are its own solids.

    Each input goes in as a copy tagged with its 1-based position and no
    element map of its own, so every piece's element map names the input
    face it came from (`_face_lineage` reads it).

    Two input forms are normalised first, because the kernel handles neither:
    a compound gets an empty map entry however it was cut (so a zone in a
    compound fluid read as "does not intersect"), and a solid whose
    orientation is Reversed yields pieces with negative volume, invalid where
    the fuse added a shell. A compound of one solid is that solid (same
    faces, same numbering). A reversed one-shell solid is rebuilt forward on
    the same shell, faces in the same order.

    A compound of several solids (ISSUE-26) is not fused: a solid body is
    what the user modelled. Each of its solids goes into the generalFuse as
    its own input (`_split_solids`), so solids that touch share their joint
    face, and all their pieces are that input's group. Solids of one input
    that overlap are refused. Only a position in `merge` (a fluid group) is
    fused into the volumes its solids make (`_merge_solids`); `merge[i]` is
    filled with one list per volume: the 1-based numbers of the compound's
    solids in it.
    """
    Part = _part()
    merge = merge or {}
    args, spans, split = [], [], set()
    for tag, shape in enumerate(shapes, start=1):
        if tag - 1 in merge and len(shape.Solids) > 1:
            parts, islands = _merge_solids(shape, tag, fuzzy)
            merge[tag - 1][:] = islands
            spans.append((len(args), len(args) + len(parts)))
            args.extend(parts)
            continue
        if len(shape.Solids) > 1:
            solids = _split_solids(shape, tag)
            split.add(len(spans))
            spans.append((len(args), len(args) + len(solids)))
            args.extend(solids)
            continue
        if shape.ShapeType in ("Compound", "CompSolid"):
            if len(shape.Solids) != 1 or len(shape.Faces) != len(shape.Solids[0].Faces):
                raise ValueError(
                    f"input {tag} is a {shape.ShapeType.lower()} of "
                    f"{len(shape.Solids)} solid(s) and {len(shape.Faces)} face(s); "
                    f"remove the loose faces first"
                )
            shape = shape.Solids[0]
        if shape.ShapeType == "Solid" and shape.Orientation == "Reversed" and len(shape.Shells) == 1:
            shape = Part.Solid(shape.Shells[0])
        shape = shape.copy()
        shape.ElementMap = {}
        shape.Tag = tag
        spans.append((len(args), len(args) + 1))
        args.append(shape)
    _, pieces = args[0].generalFuse(args[1:], fuzzy)
    groups = [
        [p for p in group if p.ShapeType == "Solid"] or list(arg.Solids)
        for arg, group in zip(args, pieces)
    ]
    for n in split:
        a, b = spans[n]
        for i in range(a, b):
            for j in range(i + 1, b):
                common = _overlap(groups[i], groups[j])
                if common > 0.0:
                    raise ValueError(
                        f"solids {i - a + 1} and {j - a + 1} of input {n + 1} overlap by "
                        f"{common:.6g} mm^3; a body's solids may touch but not overlap"
                    )
    return [[p for g in groups[a:b] for p in g] for a, b in spans]


def _split_solids(shape, tag: int) -> list:
    """A multi-solid compound's solids, each to go into the generalFuse on its own.

    The compound is tagged `tag` with a fresh element map first, so each
    solid's faces are named by the compound's face numbers (solid 2's first
    face of a two-box compound is `Face7`) and `_face_lineage` traces every
    piece back to the compound. A face in no solid is refused, not dropped.
    A reversed one-shell solid is rebuilt forward on its shell, which keeps
    the names.
    """
    compound = shape.copy()
    compound.ElementMap = {}
    compound.Tag = tag
    solids = compound.Solids
    faces = [f for s in solids for f in s.Faces]
    loose = [f for f in compound.Faces if not any(f.isSame(g) for g in faces)]
    if loose:
        raise ValueError(
            f"input {tag} holds {len(loose)} face(s) outside its {len(solids)} "
            f"solids; remove the loose faces first"
        )
    out = []
    for solid in solids:
        if solid.Orientation == "Reversed" and len(solid.Shells) == 1:
            solid = _part().Solid(solid.Shells[0])
            solid.Tag = tag
        out.append(solid)
    return out


def _merge_solids(shape, tag: int, fuzzy: float) -> tuple[list, list]:
    """Fuse a multi-solid compound's solids into the volumes they make.

    Solids that touch or overlap become one solid (coplanar faces merged);
    solids that touch nothing stay separate solids. Returns the solids and,
    for each, the 1-based numbers of the compound's solids it holds. The
    compound is tagged `tag` with a fresh element map first, so each result
    face's mapped name names the compound face(s) it came from, and
    `_face_lineage` can trace it through the generalFuse that follows.
    """
    compound = shape.copy()
    compound.ElementMap = {}
    compound.Tag = tag
    solids = compound.Solids
    if len(compound.Faces) != sum(len(s.Faces) for s in solids):
        raise ValueError(
            f"input {tag} holds {len(compound.Faces)} face(s) but its "
            f"{len(solids)} solids have {sum(len(s.Faces) for s in solids)}; "
            f"remove the loose faces first"
        )
    fused = solids[0].fuse(solids[1:], fuzzy) if fuzzy > 0.0 else solids[0].fuse(solids[1:])
    fused = fused.removeSplitter()
    parts = list(fused.Solids)
    if not parts or not fused.isValid() or any(p.Volume <= 0.0 for p in parts):
        raise ValueError(
            f"input {tag}'s {len(solids)} solids do not fuse into a valid volume; "
            f"check them with Check Geometry"
        )
    islands = [
        [i for i, s in enumerate(solids, start=1) if contains(part, s.Vertexes[0].Point, 1e-6, True)]
        for part in parts
    ]
    return parts, islands


def _islands_note(islands: list) -> str:
    """'solids 1, 2 | solid 3' -- which of a fluid compound's solids are one volume."""
    return " | ".join(
        f"solid{'s' if len(group) > 1 else ''} {', '.join(map(str, group))}" for group in islands
    )


def _one(solids):
    return solids[0] if len(solids) == 1 else _part().Compound(solids)


def _placed_for(obj, shape):
    """The world `shape` as `obj`'s own Shape: itself, unless a container above `obj` moves it."""
    return shape if container_frame(obj).isIdentity(1e-9) else from_world(obj, shape)


def _hold(obj, shape) -> None:
    """Give an existing `obj` the world-placed `shape`, leaving it where it is.

    `obj.Shape = shape` takes the shape's own placement as the object's (the
    identity, for a fuse piece), and a parametric object such as a Part::Box
    then recomputes from its parameters at that placement: TD-L6-002 moved a
    body from (20,0,0) to the origin that way. So the shape goes in expressed
    in the object's own frame, the object keeps its Placement, and the touch
    the assignment made is purged, so the recompute that follows keeps the
    imprint instead of regenerating it. Dependents are touched so they still
    see the new shape. A later edit of the parameters regenerates the body,
    and the imprint with it, as any parametric edit would.
    """
    placement = obj.Placement
    held = _placed_for(obj, shape).copy()
    held.transformShape(placement.inverse().toMatrix(), True)
    held.Placement = placement
    obj.Shape = held
    obj.purgeTouched()
    for dependent in obj.InList:
        dependent.touch()


def _face_lineage(ctx: HandlerContext, obj, tag: int, group: list, shape, interface=()) -> bool:
    """Record in `ctx.lineage` which of `obj`'s old faces became which faces of `shape`.

    `group` is the input's pieces from `_fuse_groups` (input number `tag`) and
    `shape` is what `obj` is about to hold. The kernel's element map names each
    piece face's source: `FaceN;:H<tag>...` for the input face it was split
    from or kept as, and, on a shared face, the other input's face inside the
    `M2(...)` of the name. A face with no map entry is from an input the fuse
    left alone, so it keeps its number. This is the operation's own record
    (reconciliation rungs 1-2), so named faces follow the imprint instead of
    being guessed at geometrically.

    `interface` lists new faces (`FaceN`) that an interface region is about to
    name. An old face split into such a face and others keeps only the others:
    the contact patch is now the interface, and one face claimed by two
    boundary patches would block publication. An old face that became nothing
    but interface keeps it, so the clash is reported rather than hidden.
    Returns whether any old face lost its contact patch this way.
    """
    mapped = {}
    for solid in group:
        for k, face in enumerate(solid.Faces, start=1):
            name = solid.getElementMappedName(f"Face{k}") or ""
            mapped.setdefault(face.hashCode(), []).append(
                (face, solid, name[0] if isinstance(name, tuple) else name)
            )
    doc = _doc(ctx).Name
    old = world_shape(obj)
    lineage = {}
    for j, face in enumerate(shape.Faces, start=1):
        solid, name = next(
            ((s, m) for f, s, m in mapped.get(face.hashCode(), ()) if f.isSame(face)), (None, "")
        )
        if not name:
            sources = {j}
        else:
            sources = {int(n[4:]) for n, h in re.findall(r"(Face\d+);:(?:M;\w+;:)?H([0-9a-fA-F]+)", name)
                       if int(h, 16) == tag}
            # A solid of a multi-solid input that the fuse left alone keeps the
            # compound's plain name ("Face13"), which has no history.
            plain = re.fullmatch(r"Face(\d+)", name)
            if plain and solid.Tag == tag:
                sources.add(int(plain.group(1)))
            history = solid.getElementHistory(name)
            if history:
                source_tag, source, _ = history
                primary = re.match(r"Face(\d+)", source or "")
                if source_tag == tag and primary:
                    sources.add(int(primary.group(1)))
            if not sources:
                # BUG-016: a face shared with another input is named after that
                # input only (`Face1;:M#5e;GFS;:H1`). It is still a piece of one
                # of this body's own faces: the one it lies wholly on.
                sources = _host_faces(old, face)
        for i in sorted(sources):
            key = str(TopologicalEntityRef(obj.Name, f"Face{i}", doc))
            lineage.setdefault(key, []).append(f"Face{j}")
    trimmed = False
    for key, faces in lineage.items():
        kept = [f for f in faces if f not in interface]
        trimmed |= bool(kept) and len(kept) < len(faces)
        ctx.lineage[key] = kept or faces
    return trimmed


def _host_faces(old, face) -> set:
    """Numbers of the faces of `old` that `face` lies wholly on (by the kernel's common)."""
    box = face.BoundBox
    box.enlarge(1e-6)
    hosts = set()
    for i, candidate in enumerate(old.Faces, start=1):
        if not candidate.BoundBox.intersect(box):
            continue
        try:
            overlap = face.common(candidate).Area
        except Exception:  # noqa: BLE001 - no common is no host
            continue
        if abs(overlap - face.Area) <= 1e-6 * max(face.Area, 1.0):
            hosts.add(i)
    return hosts


def _shared_faces(a, b) -> list:
    """(FaceN of a, FaceN of b) for every face the two shapes share."""
    faces = {}
    for i, face in enumerate(a.Faces, start=1):
        faces.setdefault(face.hashCode(), []).append((i, face))
    return [
        (i, j)
        for j, face in enumerate(b.Faces, start=1)
        for i, other in faces.get(face.hashCode(), ())
        if other.isSame(face)
    ]


def _overlap(first: list, second: list) -> float:
    """Volume of the pieces two fuse groups have in common."""
    return sum(p.Volume for p in first if any(p.isSame(q) for q in second))


def _region_name(ctx: HandlerContext, key: str, default: str) -> str:
    """The region name the user gave as *key*, else *default* or, when a region has it, `default 2`... (F-11-15)."""
    from .cuts import _unique_name  # noqa: PLC0415

    return str(ctx.command.params.get(key) or _unique_name(ctx, default))


def _volume_region(ctx: HandlerContext, obj, name: str, role: SemanticRole):
    region = SemanticRegion(
        sem_id=new_volume_region_id(),
        names=NameTriple.from_display(name),
        role=role,
        intent=PublishIntent.FLUID_VOLUME,
    )
    ctx.regions.add_region(region)
    ctx.regions.membership(region.sem_id, ctx.revision.rev_id).add(
        TopologicalEntityRef(obj.Name, "", _doc(ctx).Name)
    )
    ctx.impacts.append(
        SemanticImpact(sem_id=region.sem_id, effect="created", note=role.value)
    )
    return region


def _split_shapes(ctx: HandlerContext, fluid, label: str):
    """The fluid's (inside, outside) halves for the zone in `ctx`'s params."""
    zone = _zone_solid(ctx)

    # Partition on one generalFuse (IB-12) rather than a common and a cut: the
    # two halves' interface faces are split identically (one shared face in
    # the fuse), so the interface is conformal by construction. A fluid held
    # as several solids is fused into the volumes they make first (ISSUE-26).
    islands: list = []
    try:
        fluid_pieces, zone_pieces = _fuse_groups([world_shape(fluid), zone], merge={0: islands})
    except Exception as exc:  # noqa: BLE001 - the kernel's refusal, reported
        raise GeometryError(
            f"{ctx.command.command_id}: {fluid.Name} could not be split by the zone: {exc}"
        ) from None
    inside_solids = [p for p in fluid_pieces if any(p.isSame(q) for q in zone_pieces)]
    outside_solids = [p for p in fluid_pieces if not any(p.isSame(q) for q in inside_solids)]
    inside_shape = _one(inside_solids) if inside_solids else _part().Shape()
    outside_shape = _one(outside_solids) if outside_solids else _part().Shape()

    if not inside_shape.Solids:
        raise GeometryError(
            f"{ctx.command.command_id}: the zone does not intersect "
            f"{fluid.Name}. There is no {label} region to create; check the "
            f"zone's position and axis."
        )
    if not outside_shape.Solids:
        raise GeometryError(
            f"{ctx.command.command_id}: the zone swallows {fluid.Name} whole, "
            f"so there is no surrounding fluid left. A {label} region that is "
            f"the entire domain is a property of the domain, not a region."
        )
    for part, piece in ((label, inside_shape), ("surrounding fluid", outside_shape)):
        if not piece.isValid() or piece.Volume <= 0.0:
            raise GeometryError(
                f"{ctx.command.command_id}: splitting {fluid.Name} by the zone "
                f"gave an invalid {part} volume ({len(piece.Shells)} shell(s), "
                f"{piece.Volume:.6g} mm^3). Nothing was changed; move or resize "
                f"the zone, or check {fluid.Name} with Check Geometry."
            )

    if islands:
        ctx.warnings.append(
            f"{fluid.Name}'s {sum(map(len, islands))} solids were fused into "
            f"{len(islands)} fluid volume(s) ({_islands_note(islands)}); volumes "
            f"that do not touch stay separate solids."
        )
    return inside_shape, outside_shape


#: The split's inputs, stored on its inside half, so an edit upstream of the
#: fluid splits it again (BUG-030).
ZONE_SPLIT_PROPERTY = "FoamCADZoneSplit"


#: Directions of the three waves in `_shape_signature`; no two parallel, none along a direction models are built in.
_WAVES = ((11.3, 4.7, 2.9), (-3.1, 12.1, 5.3), (4.3, -2.3, 13.7))


def _shape_signature(shape) -> list:
    """Volume, area and where the faces lie: the same whether the shape was drawn or not.

    A BoundBox is read from the display mesh once there is one, so drawing, publishing or opening a model made a fresh
    fluid out of date (F-16-16). The third entry is a sum over the faces, whatever their order; it changes when a hole
    or a ring of holes moves, which volume, area and box do not show.
    """
    import math  # noqa: PLC0415

    area = shape.Area
    scale, place = 1.0 / (math.sqrt(area) or 1.0), [0.0, 0.0, 0.0]
    for face in shape.Faces:
        centre, weight = face.CenterOfMass, face.Area
        for i, (x, y, z) in enumerate(_WAVES):
            place[i] += weight * math.sin(scale * (x * centre.x + y * centre.y + z * centre.z) + 0.7)
    return [shape.Volume, area, place]


def _same_shape(shape, recorded) -> bool:
    """Whether *recorded*, an earlier `_shape_signature`, is the one of *shape*."""
    volume, area, place = _shape_signature(shape)

    def near(now, then, size):
        return abs(now - then) <= 1e-6 + 1e-9 * abs(size)

    if not near(volume, recorded[0], volume) or not near(area, recorded[1], area):
        return False
    if len(recorded[2]) == 3:
        return all(near(now, then, area) for now, then in zip(place, recorded[2]))
    # A file of FoamCAD 1.1.6 or older holds a BoundBox: the loose one of a shape that was not drawn, or the one of the
    # display mesh. That one lies on one side of the exact box all round, while the box of a moved body lies outside on
    # one side and inside on the other.
    box = shape.copy(True, False).BoundBox
    if all(near(now, then, box.DiagonalLength) for now, then in zip(
            (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax), recorded[2])):
        return True
    box = shape.optimalBoundingBox(False, False)
    out = [low - then for low, then in zip((box.XMin, box.YMin, box.ZMin), recorded[2])]
    out += [then - high for high, then in zip((box.XMax, box.YMax, box.ZMax), recorded[2][3:])]
    slack = 1e-5 + 1e-7 * box.DiagonalLength
    return max(map(abs, out)) <= 0.01 * box.DiagonalLength and (min(out) >= -slack or max(out) <= slack)


def _remember_split(ctx: HandlerContext, inside, outside, fluid, label: str) -> None:
    import json  # noqa: PLC0415
    from ..agent.codec import encode  # noqa: PLC0415 - agent imports cfd

    try:
        record = json.dumps({"params": encode(dict(ctx.command.params)), "label": label,
                             "outside": outside.Name,
                             "fluid_signature": _shape_signature(world_shape(fluid))}, sort_keys=True)
    except (TypeError, ValueError):
        return  # a value the codec cannot store: the split simply is not replayable
    inside.addProperty("App::PropertyString", ZONE_SPLIT_PROPERTY, "FoamCAD",
                       "zone split inputs, replayed when the split fluid changes")
    inside.setEditorMode(ZONE_SPLIT_PROPERTY, 1)
    setattr(inside, ZONE_SPLIT_PROPERTY, record)


def refresh_zone_splits(ctx: HandlerContext, changed: set) -> tuple[list, list]:
    """Split again every zone whose fluid (or zone body) is in *changed*.

    Returns (refreshed object names, stale messages), like
    `refresh_extractions`. A split that now fails leaves both halves as they
    were and is reported stale.
    """
    import dataclasses  # noqa: PLC0415
    import json  # noqa: PLC0415
    from ..agent.codec import decode  # noqa: PLC0415

    refreshed, stale = [], []
    for inside in objects_tagged(ctx.document, (ZONE_SPLIT_PROPERTY,)):  # BUG-4528: not every object per command
        stored = getattr(inside, ZONE_SPLIT_PROPERTY, "")
        if not stored:  # BUG-2328: SplitFrom is read only on a zone split
            continue
        fluid = getattr(inside, "SplitFrom", None)
        if fluid is None:
            continue
        record = json.loads(stored)
        params = decode(record["params"])
        if not {fluid.Name, str(params.get("zone", ""))} & changed:
            continue
        if (record.get("fluid_signature") is not None and _same_shape(world_shape(fluid), record["fluid_signature"])
                and str(params.get("zone", "")) not in changed):
            continue
        outside = _doc(ctx).getObject(record["outside"])
        replay = dataclasses.replace(
            ctx, command=dataclasses.replace(ctx.command, params=params))
        try:
            if outside is None:
                raise GeometryError(f"its outside half {record['outside']} is gone")
            inside_shape, outside_shape = _split_shapes(replay, fluid, record["label"])
        except GeometryError as exc:
            stale.append(f"{inside.Name}: {exc}")
            continue
        inside.Shape, outside.Shape = _placed_for(inside, inside_shape), _placed_for(outside, outside_shape)
        setattr(inside, ZONE_SPLIT_PROPERTY,
                json.dumps({**record, "fluid_signature": _shape_signature(world_shape(fluid))}, sort_keys=True))
        for half in (inside, outside):
            refreshed.append(half.Name)
            changed.add(half.Name)  # a zone split from this half follows it too
            ctx.modified.append(EntityRef("object", half.Name))
    return refreshed, stale


def volume_inside_point(shape):
    """F4: (point, clearance) inside `shape` and at least 1e-3 of its diagonal from its walls, or None."""
    from ..semantic import inside_point  # noqa: PLC0415

    FoamApp, Part = _foamcad(), _part()
    # A half of two or more solids (a zone that cuts the fluid apart) is a Compound, which has no centre of
    # mass: the point is sought in its largest solid, which lies inside the half as well.
    if getattr(shape, "ShapeType", None) in ("Compound", "CompSolid") and shape.Solids:
        shape = max(shape.Solids, key=lambda s: float(s.Volume))
    box = shape.BoundBox
    boundary = Part.Compound(shape.Faces)
    tol = 1e-3 * box.DiagonalLength

    def inside(p):
        return contains(shape, FoamApp.Vector(*p), 1e-7, False)

    def clearance(p):
        return boundary.distToShape(Part.Vertex(FoamApp.Vector(*p)))[0]

    centre = shape.CenterOfMass
    return inside_point.find((box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax), inside, clearance,
                             tol, start=(centre.x, centre.y, centre.z))


def _zone_axis(ctx: HandlerContext, inside_shape):
    """F4: (origin, axis) of a rotating zone, or None when its shape gives no axis.

    A cylinder zone: its `axis` param. A named body: the axis of its largest cylindrical (or conical) face.
    The origin is the zone's centre of mass, moved onto that axis.
    """
    from ..semantic.pair_checks import zone_axis  # noqa: PLC0415

    raw = str(ctx.command.params.get("zone", "cylinder"))
    body = _doc(ctx).getObject(raw) if raw not in ZONE_SHAPES else None
    point = direction = None
    if body is not None and getattr(body, "Shape", None) is not None and body.Shape.Solids:
        turned = [f for f in world_shape(body).Faces if type(f.Surface).__name__ in ("Cylinder", "Cone")]
        if turned:
            face = max(turned, key=lambda f: f.Area)
            point, direction = tuple(face.Surface.Center), tuple(face.Surface.Axis)
    elif raw.lower() == "cylinder":
        point = tuple(to_mm(v) for v in ctx.command.params.get("base") or ()) or (0.0, 0.0, 0.0)
        direction = tuple(ctx.command.params.get("axis") or (0.0, 0.0, 1.0))
    axis = zone_axis(direction) if direction is not None else None
    if axis is None:
        return None
    c = centre_of_mass(inside_shape)
    along = sum((cc - pp) * aa for cc, pp, aa in zip((c.x, c.y, c.z), point, axis))
    origin = tuple(round(pp + along * aa, 9) + 0.0 for pp, aa in zip(point, axis))
    return origin, axis


def _sliding_pair(ctx: HandlerContext, zone_region, inside, outside, pairs) -> str:
    """F4: the faces the rotating zone shares with the fluid, named as two sides and paired as a
    slidingInterface (coincident) on the zone, through SEM.SURFACE.CREATE and SEM.INTERFACE.CREATE (staged,
    so the split stays one undo step). Returns the pair's sem_id."""
    from ..naming.handlers import interface_create, surface_create  # noqa: PLC0415
    from ..semantic import bulk  # noqa: PLC0415
    from .cuts import _unique_name  # noqa: PLC0415
    from .extraction_workflow import _stage  # noqa: PLC0415

    plan = bulk.generate_interface_names(
        [bulk.InterfacePair(key_a="a", key_b="b", side_a=inside.Label or inside.Name,
                            side_b=outside.Label or outside.Name)],
        existing_exports=ctx.regions.export_names())
    names = {(p.key, p.name_field.value): p.after for p in plan.proposals}
    sides = {}
    for key, obj, faces in (("a", inside, pairs["inside"]), ("b", outside, pairs["outside"])):
        _stage(ctx, "SEM.SURFACE.CREATE", {
            "name": names[(key, "display_name")], "export_name": names[(key, "export_name")],
            "role": SemanticRole.INTERFACE_SIDE.value, "members": [f"{obj.Name}.{face}" for face in faces],
        }, surface_create)
        sides[key] = [a for a in ctx.artifacts if a.kind == "semantic_region"][-1].payload["sem_id"]
    _stage(ctx, "SEM.INTERFACE.CREATE", {
        "name": _unique_name(ctx, f"{zone_region.display_name} sliding interface"), "side_a": sides["a"], "side_b": sides["b"],
        "kind": "slidingInterface", "transform": {"type": "coincident"}, "zone": str(zone_region.sem_id),
    }, interface_create)
    return [a for a in ctx.artifacts if a.kind == "interface_pair"][-1].payload["interface"]


def _split_fluid(ctx: HandlerContext, *, inside_role: SemanticRole, label: str) -> None:
    """Carve a zone out of the fluid; both halves become named volumes.

    The interface between them is the whole point. An MRF zone that is a
    separate *solid* but shares no identified boundary with the fluid around it
    is not a rotating region -- it is a body floating in a mesh, and the solver
    has nowhere to put the frame change.
    """
    doc = _doc(ctx)
    fluid = _object(ctx, str(_require(ctx, "fluid")))
    inside_shape, outside_shape = _split_shapes(ctx, fluid, label)

    inside = doc.addObject("Part::Feature", ctx.command.params.get("name", label.capitalize()))
    outside = doc.addObject(
        "Part::Feature", ctx.command.params.get("outside_name", "Stationary")
    )
    # The halves replace the fluid (BUG-029). A link is what marks a body as
    # consumed (`top_level_objects`); without it the split fluid stayed in
    # the model, overlapping both halves and asking for names of its own.
    for half, shape in ((inside, inside_shape), (outside, outside_shape)):
        half.addProperty("App::PropertyLink", "SplitFrom", "FoamCAD",
                         "The fluid this zone split replaced")
        half.SplitFrom = fluid
        join_container(ctx, half)  # before the shape: it goes in the frame of the fluid's container
        half.Shape = _placed_for(half, shape)
    fluid.Visibility = False
    _remember_split(ctx, inside, outside, fluid, label)

    _recompute(ctx, inside)
    _recompute(ctx, outside)
    _record(ctx, inside)
    _record(ctx, outside)
    ctx.modified.append(EntityRef("object", fluid.Name))

    inside_region = _volume_region(ctx, inside, _region_name(ctx, "region_name", label.capitalize()), inside_role)
    # The surrounding fluid is the fluid, less the zone: an existing region
    # moves onto it rather than staying on the fluid beside a new one.
    kept = _whole_object_volume_region(ctx, fluid)
    if kept is not None:
        outside_region, membership = kept
        membership.remove(next(r for r in membership.members
                               if r.object_name == fluid.Name and not r.subelement))
        membership.add(TopologicalEntityRef(outside.Name, "", doc.Name))
        outside_region.classify(SemanticRole.STATIONARY_VOLUME)
        if ctx.command.params.get("outside_region_name"):
            outside_region.rename_display(str(ctx.command.params["outside_region_name"]))
        ctx.impacts.append(SemanticImpact(sem_id=outside_region.sem_id, effect="modified",
                                          note=SemanticRole.STATIONARY_VOLUME.value))
    else:
        outside_region = _volume_region(
            ctx,
            outside,
            _region_name(ctx, "outside_region_name", "Stationary fluid"),
            SemanticRole.STATIONARY_VOLUME,
        )

    # The interface: the faces the two halves share. Both sides are recorded,
    # because an interface with one side is a wall.
    shared = _shared_faces(inside_shape, outside_shape)
    pairs = {
        "inside": [f"Face{i}" for i in sorted({i for i, _ in shared})],
        "outside": [f"Face{j}" for j in sorted({j for _, j in shared})],
    }

    if not pairs["inside"] or not pairs["outside"]:
        raise GeometryError(
            f"{ctx.command.command_id}: the two halves share no boundary "
            f"({len(pairs['inside'])} / {len(pairs['outside'])} interface "
            f"faces). Without a shared interface the solver has nowhere to "
            f"apply the {label} condition."
        )

    # F4: both halves are fluid, each with a point proven inside it; a rotating zone gets its centre and
    # axis and its shared faces become a slidingInterface pair on it.
    for region, shape in ((inside_region, inside_shape), (outside_region, outside_shape)):
        region.region_type = "fluid"
        found = volume_inside_point(shape)
        region.inside_point = tuple(round(c, 9) + 0.0 for c in found[0]) if found else None
        if found is None:
            ctx.warnings.append(f"{region.display_name!r}: no point was found inside it, clear of its walls; "
                                f"FoamMesh needs one to seed the cell zone")
    interface = None
    if inside_role is SemanticRole.ROTATING_VOLUME:
        placed = _zone_axis(ctx, inside_shape)
        if placed is None:
            ctx.warnings.append(f"{inside_region.display_name!r}: its shape gives no rotation axis; set the "
                                f"zone's origin and axis before the sliding interface can be checked")
        else:
            inside_region.origin, inside_region.axis = placed
        interface = _sliding_pair(ctx, inside_region, inside, outside, pairs)

    ctx.artifacts.append(
        OperationArtifact(
            kind="zone_split",
            payload={
                "operation": ctx.command.command_id,
                "interface": interface,
                "fluid": fluid.Name,
                "inside": {
                    "object": inside.Name,
                    "region": str(inside_region.sem_id),
                    "role": inside_role.value,
                    "volume_mm3": round(inside_shape.Volume, 6),
                    "interface_faces": pairs["inside"],
                },
                "outside": {
                    "object": outside.Name,
                    "region": str(outside_region.sem_id),
                    "role": SemanticRole.STATIONARY_VOLUME.value,
                    "volume_mm3": round(outside_shape.Volume, 6),
                    "interface_faces": pairs["outside"],
                },
            },
        )
    )
    if interface is None:
        ctx.warnings.append(
            f"the {label} interface has {len(pairs['inside'])} face(s) on the "
            f"{label} side and {len(pairs['outside'])} on the stationary side. "
            f"Artifact 1 marks this operation review_required: pair them and "
            f"confirm the zone before publishing (§12.10)."
        )
    else:
        # The pair is made, but the zone is still a physics decision geometry cannot confirm.
        ctx.warnings.append(
            f"the {label} interface ({len(pairs['inside'])} / {len(pairs['outside'])} face(s)) is paired as a "
            f"sliding interface. Artifact 1 marks this operation review_required: confirm the zone, its "
            f"axis and its extent before publishing (§12.10)."
        )


def rotating_region(ctx: HandlerContext) -> None:
    """CFD.ROTATING_REGION (§11): an MRF/sliding zone inside the fluid."""
    _split_fluid(ctx, inside_role=SemanticRole.ROTATING_VOLUME, label="rotating")


def porous_region(ctx: HandlerContext) -> None:
    """CFD.POROUS_REGION (§11): a porous zone inside the fluid."""
    _split_fluid(ctx, inside_role=SemanticRole.POROUS_VOLUME, label="porous")


# ------------------------------------------------------------ CHT split


def cht_split(ctx: HandlerContext) -> None:
    """CFD.CHT_SPLIT (§11): pair the faces where fluid meets solid.

    Artifact 1 records this as tolerance-sensitive, and it is: the answer is
    entirely a function of how close two faces have to be before they are
    called touching. A CAD assembly that looks closed can carry micron gaps at
    every joint, and the same model gives a different interface count at 1 µm
    and at 10 µm.

    So the tolerance is a parameter, it is reported in the artifact, and it is
    never inferred. A default that silently decided which faces conduct heat
    would be a physics decision taken by a rounding rule.

    A solid that is a compound of several solids is not fused: each is
    imprinted on its own and the object stays that compound (ISSUE-26).
    """
    fluid = _object(ctx, str(_require(ctx, "fluid")))
    solid = _object(ctx, str(_require(ctx, "solid")))
    tolerance = to_mm(ctx.command.params.get("tolerance", _mm(0.001)))

    if tolerance <= 0.0:
        raise GeometryError(
            f"{ctx.command.command_id}: tolerance must be positive, got "
            f"{tolerance} mm"
        )
    if fluid.Name == solid.Name:
        raise GeometryError(
            f"{ctx.command.command_id}: the fluid and the solid are the same "
            f"object ({fluid.Name})"
        )

    for obj in (fluid, solid):
        if obj.isDerivedFrom("App::Part"):  # it holds bodies and cannot take the imprint itself
            raise GeometryError(f"{ctx.command.command_id}: {obj.Name} is not a solid body")

    # IB-02: contact is the faces generalFuse makes shared, with `tolerance`
    # as its fuzzy value. The old test -- a face's centroid within tolerance of
    # the other skin -- missed every partial contact (a chip on a corner of a
    # plate: the plate face's centroid is nowhere near the chip), and paired
    # faces that were never split to the contact patch, so the mesh saw two
    # non-conformal faces. Here the contact patch is its own face, on both.
    fluid_whole, solid_whole = world_shape(fluid), world_shape(solid)
    solid_skin = _surface_of(solid_whole)
    fluid_skin = _surface_of(fluid_whole)
    islands: list = []
    try:
        fluid_pieces, solid_pieces = _fuse_groups(
            [fluid_whole, solid_whole], tolerance, merge={0: islands}
        )
    except Exception as exc:  # noqa: BLE001 - the kernel's refusal, reported
        raise GeometryError(
            f"{ctx.command.command_id}: {fluid.Name} and {solid.Name} could not "
            f"be imprinted: {exc}"
        ) from None
    overlap = _overlap(fluid_pieces, solid_pieces)
    if overlap > 0.0:
        raise GeometryError(
            f"{ctx.command.command_id}: {fluid.Name} and {solid.Name} overlap by "
            f"{overlap:.6g} mm^3. A CHT interface is a shared face, not a shared "
            f"volume; subtract the solid from the fluid first."
        )
    fluid_shape, solid_shape = _one(fluid_pieces), _one(solid_pieces)
    shared = _shared_faces(fluid_shape, solid_shape)

    contacts = [
        {
            "fluid_face": f"Face{i}",
            "gap_mm": round(
                solid_skin.distToShape(_part().Vertex(fluid_shape.Faces[i - 1].CenterOfMass))[0], 9
            ),
        }
        for i in sorted({i for i, _ in shared})
    ]
    solid_contacts = [
        {
            "solid_face": f"Face{j}",
            "gap_mm": round(
                fluid_skin.distToShape(_part().Vertex(solid_shape.Faces[j - 1].CenterOfMass))[0], 9
            ),
        }
        for j in sorted({j for _, j in shared})
    ]

    ctx.artifacts.append(
        OperationArtifact(
            kind="cht_contact",
            payload={
                "fluid": fluid.Name,
                "solid": solid.Name,
                "tolerance_mm": tolerance,
                "fluid_faces": contacts,
                "solid_faces": solid_contacts,
                "paired": len(shared),
                "conformal": True,
                "contact_area_mm2": round(
                    sum(fluid_shape.Faces[i - 1].Area for i, _ in shared), 6
                ),
            },
        )
    )

    if not contacts or not solid_contacts:
        raise GeometryError(
            f"{ctx.command.command_id}: {fluid.Name} and {solid.Name} do not "
            f"touch within {tolerance} mm ({len(contacts)} / "
            f"{len(solid_contacts)} candidate faces). They conduct no heat as "
            f"placed; widen the tolerance deliberately, or check the assembly."
        )

    # Keep the imprint: the face numbers above are the imprinted bodies'. A
    # named face split by the contact keeps only the part off it, as in
    # share_topology: the patch now conducts heat, it is no inlet or wall.
    trimmed = False
    for tag, (obj, group, shape, contact) in enumerate(
        ((fluid, fluid_pieces, fluid_shape, {c["fluid_face"] for c in contacts}),
         (solid, solid_pieces, solid_shape, {c["solid_face"] for c in solid_contacts})),
        start=1,
    ):
        trimmed |= _face_lineage(ctx, obj, tag, group, shape, contact)
        _hold(obj, shape)  # a copy: see share_topology
        _recompute(ctx, obj)
        ctx.modified.append(EntityRef("object", obj.Name))
    if islands:
        ctx.warnings.append(
            f"{fluid.Name}'s {sum(map(len, islands))} solids were fused into "
            f"{len(islands)} fluid volume(s) ({_islands_note(islands)})."
        )
    if trimmed:
        ctx.warnings.append(
            "a named face that now partly touches the other body keeps only the "
            "part that does not; the contact patch is the CHT interface."
        )
    # F-11-19: without the pair FoamMesh got the contact faces as outer walls
    next(x for x in ctx.artifacts if x.kind == "cht_contact").payload.update(
        _name_contact(ctx, fluid, solid, [c["fluid_face"] for c in contacts], [c["solid_face"] for c in solid_contacts]))

    if len(contacts) != len(solid_contacts):
        # Not an error -- a solid can touch the fluid across several faces that
        # meet one -- but it is exactly where an automatic pairing would guess.
        ctx.warnings.append(
            f"{len(contacts)} fluid face(s) touch {len(solid_contacts)} solid "
            f"face(s) within {tolerance} mm; the counts differ, so the pairing "
            f"is not one-to-one. Artifact 1's fallback for this row is manual "
            f"pairing (§12.10)."
        )
    ctx.warnings.append(
        f"contact was detected at {tolerance} mm. The same assembly gives a "
        f"different answer at a different tolerance, so confirm this is the "
        f"gap you meant before publishing."
    )


# ------------------------------------------------------- share topology


def _name_contact(ctx: HandlerContext, a, b, faces_a, faces_b) -> dict:
    """Name the contact faces of `a` and `b` as the two sides of an interface and pair them (staged: one undo step).
    A wall of just the contact faces becomes the side, with its name; a wall with more faces is left, and the clash is a
    finding that names it. A pair of one of these faces whose other side is gone (the fluid was extracted again) is
    replaced. Returns the ids; those of the pair that is there when an earlier run named the same faces."""
    from ..naming.interface_ops import interface_delete  # noqa: PLC0415
    from ..naming.handlers import interface_create, surface_classify, surface_create  # noqa: PLC0415
    from .cuts import _unique_name  # noqa: PLC0415
    from .extraction_workflow import _stage  # noqa: PLC0415

    wanted = {(a.Name, face) for face in faces_a}, {(b.Name, face) for face in faces_b}

    def faces_of(sem_id):  # in the numbers of the imprinted bodies
        if sem_id not in ctx.regions.regions:
            return set()
        refs = ctx.regions.membership(sem_id, ctx.revision.rev_id).members
        return {(ref.object_name, face) for ref in refs for face in ctx.lineage.get(str(ref), [ref.subelement])}

    for region in list(ctx.regions.regions.values()):
        if region.pair is None:
            continue
        sides = [(str(s), faces_of(s)) for s in (region.pair.side_a, region.pair.side_b)]
        for first, second in (sides, sides[::-1]):
            if (first[1], second[1]) == wanted:
                return {"side_a": first[0], "side_b": second[0], "interface": str(region.sem_id)}
        if any(s not in ctx.regions.regions for s in (region.pair.side_a, region.pair.side_b)) and any(
                faces in wanted for _side, faces in sides):
            _stage(ctx, "SEM.INTERFACE.DELETE", {"pair": str(region.sem_id)}, interface_delete)

    def side(owner, other, faces):
        for region in list(ctx.regions.regions.values()):  # a wall of just these faces (a named port): it is the side
            if (region.role in (SemanticRole.WALL, SemanticRole.UNCLASSIFIED, SemanticRole.INTERFACE_SIDE)
                    and region.pair is None and not region.locked
                    and faces_of(region.sem_id) == {(owner.Name, face) for face in faces}):
                if region.role is not SemanticRole.INTERFACE_SIDE:
                    _stage(ctx, "SEM.SURFACE.CLASSIFY", {"region": str(region.sem_id), "role": "interface_side"}, surface_classify)
                return str(region.sem_id)
        _stage(ctx, "SEM.SURFACE.CREATE", {
            "name": _unique_name(ctx, f"{owner.Label} to {other.Label}"),
            "role": "interface_side",
            "members": [f"{owner.Name}.{face}" for face in faces],
        }, surface_create)
        return [x for x in ctx.artifacts if x.kind == "semantic_region"][-1].payload["sem_id"]

    made = {"side_a": side(a, b, faces_a), "side_b": side(b, a, faces_b)}
    _stage(ctx, "SEM.INTERFACE.CREATE",
           {"name": _unique_name(ctx, f"Interface {a.Label} {b.Label}"), **made}, interface_create)
    made["interface"] = [x for x in ctx.artifacts if x.kind == "interface_pair"][-1].payload["interface"]
    return made


class SharedTopologyFeature:
    """FeaturePython proxy: the conformal compound of the `Bodies` it links.

    Faces shared between separate document objects cannot stay the same face:
    every Part::Feature recompute puts its own location on its shape, and a
    saved document stores each object's BREP separately. One compound keeps
    them shared -- a single shape with a single location, saved as one BREP --
    and `execute` re-imprints it from the bodies, so a recompute after a body
    changed shares the topology again instead of going stale.
    `BodySolids[i]` is how many of the compound's solids belong to `Bodies[i]`,
    in order.
    """

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, bodies, tolerance: float):
        obj.addProperty("App::PropertyLinkList", "Bodies", "SharedTopology")
        obj.addProperty("App::PropertyFloat", "Tolerance", "SharedTopology")
        obj.addProperty("App::PropertyIntegerList", "BodySolids", "SharedTopology")
        obj.Bodies = list(bodies)
        obj.Tolerance = float(tolerance)
        obj.Visibility = False  # the bodies stay what the user sees
        SharedTopologyFeature(obj)

    def execute(self, obj):
        shapes = [world_shape(b) for b in obj.Bodies]
        if len(shapes) < 2 or not all(s.Solids for s in shapes):
            return
        solids, counts = [], []
        for group in _fuse_groups(shapes, float(obj.Tolerance)):
            fresh = [p for p in group if not any(p.isSame(q) for q in solids)]
            solids.extend(fresh)
            counts.append(len(fresh))
        obj.BodySolids = counts
        obj.Shape = _placed_for(obj, _part().Compound(solids))

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def _no_shared_topology(command_id: str, names, tolerance: float) -> str:
    """M7 D-B030-9: the Share Topology refusal, with the body names as words and the tolerance rounded (it printed
    the list brackets and 17 digits)."""
    return (f"{command_id}: no two of {', '.join(str(n) for n in names)} touch within {tolerance:.3g} mm, "
            "so there is no topology to share.")


def share_topology(ctx: HandlerContext) -> None:
    """PREP.SHARE_TOPOLOGY (IB-02): make touching bodies conformal, name it.

    One generalFuse over `bodies=[...]`, `tolerance` as its fuzzy value. Every
    face where two bodies touch is imprinted identically on both, so a mesher
    sees one conformal interface instead of two mismatched coincident skins. Each touching
    pair is then named -- one surface region per side and an interface pairing
    them (`name_interfaces=False` skips this) -- because an unnamed interface
    is the first thing anyone has to find again by hand. A hidden
    SharedTopology compound of the imprinted bodies is created too: separate
    objects keep the faces identical but not shared once recomputed, and the
    compound is where they stay one face (a default DOC.EXPORT writes the
    bodies; DOC.EXPORT.BREP writes them as the compound's solids).

    Overlapping bodies are refused, not merged: which body owns the overlap is
    an engineering decision (fluid or solid?), and a fuse that took it would
    be making it silently. A body that is a compound of several solids stays
    one: its solids are imprinted separately, touching ones share their
    joint face, and solids of one body that overlap are refused (ISSUE-26).
    """
    names = list(ctx.command.params.get("bodies") or ())
    if len(names) < 2 or len(set(names)) != len(names):
        raise GeometryError(
            f"{ctx.command.command_id}: needs bodies=[two or more distinct "
            f"bodies]; got {names!r}"
        )
    objs = [_object(ctx, str(name)) for name in names]
    for obj in objs:
        if getattr(obj, "Shape", None) is None or not obj.Shape.Solids or obj.isDerivedFrom("App::Part"):
            raise GeometryError(f"{ctx.command.command_id}: {obj.Name} is not a solid body")
    tolerance = to_mm(ctx.command.params.get("tolerance", _mm(0.0)))
    if tolerance < 0.0:
        raise GeometryError(
            f"{ctx.command.command_id}: tolerance must not be negative, got {tolerance} mm"
        )

    try:
        groups = _fuse_groups([world_shape(obj) for obj in objs], tolerance)
    except Exception as exc:  # noqa: BLE001 - the kernel's refusal, reported
        raise GeometryError(f"{ctx.command.command_id}: the bodies could not be fused: {exc}") from None
    shapes = [_one(group) for group in groups]
    pairs = candidate_pairs([box_of(s) for s in shapes], tolerance)
    for i, j in pairs:
        overlap = _overlap(groups[i], groups[j])
        if overlap > 0.0:
            raise GeometryError(
                f"{ctx.command.command_id}: {objs[i].Name} and {objs[j].Name} "
                f"overlap by {overlap:.6g} mm^3. Shared topology joins bodies that "
                f"touch; decide which body owns the overlap and cut it from the other."
            )

    interfaces = []
    for i, j in pairs:
        shared = _shared_faces(shapes[i], shapes[j])
        if shared:
            interfaces.append({
                "a": objs[i].Name,
                "b": objs[j].Name,
                "faces_a": [f"Face{k}" for k in sorted({k for k, _ in shared})],
                "faces_b": [f"Face{k}" for k in sorted({k for _, k in shared})],
                "area_mm2": round(sum(shapes[i].Faces[k - 1].Area for k, _ in shared), 6),
            })
    if not interfaces:
        raise GeometryError(_no_shared_topology(ctx.command.command_id, names, tolerance))

    contact = {obj.Name: set() for obj in objs}
    if ctx.command.params.get("name_interfaces", True):
        for item in interfaces:
            contact[item["a"]].update(item["faces_a"])
            contact[item["b"]].update(item["faces_b"])
    trimmed = False
    for tag, (obj, group, shape) in enumerate(zip(objs, groups, shapes), start=1):
        trimmed |= _face_lineage(ctx, obj, tag, group, shape, contact[obj.Name])
        # A copy: the fuse leaves each shared face one TShape in both bodies,
        # which only lasts until the document is saved, and meanwhile an export
        # can give that face only one of its two side names. The compound
        # below is where the faces stay shared.
        _hold(obj, shape)
        _recompute(ctx, obj)
        ctx.modified.append(EntityRef("object", obj.Name))
    compound = _doc(ctx).addObject("Part::FeaturePython", "SharedTopology")
    SharedTopologyFeature.setup(compound, objs, tolerance)
    _recompute(ctx, compound)
    ctx.created.append(EntityRef("object", compound.Name))

    if ctx.command.params.get("name_interfaces", True):
        by_name = {obj.Name: obj for obj in objs}
        for item in interfaces:
            item.update(_name_contact(ctx, by_name[item["a"]], by_name[item["b"]], item["faces_a"], item["faces_b"]))

    ctx.artifacts.append(
        OperationArtifact(
            kind="shared_topology",
            payload={
                "bodies": [obj.Name for obj in objs],
                "compound": compound.Name,
                "tolerance_mm": tolerance,
                "interfaces": interfaces,
            },
        )
    )
    ctx.warnings.append(
        f"{len(interfaces)} interface(s) imprinted at {tolerance} mm; the bodies' "
        f"face numbers changed, and regions that named their faces follow the imprint."
    )
    if trimmed:
        ctx.warnings.append(
            "a named face that now partly touches another body keeps only the part "
            "that does not; the contact patch belongs to the interface."
        )


def _mm(value: float):
    from ..cad.units import Quantity  # noqa: PLC0415

    return Quantity(value, "mm")


# --------------------------------------------------------- baffle define


_FLUID_ROLES = (
    SemanticRole.FLUID_VOLUME,
    SemanticRole.ROTATING_VOLUME,
    SemanticRole.STATIONARY_VOLUME,
    SemanticRole.POROUS_VOLUME,
)


def _fluid_solids(ctx: HandlerContext) -> list:
    """The solids of every whole-object fluid volume region at this revision."""
    doc = _doc(ctx)
    solids = []
    for (sem_id, revision), membership in list(ctx.regions.memberships.items()):
        region = ctx.regions.regions.get(sem_id)
        if revision != ctx.revision.rev_id or region is None or region.role not in _FLUID_ROLES:
            continue
        for ref in membership.members:
            fluid = doc.getObject(ref.object_name) if not ref.subelement else None
            if fluid is not None and getattr(fluid, "Shape", None) is not None:
                solids.extend(world_shape(fluid).Solids)
    return solids


def _face_samples(face, n: int = 5) -> list:
    """Points on `face`: an n x n grid over its parameter range, kept if on the face."""
    u0, u1, v0, v1 = face.ParameterRange
    points = []
    for i in range(n):
        for j in range(n):
            u = u0 + (u1 - u0) * (i + 0.5) / n
            v = v0 + (v1 - v0) * (j + 0.5) / n
            point = face.valueAt(u, v)
            if face.isInside(point, 1e-6, True):
                points.append(point)
    return points or [face.CenterOfMass]


def _check_baffle_in_fluid(ctx: HandlerContext, obj, faces) -> None:
    """BUG-028: a baffle that crosses a fluid boundary is refused.

    A baffle is a wall inside the fluid. One partly inside a fluid and partly
    outside every fluid would be cut by the domain boundary at mesh time, and
    what the flow sees is not what was declared. A baffle wholly outside the
    fluids -- or declared before any fluid exists -- is accepted with a
    warning: the fluid may still be extracted around it.
    """
    solids = _fluid_solids(ctx)
    inside = outside = 0
    tolerance = 1e-6
    for face in faces:
        for point in _face_samples(face):
            if any(s.isInside(point, tolerance, False) for s in solids):  # isInside-ok: a count over many samples
                inside += 1
            elif not any(s.isInside(point, tolerance, True) for s in solids):  # isInside-ok: a count over many samples
                outside += 1
    if inside and outside:
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Name} crosses a fluid boundary "
            f"({inside} sample point(s) inside a fluid volume, {outside} outside "
            f"every fluid). A baffle is an internal wall; trim it to the fluid "
            f"or define it on the faces that lie inside."
        )
    if not inside:
        ctx.warnings.append(
            f"{obj.Name} is not inside a fluid volume yet"
            + ("" if solids else " (no fluid volume is defined)")
            + ". A baffle only acts once a fluid encloses it."
        )


def baffle_define(ctx: HandlerContext) -> None:
    """CFD.BAFFLE_DEFINE (§11): a zero-thickness internal wall.

    A baffle has no volume: it is a surface the flow sees from both sides. That
    makes it the one boundary that cannot be found by looking at what encloses
    the fluid -- it encloses nothing -- so it is declared, never inferred.

    `BAFFLE` is in `CRITICAL_ROLES`: misplacing one silently changes the flow
    path, so §12.15 will not auto-accept it across an edit and §12.16 blocks
    publication until it is reviewed.
    """
    obj = _object(ctx, str(_require(ctx, "object")))
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull() or not shape.Faces:
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Name} has no faces to define as a "
            f"baffle"
        )
    if shape.Solids:
        raise GeometryError(
            f"{ctx.command.command_id}: {obj.Name} is a solid. A baffle is a "
            f"zero-thickness surface the flow sees from both sides; a solid "
            f"baffle is an obstacle, and CFD.SUBTRACT_OBSTACLE is that."
        )

    faces = ctx.command.params.get("faces")
    references = (
        [f"Face{int(i)}" for i in faces]
        if faces
        else [f"Face{i}" for i in range(1, len(shape.Faces) + 1)]
    )
    placed = world_shape(obj).Faces
    _check_baffle_in_fluid(ctx, obj, [placed[int(r[4:]) - 1] for r in references])

    region = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display(str(ctx.command.params.get("name", "Baffle"))),
        role=SemanticRole.BAFFLE,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    ctx.regions.add_region(region)
    membership = ctx.regions.membership(region.sem_id, ctx.revision.rev_id)
    # A face member stored without its signature is unmappable: the next
    # geometry command, whatever it touched, invalidated the baffle.
    signatures = document_signatures(_doc(ctx)) or {}
    for reference in references:
        ref = TopologicalEntityRef(obj.Name, reference, _doc(ctx).Name)
        membership.add(ref, signatures.get(str(ref)))

    ctx.impacts.append(
        SemanticImpact(
            sem_id=region.sem_id,
            effect="created",
            note=f"baffle over {len(references)} face(s) of {obj.Name}",
        )
    )
    ctx.artifacts.append(
        OperationArtifact(
            kind="baffle",
            payload={
                "object": obj.Name,
                "region": str(region.sem_id),
                "faces": references,
                "area_mm2": round(sum(f.Area for f in shape.Faces), 6),
            },
        )
    )
    ctx.warnings.append(
        "a baffle is a critical region (§12.15): it will not be remapped "
        "automatically across an edit, and publication is blocked until it is "
        "reviewed. That is deliberate -- a baffle that moves silently changes "
        "the flow path."
    )


def _cap_length(value, field: str, command_id: str, warnings: list) -> float:
    """A cap's dimensional field, in mm, with its unit respected.

    Cap specs were the one dimensional input that crossed the Facade without
    passing through `to_mm`. Every other length on this boundary is a
    `Quantity`, and `to_mm` refuses a bare number citing Contract A.3 by name --
    but `centre` and `radius` arrived as naked floats and were used as
    millimetres whatever the caller meant. A duct capped with `radius=0.5`
    intending half an inch got half a millimetre, silently, and the extraction
    then failed or -- worse -- succeeded against the wrong opening.

    A `Quantity` is converted properly. A bare number is still accepted, because
    refusing outright would break every corpus case that predates this rule,
    but the assumption is RECORDED as a warning rather than made in silence:
    §8.1 takes the same line with STL, which carries no units and says so.
    """
    if isinstance(value, Quantity):
        return to_mm(value)
    warnings.append(
        f"{command_id}: cap {field} {value!r} carries no unit and is read as "
        f"millimetres (Contract A.3 asks for a Quantity)"
    )
    return float(value)


def _cap_specs(ctx: HandlerContext) -> list:
    """Validate and normalise `caps=`, converting lengths to millimetres.

    `normal` is deliberately left bare: it is a direction, not a length, and
    attaching millimetres to it would be a unit error of the opposite kind.
    """
    caps = ctx.command.params.get("caps") or []
    command_id = ctx.command.command_id
    normalised = []
    for cap in caps:
        if not isinstance(cap, dict) or not {"centre", "normal", "radius"} <= set(cap):
            raise GeometryError(
                f"{command_id}: each cap needs centre, normal and "
                f"radius; got {cap!r}"
            )
        normalised.append({
            **cap,
            "centre": tuple(
                _cap_length(c, "centre", command_id, ctx.warnings) for c in cap["centre"]
            ),
            "radius": _cap_length(cap["radius"], "radius", command_id, ctx.warnings),
        })
    return normalised


def _port_roles(ctx: HandlerContext) -> dict:
    """`port_roles` {port id: surface role}, validated before the extraction changes anything (BUG-1863).

    The role of an opening is the user's explicit choice in the call. It is never read from the opening's
    name: an opening called "Inlet" with no entry here stays `unclassified`.
    """
    given = ctx.command.params.get("port_roles")
    if given is None:
        return {}
    from ..naming.handlers import SURFACE_ROLES  # noqa: PLC0415

    command_id = ctx.command.command_id
    allowed = sorted(role.value for role in SURFACE_ROLES)
    if not isinstance(given, dict):
        raise GeometryError(f"{command_id}: port_roles must be {{port id: role}}, e.g. "
                            f"{{'Wall:O1': 'inlet'}}; got {given!r}")
    names = ctx.command.params.get("port_names") or {}
    roles = {}
    for port_id, role in given.items():
        if port_id not in names:
            raise GeometryError(
                f"{command_id}: port_roles names {port_id!r}, which has no entry in port_names "
                f"({sorted(names)}). Name the opening in port_names, then give its role here.")
        text = str(role).strip().lower()
        if text not in allowed:
            raise GeometryError(
                f"{command_id}: port_roles[{port_id!r}] = {role!r} is not a surface role. "
                f"The surface roles are {allowed}.")
        roles[port_id] = text
    return roles


def _extraction_inputs(obj):
    """(record, params, wall names) of a fluid this module extracted; None when it holds no usable record."""
    import json  # noqa: PLC0415
    from ..agent.codec import decode  # noqa: PLC0415

    stored = getattr(obj, EXTRACTION_PROPERTY, "")
    if not stored:
        return None
    try:
        record = json.loads(stored)
        params = decode(record["params"])
    except Exception:  # noqa: BLE001 - an unreadable record cannot say what the fluid was made from
        return None
    walls = params.get("walls") or ()
    walls = [walls] if isinstance(walls, str) else list(walls)
    return record, params, [str(w) for w in walls]


def _retire_stale_fluids(ctx: HandlerContext, again: bool = False):
    """Remove the out-of-date fluids this extraction replaces; set their regions aside (BUG-1864).

    A fluid is replaced when `stale_derived_objects` calls it out of date and it was extracted from a wall
    this call also uses. A fluid that is current is left alone. The removal is `CAD.DELETE`'s own
    (`delete_resolved`), so a fluid something else is built on, or a locked region on it, refuses the whole
    command with that reason and nothing changes. Returns None when nothing is stale, else the bookkeeping the
    caller needs: the volume regions by cavity index, the roles of the face regions by display name, and the
    face regions to carry across once the new fluid exists (`_carry_regions`).

    `again` (F-11-9, Cap All) also replaces a current fluid of the same walls with the same openings closed: a second
    one would fill the same space.
    """
    doc = _doc(ctx)
    walls = ctx.command.params.get("walls") or ()
    walls = {str(walls)} if isinstance(walls, str) else {str(w) for w in walls}
    old = []
    for item in stale_derived_objects(doc):
        obj = doc.getObject(item["object"]) if item["kind"] == "fluid" else None
        inputs = _extraction_inputs(obj) if obj is not None else None
        if inputs is not None and walls & {name for pair in _live_walls(doc, inputs[0], inputs[2]).items()
                                           for name in pair}:
            old.append((obj, inputs))
    stale = {obj.Name for obj, _ in old}
    if again:
        accepted = set(ctx.command.params["caps_accepted"])
        for obj in doc.Objects:
            inputs = _extraction_inputs(obj) if obj.Name not in stale else None
            if (inputs is not None and walls == set(inputs[2])
                    and accepted == set(inputs[1].get("caps_accepted") or ())):
                old.append((obj, inputs))
    if not old:
        return None
    doomed = [obj for obj, _ in old]
    caps = []
    for _obj, (_record_, params, _walls) in old:
        for cap_id in params.get("caps_accepted") or ():
            cap = doc.getObject("Cap_" + str(cap_id).replace(":", "_"))
            if cap is not None and cap not in doomed and cap not in caps:
                caps.append(cap)
    index_of = {obj.Name: int(inputs[0].get("index", 1)) for obj, inputs in old}
    replaced, cap_names = [o.Name for o in doomed], [o.Name for o in caps]  # a removed object has no Name
    names = set(replaced) | set(cap_names)
    rev = ctx.revision.rev_id
    snapshots = []
    for (sid, key_rev), membership in list(ctx.regions.memberships.items()):
        region = ctx.regions.regions.get(sid)
        gone = [m for m in membership.members if m.object_name in names]
        if key_rev == rev and region is not None and gone:
            snapshots.append({"region": region, "refs": gone,
                              "sigs": {str(m): membership.signatures.get(str(m)) for m in gone}})
    from ..cad.assembly_operations import delete_resolved  # noqa: PLC0415

    try:
        delete_resolved(ctx, doomed + caps)
    except GeometryError as exc:
        reason = str(exc).replace("CAD.DELETE: ", "", 1)
        if not stale:
            raise GeometryError(f"{ctx.command.command_id}: this call would replace {', '.join(replaced)}, but "
                                f"{reason}. Nothing was changed.") from None
        raise GeometryError(
            f"{ctx.command.command_id}: {', '.join(replaced)} is out of date and this call would "
            f"replace it, but {reason}. Nothing was changed.") from None

    volume_regions, roles, dropped = {}, {}, []
    for snap in snapshots:
        region = snap["region"]
        whole = [m for m in snap["refs"] if not m.subelement]
        if whole and region.intent is PublishIntent.FLUID_VOLUME:
            volume_regions[index_of.get(whole[0].object_name, 1)] = region
        elif any(m.subelement for m in snap["refs"]):
            roles[region.display_name.strip().lower()] = region.role.value
    return {"replaced": replaced, "stale": bool(stale), "caps": cap_names, "snapshots": snapshots,
            "volume_regions": volume_regions, "roles": roles, "kept": [], "dropped": dropped, "not_carried": []}


def _carry_regions(ctx: HandlerContext, retired: dict, new_objects: list, port_names: set) -> None:
    """Re-attach the replaced fluid's face regions to the faces of the new fluid that are still recognisably
    the same face (C3 identity: only SAME or MOVED), and list every member and region that was not carried.

    A region keeps its id, name, role and tags; only members move. Nothing is guessed: a face that was split,
    merged, reshaped, ambiguous or lost is reported, and a region left with no member is dropped and listed.
    """
    from ..naming.identity_handlers import _split_key, enrich_signature  # noqa: PLC0415
    from ..semantic.identity import ReferenceRecord, classify_references  # noqa: PLC0415

    doc = _doc(ctx)
    live_all = document_signatures(doc) or {}
    prefixes = tuple(f"{doc.Name}#{name}." for name in new_objects)
    live = {key: sig for key, sig in live_all.items() if key.startswith(prefixes)}
    rev = ctx.revision.rev_id
    pending = []
    for snap in retired["snapshots"]:
        region = snap["region"]
        faces = [m for m in snap["refs"] if m.subelement]
        if region.display_name.strip().lower() in port_names:
            continue  # the opening of that name was made again from the call, with its role
        if not faces:
            if str(region.sem_id) not in {r["sem_id"] for r in retired["kept"] if r["kind"] == "volume"}:
                retired["dropped"].append({
                    "display_name": region.display_name, "role": region.role.value, "sem_id": str(region.sem_id),
                    "reason": "it held the replaced fluid as a whole object and the new extraction has no "
                              "cavity to give it (or region_name was given)"})
            continue
        pending.append((snap, [ReferenceRecord(key=str(m), signature=snap["sigs"].get(str(m)),
                                               owner=str(region.sem_id),
                                               peers=getattr(snap["sigs"].get(str(m)), "peers", None))
                               for m in faces]))
    records = [rec for _snap, recs in pending for rec in recs]
    resolved = {(res.record.owner, res.record.key): res for res in classify_references(records, live)}
    for snap, recs in pending:
        region = snap["region"]
        carried = []
        for rec in recs:
            res = resolved[(rec.owner, rec.key)]
            if res.safe_to_apply and res.candidates:
                carried.append((rec, res.candidates[0].key))
            else:
                retired["not_carried"].append({
                    "region": region.display_name, "member": rec.key, "status": res.status.value,
                    "reason": "; ".join(res.reasons) or res.status.value})
        if not carried:
            retired["dropped"].append({
                "display_name": region.display_name, "role": region.role.value, "sem_id": str(region.sem_id),
                "reason": "none of its faces is recognisable on the new fluid"})
            continue
        if region.sem_id not in ctx.regions.regions:
            ctx.regions.add_region(region)
        membership = ctx.regions.membership(region.sem_id, rev)
        for rec, new_key in carried:
            ref = _split_key(new_key)
            ref = TopologicalEntityRef(ref.object_name, ref.subelement, doc.Name)
            membership.add(ref, enrich_signature(doc, ref, live.get(new_key), live.values()))
        ctx.impacts.append(SemanticImpact(
            sem_id=region.sem_id, effect="modified",
            note=f"{len(carried)} of {len(recs)} face member(s) followed the replaced fluid"))
        retired["kept"].append({"display_name": region.display_name, "role": region.role.value,
                                "sem_id": str(region.sem_id), "kind": "faces",
                                "members_carried": len(carried), "members_total": len(recs)})


def extract_internal(ctx: HandlerContext, again: bool = False, shaped=None) -> None:
    """CFD.EXTRACT_INTERNAL (§11.2): the fluid inside the walls.

    RG4-gated, and RG4 has now been run (`Test/rg4_extraction_check.py`,
    ADR-RG4-001). It did not return "yes" -- it returned a boundary, and this
    handler is written to that boundary rather than to the operation's name:

      * **Enclosed cavities** in a solid extract automatically and exactly. The
        cavity is the kernel's own inner shell, not a reconstruction, and the
        corpus agrees to 1e-12.
      * **Open ducts** need `caps=` -- their openings are supplied, never
        inferred. That is §21.5's pre-declared guided workflow, and calling it
        automatic would be the claim RG4 exists to prevent.
      * **Leaking assemblies** get no fluid volume. A gap is reported with its
        plane, its width and the pair it lies between; an assembly that is not
        closed has no inside, and returning a plausible solid anyway is how a
        leak reaches a solver.

    Artifact 1 marks the row `review_required`, which is not a formality here:
    even where extraction is exact, whether the *right* volume was extracted is
    a judgement about the model.

    For CFD.CAP_ALL_OPENINGS: `again` as in `_retire_stale_fluids`; `shaped(fluid name)` finishes the shape of the
    first fluid before the regions of the replaced one are put on its faces.
    """
    doc = _doc(ctx)
    result = _extract(ctx)
    ctx.artifacts.append(
        OperationArtifact(kind="internal_extraction", payload=result.to_dict())
    )
    _require_cavities(ctx, result)

    # CF-4/CR-12: names the user gave accepted openings stay on the extracted fluid.
    port_names = ctx.command.params.get("port_names") or {}
    named_ports = []
    if port_names:
        try:
            named_ports = interface_report.named_ports(dict(port_names), result.ports)
        except ValueError as exc:
            raise GeometryError(f"{ctx.command.command_id}: {exc}") from None
    port_roles = _port_roles(ctx)

    # BUG-1864: running the extraction again on edited walls replaces the out-of-date fluid it made
    # before (one undo step); it is read, and its faces' regions are set aside, before anything changes.
    retired = _retire_stale_fluids(ctx, again)

    created = []
    for index, cavity in enumerate(result.cavities, start=1):
        obj = doc.addObject(
            "Part::Feature",
            f"{ctx.command.params.get('name', 'Fluid')}"
            + (f"{index:03d}" if len(result.cavities) > 1 else ""),
        )
        obj.Shape = cavity.shape
        _remember_extraction(ctx, obj, index)
        _recompute(ctx, obj)
        _record(ctx, obj)

        region = None
        if retired and "region_name" not in ctx.command.params:
            region = retired["volume_regions"].pop(index, None)
        if region is not None:  # the replaced fluid's volume region (name, role, id) follows the new fluid
            if region.sem_id not in ctx.regions.regions:
                ctx.regions.add_region(region)
            ctx.regions.membership(region.sem_id, ctx.revision.rev_id).add(
                TopologicalEntityRef(obj.Name, "", _doc(ctx).Name))
            ctx.impacts.append(SemanticImpact(
                sem_id=region.sem_id, effect="modified", note="followed the replaced fluid volume"))
            retired["kept"].append({"display_name": region.display_name, "role": region.role.value,
                                    "sem_id": str(region.sem_id), "kind": "volume"})
        else:
            number = f" {index}" if len(result.cavities) > 1 else ""
            region = _volume_region(
                ctx,
                obj,
                f"{ctx.command.params['region_name']}{number}" if ctx.command.params.get("region_name")
                else _region_name(ctx, "region_name", f"Fluid{number}"),
                SemanticRole.FLUID_VOLUME,
            )
        created.append({"object": obj.Name, "region": str(region.sem_id),
                        "volume_mm3": round(cavity.volume_mm3, 6)})

    if shaped is not None:
        shaped(created[0]["object"])

    # BUG-461: a cap built on a surface wall is part of the model the fluid was cut from, so it
    # is kept as an object (one undo step with the fluid) rather than left only in memory.
    caps_kept = []
    for cap_id, face in getattr(result, "accepted_caps", ()):
        cap_obj = doc.addObject("Part::Feature", "Cap_" + cap_id.replace(":", "_"))
        cap_obj.Shape = face
        cap_obj.Label = f"Cap {cap_id}"
        _recompute(ctx, cap_obj)
        _record(ctx, cap_obj)
        caps_kept.append({"id": cap_id, "object": cap_obj.Name,
                          "area_mm2": round(float(face.Area), 6)})

    if named_ports:
        from ..naming.handlers import surface_create  # noqa: PLC0415
        from .extraction_workflow import _stage  # noqa: PLC0415

        for port in named_ports:
            fluid = created[port["cavity"] - 1]["object"]
            # BUG-1863: a role comes from the call (port_roles) or from the region of that name on the fluid
            # this one replaces; a name is never read as a role.
            role = port_roles.get(port["id"])
            if role is None:
                role = (retired or {}).get("roles", {}).get(port["name"].strip().lower(), "unclassified")
            _stage(ctx, "SEM.SURFACE.CREATE", {
                "name": port["name"],
                "role": role,
                "members": [f"{fluid}.{face}" for face in port.get("fluid_faces") or [port["fluid_face"]]],
            }, surface_create)
            port["region"] = [a for a in ctx.artifacts
                              if a.kind == "semantic_region"][-1].payload["sem_id"]
            port["object"] = fluid
            port["role"] = role
            if retired and port["name"].strip().lower() in retired["roles"]:
                retired["kept"].append({"display_name": port["name"], "role": role,
                                        "sem_id": port["region"], "kind": "opening"})

    if retired:
        _carry_regions(ctx, retired, [c["object"] for c in created],
                       {str(n).strip().lower() for n in port_names.values()})
        ctx.artifacts.append(OperationArtifact(kind="stale_replacement", payload={
            "replaced": retired["replaced"], "cap_objects_replaced": retired["caps"],
            "regions_kept": retired["kept"], "regions_dropped": retired["dropped"],
            "members_not_carried": retired["not_carried"]}))
        lost = ": " + ", ".join(row["display_name"] for row in retired["dropped"]) if retired["dropped"] else ""
        ctx.warnings.append(
            f"{ctx.command.command_id}: replaced the {'out-of-date ' if retired['stale'] else ''}fluid "
            f"{', '.join(retired['replaced'])} with {', '.join(c['object'] for c in created)} (one undo step restores it). "
            f"{len(retired['kept'])} region(s) kept their name and role"
            + (f"; {len(retired['not_carried'])} face member(s) were not carried because their faces changed "
               f"(listed in the stale_replacement artifact), and {len(retired['dropped'])} region(s) were dropped{lost}"
               if retired["not_carried"] or retired["dropped"] else "") + ".")

    ctx.artifacts.append(
        OperationArtifact(
            kind="extracted_cavities",
            payload={"method": result.method, "cavities": created,
                     **({"cap_objects": caps_kept} if caps_kept else {}),
                     **({"named_ports": named_ports} if named_ports else {})},
        )
    )
    ctx.warnings.append(
        # M7 D-B031-10: plain words; no method id, artifact number or decision record
        f"{len(result.cavities)} cavity(ies) extracted ({result.method.replace('_', ' ')}). "
        f"Review it: extraction being exact does not make it the volume you meant. FoamCAD vouches "
        f"for enclosed cavities and, with the openings you capped, ducts -- and nothing else."
    )


def _wall_shape(obj):
    """A wall's geometry, whatever is on screen (BUG-022).

    FoamCAD compounds an assembly or component (App::Part) from its *visible*
    members only, so isolating the fluid left an assembly wall with no shape
    and marked its fluid out of date. Read such a wall (or a folder) from its
    members, leaving out the operands a member consumes.
    """
    from ..facade.dispatch import _consumes  # noqa: PLC0415

    def filing(item):
        derived = getattr(item, "isDerivedFrom", lambda *_: False)
        return derived("App::Part") or derived("App::DocumentObjectGroup")

    def placed(item):
        return world_shape(item) if getattr(item, "Shape", None) is not None else None

    if not filing(obj):
        return placed(obj)
    solids, stack = [], list(getattr(obj, "Group", ()) or ())
    while stack:
        member = stack.pop(0)
        if filing(member):
            stack.extend(getattr(member, "Group", ()) or ())
            continue
        if any(_consumes(parent, member) for parent in getattr(member, "InList", ()) or ()):
            continue  # a Cut's operand filed beside the Cut
        shape = placed(member)
        if shape is not None and not shape.isNull():
            solids.extend(shape.Solids)
    return _part().makeCompound(solids) if solids else None


def _extract(ctx: HandlerContext):
    """Run the extraction `ctx.command.params` describes (walls, openings, caps...)."""
    walls = _targets_named(ctx, "walls")
    enclosure_names = set(ctx.command.params.get("enclosures") or ())
    shapes = []
    enclosures = []
    named = []  # (object name, wall shape), for opening detection (CF-4)
    members: dict = {}  # object name -> ("wall"|"enclosure", [shapes])
    for obj in walls:
        shape = _wall_shape(obj)
        if shape is None or shape.isNull():
            raise GeometryError(
                f"{ctx.command.command_id}: {obj.Name} has no shape"
            )
        named.append((obj.Name, shape))
        if obj.Name in enclosure_names:
            members[obj.Name] = ("enclosure", [shape])
        else:
            members[obj.Name] = ("wall", list(shape.Solids or [shape]))

    caps = _cap_specs(ctx)
    plugs = []

    # CF-4: the openings the user accepted from CFD.DETECT_OPENINGS' proposals.
    # The same detection runs here, so an id means the same loop in both calls.
    detection = None
    accepted = []
    accepted_ids = ctx.command.params.get("caps_accepted")
    if accepted_ids is not None:
        detection = _detect(ctx, named)
        try:
            accepted = volume_review.accepted_proposals(detection.proposals, accepted_ids)
            replacements, accepted_plugs = volume_review.apply_accepted(
                named, detection, accepted)
        except (volume_review.OpeningReviewError, ExtractionError) as exc:
            raise GeometryError(f"{ctx.command.command_id}: {exc}") from None
        members.update(replacements)
        plugs.extend(accepted_plugs)
    for kind, group in members.values():
        (enclosures if kind == "enclosure" else shapes).extend(group)
    if caps and all(s.Solids for s in shapes):
        try:
            caps, turned = outward_caps(shapes, caps)
        except ExtractionError as exc:
            raise GeometryError(f"{ctx.command.command_id}: {exc}") from None
        if ctx.command.command_id == "CFD.EXTRACT_INTERNAL":  # said once, not at every refresh
            ctx.warnings.extend(f"the direction of cap {number} pointed into the body; it was turned to point outward"
                                for number in turned)
    for ref in ctx.command.params.get("openings") or ():
        name, _, sub = str(ref).partition(".")
        try:
            face = world_shape(_object(ctx, name)).getElement(sub)
            plugs.append(opening_plug(face)[0])
        except ExtractionError as exc:
            raise GeometryError(f"{ctx.command.command_id}: {ref}: {exc}") from None
        except GeometryError:
            raise
        except Exception as exc:  # noqa: BLE001 - a bad sub-element reference
            raise GeometryError(
                f"{ctx.command.command_id}: opening {ref} is not a face: {exc}"
            ) from None

    # IB-01: a point in the fluid (and optionally one outside it) switches leak
    # detection from pairwise joint gaps to connectivity from the seed.
    points = {}
    for key in ("seed", "outside"):
        value = ctx.command.params.get(key)
        if value is not None:
            if len(value) != 3:
                raise GeometryError(
                    f"{ctx.command.command_id}: {key} needs three coordinates; got {value!r}"
                )
            points[key] = tuple(
                _cap_length(c, key, ctx.command.command_id, ctx.warnings) for c in value
            )

    # CR-12: several seeds keep several fluid regions (seed-selected multi-volume).
    extra_seeds = []
    for index, value in enumerate(ctx.command.params.get("seeds") or ()):
        if len(value) != 3:
            raise GeometryError(
                f"{ctx.command.command_id}: seeds[{index}] needs three coordinates; got {value!r}"
            )
        extra_seeds.append(tuple(
            _cap_length(c, f"seeds[{index}]", ctx.command.command_id, ctx.warnings) for c in value
        ))
    if extra_seeds:
        points["seeds"] = extra_seeds

    contact_tol = to_mm(ctx.command.params.get("contact_tolerance", _mm(1e-6)))
    max_gap = to_mm(ctx.command.params.get("leak_max_gap", _mm(10.0)))
    if max_gap <= contact_tol:
        # A gap bound at or below the contact tolerance searches for nothing,
        # and an empty leak list would read as a sealed assembly.
        raise GeometryError(
            f"{ctx.command.command_id}: leak_max_gap must exceed the contact "
            f"tolerance ({contact_tol:g} mm); got {max_gap:g} mm"
        )

    if ("seed" in points or "seeds" in points) and not plugs and not caps:
        # BUG-780: name the surface-only walls a seed test cannot flood (it needs closed solids).
        skins = [name for name, (kind, group) in members.items()
                 if kind == "wall" and not any(s.Solids for s in group)]
        if skins:
            raise GeometryError(
                f"{ctx.command.command_id}: the seed test needs closed solid walls, but "
                f"{', '.join(skins)} {'is a surface or open shell' if len(skins) == 1 else 'are surfaces or open shells'}. "
                f"Cap the openings first (CFD.DETECT_OPENINGS, then accept them with caps_accepted, "
                f"or PREP.CAP_OPENING), or extract without a seed.")

    try:
        result = extract(
            shapes,
            caps=caps,
            plugs=plugs,
            enclosures=enclosures,
            contact_tol=contact_tol,
            max_gap=max_gap,
            **points,
        )
    except ExtractionError as exc:
        raise GeometryError(f"{ctx.command.command_id}: {exc}") from None
    if accepted:
        result.ports = volume_review.ports_for(accepted, result.cavities)
        result.accepted_caps = [(p["id"], volume_review.cap_face(detection, p))
                                for p in accepted if p["kind"] == "free_loop"]
    if result.leaks:
        _name_unclosed_openings(ctx, result, named, detection, accepted, caps)
        _locate_leak_faces(result, named)
    return result


def _locate_leak_faces(result, named) -> None:
    """Give each located leak the wall face it is at: `{object, face, distance_mm}` (CR-12)."""
    import FoamApp  # noqa: PLC0415

    Part = _part()
    for leak in result.leaks:
        if leak.location is None:
            continue
        vertex = Part.Vertex(FoamApp.Vector(*leak.location))
        best = None
        for name, shape in named:
            for number, face in enumerate(shape.Faces, start=1):
                distance = face.distToShape(vertex)[0]
                if best is None or distance < best[0] - 1e-9:
                    best = (distance, name, f"Face{number}")
        if best is not None:
            leak.nearest_face = {"object": best[1], "face": best[2],
                                 "distance_mm": round(best[0], 9)}


def _detect(ctx: HandlerContext, named):
    """Opening proposals for `named` walls ([(object name, shape)])."""
    from ..prep.policy import tolerance_from_params  # noqa: PLC0415

    sew = tolerance_from_params(ctx.command.params).working_mm
    try:
        return volume_review.detect(named, sew_tol=sew)
    except Exception as exc:  # noqa: BLE001 - detection is advisory; say what failed
        raise GeometryError(
            f"{ctx.command.command_id}: opening detection failed on "
            f"{[n for n, _ in named]}: {exc}"
        ) from None


def _name_unclosed_openings(ctx, result, named, detection, accepted, caps) -> None:
    """Tell each leak which proposed-but-unaccepted opening it runs through (CF-4).

    Accepted means: passed in `caps_accepted`, or sealed by the older routes (a
    picked `openings` face, or a `caps` disc whose centre lies on the loop).
    """
    try:
        detection = detection or _detect(ctx, named)
    except GeometryError:
        return  # a leak without a named opening is still a located leak
    sealed = {p["id"] for p in accepted}
    picked = set(ctx.command.params.get("openings") or ())
    for p in detection.proposals:
        if p.get("face_ref") and p["face_ref"] in picked:
            sealed.add(p["id"])
        for cap in caps:
            if math.dist(cap["centre"], p["centre"]) <= max(cap["radius"], p.get("extent_mm", 0.0)):
                sealed.add(p["id"])
    for leak in result.leaks:
        points = [leak.location] + [tuple(q) for q in leak.path]
        leak.openings = tuple(
            volume_review.unclosed_openings(
                detection.proposals, accepted=sealed, points=points,
                path=[tuple(q) for q in leak.path]))


def detect_openings(ctx: HandlerContext) -> None:
    """CFD.DETECT_OPENINGS (CF-4): propose a cap for every opening of the walls.

    Read-only. Nothing is capped, nothing is classified as inlet or outlet
    (Plan III.4(4)); each proposal is data for a person to accept, by id, in
    `caps_accepted` of CFD.EXTRACT_INTERNAL / CFD.EXTRACT_PREPARED. Loops that
    are not planar, not closed, shared by two bodies or inside another body's
    material come back `needs_review` with the reason and cannot be accepted.
    """
    walls = _targets_named(ctx, "walls")
    named = []
    for obj in walls:
        shape = _wall_shape(obj)
        if shape is None or shape.isNull():
            raise GeometryError(f"{ctx.command.command_id}: {obj.Name} has no shape")
        named.append((obj.Name, shape))
    detection = _detect(ctx, named)
    payload = detection.to_dict()
    ctx.artifacts.append(OperationArtifact(kind="opening_proposals", payload=payload))
    if not detection.proposals:
        ctx.warnings.append(
            "no opening found: the walls have no free-edge loop and no planar face with a "
            "bore. An enclosed cavity needs no cap; extract it directly."
        )
    elif payload["needs_review"]:
        ctx.warnings.append(
            f"{payload['needs_review']} proposed opening(s) need review before they can be "
            f"capped; the reasons are in each proposal."
        )


def report_interfaces(ctx: HandlerContext) -> None:
    """CFD.INTERFACE_REPORT (CF-6 / CR-12): how every pair of bodies meets. Read-only.

    Classifies each pair as overlapping (shared volume), conformal, non-conformal,
    edge contact, gapped (with the nearest distance) or separate, with the paired
    and unpaired contact faces. Nothing is imprinted, fused, cut or named: which
    body owns an overlap, and whether a patch is an interface, are decisions this
    report hands to a person (Plan III.4(4)). Share Topology and CHT Contact act
    on what is reported here.
    """
    names = list(ctx.command.params.get("bodies") or ())
    if len(names) < 2 or len(set(names)) != len(names):
        raise GeometryError(
            f"{ctx.command.command_id}: needs bodies=[two or more distinct bodies]; got {names!r}"
        )
    tol = to_mm(ctx.command.params.get("tolerance", _mm(0.001)))
    max_gap = to_mm(ctx.command.params.get("max_gap", _mm(10.0)))
    if tol <= 0.0 or max_gap <= tol:
        raise GeometryError(
            f"{ctx.command.command_id}: tolerance must be positive and below max_gap; got "
            f"tolerance={tol:g} mm, max_gap={max_gap:g} mm"
        )
    named = []
    for name in names:
        shape = _wall_shape(_object(ctx, str(name)))
        if shape is None or shape.isNull() or not shape.Solids:
            raise GeometryError(f"{ctx.command.command_id}: {name} is not a solid body")
        named.append((str(name), shape))
    # BUG-551: a large assembly has many pairs and each can take seconds; show progress.
    indicator = None
    try:
        import FoamApp  # noqa: PLC0415

        indicator = FoamApp.Base.ProgressIndicator()
        indicator.start("Interface report", max(1, len(named) * (len(named) - 1) // 2))
    except Exception:  # noqa: BLE001 - no progress display is not a failure
        indicator = None

    def progress(done, total, a, b):
        if indicator is not None:
            try:
                indicator.next()
            except Exception:  # noqa: BLE001
                pass

    try:
        rows = interface_report.measure(named, tol=tol, max_gap=max_gap, progress=progress)
    finally:
        if indicator is not None:
            try:
                indicator.stop()
            except Exception:  # noqa: BLE001
                pass
    summary = interface_report.summarise(rows)
    ctx.artifacts.append(OperationArtifact(kind="interface_report", payload={
        "schema": "foamcad.interface-report.v1",
        "bodies": [n for n, _ in named],
        "tolerance_mm": tol,
        "max_gap_mm": max_gap,
        "pairs": rows,
        "summary": summary,
        "note": ("report only: nothing is imprinted, merged, cut or named; overlap ownership "
                 "is yours to decide"),
    }))
    if summary["counts"]["overlapping"]:
        ctx.warnings.append(
            f"{summary['counts']['overlapping']} pair(s) share volume; decide which body owns "
            f"each overlap before sharing topology or publishing."
        )
    if summary["counts"]["non_conformal"] or summary["counts"]["gapped"]:
        ctx.warnings.append(
            f"{summary['counts']['non_conformal']} non-conformal and {summary['counts']['gapped']} "
            f"gapped pair(s): {summary['unpaired_faces']} contact face(s) have no exact partner."
        )


def _require_cavities(ctx: HandlerContext, result) -> None:
    if result.leaks:
        detail = "; ".join(
            (f"{leak.gap_mm:.4f} mm" if leak.gap_mm is not None else "a passage")
            + (f" at {[round(c, 2) for c in leak.location]}" if leak.location else "")
            + f" between solids {leak.between}"
            + (f" (path of {len(leak.path)} points in the artifact)" if leak.path else "")
            for leak in result.leaks[:4]
        )
        # BUG-021: pairwise near-misses are not proof of a leak (find_leaks).
        # A flange pair outside a smaller gasket is one: the gap opens only to
        # the outside. Say so, and name the test that can tell.
        if all(leak.kind == "joint_gap" for leak in result.leaks):
            hint = (
                " These are near-miss joints between solids, not a path from "
                "the fluid: if a gap does not reach the fluid (a flange pair "
                "outside its gasket), give a seed point inside the fluid "
                "(seed=[x, y, z]; in Volume Extract, Leak detection > Seed "
                "point inside the fluid) to test whether the fluid reaches "
                "the outside."
            )
        else:
            hint = ""
        raise GeometryError(
            f"{ctx.command.command_id}: the assembly is not closed, so it has "
            f"no inside. {len(result.leaks)} leak(s): {detail}. §11.2 step 9 "
            f"requires a leak to be located, not merely reported -- these are, "
            f"and the fix is the joint, not the extractor.{hint}"
        )

    if not result.cavities:
        raise GeometryError(
            # M7 D-B029-3: one short sentence (it read as a run of fragments with the notes joined in); the
            # openings are still not inferred: a cap per opening, or a seed point to locate the leak
            f"{ctx.command.command_id}: no enclosed cavity. Detect the duct's openings and accept a cap for "
            f"each (caps=[{{centre, normal, radius}}, ...]); to locate a leak instead, pass "
            f"seed=<a point in the fluid>."
        )


#: The extraction's inputs, stored on each fluid it creates, so a design point
#: that moves a wall can extract the fluid again (BUG-009).
EXTRACTION_PROPERTY = "FoamCADExtraction"


def _remember_extraction(ctx: HandlerContext, obj, index: int) -> None:
    import json  # noqa: PLC0415
    from ..agent.codec import encode  # noqa: PLC0415 - agent imports cfd

    try:
        record = json.dumps({"params": encode(dict(ctx.command.params)), "index": index,
                             "walls_signature": _walls_signature(ctx),
                             "as_named": _as_named(ctx), "caps_on_rim": _caps_on_rim(ctx),
                             "opening_planes": _opening_planes(ctx)}, sort_keys=True)
    except (TypeError, ValueError):
        return  # a value the codec cannot store: the fluid simply is not replayable
    if not hasattr(obj, "addProperty"):
        return
    if EXTRACTION_PROPERTY not in getattr(obj, "PropertiesList", ()):
        obj.addProperty("App::PropertyString", EXTRACTION_PROPERTY, "FoamCAD",
                        "CFD.EXTRACT_INTERNAL inputs, replayed when a wall changes")
        obj.setEditorMode(EXTRACTION_PROPERTY, 1)
    setattr(obj, EXTRACTION_PROPERTY, record)


def _opening_planes(ctx: HandlerContext):
    """Each opening's centroid and outward normal; None when one cannot be read.

    A FaceN name is only an index. A wall edit that adds faces (a hole, a
    pattern) renumbers them, so a replay finds the opening by where it lies
    (BUG-014).
    """
    try:
        planes = []
        for ref in ctx.command.params.get("openings") or ():
            name, _, sub = str(ref).partition(".")
            face = _object(ctx, name).Shape.getElement(sub)
            c, n = face.CenterOfMass, face.normalAt(0, 0)
            planes.append([[c.x, c.y, c.z], [n.x, n.y, n.z]])
        return planes
    except Exception:  # noqa: BLE001 - not replayable by position; names still are
        return None


def _caps_on_rim(ctx: HandlerContext) -> list:
    """For each of `caps=`, whether it lies at an end of the walls: they have an edge in its plane, within its radius."""
    if not ctx.command.params.get("caps"):
        return []
    FoamApp = _foamcad()
    edges = [edge for obj in _targets_named(ctx, "walls") for edge in _wall_shape(obj).Edges if not edge.Degenerated]
    found = []
    for cap in _cap_specs(ctx):
        centre, normal = FoamApp.Vector(*cap["centre"]), FoamApp.Vector(*cap["normal"]).normalize()
        reach, slack = cap["radius"] * 1.001 + 1e-6, 1e-6 * cap["radius"] + 1e-6

        def inside(edge):
            low, high = edge.ParameterRange
            offsets = [edge.valueAt(low + (high - low) * t) - centre for t in (0.0, 0.3, 0.7, 1.0)]
            return all(abs(p.dot(normal)) <= slack and p.Length <= reach for p in offsets)
        found.append(any(map(inside, edges)))
    return found


def _find_openings(ctx: HandlerContext, params: dict, planes) -> dict:
    """*params* with each opening renamed to the planar face that now lies on
    its recorded plane, nearest its recorded centroid (BUG-014).

    An opening with no such face keeps its name, so the replay fails and the
    fluid is reported stale rather than capped somewhere else.
    """
    openings = list(params.get("openings") or ())
    if not planes or len(planes) != len(openings):
        return params
    FoamApp = _foamcad()
    found = []
    for ref, (centre, normal) in zip(openings, planes):
        name, _, sub = str(ref).partition(".")
        centre, normal = FoamApp.Vector(*centre), FoamApp.Vector(*normal)
        best = None
        for i, face in enumerate(_object(ctx, name).Shape.Faces, 1):
            if face.Surface.TypeId != "Part::GeomPlane" or face.normalAt(0, 0).dot(normal) < 1 - 1e-9:
                continue
            offset = face.CenterOfMass - centre
            if abs(offset.dot(normal)) > 1e-6:
                continue
            if best is None or offset.Length < best[0]:
                best = (offset.Length, f"Face{i}")
        found.append(f"{name}.{best[1]}" if best else ref)
    return {**params, "openings": found}


def _walls_signature(ctx: HandlerContext):
    """The walls' geometry at a glance; None when a wall cannot be measured.

    A command can list a wall as modified without moving it (visibility, a
    rename); an unchanged signature spares that fluid a re-extraction.
    """
    try:
        signature = []
        for obj in _targets_named(ctx, "walls"):
            signature.append([obj.Name, *_shape_signature(_wall_shape(obj))])
        return signature
    except Exception:  # noqa: BLE001 - unmeasurable means "assume it changed"
        return None


def _same_walls(document, names, recorded) -> bool:
    """Whether the bodies *names* are what the `_walls_signature` *recorded* was made from."""
    return len(names) == len(recorded) and all(
        _same_shape(_wall_shape(document.getObject(name)), then[1:]) for name, then in zip(names, recorded))


def _as_named(ctx: HandlerContext) -> list:
    """The walls that were used up by another body already when the user named them: they are meant as they are."""
    walls = ctx.command.params.get("walls") or ()
    return [name for name in ([walls] if isinstance(walls, str) else map(str, walls))
            if _successor(_doc(ctx), name) != name]


def _live_walls(document, record: dict, walls) -> dict:
    """{wall: the body that stands for it now} for the extraction *record* of a fluid (F-11-12)."""
    return {str(name): str(name) if name in record.get("as_named", ()) else _successor(document, str(name))
            for name in walls}


def _successor(document, name: str) -> str:
    """The body that now stands for wall *name*: itself, or the boolean that
    consumed it (BUG-031). A wall cut away as another body's tool, or taken
    by more than one body, keeps its name: which body is the wall is not ours
    to guess.
    """
    from ..facade.dispatch import _consumes  # noqa: PLC0415

    obj = document.getObject(name)
    seen = set()
    while obj is not None and obj.Name not in seen:
        seen.add(obj.Name)
        parents = [p for p in getattr(obj, "InList", ()) or () if _consumes(p, obj)]
        if len(parents) != 1 or getattr(parents[0], "Tool", None) is obj:
            break
        obj = parents[0]
    return obj.Name if obj is not None else name


def _follow_replaced_walls(params: dict, moved: dict) -> dict:
    """*params* with each wall, and the body of each opening, moved to its successor (`_live_walls`)."""
    if all(k == v for k, v in moved.items()):
        return params
    openings = []
    for ref in params.get("openings") or ():
        name, dot, sub = str(ref).partition(".")
        openings.append(f"{moved.get(name, name)}{dot}{sub}")
    params = {**params, "walls": list(dict.fromkeys(moved.values()))}
    if params.get("enclosures"):
        params["enclosures"] = [moved.get(name, name) for name in params["enclosures"]]
    if openings:
        params["openings"] = openings
    return params


def refresh_extractions(ctx: HandlerContext, changed: set) -> tuple[list, list]:
    """Extract again every fluid whose walls are in *changed*.

    Returns (refreshed object names, stale messages). A fluid whose extraction
    now fails, or no longer yields its cavity, is left as it was and reported
    stale rather than replaced by a guess.
    """
    import dataclasses  # noqa: PLC0415
    import json  # noqa: PLC0415
    from ..agent.codec import decode, encode  # noqa: PLC0415

    refreshed, stale = [], []
    for obj in objects_tagged(ctx.document, (EXTRACTION_PROPERTY,)):  # BUG-4528: not every object per command
        stored = getattr(obj, EXTRACTION_PROPERTY, "")
        if not stored:
            continue
        record = json.loads(stored)
        params = decode(record["params"])
        walls = params.get("walls") or ()
        walls = [walls] if isinstance(walls, str) else list(walls)
        moved = _live_walls(ctx.document, record, walls)
        if not (set(moved) | set(moved.values())) & changed:
            continue
        params = _follow_replaced_walls(params, moved)
        replay = dataclasses.replace(
            ctx, command=dataclasses.replace(ctx.command, params=params))
        signature = _walls_signature(replay)
        if (signature is not None and record.get("walls_signature") is not None
                and _same_walls(ctx.document, params["walls"], record["walls_signature"])):
            continue
        try:
            params = _find_openings(replay, params, record.get("opening_planes"))
            replay = dataclasses.replace(
                ctx, command=dataclasses.replace(ctx.command, params=params))
            if any(was and not now for was, now in zip(record.get("caps_on_rim") or (), _caps_on_rim(replay))):
                raise GeometryError("a cap no longer lies at an opening of the walls")  # it would close them midway
            result = _extract(replay)
            _require_cavities(replay, result)
            if record["index"] > len(result.cavities):
                raise GeometryError(
                    f"the walls now enclose {len(result.cavities)} cavity(ies) and this "
                    f"fluid was cavity {record['index']}: it has merged into another "
                    f"or is gone. Delete it or extract again")
            cavity = result.cavities[record["index"] - 1]
        except GeometryError as exc:
            stale.append(f"{obj.Name}: {exc}")
            continue
        obj.Shape = _placed_for(obj, cavity.shape)
        for cap_id, face in getattr(result, "accepted_caps", ()):  # BUG-461: kept cap objects follow the walls
            kept = ctx.document.getObject("Cap_" + cap_id.replace(":", "_"))
            if kept is not None:
                kept.Shape = _placed_for(kept, face)
                ctx.modified.append(EntityRef("object", kept.Name))
        setattr(obj, EXTRACTION_PROPERTY,
                json.dumps({**record, "params": encode(params), "walls_signature": signature,
                            "caps_on_rim": _caps_on_rim(replay), "opening_planes": _opening_planes(replay)},
                           sort_keys=True))
        refreshed.append(obj.Name)
        ctx.modified.append(EntityRef("object", obj.Name))
    return refreshed, stale


#: BUG-1864: what a stale-fluid finding tells the user. It is true: the extraction replaces the fluid itself.
_REPLACE_ADVICE = ("run CFD.EXTRACT_INTERNAL again on {walls}: it replaces {fluid} in one undoable step, keeping "
                   "region names and roles where their faces are still recognised and listing the ones it cannot "
                   "carry")


def stale_derived_objects(document) -> list[dict]:
    """Fluid volumes and zone halves that no longer match what they were made from (N9-18b).

    An extracted fluid is a copy of the cavity its walls enclose, and a zone split is a copy of
    the fluid it carved. `refresh_*` follow a change when they can and only warn when they
    cannot; a wall edited outside the facade is not followed at all. Both leave a copy that
    overlaps the new walls. The record each copy keeps (the walls' signature at extraction, the
    fluid's at the split) is compared with the document as it is now, so the answer does not
    depend on how the change happened: in place, or by a tool that puts its result in a new body (F-11-12).
    One dict per stale object:
    ``{"object", "kind" ("fluid"|"zone", or one of cfd/derived.py), "because", "action"}``.
    """
    import json  # noqa: PLC0415

    stale: list[dict] = []
    for obj in list(getattr(document, "Objects", ()) or ()):
        stored = getattr(obj, EXTRACTION_PROPERTY, "")
        if stored:
            try:
                record = json.loads(stored)
                from ..agent.codec import decode  # noqa: PLC0415

                walls = decode(record["params"]).get("walls") or ()
                walls = [walls] if isinstance(walls, str) else list(walls)
                recorded = record.get("walls_signature")
                if recorded is None or not walls:
                    continue
                missing = [str(name) for name in walls if document.getObject(str(name)) is None]
                live = list(dict.fromkeys(_live_walls(document, record, walls).values()))
                changed = not missing and not _same_walls(document, live, recorded)
                reason = "its wall %s is gone" % ", ".join(missing) if missing else \
                    "its walls (%s) changed after it was extracted" % ", ".join(live)
            except Exception:  # noqa: BLE001 - an unmeasurable wall cannot confirm the fluid is current
                live, changed, missing = ["its walls"], True, []
                reason = "its walls could not be measured"
            if changed or missing:
                advice = _REPLACE_ADVICE.format(walls=", ".join(live), fluid=obj.Name)
                stale.append({"object": obj.Name, "kind": "fluid", "because": reason, "action": advice})
            continue
        stored = getattr(obj, ZONE_SPLIT_PROPERTY, "")
        fluid = getattr(obj, "SplitFrom", None)
        if stored and fluid is not None:
            try:
                recorded = json.loads(stored).get("fluid_signature")
                changed = recorded is not None and not _same_shape(world_shape(fluid), recorded)
            except Exception:  # noqa: BLE001
                changed = True
            if changed:
                reason = f"the fluid {fluid.Name} it was split from changed"
                advice = f"define the zone again on {fluid.Name}, or delete {obj.Name}"
                stale.append({"object": obj.Name, "kind": "zone", "because": reason, "action": advice})
    return stale + derived.stale(document)


def stale_text(item: dict) -> str:
    """What the package and the FoamMesh section say about one row of `stale_derived_objects`."""
    return (f"{'fluid volume' if item['kind'] == 'fluid' else 'zone volume' if item['kind'] == 'zone' else 'body'} "
            f"{item['object']} is out of date: {item['because']}. Next: {item['action']}")


def _targets_named(ctx: HandlerContext, key: str) -> list:
    names = ctx.command.params.get(key)
    if names is None:
        raise GeometryError(
            f"{ctx.command.command_id} requires {key}=[<object name>, ...]"
        )
    if isinstance(names, str):
        names = [names]
    return [_object(ctx, str(name)) for name in names]


def extract_prepared(ctx: HandlerContext) -> None:
    from .extraction_workflow import extract_prepared as run  # noqa: PLC0415

    run(ctx)


HANDLERS = {
    "CFD.EXTRACT_INTERNAL": extract_internal,
    "CFD.EXTRACT_PREPARED": extract_prepared,
    "CFD.DETECT_OPENINGS": detect_openings,
    "CFD.INTERFACE_REPORT": report_interfaces,
    "CFD.ENCLOSURE.BOX": enclosure_box,
    "CFD.ENCLOSURE.CYLINDER": enclosure_cylinder,
    "CFD.ENCLOSURE.SPHERE": enclosure_sphere,
    "CFD.ENCLOSURE.CUSTOM": enclosure_custom,
    "CFD.SUBTRACT_OBSTACLE": subtract_obstacle,
    "CFD.REFINEMENT_VOLUME": refinement_volume,
    "CFD.OVERSET_REGION": overset_region,
    "CFD.ROTATING_REGION": rotating_region,
    "CFD.POROUS_REGION": porous_region,
    "CFD.CHT_SPLIT": cht_split,
    "CFD.BAFFLE_DEFINE": baffle_define,
    "PREP.SHARE_TOPOLOGY": share_topology,
}
# CF-7 (B7): symmetry cut, periodic sector, midsurface. `cuts` imports this module's
# helpers lazily, so it can be loaded here at the end.
from .cuts import HANDLERS as _CUT_HANDLERS  # noqa: E402

HANDLERS.update(_CUT_HANDLERS)
# Wave D2: solver-prep wrappers and new operations (presets, thin surfaces, tagged enclosures,
# cap-all, size hints...). Several wrap the handlers above, so this too is loaded last.
from .solver_prep import HANDLERS as _SOLVER_PREP_HANDLERS  # noqa: E402

HANDLERS.update(_SOLVER_PREP_HANDLERS)
for _cut in ("CFD.ENCLOSURE.BOX", "CFD.ENCLOSURE.CYLINDER", "CFD.ENCLOSURE.SPHERE", "CFD.ENCLOSURE.CUSTOM",
             "CFD.SUBTRACT_OBSTACLE"):
    HANDLERS[_cut] = _telling_unnamed_faces(HANDLERS[_cut])


def register_all(facade: Facade) -> list[str]:
    """Register every FC6 handler. Returns the operation IDs bound.

    All ten V1 `cfd_domain` rows, including `CFD.EXTRACT_INTERNAL`: RG4 has
    been run and closed (ADR-RG4-001), and the handler is written to the
    boundary the gate returned -- enclosed cavities exact, ducts guided via
    supplied caps, leaks refused with locations. While the gate was open this
    function deliberately left the row unregistered (see ADR-FC6-001); the
    registration and the certification arrived together, which is the order
    §3.10 requires.

    Plus two `post_v1` rows, `CFD.ENCLOSURE.CUSTOM` and `CFD.OVERSET_REGION`,
    registered under the same rule: each has its corpus evidence and its
    section in `Test/cfd_corpus_check.py`, and neither claims more than it
    certifies. `post_v1` is a release class, not a lower standard of proof.
    """
    for operation_id, handler in HANDLERS.items():
        facade.register(operation_id, handler)
    return sorted(HANDLERS)
