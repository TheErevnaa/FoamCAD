# SPDX-License-Identifier: LGPL-2.1-or-later
"""Boolean with a merge gap: no attached slivers (KNOWN_ISSUES ISSUE-40).

BUG-058's clean-up drops sliver *solids*. A sliver still attached to the main
solid (a 0.0005 mm wall or step left where a tool face lies a hair off a base
face) is part of that solid, so a filter cannot see it. The cure is upstream:
run the boolean with an OCCT fuzzy value, so faces closer than the gap are
treated as coincident and the sliver is never made.

Stock Part::Cut/Common/MultiFuse do not expose a fuzzy value (only the global
BooleanFuzzy preference, scaled by the model size to ~1e-6 x diagonal), so
this is a small FeaturePython: Base, Tools, Operation, MergeGap, Refine. It
recomputes from its operands like the stock features, and MergeGap is a
Length property, so CAD.FEATURE.SET and the feature browser edit it.
"""

from __future__ import annotations

OPERATIONS = ("Fuse", "Cut", "Common")


#: BUG-2185: facts of every face measured in this process (mean width 2A / perimeter, `face_fact` callers'
#: own), keyed by ``hashCode`` and matched with ``isSame``: same TShape and location, so the same surface,
#: boundary, area and perimeter. A Boolean result takes most faces unchanged from its operands (2327 of 2353 on
#: the pavilion Cut), so only its new faces are measured. Cleared, not trimmed, past FACE_LIMIT faces.
FACE_LIMIT = 50000
_FACES: dict = {}
_face_count = [0]


def _facts(face, create: bool):
    for known, facts in _FACES.get(face.hashCode(), ()):
        if known.isSame(face):
            return facts
    if not create:
        return None
    if _face_count[0] >= FACE_LIMIT:
        _FACES.clear()
        _face_count[0] = 0
    facts = {}
    _FACES.setdefault(face.hashCode(), []).append((face, facts))
    _face_count[0] += 1
    return facts


def face_fact(face, name: str, measure):
    """``measure(face)``, once per face (same TShape and location) in this process."""
    facts = _facts(face, True)
    if name not in facts:
        facts[name] = measure(face)
    return facts[name]


def _width(face):
    length = float(face.Length)
    return 2.0 * float(face.Area) / length if length > 0.0 else None  # None: no perimeter, never thin


#: Whole shapes whose ``face_widths`` are known, matched with ``isPartner``: a document object's shape gets a new
#: location for the same placement on every recompute, so its faces are no longer ``isSame`` the ones measured;
#: a partner has the same faces in the same order, and width is unchanged by a rigid move. Bounded.
SHAPE_LIMIT = 8
_SHAPES: list = []


def _remember_shape(shape, widths) -> None:
    _SHAPES.insert(0, (shape, widths))
    del _SHAPES[SHAPE_LIMIT:]


def _shape_widths(shape):
    for known, widths in _SHAPES:
        try:
            if known.isPartner(shape):
                return widths
        except Exception:  # noqa: BLE001 - a stand-in without isPartner
            return None
    return None


#: BUG-2185: from this many faces their widths are measured on threads (Area and Length release the GIL); below
#: it starting the threads costs more than it saves.
THREADED_FACES = 500


def face_widths(shape) -> list:
    """Mean width of each face of ``shape`` in ``Faces`` order (None: no perimeter); each face measured once."""
    widths = _shape_widths(shape)
    if widths is None:
        faces = shape.Faces
        if len(faces) >= THREADED_FACES:
            from .occt_threads import side_by_side  # noqa: PLC0415

            new = [face for face in faces if "width" not in (_facts(face, False) or ())]
            for face, width in zip(new, side_by_side(*[lambda face=face: _width(face) for face in new])):
                _facts(face, True).setdefault("width", width)
        widths = [face_fact(face, "width", _width) for face in faces]
        _remember_shape(shape, widths)
    return widths


