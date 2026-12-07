# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-D (BUG-3008): the copy and paste buttons as duplicate operations.

A clipboard is GUI state an agent cannot share with the user, so the typed route is the copy and the paste as one
operation (plan revision 6):

- ``CAD.OBJECT.COPY``          Copy + Paste (FoamCAD_Copy, FoamCAD_Paste: Std_Copy / Std_Paste): copies of the named
                               objects in the document, with the objects they depend on unless ``dependencies`` is
                               false (the stock Copy asks the same in its dependency dialog; checked by default)
- ``CAD.SKETCH.GEOMETRY.COPY`` Copy / Cut + Paste in a sketch (Sketcher_CopyClipboard, Sketcher_Cut, Sketcher_Paste):
                               the geometry and the constraints among it (and to the sketch axes and origin) added
                               to the same or another sketch at the same sketch coordinates; ``cut`` removes the
                               source geometry, as Cut does

The assembly copy and paste buttons already have typed routes: CAD.ASSEMBLY.DUPLICATE (copy + paste linked) and
CAD.ASSEMBLY.COPY.INDEPENDENT (paste independent).
"""

from __future__ import annotations

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from .handlers import GeometryError, _doc, _object, _record, _recompute
from .sketch_edit import _count, _finish, _indices
from .sketch_operations import _sketch

#: Sketcher GeoIds a copied constraint may keep: undefined, the root point / horizontal axis, the vertical axis.
_FIXED_GEO = (-2000, -1, -2)


def copy_objects(ctx: HandlerContext) -> None:
    """CAD.OBJECT.COPY: Copy then Paste of ``objects`` in their document, one undo step. The copies get the next free
    labels and keep their placements, as Std_Paste gives them."""
    doc = _doc(ctx)
    params = ctx.command.params
    raw = params.get("objects")
    names = [raw] if isinstance(raw, str) else list(raw or ())
    if not names:
        raise input_error(GeometryError("CAD.OBJECT.COPY requires 'objects' (at least one)"))
    sources = []
    for name in names:
        obj = _object(ctx, str(name))
        if obj not in sources:
            sources.append(obj)
    dependencies = params.get("dependencies", True)
    if not isinstance(dependencies, bool):
        raise input_error(GeometryError("dependencies must be true or false"))
    before = {o.Name for o in doc.Objects}
    try:
        doc.copyObject(sources, dependencies)
    except Exception as exc:  # noqa: BLE001 - the document's reason is the message
        raise GeometryError(f"CAD.OBJECT.COPY: the objects could not be copied: {exc}") from None
    made = [o for o in doc.Objects if o.Name not in before]
    if not made:
        raise GeometryError("CAD.OBJECT.COPY: nothing was copied")
    for obj in made:
        _recompute(ctx, obj)
        _record(ctx, obj)
    ctx.artifacts.append(OperationArtifact(kind="object_copy", payload={
        "sources": [o.Name for o in sources], "dependencies": dependencies,
        "copies": [o.Name for o in made], "labels": [o.Label for o in made]}))


def copy_sketch_geometry(ctx: HandlerContext) -> None:
    """CAD.SKETCH.GEOMETRY.COPY: copy (or with ``cut``, move) sketch ``geometry`` and the constraints among it into
    ``target`` (default the same sketch), at the same sketch coordinates, as the Sketcher's Copy/Cut and Paste do."""
    source = _sketch(ctx)
    indices = _indices(ctx, source)
    params = ctx.command.params
    target_name = params.get("target")
    target = source if target_name in (None, "", source.Name) else _object(ctx, str(target_name))
    if getattr(target, "TypeId", "") != "Sketcher::SketchObject":
        raise input_error(GeometryError(f"target {target.Name} is not a sketch"))
    cut = params.get("cut", False)
    if not isinstance(cut, bool):
        raise input_error(GeometryError("cut must be true or false"))
    if cut and target is source:
        raise input_error(GeometryError("cut needs another target sketch: a cut pasted back into the same sketch "
                                        "changes nothing"))
    first = _count(ctx, target)
    remap = {old: first + n for n, old in enumerate(indices)}
    geometry = list(source.Geometry)
    for old in indices:
        target.addGeometry(geometry[old].copy(), bool(source.getConstruction(old)))
    constraints = 0
    for constraint in source.Constraints:
        refs = (constraint.First, constraint.Second, constraint.Third)
        if not any(r in remap for r in refs) or not all(r in remap or r in _FIXED_GEO for r in refs):
            continue
        if constraint.Type == "InternalAlignment":
            continue  # the Sketcher's paste leaves internal geometry out too (PythonConverter OmitInternalGeometry)
        if constraint.First in remap:
            constraint.First = remap[constraint.First]
        if constraint.Second in remap:
            constraint.Second = remap[constraint.Second]
        if constraint.Third in remap:
            constraint.Third = remap[constraint.Third]
        constraint.Name = ""
        try:
            target.addConstraint(constraint)
        except Exception as exc:  # noqa: BLE001 - the Sketcher's reason is the message
            raise GeometryError(f"constraint {constraint.Type} could not be copied into {target.Name}: {exc}") from None
        constraints += 1
    if cut:
        source.delGeometries(indices)
        _recompute(ctx, source)
        ctx.modified.append(EntityRef("object", source.Name))
    _finish(ctx, target, "sketch_geometry_copy", source=source.Name, geometry=indices, cut=cut,
            created=list(range(first, first + len(indices))), constraints=constraints)


CLIPBOARD_HANDLERS = {
    "CAD.OBJECT.COPY": copy_objects,
    "CAD.SKETCH.GEOMETRY.COPY": copy_sketch_geometry,
}
