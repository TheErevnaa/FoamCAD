# SPDX-License-Identifier: LGPL-2.1-or-later
"""Which objects are bodies of the model, and where each stands: the one list every export reads (PLAN-038).

Every body of the model is written once. A body leaves the list only when a feature replaced it, when it is the hidden
original of a linked copy, or when it is no body at all (a datum, a section plane, a record). Hiding is display only.
A component, an assembly or a BIM level only holds bodies: what counts is what it holds, never its own compound Shape,
which leaves hidden members out and keeps every stage of a history that is shown (F-33-1).
"""
from __future__ import annotations

from collections import namedtuple

#: A body to write: *source* the object it was found as (a body, or a link to one), *target* the body itself,
#: *Shape* its shape in the model, *linked* True when it was reached through a link to a container.
Body = namedtuple("Body", "source target Shape linked")

SPACE_LEFT_OUT = "a space is written only when it is picked itself"
ORIGINAL_LEFT_OUT = "the hidden original of a linked copy"
SUPPRESSED_LEFT_OUT = "suppressed in its assembly"

#: Containers of an assembly that hold no bodies (joints, view groups).
NON_GEOMETRIC_GROUPS = ("Assembly::JointGroup", "Assembly::ViewGroup", "Assembly::BomGroup")


def source_key(obj) -> tuple:
    """An object's identity over documents: the parts of an assembly may be named Body in two files (F-31-4)."""
    return getattr(getattr(obj, "Document", None), "Name", ""), obj.Name


def _derived(obj, kind: str) -> bool:
    test = getattr(obj, "isDerivedFrom", None)
    return bool(test) and test(kind)


def _extended(obj, kind: str) -> bool:
    test = getattr(obj, "hasExtension", None)
    return bool(test) and test(kind)


def has_faces(obj) -> bool:
    shape = getattr(obj, "Shape", None)
    # countElement: the list of a large body's faces takes milliseconds to make, and a save asks this many times
    return shape is not None and not shape.isNull() and shape.countElement("Face") > 0


def is_folder(obj) -> bool:
    return _derived(obj, "App::DocumentObjectGroup") or getattr(obj, "TypeId", "") == "App::DocumentObjectGroup"


def is_container(obj) -> bool:
    """A folder, a component, an assembly or a BIM level: it holds bodies and is none itself (a Body is one)."""
    return (is_folder(obj) or getattr(obj, "TypeId", "") == "App::Part"
            or (_extended(obj, "App::GroupExtension") and not _derived(obj, "Part::Feature")))


def moves_members(obj) -> bool:
    """Whether the members of container *obj* move with it (a component; not a folder or a BIM level)."""
    return _extended(obj, "App::GeoFeatureGroupExtension")


def bim_type(obj) -> str:
    return str(getattr(getattr(obj, "Proxy", None), "Type", "") or "")


def outermost(obj):
    """The component, assembly or level that holds *obj* and is itself in none; *obj* when nothing holds it."""
    while True:
        above = getattr(obj, "getParentGeoFeatureGroup", lambda: None)()
        if above is None or not is_container(above):
            above = next((p for p in getattr(obj, "InList", None) or ()
                          if is_container(p) and not is_folder(p) and obj in p.Group), None)
        if above is None:
            return obj
        obj = above


def _shown(obj) -> bool:
    return bool(getattr(obj, "Visibility", True))


def left_out(obj, spaces: bool = False, linked: bool = False):
    """None when *obj* belongs in a written file; else why not, "" when it is no body of the model.

    *spaces*: the format has a place for a BIM space (IFC). *linked*: *obj* was reached through a link to the container
    that holds it, so that container being a hidden original does not count."""
    from ..cad.assembly_scale import PROXY_PROPERTY, is_suppressed  # noqa: PLC0415
    from ..facade.dispatch import _consumes, is_hidden_original  # noqa: PLC0415
    from ..facade.result_names import replaced  # noqa: PLC0415
    from ..scene.model import is_scene_object  # noqa: PLC0415
    from . import handlers as H  # noqa: PLC0415 - handlers imports this module

    if is_suppressed(obj):
        return SUPPRESSED_LEFT_OUT  # F-7-11
    kind = bim_type(obj)
    if (H._is_datum(obj) or H._shared_topology(obj) is not None or kind == "SectionPlane"
            or getattr(obj, "TypeId", "") in (*NON_GEOMETRIC_GROUPS, "App::LinkElement")    # its array is written
            or getattr(obj, PROXY_PROPERTY, "")
            or hasattr(obj, "BoundInput")    # shows an input of a feature that is held in another part
            or replaced(obj) or is_scene_object(obj)):
        return ""
    if any(_consumes(parent, obj) and has_faces(parent) for parent in getattr(obj, "InList", None) or ()):
        return ""
    if kind == "Space" and not spaces:
        return SPACE_LEFT_OUT
    if is_hidden_original(obj, inside=linked):
        return ORIGINAL_LEFT_OUT
    if not _shown(obj) and not is_container(obj) and not _derived(obj, "App::Link") and (
            not has_faces(obj) or H._sketch_region(obj)):
        return ""  # a sketch or its region put away after use
    return None


def _steps(obj, target):
    """What *obj* adds to the frame of the members of the container *target* it is, or links to."""
    import FoamApp  # noqa: PLC0415

    if not _derived(obj, "App::Link"):
        return target.Placement.toMatrix() if moves_members(target) else FoamApp.Matrix()
    scale = FoamApp.Matrix()
    scale.scale(obj.ScaleVector)
    matrix = obj.LinkPlacement.toMatrix().multiply(scale)
    return matrix.multiply(target.Placement.toMatrix()) if getattr(obj, "LinkTransform", False) else matrix


def bodies(objects, spaces: bool = False) -> list:
    """The `Body` rows of *objects*: each one itself, or the bodies its container (or the one it links to) holds;
    *spaces* as in `left_out`."""
    from ..cad.partdesign import container_frame, world_shape  # noqa: PLC0415

    found: list = []

    def walk(obj, above, linked):
        link = _derived(obj, "App::Link")
        target = obj.getLinkedObject(True) if link else obj
        if target is None:
            return
        # a link array is taken as it is shown
        if is_container(target) and not getattr(obj, "ElementCount", 0):
            inner = (above if above is not None else container_frame(obj).toMatrix()).multiply(_steps(obj, target))
            for child in target.Group:
                if left_out(child, spaces, linked or link) is None:
                    walk(child, inner, linked or link)
        elif getattr(obj, "Shape", None) is not None and not getattr(obj.Shape, "isNull", bool)():
            if above is None:
                shape = world_shape(obj)
            else:
                shape = obj.Shape
                if not above.isUnity(1e-9):
                    shape = shape.transformed(above, True, True)  # a scaled link scales, a placement keeps surfaces
            found.append(Body(obj, target, shape, linked))

    for obj in objects:
        walk(obj, None, False)
    return found


def elements(container, spaces: bool = False) -> list:
    """The bodies *container* holds and the links in it, each link as the one element it is; *spaces* as in `left_out`."""
    found: list = []
    for child in container.Group:
        if left_out(child, spaces) is not None:
            continue
        if is_container(child):
            found += elements(child, spaces)
        elif getattr(child, "Shape", None) is not None and not child.Shape.isNull():
            found.append(child)
    return found


def export_shape(obj):
    """The shape an export writes for *obj*, in the model: a body's own, or the bodies of a container together."""
    import Part  # noqa: PLC0415

    shapes = [row.Shape for row in bodies([obj]) if row.Shape.Faces]
    return shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)


class Survey:
    """What a walk through *objects* meets, for the answer and for the choice of writer.

    ``left_out`` [(object, reason)], ``hidden`` the hidden objects that are written, ``own_tree`` True when the writer
    cannot take the objects as they are (`write_xcaf`): it would keep a member that is left out, or misplace one."""

    def __init__(self, objects, spaces: bool = False):
        self.left_out, self.hidden, self.misplaced = [], [], False
        seen: set = set()

        def walk(obj, linked):
            if source_key(obj) in seen:
                return
            seen.add(source_key(obj))
            link = _derived(obj, "App::Link")
            target = obj.getLinkedObject(True) if link else obj
            holds = target is not None and is_container(target)
            if not _shown(obj) and (holds or has_faces(obj)):
                self.hidden.append(obj)
            if not holds:
                return
            if not moves_members(target) and hasattr(target, "Placement") and not _still(target.Placement):
                self.misplaced = True  # a level: its members do not move with it, the writer would move them
            for child in target.Group:
                why = left_out(child, spaces, linked or link)
                if why is None:
                    walk(child, linked or link)
                else:
                    self.left_out.append((child, why))

        for obj in objects:
            walk(obj, False)

    @property
    def own_tree(self) -> bool:
        return self.misplaced or bool(
            self.left_out and (self.hidden or any(_shown(obj) for obj, _why in self.left_out)))


def _still(placement) -> bool:
    import FoamApp  # noqa: PLC0415

    return placement.isSame(FoamApp.Placement(), 1e-9)


def moved(obj) -> bool:
    """Whether *obj* stands somewhere else in the model than its own coordinates say."""
    from .handlers import _global_placement  # noqa: PLC0415

    return not _still(_global_placement(obj))


def model_objects(document, flatten: bool = False, spaces: bool = False) -> list:
    """What an export writes when nothing is picked: each body that is in no container, and each outermost container.

    *flatten*: the bodies themselves, also those in components, assemblies and levels (IFC)."""
    def written(obj) -> bool:
        # the Shape of a link to a component lacks the hidden members
        return has_faces(obj) or (_derived(obj, "App::Link") and any(row.Shape.Faces for row in bodies([obj])))

    listed = [obj for obj in document.Objects
              if not is_container(obj) and written(obj) and left_out(obj, spaces) is None]
    if any(getattr(obj.Shape, "Solids", None) for obj in listed):  # BUG-3797: a sketch's region face is not the model
        from .handlers import _sketch_region  # noqa: PLC0415

        listed = [obj for obj in listed if not _sketch_region(obj)]
    if flatten:
        return listed
    roots: list = []
    names: set = set()
    for obj in listed:
        root = outermost(obj)
        if root.Name not in names:
            names.add(root.Name)
            roots.append(root)
    order = {obj.Name: i for i, obj in enumerate(document.Objects)}
    return sorted(roots, key=lambda obj: order[obj.Name])


def _made_from(obj) -> list:
    """The objects whose rebuild decides the shape of *obj*."""
    if is_container(obj):
        return [row.source for row in bodies([obj])]
    if _derived(obj, "PartDesign::Body"):  # up to the tip: a later feature or an unused sketch has no part in it
        return [part for part in (obj.Tip, obj.BaseFeature) if part is not None]
    found = list(getattr(obj, "OutList", None) or ())
    record = getattr(obj, "FoamCADExtraction", "")  # a fluid is a copy: it knows its walls by name only
    if record:
        import json  # noqa: PLC0415

        from ..agent.codec import decode  # noqa: PLC0415

        walls = decode(json.loads(record)["params"]).get("walls") or ()
        found += [wall for wall in map(obj.Document.getObject, [walls] if isinstance(walls, str) else map(str, walls))
                  if wall is not None]
    return found


def failed_rebuilds(objects) -> list:
    """[(body, failed, reason)]: each of *objects* that is in error or is made from something that is (F-11-27).

    A feature that cannot be rebuilt keeps its last good shape, or shows the body without its change (a Pull), and
    what is made from it is not rebuilt either: such a shape is not the one the model describes. A suppressed feature
    hands its base on and is no error."""
    rows = []
    for body in objects:
        known, todo = set(), [body]
        while todo:
            obj = todo.pop()
            key = source_key(obj)
            if key in known:
                continue
            known.add(key)
            if "Invalid" in getattr(obj, "State", ()) and not getattr(obj, "Suppressed", False):
                rows.append((body, obj, str(obj.getStatusString()).strip().rstrip(".")))
            todo += _made_from(obj)
    return rows


def failed_text(body, failed, reason: str) -> str:
    """What a finding or a warning says about one row of `failed_rebuilds`."""
    if failed is body:
        return f"{body.Label} could not be rebuilt ({reason}), so its shape is not the one the model describes"
    return (f"{failed.Label}, which {body.Label} is made from, could not be rebuilt ({reason}), so the shape of "
            f"{body.Label} is not the one the model describes")


def say_failed(ctx, objects) -> None:
    """Warn about the bodies written although their rebuild failed."""
    for row in failed_rebuilds(objects):
        ctx.warnings.append(f"{failed_text(*row)}. It was written with the shape it has now.")


def say_left_out(ctx, objects, spaces: bool = False) -> None:
    """Name in the answer the bodies that are not in the file and the hidden ones that are (F-9-12), and the ones
    whose last rebuild failed."""
    say_failed(ctx, objects)
    survey = Survey(objects, spaces)
    missing = {source_key(obj): (obj, why) for obj, why in survey.left_out if why}
    if not ctx.command.params.get("objects"):
        for obj in ctx.document.Objects:
            if source_key(obj) not in missing and not is_container(obj) and has_faces(obj):
                why = left_out(obj, spaces)
                if why:
                    missing[source_key(obj)] = (obj, why)
    for why in dict.fromkeys(why for _obj, why in missing.values()):
        labels = ", ".join(obj.Label for obj, reason in missing.values() if reason == why)
        ctx.warnings.append("Not written: %s (%s)." % (labels, why))
    if survey.hidden:
        ctx.warnings.append("Written although hidden: %s." % ", ".join(obj.Label for obj in survey.hidden))


__all__ = ["Body", "Survey", "bim_type", "bodies", "elements", "export_shape", "failed_rebuilds", "failed_text",
           "has_faces", "is_container", "left_out", "model_objects", "moved", "outermost", "say_left_out",
           "source_key"]