def known_face_widths(shape):
    """``face_widths`` of ``shape`` when every face was measured already (nothing is measured), else None."""
    known = _shape_widths(shape)
    if known is not None:
        return known
    widths = []
    for face in shape.Faces:
        facts = _facts(face, False)
        if facts is None or "width" not in facts:
            return None
        widths.append(facts["width"])
    return widths


def seed_face_widths(shape, widths) -> None:
    """Record ``widths`` (``face_widths`` of the very same shape, measured elsewhere) for the faces of ``shape``."""
    faces = shape.Faces
    if len(faces) != len(widths):
        return
    for face, width in zip(faces, widths):
        _facts(face, True).setdefault("width", width)
    _remember_shape(shape, list(widths))


def thin_faces(shape, width_mm: float) -> list[str]:
    """Names of faces narrower than ``width_mm`` (mean width 2A / perimeter)."""
    return [f"Face{index}" for index, width in enumerate(face_widths(shape), 1)
            if width is not None and width < width_mm]


#: Refining may change the volume by at most this relative amount, else the unrefined shape is kept.
REFINE_VOLUME_SAME = 1e-3


def _checked(shape, trusted, frame=None) -> bool:
    """`shape.isValid()`, once per shape (BUG-2185): a pass is marked for the caller's own check. Judged in
    ``frame``, the base operand's Placement (BUG-2497, `tolerance_health.valid_in_own_frame`)."""
    from ..direct import stack  # noqa: PLC0415
    from .tolerance_health import valid_in_own_frame  # noqa: PLC0415

    if stack.known_valid(shape):
        return True
    valid = valid_in_own_frame(shape, trusted, frame=frame)
    if valid:
        stack.mark_valid(shape)
    return valid


def compute(base_shape, tool_shapes, operation: str, gap_mm: float, refine: bool, notes=None, unrefined=None,
            trusted=(), keep_refined=None):
    """`_compute` in the base body's own frame (BUG-2497): a placed base is taken to the identity with the tools
    moved by the inverse of its Placement, and the result is placed back. BRepCheck is not frame-independent: the
    Cut of the placed pavilion vents50 is invalid where the same Cut computed in the body's frame and then placed
    is valid there (`tolerance_health.valid_in_own_frame`), and a world-frame result cannot be brought back
    exactly. A base at the identity costs nothing more."""
    frame = getattr(base_shape, "Placement", None)
    if frame is None or frame.isIdentity():
        return _compute(base_shape, tool_shapes, operation, gap_mm, refine, notes, unrefined, trusted, keep_refined)
    import FreeCAD  # noqa: PLC0415

    inverse = frame.inverse()
    local_base = base_shape.copy(False)
    local_base.Placement = FreeCAD.Placement()
    local_tools = []
    for tool in tool_shapes:
        moved = tool.copy(False)
        moved.Placement = inverse.multiply(tool.Placement)
        local_tools.append(moved)
    proven = [local for local, shape in zip([local_base, *local_tools], [base_shape, *tool_shapes])
              if any(shape is t for t in trusted)]
    first = len(unrefined) if unrefined is not None else 0
    result = _compute(local_base, local_tools, operation, gap_mm, refine, notes, unrefined, proven, keep_refined)

    def placed(shape):
        shape.Placement = frame.multiply(shape.Placement)
        return shape

    if unrefined is not None:
        for index in range(first, len(unrefined)):
            if unrefined[index] is not result:
                placed(unrefined[index])
    return placed(result)


