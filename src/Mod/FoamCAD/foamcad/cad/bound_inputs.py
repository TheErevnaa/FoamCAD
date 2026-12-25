# SPDX-License-Identifier: LGPL-2.1-or-later
"""One rule for a command whose inputs are held in different parts (F-21-1, F-5-5).

A feature reads the shape of a linked object in that object's own part, so an input from another part was used where
that part's local numbers put it: a wrong result without a word. ``binding`` runs around every handler
(``linked_edit.run``). The result belongs to the part of the first input. Each input held in another part is replaced
for the handler by ``partdesign.bind_operand``: a hidden stand-in in the first input's part that shows the input where
the model shows it and follows it. An operation that cannot take a stand-in is refused when the parts stand at
different places. With all inputs in one part nothing is done.

The stand-in is never the user's business: hidden and counted as the input it stands for, its name kept out of
messages, records and answers.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import replace

#: Operation -> the parameters that say where its result goes, the first one given decides.
FIRST = {
    **dict.fromkeys((
        "CAD.BOOLEAN.FUSE", "CAD.BOOLEAN.CUT", "CAD.BOOLEAN.COMMON", "DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.SUBTRACT",
        "DIRECT.COMBINE.INTERSECT", "DIRECT.SPLIT.BODY", "DIRECT.SPLIT.FACE", "DIRECT.IMPRINT", "CAD.MIRROR",
        "CAD.PATTERN.LINEAR", "CAD.PATTERN.CIRCULAR", "CAD.PATTERN.DRIVEN", "CAD.PATTERN.LINK_LINEAR",
        "CAD.PATTERN.LINK_CIRCULAR", "CAD.PATTERN.LINK_PATH", "CAD.PATTERN.LINK_POINT", "DIRECT.REPLACE_FACE.NURBS",
        "DIRECT.PULL.EDGE_ROUND", "CAD.FILLET", "CAD.WRAP",
        "DIRECT.PULL.UP_TO", "DIRECT.PULL.SWEEP", "DIRECT.REPLACE_FACE.ANALYTIC", "CAD.RIB"), ("base",)),
    **dict.fromkeys(("CAD.PAD", "CAD.POCKET", "CAD.REVOLVE", "CAD.HOLE"), ("body", "base", "profile")),
    "DIRECT.PULL.SKETCH_REGION": ("body", "target_body", "base", "profile"),
    **dict.fromkeys(("CAD.SCALE", "CAD.SPLIT_LINE", "CAD.BOUNDARY.BOSS", "CAD.SURFACE.MATCH", "CAD.SURFACE.TRIM"),
                    ("target",)),
    "CAD.LOFT": ("target", "cut", "sections"),
    "CAD.SWEEP": ("cut", "profile", "sections"),
    "CAD.SURFACE.SEW": ("sources",),
    "CAD.SURFACE.TO_NURBS": ("source",),
    "CAD.SURFACE.RULED": ("curves",),
    "CAD.SURFACE.BOUNDARY": ("boundary",),
    "CAD.SURFACE.PLANAR": ("boundary",),
    "CAD.SURFACE.PROFILE": ("profile",),
    "CAD.SURFACE.BLEND": ("first_edge",),
    "CAD.SURFACE.NETWORK": ("profiles", "boundaries"),
    "CAD.SURFACE.SWEEP2": ("profile",),
    "CAD.SURFACE.FILL": ("boundaries", "boundary", "wire"),
    "DIRECT.FILL.LOOP_PATCH": ("boundaries", "boundary", "wire"),
    "CAD.SURFACE.THICKEN": ("source",),
    **dict.fromkeys(("CAD.SURFACE.ORIENT", "CAD.SURFACE.TRANSFORM", "CAD.SURFACE.DEFORM"), ("source",)),
    "CAD.SURFACE.SYMMETRIC": ("half",),
    "CAD.SKETCH.CONVERT": ("sketch",),
    "CAD.CURVE.BLEND": ("start",),
    "CAD.CURVE.CREATE": ("vertices", "fit", "face"),
    "CAD.CURVE.COMPOSITE": ("sources",),
    "CAD.CURVE.INTERSECT": ("a", "target"),
    "CAD.CURVE.PROJECT": ("source",),
    "CAD.CURVE.TRIM": ("source",),
    "CAD.CURVE.OFFSET": ("source",),
}
#: Operations that read several shapes together but have not been shown to work with a stand-in: refused.
REFUSED = frozenset({"CAD.CURVE.STYLE", "CAD.SURFACE.FAIR", "CAD.SURFACE.OFFSET"})
#: Parameters that name the place of the result or a feature to rebuild, or a shape that is only measured where the
#: model shows it.
_NOT_READ = frozenset({"body", "replace", "up_to_body", "up_to_vertex"})


def part_of(obj):
    """The App::Part or assembly that holds `obj` (a Body and its features: the one that holds the Body), or None."""
    holder = obj.getParentGeoFeatureGroup()
    while holder is not None and holder.isDerivedFrom("PartDesign::Body"):
        holder = holder.getParentGeoFeatureGroup()
    return holder


def _inputs(doc, command, first):
    """([(parameter, object)] the command names, in order; the part its result goes to)."""
    from ..facade.footprint import renamed  # noqa: PLC0415

    named = []

    def note(key, name):
        obj = doc.getObject(name)
        if obj is not None:
            named.append((key, obj))
        return name

    renamed(command.command_id, command.params, note, doc.Name)
    order = [obj for key in first for k, obj in named if k == key] or [obj for _key, obj in named]
    return named, (part_of(order[0]) if order else None)


class SketchHere:
    """The stand-in of a sketch: a 2D object with the sketch's own plane, over the binder that brings its curves.

    A binder has no plane; whoever pads or wraps it takes the plane of its curves, whose front side depends on the
    order they were drawn in, and has no sketch axes to revolve about."""

    KIND = "Part::Part2DObjectPython"

    def __init__(self, obj):
        obj.Proxy = self

    @classmethod
    def make(cls, binder, sketch, home):
        obj = binder.Document.addObject(cls.KIND, sketch.Name + "Here")
        cls(obj)
        mark(obj, sketch)
        obj.addProperty("App::PropertyLink", "Curves", "FoamCAD", "The binder that follows the original")
        obj.Curves = binder
        if home is not None:
            home.Group = home.Group + [obj]  # not addObject: see join_container
        if getattr(obj, "ViewObject", None) is not None:
            obj.ViewObject.Proxy = 0
        obj.recompute()
        return obj

    def execute(self, obj):
        from .partdesign import container_frame  # noqa: PLC0415

        shape = self.shape(obj.BoundInput)  # `Curves` is only there to be made anew when either part moves
        place = container_frame(obj).inverse().multiply(obj.BoundInput.getGlobalPlacement())
        shape.Placement = place
        obj.Placement = place
        obj.Shape = shape

    @staticmethod
    def shape(source):
        return source.Shape.copy()

    def dumps(self):
        return None

    def loads(self, state):
        return None


class PlaneHere(SketchHere):
    """The stand-in of a datum or origin plane: a wide square face on it. The face a binder makes of such a plane has
    no edge and no corner; Part::Mirroring takes the place of the plane from a corner and used the part's origin."""

    KIND = "Part::FeaturePython"
    HALF = 1e5  # mm

    @staticmethod
    def shape(_source):
        import FoamApp  # noqa: PLC0415
        import Part  # noqa: PLC0415

        half = PlaneHere.HALF
        return Part.makePlane(2 * half, 2 * half, FoamApp.Vector(-half, -half, 0))


