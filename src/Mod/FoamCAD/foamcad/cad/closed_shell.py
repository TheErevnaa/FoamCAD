# SPDX-License-Identifier: LGPL-2.1-or-later
"""Closed CAD.SHELL: base minus its offset, with a retry ladder (ISSUE-35).

A closed hollow skin is the base minus its inward offset (or the outward
offset minus the base). The offset is tried in this order, and the first that
gives a solid is kept:

1. Part::Offset of the whole body, Join=Intersection (sharp walls);
2. the same with Join=Arc (rounded convex corners);
3. a boolean tree: when the base is a Fuse/Cut/Common, offset each operand
   and rebuild the same tree (erode(A+B) ~ erode A + erode B,
   erode(A-T) = erode A - dilate T, erode(A*B) = erode A * erode B, and the
   dual for dilation). OCCT's whole-body offset gives up on fused lofts
   ("BRepOffsetAPI_MakeOffsetShape not done", e.g. a car body made of two
   lofts minus wheel arches) while each loft offsets cleanly. Where operands
   meet, the union of eroded parts is smaller than the eroded union, so the
   wall is at least the thickness there and thicker at the joins (warned).

An open shell whose Part::Thickness fails (SM-60, ISSUE-31) is the closed
shell minus a `ShellOpening`: the wall behind each opened face, made by
thickening the wall's inner face (the opened face itself outward, its offset
face on the core inward) by twice the thickness, so the opening's sides
follow the inner face's normals. It keeps the thickness too, so the whole
open shell stays editable. On a closed shell that already fails OCCT's
boolean check (the Porsche body at 3 mm), whether the cut comes out valid
depends on the slab's depth, so the depth steps through `_DEPTHS` until the
cut is valid and keeps the closed shell's solid count.

Tolerance steps are not part of the ladder: Part::Offset fixes its tolerance
at Precision::Confusion, and probing 1e-7..1e-2 mm on the failing bodies with
BRepOffsetAPI directly changed nothing.

The result records the wall as ``ShellThickness`` (a Length, group Shell) and
links the offsets it drives in ``ShellOffsets``, so CAD.FEATURE.SET can edit
the thickness later (`set_thickness`); ``ShellMethod`` says which rung won.
"""

from __future__ import annotations

import contextlib
import math

from .containers import placed
from .inside import contains
from .shell_ext import faces_now

_JOINS = ("Intersection", "Arc")
_FUSES = ("Part::MultiFuse", "Part::Fuse")
_COMMONS = ("Part::MultiCommon", "Part::Common")


class ShellFailed(Exception):
    pass


#: BUG-4343: a rung the kernel deadline stopped; the other join of the same offset is not tried (it ran as long).
TIMED_OUT = "the kernel's offset did not finish within its time budget"


def _operands(obj) -> list:
    if obj.TypeId in ("Part::MultiFuse", "Part::MultiCommon"):
        return list(obj.Shapes)
    return [obj.Base, obj.Tool]


def build(doc, base, thickness_mm: float, inward: bool, name: str, recompute):
    """The closed shell, with OCCT's worker pool sized for the machine's load (BUG-1594)."""
    from .occt_threads import load_limited  # noqa: PLC0415

    with load_limited():
        return _build(doc, base, thickness_mm, inward, name, recompute)


def _build(doc, base, thickness_mm: float, inward: bool, name: str, recompute):
    """Make the closed shell; returns ``(result, method, approximate, failed rungs)``.

    ``recompute(obj)`` recomputes and raises on an invalid result (the
    handler's `_recompute`). Every object of a failed rung is removed again.
    Raises ShellFailed listing each rung that was tried.
    """
    value = -abs(thickness_mm) if inward else abs(thickness_mm)
    tried = []
    core = offsets = None
    method, approximate = "", False
    for join in _JOINS:
        offset = _offset(doc, f"{name}_Offset", base, value, join)
        error = _attempt(offset, recompute)
        if error is None:
            core, offsets, method = offset, [offset], f"offset-{join.lower()}"
            break
        doc.removeObject(offset.Name)
        tried.append(f"Part::Offset Join={join}: {error}")
        if error.startswith(TIMED_OUT):
            break
    if core is None:
        if not _kind(base):
            raise ShellFailed(tried)
        made: list = []
        try:
            core = _tree(doc, base, value, name, made, recompute)
        except ShellFailed as exc:
            for obj in reversed(made):
                if doc.getObject(obj.Name) is not None:
                    doc.removeObject(obj.Name)
            raise ShellFailed(tried + [f"boolean tree of {base.Name}'s operands: {exc}"]) from exc
        offsets = [o for o in made if o.TypeId == "Part::Offset"]
        for obj in made:
            obj.Visibility = False
        method, approximate = "boolean-tree", True

    result = doc.addObject("Part::Cut", name)
    result.Refine = False  # ISSUE-31: refining offset-minus-fuselage fails ("fatal error ... boolean")
    result.Base, result.Tool = (base, core) if inward else (core, base)
    result.addProperty("App::PropertyLength", "ShellThickness", "Shell",
                       "Wall thickness of this closed shell; editable (CAD.FEATURE.SET)")
    result.ShellThickness = abs(thickness_mm)
    result.addProperty("App::PropertyLinkListHidden", "ShellOffsets", "Shell",
                       "The offset features ShellThickness drives")
    result.ShellOffsets = offsets
    result.addProperty("App::PropertyString", "ShellMethod", "Shell",
                       "Which offset method made the inner surface")
    result.ShellMethod = method
    result.setEditorMode("ShellMethod", 1)
    recompute(result)
    core.Visibility = False
    return result, method, approximate, tried


def set_thickness(result, thickness_mm: float) -> None:
    """Drive every offset of a closed shell to the new wall (FEATURE.SET)."""
    from .drivers import refuse_driven  # noqa: PLC0415

    opening = getattr(result, "ShellOpening", None)
    driven = [(offset, "Value") for offset in result.ShellOffsets]
    if opening is not None:
        driven += [(opening, "Thickness"), (result.Base, "ShellThickness")]
    for obj, path in driven:  # all are asked before the first is written (F-12-24)
        refuse_driven(obj, path)
    for offset in result.ShellOffsets:
        old = float(getattr(offset.Value, "Value", offset.Value))
        offset.Value = math.copysign(abs(thickness_mm), old)
    if opening is not None:  # an open shell: its closed shell and opening follow
        opening.Thickness = abs(thickness_mm)
        result.Base.ShellThickness = abs(thickness_mm)


def edit_probes(result) -> tuple[int, int]:
    """`wall_probes` of the closed shell behind `result` (closed or open) after
    a thickness edit. Before the boolean tree fused with zero fuzzy (BUG-172),
    the same edit sometimes rebuilt the airliner fuselage's skin with no wall
    at all, valid and one solid (BUG-154).
    """
    closed = result.Base if getattr(result, "ShellOpening", None) is not None else result
    inward = float(getattr(closed.ShellOffsets[0].Value, "Value", closed.ShellOffsets[0].Value)) < 0
    base = closed.Base if inward else closed.Tool
    return wall_probes(closed.Shape, base.Shape, closed.ShellThickness.Value, inward)


def edit_too_near(result):
    """`too_near` of the first offset behind the shell `result` that fails it, else None."""
    gaps = (too_near(o.Source.Shape.Faces, o.Shape.Faces, float(getattr(o.Value, "Value", o.Value)))
            for o in result.ShellOffsets)
    return next((gap for gap in gaps if gap is not None), None)


def _offset(doc, name, source, value, join):
    offset = doc.addObject("Part::Offset", name)
    offset.Source = source
    offset.Value = value
    offset.Join = join
    return offset


def faithful(source, offset, distance_mm: float, samples: int = 240) -> tuple[int, int]:
    """How many sample points of `source`'s faces lie 0.5..3 x the distance from
    `offset`'s surface, of how many: ``(near, total)``.

    OCCT can return a valid offset that silently drops part of a fused body
    (two fused lofts came back as the offset of one of them, the other's
    faces missing). Every face of a true offset surface is one wall away from
    the source, so most samples (all but edge and corner points) fall in range.
    """
    import Part  # noqa: PLC0415

    surface = Part.Compound(offset.Shells)
    faces = source.Faces
    per_face = max(1, samples // max(len(faces), 1))
    deflection = max(float(source.BoundBox.DiagonalLength) / 50.0, distance_mm / 2.0)
    near = total = 0
    for face in faces:
        points = face.tessellate(deflection)[0]
        step = max(1, len(points) // per_face)
        for point in points[::step][:per_face]:
            gap = surface.distToShape(Part.Vertex(point))[0]
            total += 1
            near += int(0.5 * distance_mm <= gap <= 3.0 * distance_mm)
    return near, total


def too_near(walls, faces, thickness_mm: float, opened=()):
    """The gap (mm) at a point of `faces` that is nearer to `walls` than a wall of `thickness_mm`, else None (F-2-15).

    Past the axis of a cylinder or the middle of a box OCCT returns the offset from the other side, valid and with a
    volume. A true one is a whole wall away from every face it was made from, so the result tells, whatever the body
    looks like. Points on `walls` (the body's own skin) and on the `opened` faces (the rim) are no part of the offset;
    beside a round the rim stands off the opened face, but it has an edge on the skin and the offset has none.
    """
    import Part  # noqa: PLC0415

    t = abs(thickness_mm)
    # the box of an OffsetSurface face is that of its basis surface: always measured
    boxes = [(face, None if type(face.Surface).__name__ == "OffsetSurface" else face.BoundBox) for face in walls]

    def gap(rows, vertex, reach):
        point = vertex.Point
        near = [face for face, box in rows if box is None or (
            box.XMin - reach <= point.x <= box.XMax + reach and box.YMin - reach <= point.y <= box.YMax + reach
            and box.ZMin - reach <= point.z <= box.ZMax + reach)]
        return Part.Compound(near).distToShape(vertex)[0] if near else reach

    def is_rim(face):
        return bool(opened) and any(
            gap(boxes, Part.Vertex(e.valueAt((e.FirstParameter + e.LastParameter) / 2.0)), need) <= 1e-3
            for e in face.Edges if not e.Degenerated)

    rim = [(face, None) for face in opened]
    skin = min(1e-2, 0.1 * t)
    for face in faces[::max(1, len(faces) // 300)]:
        surface = type(face.Surface).__name__
        if opened and surface == "SurfaceOfExtrusion":
            continue  # the offset led straight on through the opened face; beside a leaning wall the rim is thinner
        exact = surface in ("Plane", "Cylinder", "Cone", "Sphere", "Toroid")
        # OCCT cuts free-form offsets up to a fifth short beside the edge of two walls (a square-to-circle loft)
        need = t * (0.999 if exact else 0.75) - 1e-3
        for point in _interior_points(face, 3):
            vertex = Part.Vertex(point)
            found = gap(boxes, vertex, need)
            if skin < found < need and not (rim and gap(rim, vertex, need) <= skin):
                if is_rim(face):
                    break
                return found
    return None


def _attempt(obj, recompute) -> str | None:
    from .occt_threads import KERNEL_DEADLINE_S, kernel_deadline, stopped_by_deadline  # noqa: PLC0415

    # BUG-4382: only an offset is bounded. A rebuilt boolean node (the tree's _Inner) is not an offset; under the
    # deadline OCCT's boolean stopped too ("User aborted") and Porsche/airliner shells that take ~70 s failed.
    bounded = kernel_deadline() if obj.TypeId == "Part::Offset" else contextlib.nullcontext()
    try:
        with bounded:  # BUG-4343: a whole-body offset that does not end is a failed rung
            recompute(obj)
    except Exception as exc:  # noqa: BLE001 - every failure is a rung failure
        if stopped_by_deadline(exc):
            return f"{TIMED_OUT} ({KERNEL_DEADLINE_S:g} s)"
        return str(exc).split(" The previous revision")[0]
    if not obj.Shape.Solids:
        return "no solid"
    if obj.TypeId == "Part::Offset":
        distance = abs(float(getattr(obj.Value, "Value", obj.Value)))
        near, total = faithful(obj.Source.Shape, obj.Shape, distance)
        if near < 0.9 * total:
            return (f"the offset is not one wall away from {obj.Source.Name} "
                    f"({total - near} of {total} sample points off)")
        thin = too_near(obj.Source.Shape.Faces, obj.Shape.Faces, distance)
        if thin is not None:
            return f"the wall would be only {thin:.3g} mm thick in places"
    return None


def _fuse_problem(shape, operands, solids, gap_mm: float) -> str | None:
    """Why `shape` is not the fuse of `operands`, or None: invalid, not
    `solids` solids (when given), or an operand dropped (points on its faces
    outside)."""
    if not shape.isValid():
        return "invalid"
    if solids is not None and len(shape.Solids) != solids:
        return f"{len(shape.Solids)} solids, want {solids}"
    for k, operand in enumerate(operands, 1):
        points = [p for face in operand.Faces for p in _interior_points(face, 3)]
        out = sum(not contains(shape, p, max(10 * gap_mm, 1e-3), True) for p in points)
        if out:
            return f"operand {k} dropped ({out} of {len(points)} points on its faces outside)"
    return None


def _face_key(face) -> tuple:
    centre = face.CenterOfMass
    return (float(face.Area), centre.x, centre.y, centre.z)


def canonical(shape):
    """`shape` rebuilt with its solids, shells and faces in a fixed order
    (BUG-172). Part::Offset returns the airliner's nose and tail offsets with
    the same faces in a different order on every recompute (probe: 26 of 26
    recomputes, a pure permutation), and OCCT's fuse depends on the order,
    so the same wall came out at different volumes run to run. The faces
    are reused as they are; only their order changes. A shape that does not
    rebuild to a valid solid of the same volume is returned unchanged."""
    import Part  # noqa: PLC0415
    from .safe_solid import solid_from_shell  # noqa: PLC0415

    solid = shape.ShapeType == "Solid"
    if not solid and not (shape.ShapeType == "Compound" and shape.childShapes()
                          and all(c.ShapeType == "Solid" for c in shape.childShapes())):
        return shape
    try:
        solids = [solid_from_shell(Part.Compound([Part.Shell(sorted(shell.Faces, key=_face_key))
                                                  for shell in sorted(s.Shells, key=_face_key)]))
                  for s in sorted(shape.Solids, key=_face_key)]
        out = solids[0] if solid else Part.Compound(solids)
    except Exception:  # noqa: BLE001 - keep the shape as given
        return shape
    if not out.isValid() or abs(out.Volume - shape.Volume) > 1e-9 * max(abs(shape.Volume), 1.0):
        return shape
    return out


class OperandFuse:
    """BUG-195: the fuse of a boolean-tree's offset operands, checked.

    A zero-gap fuse keeps every operand (BUG-172) but at some walls is invalid
    and drops one (the airliner's three outward offsets at 0.15 and 0.3 mm,
    nose missing); a 1e-3 mm gap fuses those, while 1e-5 drops operands into a
    valid solid. So each gap in `GAPS` is tried and kept only when the result
    is valid, keeps every operand and, for dilated operands (which overlap
    where they meet), has the source's solid count. Eroded operands pull
    apart at the joins, so their fuse may have more solids than the source.

    Part::Offset sometimes returns the same offset with its faces and edges
    in another order, and OCCT's fuse depends on that order: the nose offset
    reordered so drops the barrel at every gap unless the barrel is fused
    first. So at each gap the operands are tried in each rotation. Each
    operand is first put in `canonical` face order (BUG-172), so the fuse,
    and everything cut from it, no longer changes with that order.
    """

    GAPS = (0.0, 1e-3, 1e-2)

    #: execute reads only the properties and these shapes, so an undo that restores them needs no new fuse (BUG-5090)
    STATE_IN_PROPERTIES = True
    #: read through a hidden link, which OutList leaves out
    HIDDEN_INPUTS = ("Source",)

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, parts, dilated: bool):
        from .fuzzy_boolean import FuzzyBooleanFeature  # noqa: PLC0415

        FuzzyBooleanFeature.setup(obj, "Fuse", parts[0], parts[1:], 0.0, False)
        obj.addProperty("App::PropertyLinkHidden", "Source", "Boolean",
                        "The fused body whose offset operands this fuses")
        obj.Source = source
        obj.addProperty("App::PropertyBool", "Dilated", "Boolean",
                        "The operands are outward offsets, so they overlap where they meet")
        obj.Dilated = bool(dilated)
        OperandFuse(obj)

    def execute(self, obj):
        import Part  # noqa: PLC0415
        from .fuzzy_boolean import compute, install  # noqa: PLC0415

        operands = [canonical(o.Shape) for o in [obj.Base, *obj.Tools]]
        want = len(obj.Source.Shape.Solids) if obj.Dilated else None
        tried = []
        for gap in self.GAPS:
            for first in range(len(operands)):
                order = operands[first:] + operands[:first]
                shape = compute(order[0], order[1:], "Fuse", gap, False)
                problem = _fuse_problem(shape, operands, want, gap)
                if problem is None:
                    own = obj.Source.Placement
                    if not shape.Placement.isIdentity():
                        shape = Part.Compound([shape])
                    if not own.isIdentity():  # BUG-3894: the fused body's own Placement moves its operands' fuse
                        shape = shape.copy(False)
                        shape.Placement = own.multiply(shape.Placement)
                    # BUG-5100: the feature stands there and nowhere else, also when that is the origin again;
                    # `follow_sources` compares the two.
                    obj.Placement = placed(obj, own)
                    install(obj, shape)  # the result's frame (BUG-2497)
                    return
                tried.append(f"gap {gap:g} mm from operand {first + 1}: {problem}")
        raise ValueError(f"fusing the offset operands of {obj.Source.Name} failed ({'; '.join(tried)})")

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def _signed(obj, value) -> list:
    """``(operand, its offset)`` for the operands of the boolean `obj` offset by `value`: a cut's tool goes the other way."""
    return [(o, -value if k and obj.TypeId == "Part::Cut" else value) for k, o in enumerate(_operands(obj))]


def _node(doc, obj, parts, value, name):
    """The boolean `obj` made again from its offset operands `parts`, not computed yet."""
    if obj.TypeId in _FUSES:
        # Not Part::MultiFuse: its automatic fuzzy value (~7e-4 mm on the
        # airliner fuselage) sometimes drops an operand where the offset
        # operands' faces coincide, giving a valid core with no wall
        # (BUG-172, BUG-153/154). OperandFuse checks every operand is kept.
        node = doc.addObject("Part::FeaturePython", f"{name}_Inner")
        OperandFuse.setup(node, obj, parts, value > 0)
        if getattr(node, "ViewObject", None) is not None:
            node.ViewObject.Proxy = 0
    elif obj.TypeId in _COMMONS:
        node = doc.addObject("Part::MultiCommon", f"{name}_Inner")
        node.Shapes = parts
    else:
        node = doc.addObject("Part::Cut", f"{name}_Inner")
        node.Base, node.Tool = parts
    return node


def _tree(doc, obj, value, name, made, recompute):
    """An object whose shape approximates `obj` offset by `value` (mm)."""
    if _kind(obj):
        node = _node(doc, obj, [_tree(doc, o, v, name, made, recompute) for o, v in _signed(obj, value)], value, name)
        made.append(node)
    else:
        error = None
        for join in _JOINS:
            node = _offset(doc, f"{name}_Offset", obj, value, join)
            made.append(node)
            error = _attempt(node, recompute)
            if error is None:
                return node
            made.pop()
            doc.removeObject(node.Name)
            if error.startswith(TIMED_OUT):
                break
        raise ShellFailed(f"offsetting {obj.Name} failed ({error})")
    # BUG-3714: a boolean places its result by its own Placement (K07_fused_r90 holds its turn there, its operands
    # do not), so the rebuilt node takes it too; without it the core stayed unturned and the shell was wrong.
    node.Placement = obj.Placement
    error = _attempt(node, recompute)
    if error is not None:
        raise ShellFailed(f"rebuilding {obj.Name} from offset operands failed ({error})")
    return node


def _kind(obj) -> str:
    """The boolean `obj`, or a node of the tree, is: "fuse", "common" or "cut"; "" for anything else."""
    if obj is None:
        return ""
    if obj.TypeId in _FUSES or hasattr(obj, "Dilated"):  # an OperandFuse
        return "fuse"
    return "common" if obj.TypeId in _COMMONS else "cut" if obj.TypeId == "Part::Cut" else ""


def _parts(node) -> list:
    """The offset operands of a node of the tree; none of an offset."""
    if not _kind(node):
        return []
    return [node.Base, *node.Tools] if hasattr(node, "Tools") else _operands(node)


def _whole(source) -> bool:
    """`source` has its operands. One held in an error state or being deleted has not: its shell waits for it."""
    if not _kind(source):
        return source is not None
    operands = _operands(source)
    return len(operands) > 1 and all(_whole(o) for o in operands)


def _stands_for(node, source, value) -> bool:
    """`node` is `source` offset by `value`, made of the operands it has now."""
    if _kind(node) != _kind(source):
        return False
    if not _kind(source):
        return node is not None and node.TypeId == "Part::Offset" and node.Source is source and \
            (_mm(node.Value) < 0) == (value < 0)
    parts, wanted = _parts(node), _signed(source, value)
    return len(parts) == len(wanted) and all(_stands_for(p, o, v) for p, (o, v) in zip(parts, wanted))


def _mm(value) -> float:
    return float(getattr(value, "Value", value))


def _nodes(node) -> list:
    """`node` and every node under it, a cut's kept body before its tool."""
    return [node, *(n for part in _parts(node) for n in _nodes(part))] if node is not None else []


def _renewed(doc, source, node, value, name, failed):
    """`source` offset by `value`, from the operands it has now. `node`, which stood for it or for an operand it had
    before, is changed for it where it can be, so that whoever holds it still does."""
    if not _kind(source):
        node = node or _offset(doc, f"{name}_Offset", source, value, _JOINS[0])
        node.Visibility = False
        node.Source, node.Value = source, value
        if source.Shape.isNull() or "Touched" in source.State:
            source.recompute(True)
        for join in _JOINS:
            node.Join = join
            error = _attempt(node, _alone)
            if error is None:
                return node
            if error.startswith(TIMED_OUT):
                break
        node.Source = None  # so that it fails, and the shell with it, rather than give a wrong wall
        failed.append(f"{source.Label} ({error})")
        return node
    held, wanted = _parts(node), _signed(source, value)
    parts = [next((p for p in held if _stands_for(p, o, v)), None) for o, v in wanted]
    spare = [p for p in held if p is not None and p not in parts]
    for k, (operand, offset) in enumerate(wanted):
        if parts[k] is None:
            old = next((p for p in spare if _kind(p) == _kind(operand)), None)
            if old is not None:
                spare.remove(old)
            parts[k] = _renewed(doc, operand, old, offset, name, failed)
    if node is None:
        node = _node(doc, source, parts, value, name)
        node.Visibility = False
    elif hasattr(node, "Tools"):
        node.Source, node.Base, node.Tools = source, parts[0], parts[1:]
    elif hasattr(node, "Shapes"):
        node.Shapes = parts
    else:
        node.Base, node.Tool = parts
    return node


def _alone(obj) -> None:
    obj.recompute()
    if "Invalid" in obj.State:
        raise RuntimeError(obj.getStatusString())


def _renew(shell, source, core, value) -> None:
    """BUG-5108: make the inner wall of `shell` anew from the operands `source` has now."""
    from .material_names import _warn  # noqa: PLC0415

    doc, before, failed = shell.Document, _nodes(core), []
    new = _renewed(doc, source, core if _kind(core) == _kind(source) else None, value, shell.Name, failed)
    if value < 0:
        shell.Tool = new
    else:
        shell.Base = new
    nodes = _nodes(new)
    shell.ShellOffsets = offsets = [n for n in nodes if n.TypeId == "Part::Offset"]
    for user in shell.InList:  # an open shell and its opening
        if getattr(user, "ShellOpening", None) is not None:
            user.ShellOpening.Source, user.ShellOpening.Core, user.ShellOffsets = source, new, offsets
    for old in before:
        if old not in nodes:
            doc.removeObject(old.Name)
    if failed:
        text = _not_renewed(shell, source, failed)
        _warn(f"[FoamCAD] {text}\n", text)


def _not_renewed(shell, source, failed) -> str:
    return (f"The inner wall of {shell.Label} could not be made from the operands {source.Label} has now: offsetting "
            f"{', '.join(failed)} failed. Undo the change, or delete the shell and shell the body again.")


def follow_sources(objects) -> list:
    """Bring the inner walls of the boolean-tree shells among `objects` up to the bodies they were made from; returns
    the shells that were behind. BUG-5108: a wall made of the operands the body had is made of those it has now.
    BUG-5100: the rebuilt booleans are put where the booleans they stand for are. No link the core follows tells them of
    either, so the inner wall stayed as it was and the shell was wrong without a message."""
    behind = []
    for shell in objects:
        if getattr(shell, "ShellMethod", "") != "boolean-tree" or not shell.ShellOffsets:
            continue
        value = _mm(shell.ShellOffsets[0].Value)
        source, core = (shell.Base, shell.Tool) if value < 0 else (shell.Tool, shell.Base)
        if core is None or not _whole(source):
            continue
        if not _stands_for(core, source, value):
            _renew(shell, source, core, value)
            behind.append(shell)
            core = shell.Tool if value < 0 else shell.Base
        for boolean, node in _rebuilt(source, core):
            if not node.Placement.isSame(boolean.Placement, 1e-9):
                node.Placement = boolean.Placement
                if shell not in behind:
                    behind.append(shell)
    return behind


def _rebuilt(source, node):
    """``(boolean, its node)`` of every boolean of the tree, `node` being that of `source`."""
    if _kind(source) and _kind(node):
        yield source, node
        for pair in zip(_operands(source), _parts(node)):
            yield from _rebuilt(*pair)


def left_behind(doc) -> str:
    """BUG-5100, BUG-5108: bring up the shells of a file just opened that an earlier version saved with the inner wall left
    behind, for the next rebuild; what to tell the user ("" if there is none)."""
    from .handlers import objects_of_types  # noqa: PLC0415

    shells = [next((o for o in shell.InList if getattr(o, "ShellOpening", None) is not None), shell)  # its open shell
              for shell in follow_sources(objects_of_types(doc, ("Part::Cut",)))]
    if not shells:
        return ""
    return (f"{doc.Label}: the inner wall of {', '.join(o.Label for o in shells)} did not follow when the body under it "
            f"was changed in an earlier version, so the shell is wrong. Recompute the document to put it right.")


# ------------------------------------------------------------- open shells


def inner_faces(core, base, index: int, thickness_mm: float) -> list:
    """The faces of `core` (an inward offset of `base`) that are `base` face
    `index`'s (1-based) offset: most interior points of each lie one wall from
    `base`, nearest that face.

    Distances are measured to `base`'s faces, not to `base`: against a bare
    Solid, OCCT's distToShape gives 0 to a Vertex for every point inside it
    (BUG-214, the airliner's Fus_Nose and Fus_Tail lofts), so no face matched.
    """
    import Part  # noqa: PLC0415

    surface = Part.Compound(base.Faces)  # same face order, so info indices are base face indices
    reach = base.Faces[index - 1].BoundBox
    reach.enlarge(2 * thickness_mm)
    out = []
    for candidate in core.Faces:
        if not candidate.BoundBox.intersect(reach):
            continue
        points = _interior_points(candidate)
        hits = 0
        for point in points:
            gap, _, info = surface.distToShape(Part.Vertex(point))
            hits += int(info[0][0] == "Face" and info[0][1] == index - 1
                        and abs(gap - thickness_mm) < 0.05 * thickness_mm)
        if hits * 2 >= len(points):
            out.append(candidate)
    return out


def _interior_points(face, count: int = 7) -> list:
    """Up to `count` points on `face` (none on its rim): triangle centroids
    spread over it, projected onto the surface (a coarse triangle's centroid
    sags off a curved face by more than a thin wall)."""
    points, triangles = face.tessellate(max(face.BoundBox.DiagonalLength / 20.0, 1e-4))
    step = max(1, len(triangles) // count)
    centroids = [(points[a] + points[b] + points[c]) * (1.0 / 3.0) for a, b, c in triangles[::step][:count]]
    return [face.valueAt(*face.Surface.parameter(p)) for p in centroids] or [face.CenterOfMass]


def thick_face(face, distance_mm: float):
    """`face` thickened along its outward normal into a solid: a planar face
    is extruded; a curved one is offset, retried as NURBS (an offset of an
    offset surface fails in OCCT)."""
    if face.Surface.TypeId == "Part::GeomPlane":
        normal = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
        return face.extrude(normal * distance_mm)
    error = None
    for nurbs in (False, True):
        try:
            # BUG-298: OCCT's offset can corrupt its input face; the same face is offset again at the next depth
            source = face.toNurbs().Faces[0] if nurbs else face.copy()
            slab = source.makeOffsetShape(distance_mm, 1e-7, False, False, 0, 0, True)
        except Exception as exc:  # noqa: BLE001 - OCCT reports a failed offset by raising
            error = str(exc)
            continue
        if not slab.isNull() and slab.isValid() and slab.Solids:
            return slab.Solids[0]
        error = "invalid slab"
    raise ValueError(f"thickening a {face.Surface.TypeId} face by {distance_mm:g} mm failed ({error})")


_DEPTHS = (2.0, 1.5, 3.0, 5.0)  # slab depth, in wall thicknesses


class ShellOpening:
    """FeaturePython: the wall behind the opened faces of an open shell (SM-60).

    Outward, the wall's inner face is the opened face; inward, it is that
    face's offset on the core. Each is thickened away from the cavity,
    through the wall and beyond the opened face, by the first depth of
    `_DEPTHS` whose cut of the closed shell (`Closed`) is valid.
    """

    #: execute reads only the properties and the linked shapes (history purge, BUG-5090)
    STATE_IN_PROPERTIES = True

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, base, core, faces, thickness_mm, inward, closed):
        group = "Shell"
        obj.addProperty("App::PropertyLink", "Source", group, "The solid that was shelled")
        obj.addProperty("App::PropertyLink", "Core", group, "Its inward offset (inward shells)")
        obj.addProperty("App::PropertyIntegerList", "OpenFaces", group, "Opened faces of Source (1-based)")
        obj.addProperty("App::PropertyLength", "Thickness", group, "Wall thickness")
        obj.addProperty("App::PropertyBool", "Inward", group, "The wall lies inside Source")
        obj.addProperty("App::PropertyLink", "Closed", group, "The closed shell this opening cuts")
        obj.addProperty("App::PropertyFloat", "Depth", group, "Slab depth used, in wall thicknesses")
        obj.setEditorMode("Depth", 1)
        obj.Source, obj.Core, obj.OpenFaces, obj.Closed = base, core, [int(i) for i in faces], closed
        obj.Thickness, obj.Inward = abs(thickness_mm), bool(inward)
        ShellOpening(obj)

    def execute(self, obj):
        thickness = float(obj.Thickness.Value)
        base = obj.Source.Shape
        inner = []
        opened = [i for found in faces_now(obj, obj.Source, "OpenFaces", obj.OpenFaces) for i in found]
        if opened != list(obj.OpenFaces):
            obj.OpenFaces = opened
        for index in opened:
            faces = (inner_faces(obj.Core.Shape, base, index, thickness) if obj.Inward
                     else [base.Faces[index - 1]])
            if not faces:
                raise ValueError(f"face {index} of {obj.Source.Name} has no offset face on {obj.Core.Name}")
            inner.extend(faces)
        if not inner:
            raise ValueError(f"{obj.Source.Label} no longer has the faces chosen for this shell")
        closed = obj.Closed.Shape
        first = None
        for depth in _DEPTHS:
            slabs = [thick_face(face, depth * thickness) for face in inner]
            shape = slabs[0].fuse(slabs[1:]) if len(slabs) > 1 else slabs[0]
            first = first or (depth, shape)
            cut = closed.cut(shape)
            if cut.isValid() and len(cut.Solids) == len(closed.Solids):
                break
        else:  # none cuts cleanly: keep the plain depth, and the shell's recompute reports it
            depth, shape = first
        obj.Depth = depth
        obj.Shape = shape

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        if "OpenFacesLink" not in obj.PropertiesList and obj.Source is not None and not obj.Source.Shape.isNull():  # saved up to 1.1.6
            faces_now(obj, obj.Source, "OpenFaces", obj.OpenFaces)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def wall_point(face, thickness_mm: float, inward: bool):
    """A point half a wall behind the point of `face` farthest from its rim
    (near the rim, the wall behind belongs to the neighbouring faces too)."""
    import Part  # noqa: PLC0415

    rim = Part.Compound(face.Edges)
    candidates = _interior_points(face, 15)
    centre = face.valueAt(*face.Surface.parameter(face.CenterOfMass))
    if face.isInside(centre, 1e-7, True):
        candidates.append(centre)
    deepest = max(candidates, key=lambda p: rim.distToShape(Part.Vertex(p))[0])
    u, v = face.Surface.parameter(deepest)
    return face.valueAt(u, v) + face.normalAt(u, v) * ((-0.5 if inward else 0.5) * thickness_mm)


def lost_walls(closed, opened, base, faces, thickness_mm: float, inward: bool) -> list:
    """Faces of `base` (1-based), other than the opened `faces`, whose wall the
    closed shell has and the open shell `opened` lost (BUG-233): the
    `wall_point` half a wall behind each, farther than three walls from every
    opened face, is inside `closed` and not inside `opened`. The cut may only
    take the wall behind the opened faces. `closed` is asked only about a
    point `opened` lacks: classifying a point in a large skin costs about a
    tenth of a second. Volume cannot judge this: on the Porsche skin
    `Shape.Volume` and the adaptive volume of the closed and open shells
    differ by 6.5 and 14 times the material actually removed (BUG-133 family)."""
    import Part  # noqa: PLC0415

    t = abs(thickness_mm)
    opening = Part.Compound([base.Faces[int(i) - 1] for i in faces])
    lost = []
    for k, face in enumerate(base.Faces, 1):
        if k in faces:
            continue
        point = wall_point(face, t, inward)
        if opening.distToShape(Part.Vertex(point))[0] < 3 * t or contains(opened, point, 1e-6, True):
            continue
        if contains(closed, point, 1e-6, True):
            lost.append(k)
    return lost


def wall_probes(skin, base, thickness_mm: float, inward: bool) -> tuple[int, int]:
    """How many point probes of the closed shell `skin` of `base` fail, of how
    many: behind each face of `base`, a point half a wall deep must be inside
    the skin and points beyond the wall on both sides outside it. Judges a
    skin whose Shape.Volume is no guide (BUG-133; on the Porsche body neither
    Shape.Volume nor the adaptive volume gets the outward skin's sign right).
    """
    t = abs(thickness_mm)
    sign = -1.0 if inward else 1.0
    bad = total = 0
    for face in base.Faces:
        u, v = face.Surface.parameter(wall_point(face, 0.0, inward))
        point, normal = face.valueAt(u, v), face.normalAt(u, v)
        for depth, want in ((0.5 * t, True), (-0.5 * t, False), (2.0 * t, False)):
            total += 1
            bad += int(contains(skin, point + normal * (sign * depth), 1e-6, True) != want)
    return bad, total