def _compute(base_shape, tool_shapes, operation: str, gap_mm: float, refine: bool, notes=None, unrefined=None,
             trusted=(), keep_refined=None):
    """The fuzzy boolean, validated (N9-06b); fallback notes are appended to `notes` when a list is given.

    The result must be non-null, and for Common and Cut hold a solid, else `InvalidResultError` (an empty
    Common or a Cut that removes everything is a failure, not a feature with no shape).  An invalid result
    is returned as it is: the handlers' repair ladders judge it.
    A refine that makes the shape invalid or changes its volume by more than REFINE_VOLUME_SAME is dropped and the unrefined shape kept;
    that fallback changes the representation (extra splitter edges stay), so it is returned in `notes`.
    BUG-2185: `unrefined`, a list, receives the unrefined result, for a caller that may drop the refine without a
    second Boolean; `trusted` are operands proven valid (`TopoShape.isValid(trusted)`), and every pass is marked.
    The unrefined result is validated only when the refine is not kept: the outcome is the same as validating it
    first (an invalid one was refined without a guard, and still is), one full check less when refine succeeds.
    `keep_refined(refined, unrefined)`: the caller's own test of the refined shape, before it is validated; False
    returns the unrefined result as it is (the caller validates what it keeps).
    """
    from .safe_solid import validate_result  # noqa: PLC0415

    what = f"{operation} with merge gap {gap_mm:g} mm"
    if operation == "Fuse":
        shape = _merged_fuse(base_shape, list(tool_shapes), gap_mm, notes)
    elif operation == "Cut":
        shape = base_shape.cut(list(tool_shapes), gap_mm)
    else:
        shape = base_shape.common(list(tool_shapes), gap_mm)
    # An invalid result is left to the handlers' shape-fix and operand-fuse ladders, which inspect it; an empty
    # Common/Cut is a degenerate outcome nothing can repair, so it is refused here.
    validate_result(shape, what, min_solids=0 if operation == "Fuse" else 1, require_valid=False)
    notes = [] if notes is None else notes
    if unrefined is not None:
        unrefined.append(shape)
    if not refine:
        return shape
    try:
        refined = shape.removeSplitter()
    except Exception as exc:  # noqa: BLE001 - the kernel's text is the detail
        if not _checked(shape, trusted, getattr(base_shape, "Placement", None)):
            raise  # an invalid result was refined unguarded, and its failure raised, as before
        notes.append(f"refine was dropped and the unrefined result kept ({exc})")
        return shape
    from .tolerance_health import tight_refined  # noqa: PLC0415 - BUG-2488: the refine rule every path shares

    refined = tight_refined(refined, shape)
    if refined is shape:
        notes.append("refine raised the tolerances past what the merged geometry needs; the unrefined result is kept")
        return shape
    if keep_refined is not None and not keep_refined(refined, shape):
        return shape
    try:
        validate_result(refined, what + " (refined)", min_solids=1, trusted=trusted,
                        frame=getattr(base_shape, "Placement", None))
        from ..direct import stack  # noqa: PLC0415

        stack.mark_valid(refined)
        from .handlers import _signed_volume  # noqa: PLC0415 - BUG-2185: each Volume measured once (2.4 s)

        after, before = _signed_volume(refined), _signed_volume(shape)
        if abs(after - before) > REFINE_VOLUME_SAME * max(abs(before), 1.0):
            raise ValueError(f"volume {after:.9g} against {before:.9g}")
    except Exception as exc:  # noqa: BLE001 - the kernel's text is the detail
        if not _checked(shape, trusted, getattr(base_shape, "Placement", None)):
            return refined  # an invalid unrefined result: the refined one, unguarded, as before
        notes.append(f"refine was dropped and the unrefined result kept ({exc})")
        return shape
    return refined


def _merged_fuse(base_shape, tool_shapes, gap_mm: float, notes):
    """BUG-3933: OCCT's fuzzy fuse of K01_box and an overlapping K02_cyl copy (merge gap 1 mm) returned both solids
    unfused, the 4409.65 mm3 overlap counted twice (V 52274.33, union 47864.69). A fuzzy fuse with more solids than
    the exact one did not merge: half the gap is tried, then the exact fuse, and the fallback is noted."""
    shape = base_shape.fuse(tool_shapes, gap_mm)
    if len(shape.Solids) <= 1:
        return shape
    exact = base_shape.fuse(tool_shapes)
    if len(shape.Solids) <= len(exact.Solids):
        return shape
    for gap in (gap_mm / 2.0, gap_mm / 4.0):
        shape = base_shape.fuse(tool_shapes, gap)
        if len(shape.Solids) <= len(exact.Solids):
            if notes is not None:
                notes.append(f"the merge gap of {gap_mm:g} mm left the bodies unmerged; {gap:g} mm was used")
            return shape
    if notes is not None:
        notes.append(f"the merge gap of {gap_mm:g} mm left the bodies unmerged; they were merged exactly")
    return exact