def stand_in_class(obj):
    """The class that makes the stand-in of `obj`, or None: a binder alone does."""
    from ..direct.cutter import PLANE_TYPES  # noqa: PLC0415

    return (SketchHere if obj.isDerivedFrom("Part::Part2DObject") else PlaneHere if obj.TypeId in PLANE_TYPES else None)


def mark(obj, source) -> None:
    """Make `obj` a stand-in for `source`: hidden, and `BoundInput` tells it from the bodies of the model."""
    obj.addProperty("App::PropertyLinkGlobal", "BoundInput", "FoamCAD", "The object of another part shown here")
    obj.BoundInput = source
    obj.setPropertyStatus("BoundInput", "Hidden")
    obj.Label = f"{source.Label} (in place)"
    obj.Visibility = False
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.ShowInTree = False


def all_stand_ins(doc) -> list:
    return [o for kind in ("PartDesign::SubShapeBinder", SketchHere.KIND, PlaneHere.KIND) for o in doc.findObjects(kind)
            if getattr(o, "BoundInput", None) is not None]


@contextmanager
def binding(ctx):
    """Run the handler inside with every input of another part bound into the part of the first one."""
    doc, command = ctx.document, ctx.command
    first = FIRST.get(command.command_id)
    if (first is None and command.command_id not in REFUSED) or not hasattr(doc, "findObjects"):
        yield
        return
    named, home = _inputs(doc, command, first or ())
    foreign = list(dict.fromkeys(obj for key, obj in named if key not in _NOT_READ and part_of(obj) is not home))
    if not foreign:
        yield
        return
    if first is None:
        _refuse_apart(command.command_id, named)
        yield
        return
    from ..facade.footprint import renamed  # noqa: PLC0415
    from .partdesign import bind_operand  # noqa: PLC0415

    before = {o.Name for o in all_stand_ins(doc)}
    bound = {obj.Name: bind_operand(ctx, obj, home) for obj in foreign}
    for obj in foreign:
        bound[obj.Name].Visibility = obj.Visibility  # a handler that uses its input up hides it: read below
    params = renamed(command.command_id, command.params,
                     lambda key, name: name if key in _NOT_READ or name not in bound else bound[name].Name, doc.Name)
    ctx.command = replace(command, params=params)
    names = {b.Name: (b, obj) for obj in foreign for b in [bound[obj.Name]]}
    try:
        yield
    except Exception as exc:
        exc.args = tuple(_said(a, names) for a in exc.args)
        raise
    _settle(ctx, names, before)
    ctx.command = replace(ctx.command, params=renamed(  # not `command`: a component's edit is one of its part by now
        command.command_id, ctx.command.params, lambda key, name: names[name][1].Name if name in names else name, doc.Name))


def _settle(ctx, names, before):
    """After the handler: the inputs take over what it did to their stand-ins."""
    from ..facade.envelope import EntityRef  # noqa: PLC0415

    doc = ctx.document
    ctx.warnings[:] = [_said(w, names) for w in ctx.warnings]
    for artifact in ctx.artifacts:
        if isinstance(getattr(artifact, "payload", None), dict):
            said = _said(artifact.payload, names)
            artifact.payload.clear()
            artifact.payload.update(said)
    for name, (binder, obj) in names.items():
        used_up = obj.Visibility and not binder.Visibility
        binder.Visibility = False
        if used_up:
            obj.Visibility = False
        for refs in (ctx.created, ctx.modified):
            refs[:] = [r for r in refs if r.kind != "object" or r.identifier != name]
        if used_up:
            ctx.modified.append(EntityRef("object", obj.Name))
        if name not in before:
            drop_unused(doc, binder)  # the result may keep no link to it (a split body's pieces)


_LINKS = frozenset({"App::PropertyLink", "App::PropertyLinkList", "App::PropertyLinkSub", "App::PropertyLinkSubList"})
#: Links that say where an object stands (the attacher and a group read them in the right frame), not what it is made of.
_NOT_SHAPES = frozenset({"AttachmentSupport", "Support", "Group", "Origin", "ExternalGeometry", "BaseFeature"})
_NATIVE = frozenset("Part::" + t for t in (
    "MultiFuse", "Fuse", "Cut", "MultiCommon", "Common", "Section", "Mirroring", "Loft", "Sweep", "RuledSurface",
    "Compound"))


def warn_old_results(ctx) -> None:
    """Name each result of an earlier version that this command rebuilt and that is wrong because of the parts it was
    made in: its shape was kept when the file was opened, a rebuild may change it."""
    doc = ctx.document
    if not hasattr(doc, "findObjects"):
        return
    names = dict.fromkeys(r.identifier for r in (*ctx.created, *ctx.modified) if r.kind == "object")
    todo, seen = [o for o in map(doc.getObject, names) if o is not None], set()
    while todo:
        obj = todo.pop()
        if obj in seen:
            continue
        seen.add(obj)
        fault, warning = _old_fault(obj), None
        if fault == "apart":
            warning = (f"{ctx.command.command_id}: an earlier version made {obj.Label} from inputs that are in parts "
                       "with different positions, so its shape may be wrong; delete it and make it again")
        elif fault == "moved":
            warning = (f"{ctx.command.command_id}: an earlier version made {obj.Label} in a part that is moved or "
                       "turned, so it may stand at the wrong place; delete it and make it again")
        if warning and warning not in ctx.warnings:
            ctx.warnings.append(warning)
        todo.extend(o for o in getattr(obj, "InList", ()) if not o.hasExtension("App::GroupExtension"))


def _old_fault(obj) -> str:
    module = type(getattr(obj, "Proxy", None)).__module__
    if module.endswith("direct.pull_result"):
        from .partdesign import container_frame  # noqa: PLC0415

        holder = obj.getParentGeoFeatureGroup()
        if (hasattr(obj, "AuthoringFrame") and not hasattr(obj, "InContainerFrame") and holder is not None
                and not holder.isDerivedFrom("PartDesign::Body") and not container_frame(obj).isIdentity(1e-9)):
            return "moved"
        return ""
    if obj.TypeId not in _NATIVE and not (module.startswith(("foamcad.cad.", "foamcad.direct."))
                                          and not module.endswith("datum_analysis") and hasattr(obj, "Shape")):
        return ""
    if getattr(obj, "BodyFrame", None) is not None or hasattr(obj, "InputsFrom"):
        return ""  # `stand_in_body`, `containers.move_to` hold it in place
    read = []
    for name in obj.PropertiesList:
        if name in _NOT_SHAPES or obj.getTypeIdOfProperty(name) not in _LINKS:
            continue
        value = getattr(obj, name)
        for item in value if isinstance(value, list) else [value]:
            item = item[0] if isinstance(item, tuple) else item
            if hasattr(item, "Shape") and not hasattr(item, "BoundInput"):
                read.append(item)
    home = _part_frame(obj)
    if any(part_of(o) is not part_of(obj) and not _part_frame(o).isSame(home, 1e-9) for o in read):
        return "apart"
    return ""


def reattached(ctx, obj, prop, name, member, attach) -> str:
    """CAD.FEATURE.EDIT: `attach(doc, obj, prop, name, member)` with the stand-ins the re-picked input needs in the
    part or Body of `obj`, and without the one of the input it had. `name` and `member` are the inputs' own names."""
    from .containers import inputs_home  # noqa: PLC0415
    from .history import inputs_of  # noqa: PLC0415
    from .partdesign import bind_operand, into_body  # noqa: PLC0415

    doc, target, holder = ctx.document, ctx.document.getObject(name), inputs_home(obj)
    if target is None or prop in _NOT_SHAPES or prop == "ReferenceAxis" or not hasattr(target, "Shape"):
        return attach(doc, obj, prop, name, member)
    old = [b for b in all_stand_ins(doc) if b.getParentGeoFeatureGroup() is holder]
    linked = {o.Name for o in obj.OutList}
    for binder in old:
        if binder.BoundInput.Name == member and member not in linked:
            member = binder.Name
            break
    if holder is not None and holder.isDerivedFrom("PartDesign::Body"):
        target = into_body(ctx, holder, (target, []))[0]
    elif part_of(target) is not holder:
        target = bind_operand(ctx, target, holder)
    said = _said(attach(doc, obj, prop, target.Name, member),
                 {b.Name: (b, b.BoundInput) for b in {*old, target} if hasattr(b, "BoundInput")})
    for binder in old:
        if binder.Name in linked and not any(binder.Name in inputs_of(o) for o in doc.Objects if o is not holder):
            drop_unused(doc, binder)  # `inputs_of` also reads what a rolled-back feature will link again
    return said


def rebuild_beside_a_failure(doc) -> None:
    """BUG-5126: a stand-in names its original through the assembly, so a recompute skips it and all that reads it
    while any other component of that assembly is in error (its file is missing). What reads nothing that failed is
    built here."""
    from .history import waits_for  # noqa: PLC0415
    from .merge_observer import clear_shape_cache  # noqa: PLC0415

    late = [b for b in all_stand_ins(doc) if waits_for(b) is not None]
    for shown in {b.BoundInput for b in late}:
        clear_shape_cache(shown)  # the assembly was skipped as well: it still shows the component where it stood
    waiting = {o.Name for b in late for o in (b, *b.InListRecursive) if o.Document is doc}
    for obj in [o for o in reversed(doc.TopologicalSortedObjects) if o.Name in waiting]:
        shown = getattr(obj, "BoundInput", None)
        read = obj.OutList if shown is None else [o for o in (shown, getattr(obj, "Curves", None)) if o is not None]
        if waits_for(obj) is None or any("Invalid" in o.State or waits_for(o) is not None for o in read):
            continue
        obj.recompute()
        if "Invalid" not in obj.State:
            obj.purgeTouched()


def drop_unused(doc, binder) -> None:
    if not users(binder):
        for unused in [binder, *stand_ins(binder)]:
            doc.removeObject(unused.Name)


def users(binder) -> list:
    """The features that read `binder`, without the part or Body that holds it."""
    return [o for o in binder.InList if not o.hasExtension("App::GroupExtension")]


def stand_ins(obj) -> list:
    """The stand-ins that `obj` alone uses: they go with it when it is deleted."""
    found = [o for o in obj.OutList if hasattr(o, "BoundInput") and all(u is obj for u in users(o))]
    return found + [below for o in found for below in stand_ins(o)]


def _said(value, names):
    """`value` (text, or dicts and lists of it) with the inputs' own names and labels for those of the stand-ins."""
    if isinstance(value, str):
        for name, (binder, obj) in names.items():
            value = re.sub(r"\b%s\b" % re.escape(name), obj.Name, value.replace(binder.Label, obj.Label))
        return value
    if isinstance(value, dict):
        return {_said(k, names): _said(v, names) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_said(v, names) for v in value)
    return value


def own_names(obj, params) -> dict:
    """`params` as the user gave them, for the creating record of `obj`: a stand-in's name becomes its input's."""
    doc = getattr(obj, "Document", None)
    names = {b.Name: b.BoundInput.Name for b in all_stand_ins(doc)} if hasattr(doc, "findObjects") else {}
    return _swapped(params, names) if names else params


def bound_names(inputs, params) -> dict:
    """The reverse, for the replay of a record: the names in `params` whose stand-in is one of `inputs`."""
    swap = {o.BoundInput.Name: o.Name for o in inputs if getattr(o, "BoundInput", None) is not None}
    return _swapped(params, swap) if swap else params


def _swapped(value, swap):
    """`value` with "Name" and "Name.SubN" renamed by `swap`."""
    if isinstance(value, str):
        name, dot, sub = value.partition(".")
        return swap.get(name, name) + dot + sub
    if isinstance(value, dict):
        return {k: _swapped(v, swap) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_swapped(v, swap) for v in value)
    return value


def _refuse_apart(command_id, named):
    from .handlers import GeometryError  # noqa: PLC0415

    a = named[0][1]
    for _key, b in named[1:]:
        if part_of(a) is not part_of(b) and not _part_frame(a).isSame(_part_frame(b), 1e-9):
            raise GeometryError(f"{command_id}: {a.Label} and {b.Label} are in parts with different positions; move "
                                "them into one part first, then run the command again")


def _part_frame(obj):
    import FoamApp  # noqa: PLC0415

    part = part_of(obj)
    return part.getGlobalPlacement() if part is not None else FoamApp.Placement()
