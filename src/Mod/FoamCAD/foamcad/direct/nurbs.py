# SPDX-License-Identifier: LGPL-2.1-or-later
"""NURBS face replacement (Master Plan 7.6, 6.5, 21.5; SM-28, ADR-RG7-001).

`DIRECT.REPLACE_FACE.NURBS` replaces one complex-surface face of a body with a
face from another object -- typically a network patch (CAD.SURFACE.NETWORK) --
and re-sews the body. It began as the RG7 research prototype; ADR-RG7-001
closes RG7 by certifying a limited class and promotes the row to `post_v1`.

RG7 asked "Which NURBS Replace/Fill/Offset operations can be promised safely?"
against three criteria, and this module is where each is kept:

  1. *Maximum deviation bounded and reported per operation (3.8).* Every run
     computes `surface_bound.certified_bound`: an **upper** bound on the
     two-sided Hausdorff distance between the replaced face and its
     replacement (control-net difference on a common B-spline basis). The
     sampled distance, a lower bound, is reported next to it, so the user sees
     the interval the true deviation lies in.
  2. *Failure is safe -- previous revision intact (Gate D).* Every refusal
     raises `GeometryError` before the document is touched; the Facade rolls
     back, and the evidence travels on the rollback path.
  3. *Certified surface classes explicitly bounded.* The bound's premises are
     the classes: both faces untrimmed, one wire, exactly convertible surface
     types, matching weights. Anything else is refused with the premise that
     failed and the fallback (`surface_bound.BoundUnavailable`). There is no
     uncertified path through this operation.

*Review stays.* The row is `automation_safety=review_required`: agents may run
it and the result is flagged. The handler refuses if the row is ever made
`automation_safe`; unattended replacement would need its own decision.

**Representation.** ADR-RG1-001 chose the Direct Edit Stack: an auditable
document feature above a retained base, never an in-place shape swap (3.9).
This module follows that pattern but does **not** join `stack.KINDS`: a
stack kind's recompute is a pure function of its parameters, while this node's
recompute must re-derive the certified bound and re-apply `MaxDeviation`, and
may refuse. So `NurbsReplaceFace` is its own proxy, in its own module, with the
same lineage guarantees. `DIRECT.STACK.SUPPRESS` does not apply to it; its own
`Suppressed` property does.
"""

from __future__ import annotations

import math

from ..cad.handlers import GeometryError, _doc, _object, _record, _recompute, _require
from ..cad.safe_solid import solid_from_shell
from ..cad.surface_bound import BoundUnavailable, certified_bound
from ..cad.units import to_mm
from ..capability.registry import ReleaseClass, registry
from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from . import stack

#: The operation this module implements. One place, because it appears in the
#: matrix lookup, in five refusal messages, and in the evidence payload.
OPERATION_ID = "DIRECT.REPLACE_FACE.NURBS"

#: The gate that owned it (21.5, artifact 6 section 9), and the ADR that closed it.
RESEARCH_GATE = "RG7"
DECISION = "ADR-RG7-001"

#: The pre-declared fallback, verbatim from the matrix row. It travels in the
#: refusals so they tell the user what to do instead, rather than only what
#: failed.
FALLBACK = "native Surface workbench"

#: Where FoamCAD looks for the proxy on reload. Saved documents store
#: module+class, so this module must stay importable at exactly this path.
PROXY_MODULE = "foamcad.direct.nurbs"

FEATURE_TYPE = "Part::FeaturePython"

#: Surfaces the *certified* row `DIRECT.REPLACE_FACE.ANALYTIC` covers. A face of
#: one of these types is not this operation's business, and sending it here
#: would route certified work through an uncertified path.
ANALYTIC_SURFACES = frozenset(
    {"Plane", "Cylinder", "Cone", "Sphere", "Toroid", "Torus"}
)

#: Default sampling density per parameter direction. 12 x 12 = 144 points per
#: face per direction of comparison. Chosen so a run costs well under a second
#: and the number is still meaningful; it is a *parameter of the measurement*
#: and travels in the evidence, because a deviation quoted without its sampling
#: density cannot be reproduced or compared.
DEFAULT_SAMPLES = 12

#: Points taken along each boundary wire when checking that the replacement
#: closes the same opening.
BOUNDARY_SAMPLES = 64


def is_complex_surface(surface_type: str) -> bool:
    """Whether a surface type is `complex_surface` in the matrix's sense.

    Defined by exclusion rather than by an allow-list of NURBS class names.
    OCCT grows surface types; an allow-list would silently refuse a new one as
    though it were analytic, which is the wrong refusal with the wrong message.
    """
    return surface_type not in ANALYTIC_SURFACES


# ------------------------------------------------------------- measurement


def _face_sample_points(face, samples: int) -> list:
    """Points on `face`, on a regular grid over its parameter domain.

    Trimmed faces are respected where OCCT will say so (`isPartOfDomain`); when
    it will not, the point is kept. Keeping it can only *over*-report deviation
    -- a point outside the trim measured against the other face is a distance
    that should not count -- and over-reporting a measurement is the safe
    direction to be wrong in.
    """
    u0, u1, v0, v1 = face.ParameterRange
    if samples < 2:
        samples = 2

    points = []
    for i in range(samples):
        u = u0 + (u1 - u0) * i / (samples - 1)
        for j in range(samples):
            v = v0 + (v1 - v0) * j / (samples - 1)
            try:
                if not face.isPartOfDomain(u, v):
                    continue
            except Exception:  # noqa: BLE001 - no trim information; keep it
                pass
            try:
                points.append(face.valueAt(u, v))
            except Exception:  # noqa: BLE001 - degenerate corner; skip it
                continue
    return points


def _distances_to(points, target) -> list[float]:
    """Distance from each point to `target`, using the kernel's own measure."""
    import Part  # noqa: PLC0415

    out = []
    for point in points:
        try:
            out.append(float(Part.Vertex(point).distToShape(target)[0]))
        except Exception as exc:  # noqa: BLE001
            raise GeometryError(
                f"{OPERATION_ID}: the deviation measurement failed at "
                f"({point.x:.6g}, {point.y:.6g}, {point.z:.6g}): {exc}. "
                f"No deviation evidence can be produced, so the replacement is "
                f"refused."
            ) from exc
    return out


def _percentile(sorted_values: list[float], fraction: float) -> float:
    """Nearest-rank percentile of an already-sorted list."""
    if not sorted_values:
        return 0.0
    rank = max(1, math.ceil(fraction * len(sorted_values)))
    return sorted_values[min(rank, len(sorted_values)) - 1]


def _distribution(values: list[float]) -> dict:
    """Summarise a sample of distances.

    3.8 asks for deviation information, not a single number. A maximum alone
    hides whether one corner is off or the whole face is, and those call for
    different decisions.
    """
    if not values:
        return {
            "count": 0,
            "max_mm": None,
            "mean_mm": None,
            "rms_mm": None,
            "p50_mm": None,
            "p95_mm": None,
        }
    ordered = sorted(values)
    total = math.fsum(ordered)
    squares = math.fsum(v * v for v in ordered)
    return {
        "count": len(ordered),
        "max_mm": round(ordered[-1], 12),
        "mean_mm": round(total / len(ordered), 12),
        "rms_mm": round(math.sqrt(squares / len(ordered)), 12),
        "p50_mm": round(_percentile(ordered, 0.50), 12),
        "p95_mm": round(_percentile(ordered, 0.95), 12),
    }


def sampled_deviation(original, replacement, samples: int = DEFAULT_SAMPLES) -> dict:
    """Measure how far the replacement face departs from the original.

    **What this returns, stated exactly.** A regular grid of `samples` x
    `samples` points is taken on each face's parameter domain. For every point
    on the original the distance to the *replacement face as a shape* is
    measured, and for every point on the replacement the distance back to the
    original. The reported `max_mm` is the larger of the two maxima.

    That is a two-sided sampled estimate of the Hausdorff distance, and the
    direction of its error is the whole point:

        Every sampled point lies on the surface, so every measured distance is
        realised somewhere. The maximum over a finite sample is therefore a
        **lower bound** on the true Hausdorff distance -- it can only be too
        small, never too large.

    A certified bound has to be an upper bound. This is not one and cannot be
    turned into one by sampling harder; the upper bound is the control-net
    argument in `surface_bound.certified_bound`. Both are reported, because
    together they bracket the true deviation.

    Both directions are measured because one is not enough. A replacement that
    covers the original exactly but extends past it has zero forward deviation
    at every sampled point and is still wrong.
    """
    forward = _distances_to(_face_sample_points(original, samples), replacement)
    reverse = _distances_to(_face_sample_points(replacement, samples), original)

    forward_stats = _distribution(forward)
    reverse_stats = _distribution(reverse)
    maxima = [s["max_mm"] for s in (forward_stats, reverse_stats) if s["max_mm"] is not None]

    if not maxima:
        raise GeometryError(
            f"{OPERATION_ID}: neither face yielded a single sample point, so no "
            f"deviation could be measured. Without a measurement there is no "
            f"evidence, and without evidence the replacement is refused."
        )

    return {
        "method": (
            "two-sided sampled Hausdorff estimate; regular parameter grid on "
            "each face, kernel point-to-shape distance"
        ),
        "bound_direction": "lower_bound_only",
        "bound_direction_note": (
            "every sampled distance is realised on the surface, so the maximum "
            "over a finite sample can only under-report the true Hausdorff "
            "distance. This is not an upper bound and must not be used as one."
        ),
        "samples_per_direction": samples,
        "max_mm": max(maxima),
        "forward": forward_stats,
        "reverse": reverse_stats,
    }


def boundary_gap(original, replacement, samples: int = BOUNDARY_SAMPLES) -> float:
    """The largest gap between the two faces' outer boundaries.

    Measured before anything is built. A replacement whose boundary does not
    meet the opening cannot be sewn into a closed solid, and finding that out
    from a failed sew gives the user "sewing failed" instead of "your boundary
    is 2 mm away". Two-sided, for the same reason `sampled_deviation` is.
    """
    a = original.OuterWire
    b = replacement.OuterWire

    try:
        points_a = a.discretize(Number=samples)
        points_b = b.discretize(Number=samples)
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(
            f"{OPERATION_ID}: could not sample the face boundaries ({exc}), so "
            f"boundary agreement could not be checked."
        ) from exc

    forward = _distances_to(points_a, b)
    reverse = _distances_to(points_b, a)
    return max(max(forward, default=0.0), max(reverse, default=0.0))


# ---------------------------------------------------------------- geometry


def replace_face(shape, index: int, replacement):
    """Swap face `index` (1-based) of `shape` for `replacement`, re-sewing.

    Pure: takes shapes, returns a shape, touches no document. The kept faces
    plus the replacement are sewn into a shell and closed into a solid -- the
    same technique `stack._sew_heal` uses, and the right one here because the
    replacement is required to close the same opening (that is what
    `boundary_gap` enforces upstream), so no neighbour has to be extended.

    Raises rather than returning a shell that looks fine until it is meshed.
    """
    import Part  # noqa: PLC0415

    faces = shape.Faces
    if not 1 <= index <= len(faces):
        raise GeometryError(
            f"{OPERATION_ID}: face {index} does not exist; the base has "
            f"{len(faces)} faces"
        )

    kept = [f for i, f in enumerate(faces, 1) if i != index]
    if not kept:
        raise GeometryError(
            f"{OPERATION_ID}: replacing the only face of a shape would leave "
            f"nothing to sew it to"
        )

    try:
        shell = Part.Shell(kept + [replacement])
        shell.sewShape()
        solid = solid_from_shell(shell)
    except Exception as exc:  # noqa: BLE001 - kernel refusal is a real answer
        raise GeometryError(
            f"{OPERATION_ID}: the replacement could not be sewn into a closed "
            f"solid ({exc}). The previous revision is preserved. Fallback: "
            f"{FALLBACK}."
        ) from exc

    if not solid.isValid() or not solid.Solids:
        raise GeometryError(
            f"{OPERATION_ID}: the replacement produced an invalid solid. The "
            f"previous revision is preserved. Fallback: {FALLBACK}."
        )
    return solid


# ------------------------------------------------------------ document node


class NurbsReplaceFace(stack.FollowsOriginal):
    """Proxy for a NURBS face replacement (3.9, ADR-RG1-001, ADR-RG7-001).

    FoamCAD serialises this class's module and name, so it must remain
    importable at `foamcad.direct.nurbs.NurbsReplaceFace`.

    Deliberately *not* a `stack.DirectEdit`: see the module docstring. It keeps
    the same lineage guarantee -- `Base` and `Replacement` are links, so the
    originals are children rather than casualties -- and re-derives the bound
    on every recompute, so the numbers on the node always describe the shape
    the node currently has. A stored number that outlived the geometry it
    described would be worse than no number.
    """

    def __init__(self, obj):
        obj.Proxy = self

        obj.addProperty(
            "App::PropertyLink", "Base", "NurbsReplace",
            "The feature whose face is replaced. Lineage, per 3.9.",
        )
        obj.addProperty(
            "App::PropertyLink", "Replacement", "NurbsReplace",
            "The feature supplying the replacement surface. Retained, not consumed.",
        )
        obj.addProperty(
            "App::PropertyStringList", "Targets", "NurbsReplace",
            "The replaced subelement, in the base's topology",
        )
        obj.addProperty(
            "App::PropertyStringList", "TargetSignatures", "NurbsReplace",
            "Geometric signature of the target, so the edit survives an "
            "upstream renumbering (12.13 rungs 5-6)",
        )
        obj.addProperty(
            "App::PropertyInteger", "ReplacementFace", "NurbsReplace",
            "1-based index of the face to take from Replacement",
        )
        obj.addProperty(
            "App::PropertyLength", "BoundaryTolerance", "NurbsReplace",
            "How far the replacement's boundary may sit from the opening it fills",
        )
        obj.addProperty(
            "App::PropertyInteger", "Samples", "NurbsReplace",
            "Grid density per parameter direction used to measure deviation",
        )
        obj.addProperty(
            "App::PropertyBool", "Suppressed", "NurbsReplace",
            "Skip this edit without deleting it",
        )

        # -- evidence, re-derived on every recompute -----------------------
        obj.addProperty(
            "App::PropertyLength", "SampledMaxDeviation", "RG7Evidence",
            "Measured two-sided sampled deviation. A LOWER bound on the true "
            "Hausdorff distance.",
        )
        obj.addProperty(
            "App::PropertyBool", "CertifiedDeviationBound", "RG7Evidence",
            "True when DeviationBound is a certified upper bound (ADR-RG7-001)",
        )
        obj.addProperty(
            "App::PropertyString", "ResearchGate", "RG7Evidence",
            "The research gate that owned this operation (21.5); closed by ADR-RG7-001",
        )
        obj.addProperty(
            "App::PropertyString", "ReleaseClass", "RG7Evidence",
            "Release class from the Capability Assurance Matrix",
        )
        self._add_bound_properties(obj)
        stack._add_frame_property(obj)

        obj.ReplacementFace = 1
        obj.Samples = DEFAULT_SAMPLES
        obj.Suppressed = False
        obj.CertifiedDeviationBound = False
        obj.ResearchGate = RESEARCH_GATE
        obj.ReleaseClass = ReleaseClass.POST_V1.value

    @staticmethod
    def _add_bound_properties(obj) -> None:
        """The SM-28 properties; added on restore to nodes saved before them."""
        if not hasattr(obj, "MaxDeviation"):
            obj.addProperty(
                "App::PropertyLength", "MaxDeviation", "NurbsReplace",
                "Refuse the replacement when the certified bound exceeds this (0 = no limit)",
            )
        if not hasattr(obj, "DeviationBound"):
            obj.addProperty(
                "App::PropertyLength", "DeviationBound", "RG7Evidence",
                "Certified UPPER bound on the two-sided Hausdorff distance between "
                "the replaced face and the replacement (ADR-RG7-001)",
            )

    # -- the disclosure, kept next to the thing it describes ----------------

    def evidence(self, obj) -> dict:
        """What this node measured and what it certifies."""
        return {
            "feature": obj.Name,
            "base": obj.Base.Name if obj.Base else None,
            "replacement": obj.Replacement.Name if obj.Replacement else None,
            "targets": list(obj.Targets),
            "replacement_face": int(obj.ReplacementFace),
            "boundary_tolerance_mm": float(obj.BoundaryTolerance.Value),
            "max_deviation_mm": float(obj.MaxDeviation.Value) or None,
            "deviation_bound_mm": float(obj.DeviationBound.Value),
            "sampled_max_deviation_mm": float(obj.SampledMaxDeviation.Value),
            "certified_bound": bool(obj.CertifiedDeviationBound),
            "research_gate": obj.ResearchGate,
            "release_class": obj.ReleaseClass,
        }

    @staticmethod
    def _follow(obj):
        """F-24-9: the face taken from the replacement is found again when an edit gave it another number."""
        from ..cad.face_links import numbers  # noqa: PLC0415

        face = numbers(obj, obj.Replacement, "ReplacementFace", "Face", [obj.ReplacementFace], one=1)[0][0]
        if face != obj.ReplacementFace:
            obj.ReplacementFace = face

    def execute(self, obj):
        """Recompute the replaced shape and re-derive its deviation bound."""
        base = getattr(obj, "Base", None)
        replacement = getattr(obj, "Replacement", None)
        if base is None:
            raise GeometryError(f"{obj.Name} has no Base; the lineage is broken")
        if replacement is None:
            raise GeometryError(f"{obj.Name} has no Replacement surface")

        base_shape = base.Shape
        if base_shape is None or base_shape.isNull():
            raise GeometryError(f"{obj.Name}: the base shape is null")

        if obj.Suppressed:
            stack._assign(obj, base_shape.copy())
            obj.SampledMaxDeviation = 0.0
            obj.DeviationBound = 0.0
            return

        targets = list(obj.Targets)
        if len(targets) != 1:
            raise GeometryError(
                f"{obj.Name}: a NURBS face replacement acts on exactly one "
                f"face; {len(targets)} were stored"
            )

        try:
            original = stack._relink(obj, base_shape)[0]  # F-24-7: follows a base body that was moved
        except stack.DirectEditError as exc:
            raise GeometryError(f"{obj.Name}: {exc}") from exc

        index = stack._face_index(obj.Targets[0])
        self._follow(obj)

        replacement_shape = replacement.Shape
        rf = int(obj.ReplacementFace)
        if replacement_shape is None or not 1 <= rf <= len(replacement_shape.Faces):
            raise GeometryError(
                f"{obj.Name}: Replacement face {rf} does not exist on "
                f"{replacement.Name}"
            )
        new_face = replacement_shape.Faces[rf - 1]

        # Re-certified, never remembered: an upstream edit that moves either
        # face outside the classes or past MaxDeviation fails the recompute.
        limit = float(obj.MaxDeviation.Value) or None
        bound = bound_or_refuse(original, new_face, limit, f"Face{index}")
        stack._assign(obj, replace_face(base_shape, index, new_face))
        obj.DeviationBound = bound["bound_mm"]
        obj.CertifiedDeviationBound = True
        obj.ReleaseClass = ReleaseClass.POST_V1.value
        obj.SampledMaxDeviation = sampled_deviation(
            original, new_face, int(obj.Samples)
        )["max_mm"]

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        self._add_bound_properties(obj)
        if "BaseFrame" not in obj.PropertiesList:
            stack._add_frame_property(obj)
            obj.BaseFrame = stack._frame_now(obj)
        if obj.Replacement and "ReplacementFaceSeen" not in obj.PropertiesList:
            try:
                self._follow(obj)
            except ValueError:  # the next rebuild says it
                pass

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        return None


def create(
    doc,
    base,
    replacement,
    target: str,
    replacement_face: int,
    boundary_tolerance_mm: float,
    samples: int = DEFAULT_SAMPLES,
    name: str = "ReplaceFaceNURBS",
    max_deviation_mm: float | None = None,
):
    """Push a replacement node above `base`.

    The base and the replacement are both retained as links (3.9). The target's
    signature is captured now, at authoring time, for the reason
    `stack.create` gives: it is the only moment its meaning is unambiguous.
    """
    from .anchor import FaceSignature  # noqa: PLC0415

    obj = doc.addObject(FEATURE_TYPE, name)
    NurbsReplaceFace(obj)
    obj.Base = base
    obj.Replacement = replacement
    obj.Targets = [target]

    index = stack._face_index(target)
    faces = base.Shape.Faces
    obj.TargetSignatures = [
        FaceSignature.of(faces[index - 1]).encode() if 1 <= index <= len(faces) else ""
    ]
    obj.BaseFrame = stack._frame_now(obj)

    obj.ReplacementFace = int(replacement_face)
    obj.BoundaryTolerance = float(boundary_tolerance_mm)
    obj.Samples = int(samples)
    obj.MaxDeviation = float(max_deviation_mm or 0.0)
    return obj


def is_nurbs_replace(obj) -> bool:
    return isinstance(getattr(obj, "Proxy", None), NurbsReplaceFace)


def bound_or_refuse(original, replacement, limit_mm: float | None, target: str) -> dict:
    """The certified bound, or a `GeometryError` that says why there is none.

    Outside the certified classes there is no bound, and without a bound the
    replacement is refused: ADR-RG7-001 gives this operation no uncertified
    path. Over `limit_mm` it is refused too; when the sampled pairing distance
    is already under the limit, the message says the gap is in how the two
    faces are parametrised rather than in their shape.
    """
    try:
        bound = certified_bound(original, replacement, goal_mm=limit_mm)
    except BoundUnavailable as exc:
        raise GeometryError(
            f"{OPERATION_ID}: no certified deviation bound for {target}: {exc}. "
            f"Nothing was modified and the previous revision is intact. "
            f"Fallback: {FALLBACK}."
        ) from exc
    if limit_mm is not None and bound["bound_mm"] > limit_mm:
        floor = bound["correspondence_max_mm"]
        why = (
            "the faces differ by more than the limit"
            if floor > limit_mm else
            f"the faces are paired parameter-to-parameter and their parametrisations "
            f"differ (the paired points are up to {floor:.6g} mm apart); rebuild the "
            f"replacement on the original's boundary curves to tighten it"
        )
        raise GeometryError(
            f"{OPERATION_ID}: the certified deviation bound for {target} is "
            f"{bound['bound_mm']:.6g} mm, over the max_deviation of {limit_mm:.6g} mm; "
            f"{why}. Nothing was modified and the previous revision is intact. "
            f"Fallback: {FALLBACK}."
        )
    return bound


# ----------------------------------------------------------------- handler


def _assert_review_row() -> None:
    """Refuse to run if the matrix row stops flagging results for review.

    ADR-RG7-001 promotes the row to `post_v1` with `review_required`: an agent
    may run it and the result is flagged. Making it `automation_safe` --
    unattended face replacement -- is a separate decision, so the handler
    declines rather than being promoted further by a one-word CSV edit.
    """
    capability = registry().get(OPERATION_ID)
    if capability.is_automation_safe:
        raise GeometryError(
            f"{OPERATION_ID} is recorded as automation_safety="
            f"{capability.automation_safety.value}, but {DECISION} certifies it "
            f"with review_required only. Making it automation-safe needs its own "
            f"decision recorded as an ADR; it must not be done by editing the "
            f"matrix. Refusing to run."
        )


def replace_face_nurbs(ctx: HandlerContext) -> None:
    """DIRECT.REPLACE_FACE.NURBS (7.6, 6.5; SM-28, ADR-RG7-001).

    Replaces one complex-surface face with a face of another object when a
    certified deviation bound exists, emits the bound and the sampled
    measurement together, and refuses -- leaving the previous revision intact
    -- when the replacement does not close the same opening, falls outside the
    certified classes, or its bound exceeds the caller's max_deviation.
    """
    _assert_review_row()
    release_class = registry().get(OPERATION_ID).release_class.value

    doc = _doc(ctx)
    base = _object(ctx, str(_require(ctx, "base")))
    replacement = _object(ctx, str(_require(ctx, "replacement")))

    base_shape = base.Shape
    if base_shape is None or base_shape.isNull() or not base_shape.Faces:
        raise GeometryError(f"{OPERATION_ID}: {base.Name} has no faces to replace")

    index = int(_require(ctx, "face"))
    if not 1 <= index <= len(base_shape.Faces):
        raise GeometryError(
            f"{OPERATION_ID}: face {index} does not exist; {base.Name} has "
            f"{len(base_shape.Faces)} faces"
        )
    original = base_shape.Faces[index - 1]
    original_type = type(original.Surface).__name__

    # 3.10, from the other side: analytic faces have their own certified row,
    # with its own corpus; this row covers geometry_class=complex_surface only.
    if not is_complex_surface(original_type):
        raise GeometryError(
            f"{OPERATION_ID}: Face{index} of {base.Name} is a {original_type}, "
            f"which is an analytic surface. Use DIRECT.REPLACE_FACE.ANALYTIC, "
            f"which is certified for it. This row covers "
            f"geometry_class=complex_surface only."
        )

    replacement_shape = replacement.Shape
    replacement_index = int(ctx.command.params.get("replacement_face", 1))
    if (
        replacement_shape is None
        or replacement_shape.isNull()
        or not 1 <= replacement_index <= len(replacement_shape.Faces)
    ):
        count = 0 if replacement_shape is None else len(replacement_shape.Faces)
        raise GeometryError(
            f"{OPERATION_ID}: replacement face {replacement_index} does not "
            f"exist; {replacement.Name} has {count} face(s)"
        )
    new_face = replacement_shape.Faces[replacement_index - 1]
    new_type = type(new_face.Surface).__name__

    tolerance_param = ctx.command.params.get("boundary_tolerance")
    boundary_tolerance = (
        to_mm(tolerance_param) if tolerance_param is not None else 1e-3
    )
    requested = ctx.command.params.get("max_deviation")
    requested_max = to_mm(requested) if requested is not None else None
    if requested_max is not None and requested_max <= 0:
        raise GeometryError(f"{OPERATION_ID}: max_deviation must be positive")
    samples = int(ctx.command.params.get("samples", DEFAULT_SAMPLES))

    # -- measure first, build second ------------------------------------
    #
    # Every measurement happens before the document is touched. A refusal that
    # has already created a node relies on the cleanup path being right; a
    # refusal that never created one does not.
    gap = boundary_gap(original, new_face)
    deviation = sampled_deviation(original, new_face, samples)

    evidence = {
        "operation_id": OPERATION_ID,
        "research_gate": RESEARCH_GATE,
        "gate_status": f"CLOSED ({DECISION})",
        "release_class": release_class,
        "certified_bound": False,
        "deviation_bound_mm": None,
        "evidence_class": "certified_bound",
        "fallback": FALLBACK,
        # 3.8: an operation record identifying the input revision.
        "input_revision": str(ctx.command.expected_revision),
        "draft_revision": str(ctx.revision.rev_id),
        "actor": ctx.command.actor.value,
        "source": ctx.command.source.value,
        "base": base.Name,
        "target_face": f"Face{index}",
        "target_surface_type": original_type,
        "target_area_mm2": round(float(original.Area), 9),
        "replacement": replacement.Name,
        "replacement_face": f"Face{replacement_index}",
        "replacement_surface_type": new_type,
        "replacement_area_mm2": round(float(new_face.Area), 9),
        "boundary_tolerance_mm": boundary_tolerance,
        "boundary_max_gap_mm": round(gap, 12),
        "boundary_within_tolerance": gap <= boundary_tolerance,
        "requested_max_deviation_mm": requested_max,
        "sampled_max_deviation_mm": round(deviation["max_mm"], 12),
        "deviation": deviation,
    }

    def emit(accepted: bool, note: str) -> None:
        payload = dict(evidence)
        payload["accepted"] = accepted
        payload["outcome_note"] = note
        ctx.artifacts.append(
            OperationArtifact(kind="nurbs_replace_evidence", payload=payload)
        )

    # -- refusals. Each emits its evidence first, because the Facade carries
    # artifacts back on the rollback path and a refusal without numbers is the
    # least useful kind (16.5).

    if gap > boundary_tolerance:
        emit(False, "refused: boundary outside tolerance")
        raise GeometryError(
            f"{OPERATION_ID}: the replacement's boundary is up to "
            f"{gap:.6g} mm from the opening it must fill, which exceeds the "
            f"boundary tolerance of {boundary_tolerance:.6g} mm. Nothing was "
            f"modified and the previous revision is intact. Fallback: "
            f"{FALLBACK}."
        )

    try:
        bound = bound_or_refuse(original, new_face, requested_max, f"Face{index}")
    except GeometryError as exc:
        emit(False, f"refused: {exc}")
        raise
    evidence.update(
        certified_bound=True,
        deviation_bound_mm=round(bound["bound_mm"], 12),
        bound=bound,
    )

    if requested_max is None:
        ctx.warnings.append(
            f"{OPERATION_ID}: no max_deviation was declared, so no deviation "
            f"limit was applied. The replacement is within "
            f"{bound['bound_mm']:.6g} mm of Face{index} (certified upper bound; "
            f"sampled {deviation['max_mm']:.6g} mm)."
        )

    # -- build ------------------------------------------------------------

    obj = create(
        doc,
        base,
        replacement,
        f"Face{index}",
        replacement_index,
        boundary_tolerance,
        samples,
        str(ctx.command.params.get("name", "ReplaceFaceNURBS")),
        requested_max,
    )
    try:
        _recompute(ctx, obj)
    except Exception:
        # A failed edit must not leave a half-built node behind. The Facade
        # rolls the revision back and aborts the document transaction;
        # removing the object here means the failure is clean even where the
        # document does not support transactions (a stub, an older FoamCAD).
        try:
            doc.removeObject(obj.Name)
        except Exception:  # noqa: BLE001 - never mask the original failure
            pass
        emit(False, "refused: the replaced shape failed to recompute")
        raise

    base.Visibility = False
    replacement.Visibility = False
    _record(ctx, obj)
    ctx.modified.append(EntityRef("object", base.Name))

    evidence["feature"] = obj.Name
    evidence["result_volume_mm3"] = round(float(obj.Shape.Volume), 9)
    evidence["base_volume_mm3"] = round(float(base_shape.Volume), 9)
    evidence["node_deviation_bound_mm"] = round(float(obj.DeviationBound.Value), 12)
    evidence["node_sampled_max_deviation_mm"] = round(
        float(obj.SampledMaxDeviation.Value), 12
    )

    emit(True, "completed; certified deviation bound recorded with the sampled measurement")