def require_operands_kept(shape, operands, gap_mm: float) -> None:
    """BUG-3933: refuse a fuzzy Fuse that dropped a body. OCCT's fuzzy fuse of K01_box with an overlapping K02_cyl at
    merge gap 0.5 mm or more returned the box alone (V 24000; exact 39685.91). A Fuse holds every operand, so its box
    covers each operand's vertices and edge midpoints (within the gap): points, not the operand's own box, which
    OCCT makes loose on a curved face (BUG-133). Not for `closed_shell.OperandFuse`, whose ladder judges each try."""
    from .safe_solid import InvalidResultError  # noqa: PLC0415

    box = shape.BoundBox
    box.enlarge(2.0 * gap_mm + 1e-6)
    for operand in operands:
        points = [v.Point for v in operand.Vertexes]
        points += [e.valueAt((e.FirstParameter + e.LastParameter) / 2.0) for e in operand.Edges if not e.Degenerated]
        if not all(box.isInside(p) for p in points):
            raise InvalidResultError(
                f"the merge gap of {gap_mm:g} mm made the geometry kernel drop part of a body from the merge; use a "
                f"smaller merge gap, or 0 for an exact merge")


def install(obj, shape):
    """Set a feature's Shape to a `compute` result. A result of a placed base carries the base's Placement (it was
    computed in that frame), and a recomputing feature's Shape takes the feature's own Placement in place of the
    shape's: the feature takes the result's frame first, or the body would land the base's Placement away from where
    it is (2000 mm on a probe). A result at the identity leaves the feature's Placement as it is."""
    placement = shape.Placement
    if not placement.isIdentity():
        from .containers import placed  # noqa: PLC0415

        placement = placed(obj, placement)
        if not obj.Placement.isSame(placement, 0.0):
            obj.Placement = placement
    obj.Shape = shape


class FuzzyBooleanFeature:
    """FeaturePython proxy: Operation(Base, Tools) with OCCT fuzzy = MergeGap."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, operation: str, base, tools, gap_mm: float, refine: bool):
        obj.addProperty("App::PropertyLink", "Base", "Boolean")
        obj.addProperty("App::PropertyLinkList", "Tools", "Boolean")
        obj.addProperty("App::PropertyEnumeration", "Operation", "Boolean")
        obj.Operation = list(OPERATIONS)
        obj.addProperty("App::PropertyLength", "MergeGap", "Boolean",
                        "Faces closer than this are treated as coincident, so no "
                        "attached sliver is left between them")
        obj.addProperty("App::PropertyBool", "Refine", "Boolean")
        obj.Operation = operation
        obj.Base = base
        obj.Tools = list(tools)
        obj.MergeGap = gap_mm
        obj.Refine = bool(refine)
        FuzzyBooleanFeature(obj)

    def execute(self, obj):
        base = getattr(obj, "Base", None)
        tools = list(getattr(obj, "Tools", []) or [])
        if base is None or not tools:
            return
        notes = []
        shape = compute(base.Shape, [t.Shape for t in tools], str(obj.Operation),
                        float(obj.MergeGap.Value), bool(obj.Refine), notes)
        if str(obj.Operation) == "Fuse":
            require_operands_kept(shape, [base.Shape, *(t.Shape for t in tools)], float(obj.MergeGap.Value))
        if notes or hasattr(obj, "ResultNote"):
            if not hasattr(obj, "ResultNote"):
                obj.addProperty("App::PropertyString", "ResultNote", "Boolean",
                                "A fallback that changed the representation, empty when none")
            obj.ResultNote = "; ".join(notes)
        install(obj, shape)

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass
