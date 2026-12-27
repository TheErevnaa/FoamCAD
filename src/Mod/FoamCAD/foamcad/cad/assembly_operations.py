# SPDX-License-Identifier: LGPL-2.1-or-later
"""Facade adapters for the native FoamCAD Assembly workbench.

These operations deliberately construct Assembly workbench objects and call
its own solver.  FoamCAD records the operation and its semantic impacts; it
does not maintain a second assembly or constraint model.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Any

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from . import assembly_diagnostics as diagnostics
from . import assembly_joint_repair as joint_repair
from . import joint_data, linked_edit
from .containers import follow, linked_group, move_to, put_in, take_out


def _helpers():
    # Lazy import keeps ``foamcad`` importable without FoamCAD and avoids the
    # registration cycle in ``cad.handlers``.
    from .handlers import GeometryError, _doc, _object, _record, _recompute, _require

    return GeometryError, _doc, _object, _record, _recompute, _require


def _is_assembly(obj) -> bool:
    return bool(getattr(obj, "isDerivedFrom", lambda *_: False)(
        "Assembly::AssemblyObject"
    ))


def _assembly(ctx: HandlerContext, name: str | None = None):
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly_name = name or ctx.command.params.get("assembly")
    if not assembly_name:
        raise input_error(GeometryError(f"{ctx.command.command_id} requires assembly=..."))
    assembly = _object(ctx, str(assembly_name))
    if not _is_assembly(assembly):
        raise GeometryError(f"{assembly.Name} is not an Assembly::AssemblyObject")
    repair_joint_views(getattr(_existing_joint_group(assembly), "Group", ()))
    return assembly


def _open_documents():
    try:
        import FoamApp
        return tuple(FoamApp.listDocuments().values())
    except ImportError:
        return ()


def _source(ctx: HandlerContext, raw, document_name=None):
    """Resolve internal object identity, never an editable display label."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    if isinstance(raw, dict):
        document_name = raw.get("document", raw.get("source_document", document_name))
        raw = raw.get("object", raw.get("source"))
    if not isinstance(raw, str) or not raw:
        raise GeometryError(f"{ctx.command.command_id}: source needs an internal object name")
    bound = _doc(ctx)
    documents = _open_documents()
    if document_name:
        matches = [doc for doc in (documents or (bound,)) if doc.Name == document_name]
        if len(matches) != 1:
            raise GeometryError(f"{ctx.command.command_id}: source document {document_name!r} is not open")
        doc = matches[0]
    else:
        matches = [doc for doc in documents if doc.getObject(raw) is not None]
        if len(matches) > 1 and bound in matches and str(getattr(bound, "Name", "")).startswith("FoamCADPreview"):
            # BUG-1883: inside the facade's disposable preview clone the object is also in the real document it was
            # copied from; the clone's own copy is the one the preview must use
            matches = [bound]
        if len(matches) > 1:
            raise GeometryError(
                f"{ctx.command.command_id}: object {raw!r} exists in several open documents; "
                "pass source_document or {document, object}"
            )
        doc = bound
    source = doc.getObject(raw)
    if source is None:
        raise GeometryError(
            f"{ctx.command.command_id}: no source object {raw!r} in document {doc.Name!r}"
        )
    return source


def _component(ctx: HandlerContext, assembly, name):
    GeometryError = _helpers()[0]
    component = _helpers()[2](ctx, str(name))
    if component not in getattr(assembly, "Group", ()):
        raise GeometryError(
            f"{ctx.command.command_id}: {component.Name} is not a direct occurrence in {assembly.Name}"
        )
    return component


def _occurrences(ctx: HandlerContext, assembly):
    GeometryError = _helpers()[0]
    params = ctx.command.params
    names = params.get("targets", [params["target"]] if "target" in params else None)
    if not isinstance(names, (list, tuple)) or not names:
        raise GeometryError(f"{ctx.command.command_id} requires target= or nonempty targets=")
    result = []
    for name in names:
        if isinstance(name, dict):
            obj = _source(ctx, name)
            if _parent_assembly(ctx, obj) is None:
                raise GeometryError(f"{ctx.command.command_id}: {obj.Name} is not an assembly occurrence")
        else:
            obj = _component(ctx, assembly, name)
        result.append(obj)
    if len({(obj.Document.Name, obj.Name) for obj in result}) != len(result):
        raise GeometryError(f"{ctx.command.command_id}: duplicate occurrence in targets")
    if any(getattr(obj, "TypeId", "") not in ("App::Link", "Assembly::AssemblyLink") for obj in result):
        raise GeometryError(f"{ctx.command.command_id}: targets must be assembly link occurrences")
    return result


def _linked_definition(obj):
    from .assembly_scale import definition  # noqa: PLC0415 - imports this module

    return definition(obj)  # the part, also of a lightweight component (F-6-4)


def _own_joints(ctx, components) -> list:
    """The groundings, joints and mates of ``components`` in the assembly each stands in. They mean nothing without
    the part, so every deletion of a part takes them along (BUG-5008; Delete in the window did, BUG-4729)."""
    found = []
    for component in components:
        assembly = _parent_assembly(ctx, component)
        if assembly is not None:
            found.extend(joint for owner, joint in joint_repair.joints_referencing(assembly.Document, component)
                         if owner is assembly and joint not in found and joint not in components)
    return found


def _joints_gone(ctx, joints) -> None:
    if joints:
        ctx.warnings.append(f"{ctx.command.command_id}: also deleted the groundings and joints of what was deleted: "
                            + ", ".join(joint.Label for joint in joints))
    for part in [joint.ObjectToGround for joint in joints if getattr(joint, "ObjectToGround", None) is not None]:
        _warn_none_grounded(ctx, _parent_assembly(ctx, part), joints)


def _warn_none_grounded(ctx, assembly, gone=()) -> None:
    text = f"{ctx.command.command_id}: no component is grounded now; ground one before solving"
    if text not in ctx.warnings and not [j for j in getattr(_existing_joint_group(assembly), "Group", ())
                                         if getattr(j, "ObjectToGround", None) is not None and j not in gone]:
        ctx.warnings.append(text)


def _parent_assembly(ctx, obj):
    GeometryError = _helpers()[0]
    parents = [parent for parent in getattr(obj, "InList", ())
               if _is_assembly(parent) and obj in getattr(parent, "Group", ())]
    if len(parents) > 1:
        raise GeometryError(f"{ctx.command.command_id}: {obj.Name} has ambiguous assembly ownership")
    return parents[0] if parents else None


def _world_placement(ctx, obj):
    placement = obj.Placement
    parent = _parent_assembly(ctx, obj)
    seen = {obj.Name}
    while parent is not None:
        if parent.Name in seen:
            raise _helpers()[0](f"{ctx.command.command_id}: cyclic assembly ancestry")
        seen.add(parent.Name)
        placement = parent.Placement * placement
        parent = _parent_assembly(ctx, parent)
    return placement


def _shown_through(ctx, assembly):
    """M7 D-B052-8: the object whose world placement places *assembly*'s members on screen. A sub-assembly that
    is used through one link (UnitLink -> Unit) and sits in no assembly itself is seen where that link is."""
    if _parent_assembly(ctx, assembly) is not None:
        return assembly
    links = [obj for obj in getattr(assembly, "InList", ())
             if getattr(obj, "LinkedObject", None) is assembly and _parent_assembly(ctx, obj) is not None]
    return links[0] if len(links) == 1 else assembly


def _joint_group(assembly):
    for child in getattr(assembly, "Group", ()):
        if getattr(child, "TypeId", "") == "Assembly::JointGroup":
            return child
    return assembly.newObject("Assembly::JointGroup", "Joints")


def _existing_joint_group(assembly):
    return next(
        (child for child in getattr(assembly, "Group", ())
         if getattr(child, "TypeId", "") == "Assembly::JointGroup"),
        None,
    )


def _native_joint_modules():
    """Load the Assembly workbench's Python proxy layer on demand."""
    try:
        import JointObject  # type: ignore[import-not-found]
        import UtilsAssembly  # type: ignore[import-not-found]
    except ImportError as exc:
        raise _helpers()[0](
            "native Assembly JointObject integration is unavailable; "
            "FoamCAD does not provide a replacement relation model"
        ) from exc
    return JointObject, UtilsAssembly


_NATIVE_VIEWS = {"Joint": "ViewProviderJoint", "GroundedJoint": "ViewProviderGroundedJoint"}


def _attach_native_view(joint, provider_name: str) -> None:
    """Give a new joint the native view provider the Assembly commands give it.

    Without it the joint's view proxy is empty (or ``1`` after a GUI restore)
    and native Joint.execute/solve crash calling ``redrawJointPlacements``.
    Headless there is no view object and nothing to do.
    """
    try:
        import FoamApp
    except ImportError:
        return
    if not getattr(FoamApp, "GuiUp", False) or getattr(joint, "ViewObject", None) is None:
        return
    import JointObject  # type: ignore[import-not-found]
    getattr(JointObject, provider_name)(joint.ViewObject)


def _select_wireframe(vobj) -> None:
    """Select the joint's "Wireframe" display mode (BUG-1670).

    A view object restored from a headless-authored file has an empty DisplayMode enumeration (the Python proxy
    that lists the modes was missing when it loaded), so assigning the name raises ValueError. Give the
    enumeration its single mode first, as the proxy's getDisplayModes would have.
    """
    try:
        vobj.DisplayMode = "Wireframe"
        return
    except ValueError:
        pass
    vobj.DisplayMode = ["Wireframe"]
    vobj.DisplayMode = "Wireframe"


def _joint_view_ready(provider, kind):
    # Stock attach() builds these Coin nodes; loads() restores no Python state.
    fields = (("app_obj", "switch_JCS1", "switch_JCS2", "switch_JCS_preview", "display_mode")
              if kind == "Joint" else
              ("app_obj", "gui_doc", "transform", "pick", "lockpadSeparator",
               "billboard", "scale", "transformSeparator"))
    return all(getattr(provider, field, None) is not None for field in fields)


def repair_joint_views(objects) -> list[str]:
    """Initialize missing native joint GUI state after document restoration."""
    try:
        import FoamApp
        if not getattr(FoamApp, "GuiUp", False):
            return []
        import JointObject  # type: ignore[import-not-found]
    except ImportError:
        return []
    repaired = []
    for obj in objects:
        # Even looking up ViewObject can enter native GUI code during restore.
        if getattr(getattr(obj, "Document", None), "Restoring", False):
            continue
        kind = type(getattr(obj, "Proxy", None)).__name__
        if kind not in _NATIVE_VIEWS:
            continue
        vobj = getattr(obj, "ViewObject", None)
        if vobj is None:
            continue
        cls = getattr(JointObject, _NATIVE_VIEWS[kind])
        provider = getattr(vobj, "Proxy", None)
        if isinstance(provider, cls) and _joint_view_ready(provider, kind):
            continue
        # Grounded attach() returns early without a target. Do not claim success.
        if kind == "GroundedJoint" and getattr(obj, "ObjectToGround", None) is None:
            continue
        if not isinstance(provider, cls):
            # G-M4PD: a view restored with a Proxy (``1`` from a file without GuiDocument.xml) counts as attached,
            # so assigning a new one does not attach it, only updates it: updateData then hit an unattached
            # provider ("no attribute 'switch_JCS1'"). Attach first in that case.
            attached = provider is not None
            provider = cls.__new__(cls)  # __init__ re-adds the view extension
            if attached:
                provider.attach(vobj)
            vobj.Proxy = provider
        # Some view bindings attach when Proxy is assigned; never attach twice.
        if not _joint_view_ready(provider, kind):
            provider.attach(vobj)
        if not _joint_view_ready(provider, kind):
            raise RuntimeError(f"native joint view attach incomplete: {obj.Name}")
        _select_wireframe(vobj)
        if hasattr(provider, "redrawJointPlacements"):
            provider.redrawJointPlacements(obj)
        repaired.append(obj.Name)
    return repaired


def _joint_reference(ctx: HandlerContext, raw, assembly):
    """Convert a stable object/subelement reference to native XLinkSub form."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    if isinstance(raw, str):
        bits = raw.split(".", 1)
        object_name, subelement = bits[0], bits[1] if len(bits) == 2 else ""
        vertex = None
    elif isinstance(raw, dict):
        object_name = raw.get("object", raw.get("component", raw.get("name")))
        subelement = raw.get("subelement", raw.get("element", ""))
        vertex = raw.get("vertex")
    elif isinstance(raw, (list, tuple)) and len(raw) in (2, 3):
        object_name, subelement = raw[0], raw[1]
        vertex = raw[2] if len(raw) == 3 else None
    else:
        raise GeometryError(
            f"{ctx.command.command_id}: reference must be object.subelement "
            "or {object, subelement, vertex}"
        )
    if not object_name:
        raise GeometryError(f"{ctx.command.command_id}: reference has no object")
    obj = _object(ctx, str(object_name))
    try:
        return native_joint_reference(assembly, obj, str(subelement or ""), vertex)
    except ValueError as exc:
        raise GeometryError(f"{ctx.command.command_id}: {exc}") from exc


_ELEMENT = re.compile(r"(Face|Edge|Vertex)\d+")


def native_joint_reference(assembly, obj, subelement="", vertex=None):
    """Root a connector at the component of ``assembly`` that carries it.

    The native solver moves ``ref[0]`` as one rigid body and reads the
    connector through the sub-path ``ref[1]`` (as the stock joint tool's
    ``getComponentReference`` does).  ``obj``/``subelement`` may name the
    component itself, a part link anywhere inside a nested sub-assembly
    ("L1_Blade.Face3"), or a full selection path from an ancestor
    ("Root.Mod1.M1_Rotating.L1_Blade.Face3").  A part inside a sub-assembly
    therefore moves the whole sub-assembly (BUG-060).  Raises ValueError.
    """
    doc = obj.Document
    names = [n for n in subelement.split(".")] if subelement else []
    mapped = next((i for i, n in enumerate(names) if n.startswith(";")), None)
    if mapped is not None:  # BUG-3687: a view pick names its element twice (".;#1f2:1;....Face14"): keep "Face14"
        names = names[:mapped] + names[-1:]
    element = ""
    if names and (_ELEMENT.fullmatch(names[-1]) or doc.getObject(names[-1]) is None):
        element = names.pop()
    path = [obj]
    for name in names:
        if not name:
            continue
        # BUG-3687: past a component the path names objects of its part's file ("Housing.PolarPattern001.")
        holder = path[-1]
        linked = getattr(holder, "LinkedObject", None)
        holder_doc = getattr(linked, "Document", None) or getattr(holder, "Document", None) or doc
        inner = holder_doc.getObject(name) or doc.getObject(name)
        if inner is None:
            raise ValueError(f"{name!r} in reference {obj.Name}.{subelement} does not resolve")
        path.append(inner)
    if assembly not in path:
        # Walk up from the named object to the joint's assembly (folders are
        # not placement containers, so they are skipped like the native tool).
        seen, parent = set(), path[0]
        while parent is not assembly:
            parent = parent.getParentGeoFeatureGroup() if hasattr(
                parent, "getParentGeoFeatureGroup") else None
            if parent is None or parent.Name in seen:
                raise ValueError(
                    f"{path[-1].Name} is not inside assembly {assembly.Name}; a joint "
                    "connects components of the assembly that owns it")
            seen.add(parent.Name)
            path.insert(0, parent)
    inside = path[path.index(assembly) + 1:]
    inside = [o for o in inside if not o.isDerivedFrom("App::DocumentObjectGroup")
              and not (o.isDerivedFrom("Assembly::AssemblyLink")
                       and not getattr(o, "Rigid", True))]
    if not inside:
        raise ValueError(
            f"{assembly.Name} is the joint's own assembly; reference a component inside it")
    component, target = inside[0], inside[-1]
    if not _is_assembly(target) and not hasattr(target, "Shape"):
        raise ValueError(f"{target.Name} is not a component with a Shape")
    if element and _is_assembly(target):
        raise ValueError(
            f"{element} on {target.Name}: a sub-assembly has no faces of its own; "
            "reference the part link inside it that carries the face")
    prefix = "".join(o.Name + "." for o in inside[1:])
    if not element:
        return [component, [prefix, prefix]]
    from .assembly_scale import is_lightweight, lightweight_text  # noqa: PLC0415 - imports this module

    if is_lightweight(target):  # F-6-2: Face1 of the box is another face of the part, or none
        raise ValueError(lightweight_text([target], "mate"))
    second = str(vertex or element)
    path, element = _group_element(component, prefix, element)
    if vertex:
        _same, second = _group_element(component, prefix, second)
    else:
        second = element
    return [component, [path + element, path + second]]


def _group_element(component, prefix, element):
    """``(prefix, element)`` naming *element* through the body that carries it.

    P24-W7X8-001: a component (App::Part) has a Shape of its own, so "P1Link.Face2" reads naturally (and
    CAD.ASSEMBLY.MATEREF.SET stores FaceN of the part's Shape), but the native sub-path "Face2" of a link to an
    App::Part resolves to nothing: the mate's descriptor met a null shape ("cannot determine type of null
    shape") and the joint got a connector that names no face. When the element does not resolve as given, it
    is looked up among the faces/edges/vertices of the bodies inside the group and named through that body
    ("Box.Face2"). A reference that resolves as given is returned unchanged.
    """
    try:
        import Part  # noqa: PLC0415 - the kernel; foamcad stays importable without it
        if not Part.getShape(component, prefix + element, needSubElement=True).isNull():
            return prefix, element
        wanted = Part.getShape(component, prefix).getElement(element)
    except Exception:  # noqa: BLE001 - not resolvable here: keep the reference as given
        return prefix, element
    kind = _ELEMENT.fullmatch(element).group(1)
    holder = component.getSubObject(prefix, retType=1) if prefix else component
    holder = holder.getLinkedObject(True) if holder is not None else None

    def signature(shape):
        if kind == "Vertex":
            return (shape.Point.x, shape.Point.y, shape.Point.z)
        c = shape.CenterOfMass
        return (c.x, c.y, c.z, shape.Area if kind == "Face" else shape.Length)

    goal = signature(wanted)

    def walk(group, path):
        for child in getattr(group, "Group", None) or ():
            inner = path + child.Name + "."
            if getattr(child, "Group", None) is not None and not hasattr(child, "Shape") or \
                    child.isDerivedFrom("App::Part"):
                yield from walk(child, inner)
            elif hasattr(child, "Shape"):
                yield child, inner

    # visible bodies first: a consumed operand can share a face with the result that consumed it
    for _child, inner in sorted(walk(holder, ""), key=lambda pair: not getattr(pair[0], "Visibility", True)):
        try:
            items = getattr(Part.getShape(component, prefix + inner), kind + "es" if kind == "Vertex" else kind + "s")
        except Exception:  # noqa: BLE001 - a child without a shape
            continue
        for index, item in enumerate(items, 1):
            if all(abs(a - b) <= 1e-6 * max(1.0, abs(b)) for a, b in zip(signature(item), goal)):
                return prefix + inner, f"{kind}{index}"
    return prefix, element


def _ground_sub_assembly_base(ctx: HandlerContext, assembly, joint_type, ref1, ref2):
    """Fix a nested sub-assembly's base component before its first joint.

    A nested sub-assembly is its own native solve scope: its parent moves it
    as one rigid body, and inside it the solver keeps only joints connected to
    a grounded component.  Without one the joint is dropped and the pre-solve
    moves Reference1 instead of Reference2 (BUG-060).  Like a SolidWorks
    sub-assembly, the base (Reference1) component is fixed in the
    sub-assembly's own frame; the parent still places the whole group.
    Returns the new GroundedJoint, or None when nothing was needed.
    """
    if _parent_assembly(ctx, assembly) is None or joint_type in _NON_CONNECTING_TYPES:
        return None
    joints = getattr(_existing_joint_group(assembly), "Group", ())
    if any(getattr(j, "ObjectToGround", None) is not None for j in joints):
        return None
    from JointObject import GroundedJoint  # type: ignore[import-not-found]
    ground = _joint_group(assembly).newObject("App::FeaturePython", "GroundedJoint")
    GroundedJoint(ground, ref1[0])
    _attach_native_view(ground, "ViewProviderGroundedJoint")
    _helpers()[3](ctx, ground)
    return ground


# Native joints that couple motion without connecting the parts (no grounding path).
_NON_CONNECTING_TYPES = ("RackPinion", "Screw", "Gears", "Belt")


def _same_component(ref1, ref2) -> None:
    """Both connectors on one rigid component make a self-joint the solver drops."""
    if ref1[0] is ref2[0]:
        raise _helpers()[0](
            f"both connectors are on {ref1[0].Name}, which moves as one rigid body here; "
            + (f"create the joint inside sub-assembly {ref1[0].Name} instead"
               if _is_assembly(ref1[0]) else "pick connectors on two different components"))


def _joint(ctx: HandlerContext, name=None):
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly = _assembly(ctx)
    joint = _object(ctx, str(name if name is not None else _require(ctx, "joint")))
    group = _existing_joint_group(assembly)
    if group is None:
        raise GeometryError(
            f"{ctx.command.command_id}: {assembly.Name} has no native JointGroup"
        )
    if joint not in getattr(group, "Group", ()):
        raise GeometryError(
            f"{ctx.command.command_id}: {joint.Name} is not a joint in {assembly.Name}"
        )
    if not hasattr(joint, "Proxy") or not hasattr(joint.Proxy, "setJointConnectors"):
        raise GeometryError(
            f"{ctx.command.command_id}: {joint.Name} is not an editable native joint"
        )
    return assembly, joint


# Joint card values, per native joint type.  Each value drives exactly the
# native property the Assembly solver reads for that type; a value the type
# does not use is refused rather than written somewhere it has no effect.
# The offset along / rotation about the joint axis go into Offset2, which the
# native joint pre-solves onto the moving part (as its own task panel does).
_AXIAL_TYPES = ("Fixed", "Revolute", "Cylindrical", "Slider")
#: Joint types whose connectors ``keep_position`` can lock where the parts stand.
KEEP_POSITION_TYPES = _AXIAL_TYPES
JOINT_VALUE_FIELDS = {
    # param: (unit, native property, joint types that use it)
    "offset": ("mm", "Offset2.Base.z", _AXIAL_TYPES),
    "rotation": ("deg", "Offset2.yaw", _AXIAL_TYPES),
    "distance": ("mm", "Distance", ("Distance", "RackPinion", "Screw", "Gears", "Belt")),
    "distance2": ("mm", "Distance2", ("Gears", "Belt")),
    "angle": ("deg", "Angle", ("Angle",)),
    "length_min": ("mm", "LengthMin", ("Cylindrical", "Slider")),
    "length_max": ("mm", "LengthMax", ("Cylindrical", "Slider")),
    "angle_min": ("deg", "AngleMin", ("Revolute", "Cylindrical")),
    "angle_max": ("deg", "AngleMax", ("Revolute", "Cylindrical")),
    "flip": ("bool", "flipOnePart", ("Fixed", "Revolute", "Cylindrical", "Slider",
                                     "Distance", "Parallel")),
}


def joint_value_fields(joint_type: str) -> tuple[str, ...]:
    """The value params ``joint_type`` accepts, in card order."""
    return tuple(name for name, (_u, _p, types) in JOINT_VALUE_FIELDS.items()
                 if joint_type in types)


def _between_axes(refs) -> bool:
    """Whether a Distance between these references is one between two axes (``assembly_mates.hold_axes``)."""
    from . import assembly_mates as mates
    try:
        return None not in refs and mates.axis_pair(*(mates.descriptor(None, ref) for ref in refs))
    except Exception:  # noqa: BLE001 - a reference that is gone is reported by the joint's own recompute
        return False


def _facing(assembly, refs, joint=None) -> float | None:
    """The cosine between the outward normals of two planar references (-1: they face each other); None for others. For a
    face of ``joint`` that is gone, the geometry stored with the joint."""
    import FoamApp
    from .assembly_mates import _dot, descriptor
    if not all(refs):
        return None
    found = []
    for number, ref in enumerate(refs):
        try:
            one = descriptor(assembly, ref)
        except Exception:  # noqa: BLE001 - the face is gone
            kept = ((joint_data.stored(joint) or {}).get("refs") if joint else None) or (None, None)
            if not kept[number] or not kept[number].get("dir"):
                return None
            turn = ref[0].getGlobalPlacement().Rotation
            one = dict(kept[number], dir=tuple(turn.multVec(FoamApp.Vector(*kept[number]["dir"]))))
        found.append(one)
    first, second = found
    return _dot(first["dir"], second["dir"]) if first["kind"] == second["kind"] == "plane" else None


def _set_connectors(joint, refs) -> None:
    """The native joint's references, solved. Where the new faces stand square, neither side is the nearer one and the
    native joint takes one by rounding: they start on the side the joint had (PLAN-038 F-6-19). Two axes of a Distance only get them: the solve is ``hold_axes``' (with
    the joint's values), as the native one has no direction to part them in when they lie on each other (BUG-4971)."""
    if joint_data.shown_type(joint) == "Distance":
        if _between_axes(refs):
            from .assembly_mates import connect_axes
            connect_axes(joint, *refs)
            return
        label = joint.Label
        joint.JointType = "Distance"  # it may have been held on one axis until now
        joint.Label = label
    assembly = joint.Proxy.getAssembly(joint)
    was, now = _facing(assembly, _joint_refs(joint), joint), _facing(assembly, refs)
    if was is not None and now is not None and abs(now) < 0.1 and abs(was) > 0.9:
        from . import assembly_mates as mates
        mates._preseat(assembly, *refs, *(mates.descriptor(assembly, ref) for ref in refs), "Coincident", was > 0)
    joint.Proxy.setJointConnectors(joint, refs)


def angle_of_faces(joint, value: float) -> float:
    """The native value of an Angle joint for ``value`` deg between its two faces, and the other way round (F-6-14). A joint
    made as such keeps the angle of its connectors, as it was given."""
    from . import assembly_mates as mates
    if (joint_data.stored(joint) or {}).get("angle") == "connectors":
        return value
    refs = _joint_refs(joint)
    if not all(refs):
        return value
    first, second = (mates.descriptor(None, ref).get("dir") for ref in refs)
    if first is None or second is None:
        return value
    return mates.native_angle(value, mates._connector_axis(joint, 1), first, mates._connector_axis(joint, 2), second)


def _apply_joint_values(ctx: HandlerContext, joint) -> None:
    GeometryError = _helpers()[0]
    from .drivers import refuse_driven
    from .units import to_deg, to_mm
    from ..facade.envelope import Quantity
    params = ctx.command.params
    joint_type = joint_data.shown_type(joint)
    axes = joint_type == "Distance" and _between_axes(_joint_refs(joint))
    offset = distance = None
    for name, (unit, prop, types) in JOINT_VALUE_FIELDS.items():
        if name not in params:
            continue
        if joint_type not in types:
            raise GeometryError(
                f"{ctx.command.command_id}: a {joint_type} joint has no {name!r} value; "
                f"it accepts {', '.join(joint_value_fields(joint_type)) or 'none'}"
            )
        value = params[name]
        if unit == "bool":
            continue
        refuse_driven(joint, prop.replace("yaw", "Rotation"))  # PLAN-038 (F-12-1): its expression would put the old value back
        if name in ("length_min", "length_max", "angle_min", "angle_max"):
            enable = "Enable" + prop
            if value is None:  # None clears the limit
                setattr(joint, enable, False)
                continue
        if not isinstance(value, Quantity):
            raise GeometryError(
                f"{ctx.command.command_id}: {name} must be a {unit} Quantity"
            )
        number = to_mm(value) if unit == "mm" else to_deg(value)
        if prop.startswith("Offset2"):
            import FoamApp
            if offset is None:
                offset = FoamApp.Placement(joint.Offset2)
            if prop.endswith(".z"):
                offset.Base = FoamApp.Vector(offset.Base.x, offset.Base.y, number)
            else:
                _yaw, pitch, roll = offset.Rotation.getYawPitchRoll()
                offset.Rotation = FoamApp.Rotation(number, pitch, roll)
            continue
        if name in ("distance", "distance2") and number < 0 and joint_type in ("Gears", "Belt"):
            raise GeometryError(f"{ctx.command.command_id}: {name} of a {joint_type} joint must be positive")
        if axes:
            distance = number
            continue
        if name == "angle":
            number = angle_of_faces(joint, abs((number + 180.0) % 360.0 - 180.0))
        setattr(joint, prop, number)
        if prop in ("LengthMin", "LengthMax", "AngleMin", "AngleMax"):
            setattr(joint, "Enable" + prop, True)
    if offset is not None:
        # One assignment: the native onChanged pre-solves the part once.
        joint.Offset2 = offset
    if any(params.get(name) is not None for name in ("length_min", "length_max", "angle_min", "angle_max")):
        _into_limits(joint.Proxy.getAssembly(joint), joint)
    if axes:  # BUG-4971, 4972: value, side and parts together
        from .assembly_mates import hold_axes
        hold_axes(ctx, joint.Proxy.getAssembly(joint), joint, float(joint.Distance) if distance is None else distance,
                  params.get("flip"))
    if params.get("flip"):
        if not axes:
            from .assembly_mates import flip_part
            flip_part(ctx, joint, *_joint_refs(joint))
        if joint_data.stored(joint) is not None:
            joint_data.update(joint, flip=not joint_data.flip_of(joint))


#: Joint types the native solver couples through the orbit angle of one connector about the other's axis.
GEAR_TYPES = ("Gears", "Belt")
_COAXIAL_TOL = 1e-6  # mm


def connector_on_axis(origin1, axis1, origin2, axis2, tol: float = _COAXIAL_TOL) -> bool:
    """Whether either connector origin lies on the other connector's Z axis (pure, 3-tuples).

    The gear coupling measures the angle of connector 2 orbiting connector 1's axis, and the reverse. With the
    origin on the axis that angle is undefined and the native solver faults the process (BUG-2754)."""
    def off_axis(origin, base, axis):
        d = [origin[i] - base[i] for i in range(3)]
        n = sum(a * a for a in axis) ** 0.5 or 1.0
        z = [a / n for a in axis]
        along = sum(d[i] * z[i] for i in range(3))
        return sum((d[i] - along * z[i]) ** 2 for i in range(3)) ** 0.5
    return off_axis(origin2, origin1, axis1) <= tol or off_axis(origin1, origin2, axis2) <= tol


def _refuse_coaxial_gears(ctx: HandlerContext, joint, joint_type: str, ref1, ref2, stored=False) -> None:
    """BUG-2754: refuse a Gears / Belt joint whose connectors share an axis, before anything reaches the solver.
    ``stored`` reads the joint's own connector placements (its current references) instead of new picks."""
    if joint_type not in GEAR_TYPES or ref1 is None or ref2 is None:
        return
    _JointObject, UtilsAssembly = _native_joint_modules()
    import FoamApp
    ends = []
    for index, ref in enumerate((ref1, ref2)):
        local = (getattr(joint, f"Placement{index + 1}") if stored
                 else joint.Proxy.findPlacement(joint, ref, index))
        plc = UtilsAssembly.getJcsGlobalPlc(local, ref)
        z = plc.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        ends.append(((plc.Base.x, plc.Base.y, plc.Base.z), (z.x, z.y, z.z)))
    if connector_on_axis(ends[0][0], ends[0][1], ends[1][0], ends[1][1]):
        raise _helpers()[0](
            f"{ctx.command.command_id}: the two {joint_type} connectors share an axis, so the gear coupling has no "
            "orbit angle to drive; pick the two gears' own faces or circular edges on separate axes")


def forget_undo(assembly) -> None:
    """Drop the poses the native assembly keeps to undo its last solve (BUG-3685 / BUG-3689).

    Making a native joint starts by undoing that solve (``JointObject.Joint`` calls ``undoSolve``), which put every
    part back where it was before the previous joint: a flipped relation looked dropped, unconnected parts jumped
    and poses the user had undone came back."""
    clear = getattr(assembly, "clearUndo", None)
    if callable(clear):
        clear()


def violated(assembly) -> list:
    try:
        return list(diagnostics.violated_relations(assembly))
    except Exception:  # noqa: BLE001 - a relation the diagnostics cannot read is not a conflict
        return []


def broken_labels(assembly, before) -> list:
    """Labels of the relations that stopped holding since ``before`` (a ``violated`` list)."""
    return [assembly.Document.getObject(name).Label for name in violated(assembly) if name not in before]


def relation_errors(assembly) -> dict:
    try:
        return diagnostics.relation_errors(assembly)
    except Exception:  # noqa: BLE001 - as in ``violated``
        return {}


class Standing(dict):
    """``relation_errors`` with the couplings and limits of the same moment: what an edit must keep."""

    couplings: dict = {}
    limits: dict = {}


def standing(assembly) -> Standing:
    from . import assembly_couplings
    found = Standing(relation_errors(assembly))
    found.couplings, found.limits = assembly_couplings.states(assembly), assembly_couplings.limits(assembly)
    return found


def _into_limits(assembly, joint) -> None:
    """Take the free part to the nearest pose inside the joint's limits: the native solve leaves it outside."""
    import FoamApp
    missed = diagnostics.limits_missed(assembly, joint)
    if not missed:
        return
    _JointObject, UtilsAssembly = _native_joint_modules()
    ends = [UtilsAssembly.getJcsGlobalPlc(getattr(joint, f"Placement{n}"), getattr(joint, f"Reference{n}")) for n in (1, 2)]
    now = ends[0].inverse().multiply(ends[1])
    turned = now.Rotation.multVec(FoamApp.Vector(1, 0, 0))
    length = missed["length"][1] if "length" in missed else now.Base.z
    angle = missed["angle"][1] if "angle" in missed else math.degrees(math.atan2(turned.y, turned.x))
    offset = FoamApp.Placement(joint.Offset2)
    members = [m for m in getattr(assembly, "Group", ()) if hasattr(m, "Placement")]
    for side in (1.0, -1.0):  # the other sign when the connectors face each other
        shift = FoamApp.Placement(FoamApp.Vector(0, 0, -side * length), FoamApp.Rotation(-side * angle, 0, 0))
        joint.Offset2 = offset.multiply(shift)  # the native joint brings the part to its connector
        poses = [(m, m.Placement) for m in members]
        joint.Offset2 = offset
        for member, pose in poses:
            member.Placement = pose
        if not diagnostics.limits_missed(assembly, joint):
            return


def _tilt(assembly, joint) -> None:
    """Turn the free part a degree about its connector, on an axis no face stands on."""
    from .assembly_mates import _mover
    import FoamApp
    part, side = _mover(assembly, joint.Reference1, joint.Reference2)
    if part is None:
        return
    number = 2 if side > 0 else 1
    connector = _native_joint_modules()[1].getJcsGlobalPlc(getattr(joint, f"Placement{number}"), getattr(joint, f"Reference{number}"))
    centre = assembly.getGlobalPlacement().inverse().multVec(connector.Base)
    part.Placement = FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(3, 2, 1), 1.0), centre).multiply(part.Placement)


def _started_aside(assembly, joints, off) -> bool:
    """Solve ``joints`` from another start: exactly square (Distance, Parallel) or exactly opposite (Angle 180) the
    native solver has no direction to turn a free part in and leaves it. False with the parts back where they were."""
    from .assembly_mates import _solve
    poses = [(m, m.Placement) for m in getattr(assembly, "Group", ()) if hasattr(m, "Placement")]
    for start in (lambda joint: _tilt(assembly, joint), lambda joint: joint.Proxy.flipOnePart(joint),
                  lambda joint: joint.Proxy.preSolve(joint, False)):
        for joint in joints:
            start(joint)
        if not _solve(assembly) and not off():
            return True
        for part, pose in poses:
            part.Placement = pose
        forget_undo(assembly)
    return False


def _not_held(assembly, active, before) -> list:
    """The joints of ``active`` that do not hold, solved again if need be, and any other that is farther off than
    ``before`` (their ``relation_errors``)."""
    from .assembly_mates import _solve
    names = {joint.Name for joint in active}

    def off() -> list:
        return [assembly.Document.getObject(name) for name, error in relation_errors(assembly).items()
                if name in names or error > before.get(name, 0.0) + 1.0e-3]

    unread = [joint for joint in active if str(joint.JointType) in diagnostics.COUPLERS]  # only the solver can tell
    failed, code = off(), None
    if failed or unread:
        forget_undo(assembly)
        code = _solve(assembly)
        failed = off()
        own = [joint for joint in failed if joint in active]
        if own and not code and _started_aside(assembly, own, off):
            failed = []
    return failed or (unread if code else [])


def _against(assembly, active, failed) -> tuple:
    """(the ``failed`` joints that are ``active``, the relations these stand against)."""
    own = [joint for joint in failed if joint in active]
    parts = [{ref[0].Name for ref in _joint_refs(joint) if ref} for joint in own]
    return own, [joint for joint in failed if joint not in active] or [
        joint for joint in getattr(_existing_joint_group(assembly), "Group", ()) if hasattr(joint, "JointType")
        and joint not in active and not joint.Suppressed
        and {ref[0].Name for ref in _joint_refs(joint) if ref} in parts]


def _loose(assembly, joints) -> bool:
    """Nothing fixes any part of ``joints``: the solver leaves them where they are."""
    return not any(assembly.isPartConnected(ref[0]) for joint in joints for ref in _joint_refs(joint) if ref)


def settle(ctx: HandlerContext, assembly, joints, before) -> list:
    """BUG-4993: solve after a state the user asked for (a component or a configuration switched ``joints`` on, a
    sub-assembly became rigid). It stays as asked; what does not hold in it is named in a warning. Returns the
    components that moved."""
    poses = [(m, m.Placement) for m in getattr(assembly, "Group", ()) if hasattr(m, "Placement")]
    active = [joint for joint in joints if hasattr(joint, "JointType") and not joint.Suppressed]
    for joint in active:
        _into_limits(assembly, joint)
    failed = _not_held(assembly, active, before)
    failed += [joint for joint in active if joint not in failed and diagnostics.limits_missed(assembly, joint)]
    if failed:
        own, others = _against(assembly, active, failed)
        named = own or active or others
        text = (f"{ctx.command.command_id}: the change is made, but {', '.join(j.Label for j in named)} "
                "cannot hold")
        if others and others is not named:
            text += f" together with {', '.join(j.Label for j in others)}; suppress or remove one of them"
        elif _loose(assembly, named):
            text += ": nothing fixes the parts. Fix one component first"
        else:
            text += ": the parts are fixed, or held by other relations. Suppress or remove one of those"
        ctx.warnings.append(text)
    from . import assembly_couplings
    assembly_couplings.remember_all(assembly, active)
    return [member for member, pose in poses if not member.Placement.isSame(pose, 1.0e-9)]


def _hold_others(ctx: HandlerContext, assembly, joints, active, before, made) -> None:
    """The couplings and limits of the joints that were not edited still hold after the edit: their parts are taken along. A
    new relation (``made``) may put the parts of a coupling where the user wants them, and is only told of a limit."""
    from . import assembly_couplings as couplings
    GeometryError = _helpers()[0]
    label = ", ".join(joint.Label for joint in active or joints)
    own = {joint.Name for joint in joints}
    was = {name: state for name, state in before.couplings.items() if name not in own}
    if was:
        left = couplings.solve_in_step(assembly, None, was)[1]
        others = [assembly.Document.getObject(name) for name in left]
        if made:
            couplings.remember_all(assembly, [joint for joint in others if couplings.stored(joint) is not None])
        elif others or _not_held(assembly, active, before):
            others = others or [assembly.Document.getObject(name) for name in was]
            raise GeometryError(
                f"{ctx.command.command_id}: {label} cannot hold together with {', '.join(j.Label for j in others)} this "
                f"way; suppress or remove {'that relation' if len(others) == 1 else 'one of them'}, or change what you "
                "asked for")
    past = [row for row in couplings.past_limits(assembly, before.limits) if row["joint"] not in own]
    if past and active:
        fixed = couplings.fixed_names(assembly)
        part = next((ref[0] for joint in active for ref in _joint_refs(joint) if ref and ref[0].Name not in fixed), None)
        if part is not None:
            rest = couplings.keep_limits(assembly, part, before.limits, was)[1]
            if not _not_held(assembly, active, before):
                past = [row for row in rest if row["joint"] not in own]
    for row in past:
        if made:
            ctx.warnings.append(
                f"{ctx.command.command_id}: {label} takes {row['label']} to {couplings.limit_text(row, 'value')}, outside its "
                f"limit of {couplings.limit_text(row)}. Change {label}, or give {row['label']} another limit")
            continue
        raise GeometryError(
            f"{ctx.command.command_id}: {label} would take {row['label']} to {couplings.limit_text(row, 'value')}, outside its "
            f"limit of {couplings.limit_text(row)}. Give another value, or give {row['label']} another limit")


def _hold_edit(ctx: HandlerContext, assembly, joints, before, floating=False, made=False) -> None:
    """BUG-4976: what was asked of ``joints`` holds and no other relation is farther off than ``before`` (their
    ``relation_errors``), or the command is refused.
    ``floating``: parts that nothing fixes, or gears without a radius, only give a warning (a repaired reference is right
    without a pose, and a script may make its joints before it fixes a part or gives the values).
    ``before``: ``standing``. ``made``: the joints are new."""
    from . import assembly_couplings
    GeometryError = _helpers()[0]
    active = [joint for joint in joints if not getattr(joint, "Suppressed", False)]
    failed = _not_held(assembly, active, before)
    for joint in joints:
        joint_data.follow_turn(joint)
    blank = [joint for joint in active if str(joint.JointType) in GEAR_TYPES and not (joint.Distance and joint.Distance2)]
    if failed and all(joint in blank for joint in failed):  # the native solve ends at a gear without a radius
        text = (f"{ctx.command.command_id}: {', '.join(joint.Label for joint in blank)} needs two radii, and the assembly "
                "does not solve without them. Give both")
        if floating:
            ctx.warnings.append(text)
            return
        raise GeometryError(text)
    if failed:
        own, others = _against(assembly, active, failed)
        label = ", ".join(joint.Label for joint in own or active or joints)
        if _loose(assembly, own or failed):
            text = (f"{ctx.command.command_id}: {label} joins parts that nothing fixes, so the solver leaves them where they "
                    "are. Fix one component first")
            if floating:
                ctx.warnings.append(text)
                return
            raise GeometryError(text)
        if others:
            raise GeometryError(
                f"{ctx.command.command_id}: {label} cannot hold together with {', '.join(j.Label for j in others)} this "
                f"way; suppress or remove {'that relation' if len(others) == 1 else 'one of them'}, or change what you "
                "asked for")
        broken = [assembly.Document.getObject(name) for name in before]
        broken = ", ".join(joint.Label for joint in broken if joint is not None and joint not in joints)
        if broken and assembly.solve(False) not in (0, diagnostics.NOT_HELD):  # two fixed parts that do not agree stop the whole solve
            raise GeometryError(f"{ctx.command.command_id}: {label} cannot be held, because {broken} did not hold before and "
                                "the assembly does not solve. Suppress or remove what does not hold first")
        raise GeometryError(f"{ctx.command.command_id}: {label} cannot be held this way: its parts are fixed, or held by "
                            "other relations. Suppress or remove one of those, or change what you asked for")
    for joint in active:  # one that was switched on again, or whose part stands free: taken inside
        if diagnostics.limits_missed(assembly, joint):
            poses = [(m, m.Placement) for m in getattr(assembly, "Group", ()) if hasattr(m, "Placement")]
            _into_limits(assembly, joint)
            if diagnostics.limits_missed(assembly, joint) or _not_held(assembly, active, before):
                for part, pose in poses:
                    part.Placement = pose
    _hold_others(ctx, assembly, joints, active, before, made)
    assembly_couplings.remember_all(assembly, active)
    for joint in active:
        for kind, (value, limit) in diagnostics.limits_missed(assembly, joint).items():
            unit = "mm" if kind == "length" else "deg"
            raise GeometryError(f"{ctx.command.command_id}: {joint.Label} stands at {value:.4g} {unit}, outside its limit "
                                f"of {limit:.4g} {unit}, and its parts cannot move there. Give another limit, or suppress "
                                "the relation that holds them")


def related(target):
    """(assembly, labels of its active joints on ``target``), or (None, [])."""
    assembly = getattr(target, "getParentGeoFeatureGroup", lambda: None)()
    if not _is_assembly(assembly):
        return None, []
    joints = [joint.Label for owner, joint in joint_repair.joints_referencing(target.Document, target)
              if owner is assembly and hasattr(joint, "JointType") and not getattr(joint, "Suppressed", False)]
    return assembly, joints


def hold_relations(ctx: HandlerContext, target, assembly, joints, before, start=None) -> None:
    """BUG-3689: a component moved by hand keeps its relations (the parts joined to it follow) or the move is
    refused. It was left off its axis, or put back, without a word. ``start``: ``standing`` before the move."""
    from . import assembly_couplings as couplings
    GeometryError = _helpers()[0]
    asked = target.Placement.copy()
    solve = getattr(assembly, "solve", None)
    if not callable(solve):
        return
    forget_undo(assembly)
    if int(solve(False)) == -6 or not couplings.fixed_names(assembly):  # 0 as well: a loose sub-assembly solves its own
        return  # nothing is fixed: there is no pose to hold it to
    broken = broken_labels(assembly, before)
    if start is not None and not broken and target.Placement.isSame(asked, 1.0e-3):
        left = couplings.solve_in_step(assembly, target, start.couplings, stays=True)[1] if start.couplings else []
        broken = [assembly.Document.getObject(name).Label for name in left]
        rows = couplings.keep_limits(assembly, target, start.limits, start.couplings, stays=True)[1] if not broken else []
        for row in rows:
            raise GeometryError(
                f"{ctx.command.command_id}: {target.Label} cannot go there: {row['label']} would stand at "
                f"{couplings.limit_text(row, 'value')}, outside its limit of {couplings.limit_text(row)}. Move it less far, or "
                "give the joint another limit")
        broken = broken or broken_labels(assembly, before)
    if broken or not target.Placement.isSame(asked, 1.0e-3):
        raise GeometryError(
            f"{ctx.command.command_id}: {target.Label} cannot go there while {', '.join(broken or joints)} "
            f"hold{'s' if len(broken or joints) == 1 else ''} it. Move it along its free directions, or suppress the "
            "joint first")


def refresh_joint_data(ctx: HandlerContext, assembly) -> None:
    for joint in joint_data.refresh(assembly, ctx.warnings):
        _helpers()[3](ctx, joint, created=False)


def _joint_refs(joint):
    """The joint's current (reference1, reference2), None where unset."""
    refs = (getattr(joint, "Reference1", None), getattr(joint, "Reference2", None))
    return tuple(r if r and r[0] is not None else None for r in refs)


def _connect_in_place(joint, ref1, ref2) -> None:
    """Lock the parts where they stand instead of snapping the connectors together.

    The native `setJointConnectors` pre-solves the moving part so the two
    connectors meet (origin to origin, flipped when they face apart), which
    throws away a pose the parts were already placed in.  Instead, shift
    connector 1 onto connector 2 through Offset1 *before* the references are
    set: the joint is satisfied as it stands, and neither the snap solve nor
    the Offset1 re-solve runs (each a whole-assembly MbD solve, seconds on a
    few hundred parts).  Offset2 stays free for the values along the joint axis.
    """
    _JointObject, UtilsAssembly = _native_joint_modules()
    proxy = joint.Proxy
    g1 = UtilsAssembly.getJcsGlobalPlc(proxy.findPlacement(joint, ref1, 0), ref1)
    g2 = UtilsAssembly.getJcsGlobalPlc(proxy.findPlacement(joint, ref2, 1), ref2)
    joint.Offset1 = joint.Offset1.multiply(g1.inverse()).multiply(g2)  # no references yet: no solve
    joint.Reference1 = ref1
    joint.Placement1 = proxy.findPlacement(joint, ref1, 0)
    joint.Reference2 = ref2
    joint.Placement2 = proxy.findPlacement(joint, ref2, 1)


def create_joint(ctx: HandlerContext) -> None:
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    JointObject, _UtilsAssembly = _native_joint_modules()
    assembly = _assembly(ctx)
    refresh_joint_data(ctx, assembly)
    joint_type = str(_require(ctx, "joint_type"))
    if joint_type not in JointObject.JointTypes:
        raise GeometryError(
            f"CAD.ASSEMBLY.JOINT.CREATE: unsupported native joint type {joint_type!r}; "
            f"choose one of {JointObject.JointTypes}"
        )
    ref1 = _joint_reference(ctx, _require(ctx, "reference1"), assembly)
    ref2 = _joint_reference(ctx, _require(ctx, "reference2"), assembly)
    _same_component(ref1, ref2)
    keep = bool(ctx.command.params.get("keep_position", False))
    if keep and joint_type not in KEEP_POSITION_TYPES:
        raise GeometryError(
            "CAD.ASSEMBLY.JOINT.CREATE: keep_position applies to "
            f"{', '.join(KEEP_POSITION_TYPES)} joints, not {joint_type}"
        )
    before = standing(assembly)
    grounded = _ground_sub_assembly_base(ctx, assembly, joint_type, ref1, ref2)
    forget_undo(assembly)
    group = _joint_group(assembly)
    joint = group.newObject("App::FeaturePython", ctx.command.params.get("name", "Joint"))
    JointObject.Joint(joint, JointObject.JointTypes.index(joint_type))
    # Setting JointType rewrites any joint-type word in the label ("BearingBall" -> "BearingFixed").
    if "name" in ctx.command.params:
        joint.Label = str(ctx.command.params["name"])
    _attach_native_view(joint, "ViewProviderJoint")
    _refuse_coaxial_gears(ctx, joint, joint_type, ref1, ref2)
    if keep:
        _connect_in_place(joint, ref1, ref2)
    else:
        _set_connectors(joint, [ref1, ref2])
    joint_repair.store_identity(joint, 1, joint.Reference1)
    joint_repair.store_identity(joint, 2, joint.Reference2)
    joint_data.remember(joint, joint_type)
    if joint_type == "Angle":
        joint_data.update(joint, angle="connectors")
    _apply_joint_values(ctx, joint)
    _recompute(ctx, joint)
    _hold_edit(ctx, assembly, [joint], before, floating=True, made=True)  # BUG-4991
    _record(ctx, joint)
    _record(ctx, ref1[0], created=False)
    _record(ctx, ref2[0], created=False)
    _emit(ctx, "joint.create", assembly=assembly.Name, joint=joint.Name,
          joint_type=joint.JointType,
          **({"grounded": ref1[0].Name} if grounded is not None else {}))


def _set_suppressed(ctx: HandlerContext, joint, value) -> None:
    """The native Suppressed flag: a suppressed joint stays in the tree but is left out of the solve."""
    if not isinstance(value, bool):
        raise _helpers()[0](f"{ctx.command.command_id}: suppressed must be true or false")
    if not hasattr(joint, "Suppressed"):
        raise _helpers()[0](f"{ctx.command.command_id}: {joint.Name} cannot be suppressed "
                            "(no native Suppressed property)")
    if bool(joint.Suppressed) != value:
        joint.Suppressed = value


def _edit_joints(ctx: HandlerContext) -> None:
    """Multi-edit: the same values and/or suppression applied to every joint of ``joints``."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    params = ctx.command.params
    names = params["joints"]
    if not isinstance(names, (list, tuple)) or not names:
        raise GeometryError("CAD.ASSEMBLY.JOINT.EDIT: joints must be a nonempty list of joint names")
    for key in ("joint", "joint_type", "reference1", "reference2"):
        if key in params:
            raise GeometryError(f"CAD.ASSEMBLY.JOINT.EDIT: {key} cannot be combined with joints; "
                                "multi-edit changes values and suppression only")
    edited = []
    assembly = _assembly(ctx)
    refresh_joint_data(ctx, assembly)
    before = standing(assembly)
    for name in dict.fromkeys(str(n) for n in names):
        assembly, joint = _joint(ctx, name)
        _refuse_coaxial_gears(ctx, joint, str(getattr(joint, "JointType", "")), *_joint_refs(joint), stored=True)
        if "suppressed" in params:
            _set_suppressed(ctx, joint, params["suppressed"])
        _apply_joint_values(ctx, joint)
        _recompute(ctx, joint)
        _record(ctx, joint, created=False)
        edited.append(joint)
    _hold_edit(ctx, assembly, edited, before)
    _emit(ctx, "joint.edit", assembly=assembly.Name, joints=[joint.Name for joint in edited],
          suppressed=params.get("suppressed"))


def edit_joint(ctx: HandlerContext) -> None:
    _GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    JointObject, _UtilsAssembly = _native_joint_modules()
    if ctx.command.params.get("joints") is not None:
        return _edit_joints(ctx)
    assembly, joint = _joint(ctx)
    refresh_joint_data(ctx, assembly)
    before = standing(assembly)
    params = ctx.command.params
    refs, stored = _joint_refs(joint), True
    if "reference1" in params and "reference2" in params:
        refs, stored = (_joint_reference(ctx, params["reference1"], assembly),
                        _joint_reference(ctx, params["reference2"], assembly)), False
    _refuse_coaxial_gears(ctx, joint, str(params.get("joint_type", getattr(joint, "JointType", ""))), *refs,
                          stored=stored)
    if "joint_type" in ctx.command.params:
        joint_type = str(ctx.command.params["joint_type"])
        if joint_type not in JointObject.JointTypes:
            raise _GeometryError(f"CAD.ASSEMBLY.JOINT.EDIT: unsupported native joint type {joint_type!r}")
        label = joint.Label
        if joint_type != joint_data.shown_type(joint):  # the card sends the native type it shows; the mate stays
            joint_data.update(joint, mate=joint_type)
        joint.Proxy.setJointType(joint, joint_type)
        # Stock renames the type word anywhere in the label; only a default label
        # ("Fixed001") should follow the type, not a chosen name that contains one.
        if not any(label.startswith(t) for t in JointObject.JointTypes):
            joint.Label = label
    if "reference1" in ctx.command.params or "reference2" in ctx.command.params:
        if "reference1" not in ctx.command.params or "reference2" not in ctx.command.params:
            raise _GeometryError("CAD.ASSEMBLY.JOINT.EDIT: reference1 and reference2 are required together")
        refs = [_joint_reference(ctx, ctx.command.params["reference1"], assembly),
                _joint_reference(ctx, ctx.command.params["reference2"], assembly)]
        _same_component(refs[0], refs[1])
        _ground_sub_assembly_base(ctx, assembly, str(joint.JointType), *refs)
        mate, flip = joint_data.mate_of(joint), joint_data.flip_of(joint)
        kept = {k: v for k, v in (joint_data.stored(joint) or {}).items() if k in ("angle", "pair")}
        joint.Detach1 = joint.Detach2 = False  # a replaced part's lost connector was left detached
        _set_connectors(joint, refs)  # meets in the nearest direction: a flipped pair stays flipped
        joint_data.remember(joint, mate, flip)
        if kept:
            joint_data.update(joint, **kept)
        joint_repair.store_identity(joint, 1, joint.Reference1)
        joint_repair.store_identity(joint, 2, joint.Reference2)
    if "suppressed" in ctx.command.params:
        _set_suppressed(ctx, joint, ctx.command.params["suppressed"])
    _apply_joint_values(ctx, joint)
    _recompute(ctx, joint)
    _hold_edit(ctx, assembly, [joint], before)
    _record(ctx, joint, created=False)
    _emit(ctx, "joint.edit", assembly=assembly.Name, joint=joint.Name,
          joint_type=getattr(joint, "JointType", ""),
          suppressed=bool(getattr(joint, "Suppressed", False)))


def remove_joint(ctx: HandlerContext) -> None:
    _GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly, joint = _joint(ctx)
    doc = _doc(ctx)
    doc.removeObject(joint.Name)
    _recompute(ctx, assembly)
    ctx.deleted.append(EntityRef("object", joint.Name))
    _emit(ctx, "joint.remove", assembly=assembly.Name, joint=joint.Name)


def repair_joint(ctx: HandlerContext) -> None:
    """Re-resolve recorded connectors or bind explicit replacements atomically."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly, joint = _joint(ctx)
    if getattr(joint, "ObjectToGround", None) is not None:
        raise GeometryError("CAD.ASSEMBLY.JOINT.REPAIR: grounded joints use occurrence reparent repair")
    replacements = []
    impact = []
    for number in (1, 2):
        old = joint_repair.saved_identity(joint, number)
        raw = ctx.command.params.get(f"reference{number}")
        identity = (joint_repair.reference_identity(_joint_reference(ctx, raw, assembly))
                    if raw is not None else old)
        try:
            ref = joint_repair.resolve_identity(_doc(ctx), identity,
                                                automatic=raw is None)
        except ValueError as exc:
            raise GeometryError(
                f"CAD.ASSEMBLY.JOINT.REPAIR: connector {number}: {exc}; "
                f"provide reference{number} with an explicit replacement"
            ) from exc
        if _parent_assembly(ctx, ref[0]) is not assembly:
            raise GeometryError(
                f"CAD.ASSEMBLY.JOINT.REPAIR: connector {number} must belong "
                f"directly to {assembly.Name}"
            )
        replacements.append(ref)
        resolved_identity = joint_repair.reference_identity(ref)
        impact.append({"connector": number, "old": old, "new": resolved_identity,
                       "changed": old != resolved_identity})
    if replacements[0][0] is replacements[1][0]:
        raise GeometryError("CAD.ASSEMBLY.JOINT.REPAIR: both connectors resolve to one occurrence")
    if not any(row["changed"] for row in impact) and all(
            joint_repair.reference_identity(getattr(joint, f"Reference{number}", None)) ==
            joint_repair.reference_identity(replacements[number - 1]) for number in (1, 2)):
        raise GeometryError("CAD.ASSEMBLY.JOINT.REPAIR: both connectors already resolve")
    before = standing(assembly)
    _set_connectors(joint, replacements)
    if joint.Reference1 and joint.Reference1[0] is replacements[1][0]:
        replacements.reverse()  # the solver has turned the connectors round
    for number, ref in enumerate(replacements, 1):
        joint_repair.store_identity(joint, number, ref)
        joint_data.refresh_ref(joint, number)
        if joint_repair.reference_identity(getattr(joint, f"Reference{number}", None)) != \
                joint_repair.reference_identity(ref):
            raise GeometryError(f"CAD.ASSEMBLY.JOINT.REPAIR: native connector {number} did not persist")
    if joint_data.shown_type(joint) == "Distance" and _between_axes(replacements):
        from .assembly_mates import hold_axes
        hold_axes(ctx, assembly, joint, float(joint.Distance))
    _recompute(ctx, joint)
    from .assembly_mates import _solve
    solver = getattr(assembly, "solve", None)
    code = _solve(assembly) if callable(solver) else None
    if code != 0:
        raise GeometryError(f"CAD.ASSEMBLY.JOINT.REPAIR: native solve failed ({code})")
    _hold_edit(ctx, assembly, [joint], before, floating=True)
    _recompute(ctx, assembly)
    _record(ctx, joint, created=False)
    for ref in replacements:
        _record(ctx, ref[0], created=False)
    _emit(ctx, "joint.repair", assembly=assembly.Name, joint=joint.Name,
          impact=impact, solver_code=code)


def query_relations(ctx: HandlerContext) -> None:
    _GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly = _assembly(ctx)
    group = _existing_joint_group(assembly)
    relations = []
    for joint in getattr(group, "Group", ()) if group is not None else ():
        refs = []
        for prop in ("Reference1", "Reference2"):
            ref = getattr(joint, prop, None)
            refs.append({
                "object": getattr(ref[0], "Name", None) if ref and len(ref) == 2 else None,
                "subelements": list(ref[1]) if ref and len(ref) == 2 else [],
            })
        relations.append({
            "name": joint.Name,
            "type": getattr(joint, "JointType", "GroundedJoint"),
            **({"mate": joint_data.mate_of(joint), "flip": joint_data.flip_of(joint)}
               if hasattr(joint, "JointType") else {}),
            "references": refs,
        })
    try:
        report = diagnostics.analyze_assembly(assembly, detail=False)
        summary = {"dof": report.get("total_dof"), "classification": report["classification"],
                   "conflicts": report.get("conflicting_joints"),
                   "message": report["message"]}
    except Exception as exc:  # noqa: BLE001 - the relation list is still valid
        summary = {"dof": None, "classification": "unavailable", "conflicts": None,
                   "message": f"mobility analysis failed: {exc}"}
    _emit(ctx, "joint.query", assembly=assembly.Name, relations=relations,
          dof=summary["dof"], conflicts=summary["conflicts"],
          classification=summary["classification"], message=summary["message"],
          limitations=["native Assembly exposes no DOF/conflict report; the DOF is "
                       "FoamCAD's read-only analysis (CAD.ASSEMBLY.DOF lists its limits)"])


def dof_report(ctx: HandlerContext) -> None:
    """Per-occurrence and whole-mechanism DOF, redundancy and conflict report (read-only)."""
    assembly = _assembly(ctx)
    start = time.perf_counter()
    report = diagnostics.analyze_assembly(assembly)
    report["timings_ms"]["total"] = round((time.perf_counter() - start) * 1000, 3)
    report["limitations"] = [
        "The native Assembly solver exposes no DOF count or conflict list (solve() returns "
        "0 / -6 / -1 and drops conflicting relations silently); this report is FoamCAD's "
        "first-order analysis of the document's joints at the solved pose. It moves nothing.",
        "Modelled relations: Fixed, Revolute, Cylindrical, Slider, Ball, Parallel, "
        "Perpendicular, Angle, Distance (plane, point, edge, cylinder and sphere pairs). Couplers "
        "(RackPinion, Screw, Gears, Belt) and Distance between curved geometry are not "
        "modelled: the DOF is then an upper bound (dof_exact false).",
        "Limit mates are inequalities: they are listed with their state but do not change "
        "the DOF count. A linkage at a singular pose shows extra instantaneous DOF.",
    ]
    _emit(ctx, "dof", **report)


def _emit(ctx: HandlerContext, operation: str, **payload: Any) -> None:
    ctx.artifacts.append(
        OperationArtifact(kind="assembly_operation", payload={"operation": operation, **payload})
    )


def create_assembly(ctx: HandlerContext) -> None:
    """Create a root or nested native Assembly object."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    doc = _doc(ctx)
    parent_name = ctx.command.params.get("parent") or ctx.command.params.get("assembly")
    if parent_name:
        parent = _assembly(ctx, str(parent_name))
        assembly = parent.newObject(
            "Assembly::AssemblyObject", ctx.command.params.get("name", "Assembly")
        )
    else:
        assembly = doc.addObject(
            "Assembly::AssemblyObject", ctx.command.params.get("name", "Assembly")
        )
    if hasattr(assembly, "Type"):
        assembly.Type = "Assembly"
    joint_group = _joint_group(assembly)
    _recompute(ctx, assembly)
    _record(ctx, assembly)
    _record(ctx, joint_group)
    _emit(ctx, "create", assembly=assembly.Name)


def source_to_hide(source, document) -> bool:
    """BUG-4708: whether CAD.ASSEMBLY.INSERT hides *source* once it is linked: a shown part of the assembly's own
    document that no assembly holds (its occurrence takes its place on screen). A source of another file, a
    sub-assembly and a part that is a member of an assembly stay as they are."""
    own = getattr(source, "Document", None)
    if own is None or getattr(own, "Name", None) != getattr(document, "Name", None) or _is_assembly(source):
        return False
    if not getattr(source, "Visibility", False):
        return False
    seen, parent = set(), source
    while parent is not None and id(parent) not in seen:
        seen.add(id(parent))
        parent = parent.getParentGeoFeatureGroup() if hasattr(parent, "getParentGeoFeatureGroup") else None
        if _is_assembly(parent):
            return False
    return True


def insert_component(ctx: HandlerContext) -> None:
    """Insert one or more native links in one facade transaction/recompute."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    from .units import to_mm
    from ..facade.envelope import Quantity
    assembly = _assembly(ctx)
    params = ctx.command.params
    position = params.get("position")
    if position is not None:
        if not isinstance(position, (list, tuple)) or len(position) != 3 or any(
            not isinstance(value, Quantity) for value in position
        ):
            raise GeometryError(
                "CAD.ASSEMBLY.INSERT: position must be three length Quantities "
                "in the destination assembly's local coordinates"
            )
        local_position = tuple(to_mm(value) for value in position)
        import FoamApp
    raw_sources = params.get("sources")
    if raw_sources is None:
        raw_sources = [{"object": _require(ctx, "source"),
                        "document": params.get("source_document"),
                        "name": params.get("name")}]
    if not isinstance(raw_sources, (list, tuple)) or not raw_sources:
        raise GeometryError("CAD.ASSEMBLY.INSERT: sources must be a nonempty list")
    sources = []
    for raw in raw_sources:
        source = _source(ctx, raw)
        source_doc = getattr(source, "Document", _doc(ctx))
        if source_doc is not _doc(ctx):
            if not getattr(source_doc, "FileName", "") or not getattr(_doc(ctx), "FileName", ""):
                raise GeometryError(
                    "CAD.ASSEMBLY.INSERT: native cross-document links require both "
                    "the source and destination documents to be saved first"
                )
        ancestor = assembly
        cyclic = source is assembly
        while not cyclic and _is_assembly(source) and ancestor is not None:
            cyclic = ancestor is source
            ancestor = _parent_assembly(ctx, ancestor)
        if cyclic:
            raise GeometryError("CAD.ASSEMBLY.INSERT: cannot create a cyclic assembly link")
        # An App::Part (an imported STEP's nested group) has no Shape but links as a whole (BUG-444).
        if not hasattr(source, "Shape") and not _is_assembly(source) and not source.isDerivedFrom("App::Part"):
            raise GeometryError(f"CAD.ASSEMBLY.INSERT: {source.Name} is not a linkable part or assembly")
        sources.append((source, raw.get("name") if isinstance(raw, dict) else None))
    # PLAN-021 A5-04: the first part placed in an empty top-level assembly is fixed in the same undo step;
    # OD-10: by default, as the Insert picker opens (fix_first false places it free).
    fix_first = bool(params.get("fix_first", True)) and _parent_assembly(ctx, assembly) is None and not any(
        _is_assembly(member) or member.TypeId in ("App::Link", "Assembly::AssemblyLink")
        for member in getattr(assembly, "Group", ()))
    links = []
    # BUG-2188: newObject adds one member at a time, and every add copies and re-sets the whole Group
    # (O(n) per link, App/GroupExtension.cpp addObjects). Several links are created in the document and
    # added with ONE addObjects call; a single link keeps newObject.
    batch = len(sources) > 1 and hasattr(assembly, "addObjects")
    created = []
    for source, name in sources:
        link_type = "Assembly::AssemblyLink" if _is_assembly(source) else "App::Link"
        if batch:
            created.append(_doc(ctx).addObject(link_type, name or source.Name + "Link"))
        else:
            created.append(assembly.newObject(link_type, name or source.Name + "Link"))
    if batch:
        assembly.addObjects(created)
    for (source, name), link in zip(sources, created):
        link.LinkedObject = source
        if position is not None:
            rotation = (source.Placement.Rotation if hasattr(source, "Placement")
                        else FoamApp.Rotation())
            link.Placement = FoamApp.Placement(FoamApp.Vector(*local_position), rotation)
        if "rigid" in params and hasattr(link, "Rigid"):
            link.Rigid = bool(params["rigid"])
        links.append(link)
    # BUG-2188: the assembly's compound only gathers links to shapes that were valid already; walking it with
    # Shape.isValid() cost 0.35 s of a 0.54 s batch at 600 links and grows with every link. Each new link's own
    # state is still checked below.
    from .handlers import RIGID
    _recompute(ctx, assembly, unchanged=RIGID)
    # the new links' parent is `assembly`: its world placement is resolved once, not per link (each
    # _world_placement walks the parent's whole Group, 1.2 ms at 2000 links)
    assembly_world = None
    # BUG-4708: a source of this document that is in no assembly sat, still shown, exactly over its new occurrence,
    # and the next pick landed on it (a body the assembly does not hold). It is hidden in the same undo step.
    hidden = set()
    if params.get("hide_source", True):
        for source, _name in sources:
            if (source.Name not in hidden and source_to_hide(source, _doc(ctx))):
                _set_recorded_visibility(source, False)
                _record_display(ctx, source)
                hidden.add(source.Name)
    for link in links:
        if "Invalid" in getattr(link, "State", ()):
            raise GeometryError(f"CAD.ASSEMBLY.INSERT: {link.Name} failed to recompute")
        _record(ctx, link)
        if assembly_world is None and hasattr(link, "Placement"):
            assembly_world = _world_placement(ctx, assembly)
        pose = ({"local_position": list(link.Placement.Base),
                 "world_position": list((assembly_world * link.Placement).Base)}
                if hasattr(link, "Placement") else {})
        _emit(ctx, "insert", assembly=assembly.Name,
              source_document=getattr(getattr(link.LinkedObject, "Document", None), "Name", _doc(ctx).Name),
              source=link.LinkedObject.Name, link=link.Name, source_hidden=link.LinkedObject.Name in hidden,
              **pose)
    if fix_first and links and not any(getattr(j, "ObjectToGround", None) is not None
                                       for j in getattr(_existing_joint_group(assembly), "Group", ())):
        from JointObject import GroundedJoint  # type: ignore[import-not-found]
        ground = _joint_group(assembly).newObject("App::FeaturePython", "GroundedJoint")
        GroundedJoint(ground, links[0])
        _attach_native_view(ground, "ViewProviderGroundedJoint")
        _recompute(ctx, ground)
        _record(ctx, ground)
        _emit(ctx, "ground", assembly=assembly.Name, target=links[0].Name, grounded=True, joint=ground.Name,
              automatic=True)
    configuration = str(params.get("configuration") or "").strip()
    if configuration:  # BUG-1042: choose the configuration at insert, in the same undo step
        from . import assembly_mate_refs as refs
        from . import occurrence_config
        sub = refs._sub_command(ctx, "CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", {
            "assembly": assembly.Name, "targets": [link.Name for link in links], "configuration": configuration})
        # by operation id: the sub-command carries its own keys, which CAD.ASSEMBLY.OCCURRENCE.CONFIGURE declares
        occurrence_config.HANDLERS[sub.command.command_id](sub)
        refs._merge(ctx, sub)
    if params.get("mate_references"):  # BUG-1052 / BUG-1042: mate-on-insert from named mate references
        from . import assembly_mate_refs as refs
        rows = refs.apply_to_new(ctx, assembly, links)
        _emit(ctx, "insert_mates", assembly=assembly.Name, mates=rows)
        if not rows:
            ctx.warnings.append("CAD.ASSEMBLY.INSERT: mate_references was asked but no inserted part shares a "
                                "mate reference name with another occurrence")


def duplicate_occurrence(ctx: HandlerContext) -> None:
    """Create new occurrences sharing their existing editable definitions.

    `with_joints` copies each original's joints onto its copy (copy with mates, BUG-1052):
    see `_copy_joints`.
    """
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly = _assembly(ctx)
    from .assembly_scale import part_file_text, refuse_lightweight  # noqa: PLC0415 - imports this module
    from .assembly_tools import copy_components  # noqa: PLC0415 - imports this module

    originals = _occurrences(ctx, assembly)
    if ctx.command.params.get("with_joints"):
        refuse_lightweight(ctx, originals, "copy joints")
    for original in originals:
        source = _linked_definition(original)
        if source is None:
            raise GeometryError(f"CAD.ASSEMBLY.DUPLICATE: {part_file_text(original)}")
        if source.Document is not _doc(ctx) and (
            not getattr(source.Document, "FileName", "") or not getattr(_doc(ctx), "FileName", "")
        ):
            raise GeometryError("CAD.ASSEMBLY.DUPLICATE: cross-document links require both documents to be saved")
    rows = []
    for original in originals:
        placement = (original.Placement if original.Document is _doc(ctx) and _parent_assembly(ctx, original) is assembly
                     else _world_placement(ctx, assembly).inverse() * _world_placement(ctx, original))
        rows.append((original, original.Name + "Copy", placement, None))
    created = copy_components(ctx, assembly, rows)
    joints = _copy_joints(ctx, assembly, originals, created) if ctx.command.params.get("with_joints") else {}
    for original, link in zip(originals, created):
        _record(ctx, link)
        _emit(ctx, "duplicate", assembly=assembly.Name, original=original.Name,
              link=link.Name, shared_source=_linked_definition(link).Name,
              joints=joints.get(link.Name, []))


#: Values a copied joint keeps from its original (BUG-1052).
_JOINT_VALUES = ("Distance", "Distance2", "Angle", "Offset1", "Offset2", "Detach1", "Detach2",
                 "LengthMin", "LengthMax", "AngleMin", "AngleMax", "EnableLengthMin",
                 "EnableLengthMax", "EnableAngleMin", "EnableAngleMax")


def _copy_joints(ctx: HandlerContext, assembly, originals, created) -> dict:
    """Copy with mates (BUG-1052): rebuild every joint of each original on its copy.

    The joint's side on the original moves to the same element of the copy; the other side keeps
    its reference unless `joint_references` maps that joint's name to a new one (the next hole,
    the next shaft). Values (distance, angle, offsets, limits) are copied. Grounding is not: the
    copy floats. The assembly is then solved once; if the solver cannot hold the copied joints
    the command fails and the revision is preserved. Returns {copy link: [joint names]}.
    """
    from .assembly_mates import _new_joint, _solve  # noqa: PLC0415

    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    retarget = dict(ctx.command.params.get("joint_references") or {})
    group = _existing_joint_group(assembly)
    pairs = {o.Name: c for o, c in zip(originals, created)}
    made, used, before = {}, set(), standing(assembly)
    for joint in list(getattr(group, "Group", ())) if group is not None else ():
        if not hasattr(joint, "Reference1") or not hasattr(joint, "Reference2"):
            continue  # a GroundedJoint: the copy floats
        refs = [joint.Reference1, joint.Reference2]
        sides = [i for i, r in enumerate(refs) if r and r[0] is not None and r[0].Name in pairs]
        if len(sides) != 1:
            continue
        side = sides[0]
        copy = pairs[refs[side][0].Name]
        new_refs = [[r[0], list(r[1])] for r in refs]
        new_refs[side] = [copy, list(refs[side][1])]
        if joint.Name in retarget:
            new_refs[1 - side] = _joint_reference(ctx, retarget[joint.Name], assembly)
            used.add(joint.Name)
        new = _new_joint(ctx, assembly, str(joint.JointType), new_refs[0], new_refs[1],
                         f"{joint.Label} copy")
        turned = new.Reference1[0] is not new_refs[0][0]  # BUG-5000: the solver wanted the other connector first
        for prop in _JOINT_VALUES:
            to = prop[:-1] + "21"[int(prop[-1]) - 1] if turned and prop[:-1] in ("Offset", "Detach") else prop
            if hasattr(joint, prop) and hasattr(new, to):
                setattr(new, to, getattr(joint, prop))
        joint_data.remember(new, joint_data.mate_of(joint), joint_data.flip_of(joint))
        made.setdefault(copy.Name, []).append(new.Name)
    unknown = sorted(set(retarget) - used)
    if unknown:
        raise GeometryError(f"CAD.ASSEMBLY.DUPLICATE: joint_references names {', '.join(unknown)}, "
                            f"which is not a joint of the copied occurrence(s)")
    if made:
        _recompute(ctx, assembly)
        code = _solve(assembly)
        if code != 0:
            raise GeometryError(f"CAD.ASSEMBLY.DUPLICATE: the solver could not hold the copied joints "
                                f"(code {code}); name a new reference for each in joint_references")
        _hold_edit(ctx, assembly, [_doc(ctx).getObject(name) for names in made.values() for name in names], before,
                   floating=True, made=True)
        for names in made.values():
            for name in names:
                _record(ctx, _doc(ctx).getObject(name))
    return made


def _copyable_definition_closure(ctx: HandlerContext, source):
    """Find the native dependency graph we can safely clone as editable objects."""
    GeometryError = _helpers()[0]
    operation = "CAD.ASSEMBLY.COPY.INDEPENDENT"
    closure = []
    pending = [source]
    seen = set()
    while pending:
        obj = pending.pop()
        key = (obj.Document.Name, obj.Name)
        if key in seen:
            continue
        seen.add(key)
        if obj.Document is not source.Document:
            raise GeometryError(
                f"{operation}: {obj.Name} is an external dependency; import and repair the source first"
            )
        type_id = getattr(obj, "TypeId", "")
        if (_is_assembly(obj) or type_id in ("App::Link", "Assembly::AssemblyLink")
                or "Joint" in type_id or type_id.startswith("Spreadsheet::")):
            raise GeometryError(f"{operation}: dependency {obj.Name} ({type_id}) cannot be independently cloned")
        supported = (
            type_id.startswith(("PartDesign::", "Sketcher::"))
            or type_id in ("App::Origin", "App::Point", "App::Line", "App::Plane", "App::CoordinateSystem")
            or bool(getattr(obj, "isDerivedFrom", lambda *_: False)("Part::Feature"))
        )
        if not supported:
            raise GeometryError(f"{operation}: unsupported editable dependency {obj.Name} ({type_id})")
        if getattr(obj, "ExpressionEngine", ()):
            raise GeometryError(
                f"{operation}: {obj.Name} has expressions; their references cannot yet be verified independent"
            )
        closure.append(obj)
        pending.extend(getattr(obj, "OutList", ()))
    return closure


def _clone_definition(ctx: HandlerContext, source):
    """Use native recursive copy, then prove every copied link stays inside it."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    doc = _doc(ctx)
    copier = getattr(doc, "copyObject", None)
    if not callable(copier):
        raise GeometryError("CAD.ASSEMBLY.COPY.INDEPENDENT: native document copyObject is unavailable")
    before = {obj.Name for obj in getattr(doc, "Objects", ())}
    cloned = copier(source, True)
    new_objects = [obj for obj in doc.Objects if obj.Name not in before]
    new_keys = {(obj.Document.Name, obj.Name) for obj in new_objects}
    if not hasattr(cloned, "Name") or cloned.Name not in {obj.Name for obj in new_objects}:
        raise GeometryError(
            "CAD.ASSEMBLY.COPY.INDEPENDENT: native copy did not identify one new editable definition"
        )
    for obj in new_objects:
        retained = [dep for dep in getattr(obj, "OutList", ())
                    if (dep.Document.Name, dep.Name) not in new_keys]
        if retained:
            names = [f"{dep.Document.Name}/{dep.Name}" for dep in retained]
            raise GeometryError(
                f"CAD.ASSEMBLY.COPY.INDEPENDENT: native copy retained dependencies "
                f"from the original graph: {names}"
            )
    return cloned, new_objects


def _unique_label(doc, base: str) -> str:
    """``base``, or ``base 2``, ``base 3``... when a document object already carries that label."""
    taken = {obj.Label for obj in getattr(doc, "Objects", ())}
    label, number = base, 1
    while label in taken:
        number += 1
        label = f"{base} {number}"
    return label


def independent_copy(ctx: HandlerContext) -> None:
    """Clone a supported editable dependency graph and link its new root."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    doc = _doc(ctx)
    assembly = _assembly(ctx)
    originals = _occurrences(ctx, assembly)
    definitions = []
    for original in originals:
        source = _linked_definition(original)
        if source is None:
            raise GeometryError(f"CAD.ASSEMBLY.COPY.INDEPENDENT: {original.Name} has no resolved source")
        if original.Document is not doc:
            raise GeometryError("CAD.ASSEMBLY.COPY.INDEPENDENT: external occurrences are unsupported")
        if source.Document is not doc and (
            not getattr(source.Document, "FileName", "") or not getattr(doc, "FileName", "")
        ):
            raise GeometryError(
                "CAD.ASSEMBLY.COPY.INDEPENDENT: cross-document native copying requires "
                "both source and destination documents to be saved"
            )
        if not hasattr(source, "Shape"):
            raise GeometryError(f"CAD.ASSEMBLY.COPY.INDEPENDENT: {source.Name} is not an editable part")
        shape = source.Shape
        if shape is None or shape.isNull() or not shape.isValid():
            raise GeometryError(
                f"CAD.ASSEMBLY.COPY.INDEPENDENT: {source.Name} has no valid part geometry to copy"
            )
        _copyable_definition_closure(ctx, source)
        definitions.append(source)
    created = []
    custom = ctx.command.params.get("name")
    if custom is not None and (not isinstance(custom, str) or not custom.strip() or len(originals) != 1):
        raise GeometryError("CAD.ASSEMBLY.COPY.INDEPENDENT: name must be non-empty text and is "
                            "only for a single occurrence; leave it out to auto-name the copies")
    custom = custom.strip() if custom else None
    if custom and (doc.getObject(custom) is not None
                   or any(obj.Label == custom for obj in getattr(doc, "Objects", ()))):
        raise GeometryError(f"CAD.ASSEMBLY.COPY.INDEPENDENT: name {custom!r} is taken by another object")
    for original, source in zip(originals, definitions):
        cloned, copied_graph = _clone_definition(ctx, source)
        # BUG-2796: `name` names the new occurrence (as INSERT's does), Name and Label; the cloned definition is
        # labelled after its source. It used to label the definition, and the occurrence then took the same
        # label with a number ("LDcopy001") under the internal name "LDIndependent".
        cloned.Label = _unique_label(doc, source.Label + " independent")
        link = assembly.newObject("App::Link", custom or original.Name + "Independent")
        link.LinkedObject = cloned
        if _parent_assembly(ctx, original) is assembly:
            link.Placement = original.Placement
        else:
            link.Placement = _world_placement(ctx, assembly).inverse() * _world_placement(ctx, original)
        link.Label = custom or original.Label + " independent"
        created.append((source, cloned, copied_graph, link))
    _recompute(ctx, assembly)
    for source, cloned, copied_graph, link in created:
        for dependency in copied_graph:
            if "Invalid" in getattr(dependency, "State", ()):
                raise GeometryError(
                    f"CAD.ASSEMBLY.COPY.INDEPENDENT: copied dependency {dependency.Name} is invalid"
                )
            shape = getattr(dependency, "Shape", None)
            if shape is not None and not shape.isNull() and not shape.isValid():
                raise GeometryError(
                    f"CAD.ASSEMBLY.COPY.INDEPENDENT: copied dependency {dependency.Name} has invalid geometry"
                )
        _record(ctx, cloned)
        for dependency in copied_graph:
            if dependency is not cloned:
                _record(ctx, dependency)
        _record(ctx, link)
        _emit(ctx, "independent_copy", assembly=assembly.Name,
              source_document=source.Document.Name, source=source.Name,
              definition=cloned.Name, copied_graph=[obj.Name for obj in copied_graph],
              link=link.Name,
              copy_kind="shape_only" if getattr(source, "TypeId", "") == "Part::Feature"
              and len(copied_graph) == 1 else "parametric")


def reparent_occurrence(ctx: HandlerContext) -> None:
    """Move an occurrence to another native assembly, preserving world pose."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly = _assembly(ctx)
    component = _component(ctx, assembly, _require(ctx, "target"))
    destination = _assembly(ctx, str(_require(ctx, "destination")))
    if destination is assembly:
        raise GeometryError("CAD.ASSEMBLY.REPARENT: destination is already the parent")
    if _is_assembly(component):
        if destination is component or component in getattr(destination, "InListRecursive", ()):
            raise GeometryError("CAD.ASSEMBLY.REPARENT: cyclic assembly move")
    elif getattr(component, "TypeId", "") not in ("App::Link", "Assembly::AssemblyLink"):
        raise GeometryError("CAD.ASSEMBLY.REPARENT: target must be an occurrence or subassembly")
    if component is destination or destination in getattr(component, "Group", ()):
        raise GeometryError("CAD.ASSEMBLY.REPARENT: cyclic assembly move")
    preserve_world = ctx.command.params.get("preserve_world", True)
    if not isinstance(preserve_world, bool):
        raise GeometryError("CAD.ASSEMBLY.REPARENT: preserve_world must be a Boolean")
    world = _world_placement(ctx, component) if preserve_world else None
    destination_world = _world_placement(ctx, _shown_through(ctx, destination)) if preserve_world else None
    plan = joint_repair.reparent_plan(_doc(ctx), assembly, destination, component)
    planned_names = {row["joint"] for row in plan["actions"]}
    dependents = [obj.Name for obj in getattr(component, "InList", ())
                  if obj is not assembly and not _is_folder(obj) and obj.Name not in planned_names]
    if dependents:
        raise GeometryError("CAD.ASSEMBLY.REPARENT: unplanned dependents " +
                            repr(dependents))
    joints = []  # (row of the plan, joint)
    for action in plan["actions"]:
        joint = _object(ctx, action["joint"])
        if action["action"] == "suppress" and joint_data.keep_off(joint):
            ctx.warnings.append(f"{joint.Label} between {action['parts'][0]} and {action['parts'][1]} is suppressed: "
                                "the two parts are in different assemblies now")
        joints.append((action, joint))
    folder = _folder_parent(component)
    if folder is not None:
        take_out(folder, component)
    take_out(assembly, component)
    put_in(destination, component)
    follow(_doc(ctx))
    if preserve_world:
        component.Placement = destination_world.inverse() * world
    for action, joint in joints:
        old_group = _existing_joint_group(_object(ctx, action["from_assembly"]))
        if action["from_assembly"] != action["to_assembly"]:
            take_out(old_group, joint)
            _joint_group(destination).addObject(joint)  # the assembly takes the joint in as well
        for number, names in enumerate(action.get("refs", ()), 1):
            joint_repair.set_part(joint, number, names)
        _record(ctx, joint, created=False)
    _recompute(ctx, destination)
    grounded = [joint for action, joint in joints if action["action"] == "move_ground_to_destination"]
    if any(joint.ObjectToGround is not component for joint in grounded):
        raise GeometryError("CAD.ASSEMBLY.REPARENT: native ground relation did not survive")
    if grounded:
        from .assembly_mates import _solve
        solver = getattr(destination, "solve", None)
        code = _solve(destination) if callable(solver) else None
        if code != 0:
            raise GeometryError(f"CAD.ASSEMBLY.REPARENT: destination native solve failed ({code})")
    _record(ctx, component, created=False)
    _emit(ctx, "reparent", from_assembly=assembly.Name,
          assembly=destination.Name, target=component.Name, preserve_world=preserve_world,
          joint_impact=plan, solver_code=0 if grounded else None)


def rename_occurrence(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.RENAME: relabel an occurrence, subassembly or joint; its Name is kept."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly = _assembly(ctx)
    target = _object(ctx, str(_require(ctx, "target")))
    if target in getattr(_existing_joint_group(assembly), "Group", ()):
        component = target  # a joint of this assembly (BUG-089)
    else:
        component = _component(ctx, assembly, target.Name)
        if getattr(component, "TypeId", "") not in ("App::Link", "Assembly::AssemblyLink") and not _is_assembly(component):
            raise GeometryError("CAD.ASSEMBLY.RENAME: target must be an occurrence, subassembly or joint")
    label = str(_require(ctx, "label")).strip()
    if not label:
        raise GeometryError("CAD.ASSEMBLY.RENAME: label cannot be empty")
    if any(obj.Label == label and obj is not component for obj in _doc(ctx).Objects):
        raise GeometryError(f"CAD.ASSEMBLY.RENAME: label {label!r} is taken by another object")
    component.Label = label
    if component.Label != label:
        raise GeometryError(f"CAD.ASSEMBLY.RENAME: FoamCAD refused label {label!r} (got {component.Label!r})")
    _record(ctx, component, created=False)
    _emit(ctx, "rename", assembly=assembly.Name, target=component.Name, label=label)


def delete_occurrence(ctx: HandlerContext) -> None:
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly = _assembly(ctx)
    component = _component(ctx, assembly, _require(ctx, "target"))
    if getattr(component, "TypeId", "") not in ("App::Link", "Assembly::AssemblyLink"):
        raise GeometryError("CAD.ASSEMBLY.DELETE.OCCURRENCE: target must be a link occurrence")
    joints = _own_joints(ctx, [component])
    dependents = [obj.Name for obj in getattr(component, "InList", ()) if obj is not assembly and obj not in joints]
    if dependents:
        raise GeometryError(f"CAD.ASSEMBLY.DELETE.OCCURRENCE: {component.Name} has dependents {dependents}")
    _joints_gone(ctx, joints)
    name = component.Name
    for gone in [joint.Name for joint in joints] + [name]:
        _doc(ctx).removeObject(gone)
        ctx.deleted.append(EntityRef("object", gone))
    _recompute(ctx, assembly)
    ctx.revision.body_inventory.pop(name, None)
    _emit(ctx, "delete_occurrence", assembly=assembly.Name, target=name)


#: ``CAD.ASSEMBLY.GROUND`` modes: Fix, Float (remove the grounded joint) or Toggle the current state.
GROUND_MODES = ("fix", "float", "toggle")


def ground_component(ctx: HandlerContext) -> None:
    """Create the native GroundedJoint proxy for an assembly component."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly = _assembly(ctx)
    target = _object(ctx, str(_require(ctx, "target")))
    if target not in getattr(assembly, "Group", ()):
        raise GeometryError(
            f"CAD.ASSEMBLY.GROUND: {target.Name} is not a direct component of "
            f"{assembly.Name}"
        )
    existing = next(
        (joint for joint in getattr(_existing_joint_group(assembly), "Group", ())
         if getattr(joint, "ObjectToGround", None) is target),
        None,
    )
    mode = ctx.command.params.get("mode", "fix")
    if mode not in GROUND_MODES:
        raise GeometryError(f"CAD.ASSEMBLY.GROUND: mode must be one of {', '.join(GROUND_MODES)}")
    if mode == "toggle":
        mode = "float" if existing is not None else "fix"
    if mode == "float":
        if existing is None:
            raise GeometryError(f"CAD.ASSEMBLY.GROUND: {target.Label} is not grounded, so there is "
                                "nothing to float")
        _doc(ctx).removeObject(existing.Name)
        _recompute(ctx, assembly)
        ctx.deleted.append(EntityRef("object", existing.Name))
        _record(ctx, target, created=False)
        _warn_none_grounded(ctx, assembly)
        _emit(ctx, "ground", assembly=assembly.Name, target=target.Name, grounded=False,
              removed=existing.Name)
        return
    if existing is not None:
        # OD-10: Insert grounds the first part, so a recipe that grounds it again is a D20 no-op: no new joint,
        # no undo step, a note that says so (not a refusal).
        ctx.no_change = (f"CAD.ASSEMBLY.GROUND: No change: {target.Label} is already grounded by "
                         f"{existing.Label}, so nothing was committed.")
        return
    joint_group = _joint_group(assembly)
    try:
        from JointObject import GroundedJoint  # type: ignore[import-not-found]
    except ImportError as exc:
        raise GeometryError(
            "CAD.ASSEMBLY.GROUND: native GroundedJoint API is unavailable in "
            "this runtime; no FoamCAD grounding substitute is provided"
        ) from exc
    joint = joint_group.newObject("App::FeaturePython", "GroundedJoint")
    GroundedJoint(joint, target)
    _attach_native_view(joint, "ViewProviderGroundedJoint")
    _recompute(ctx, joint)
    _record(ctx, joint)
    _record(ctx, target, created=False)
    _emit(ctx, "ground", assembly=assembly.Name, target=target.Name, joint=joint.Name,
          grounded=True)


#: What `AssemblyObject::solve` can return (src/Mod/Assembly/App/AssemblyObject.cpp): 0, -1 (the
#: solver threw while solving, which is how it reports over-constrained, conflicting or redundant
#: joints), -6 (no grounded part) and -7 (a joint does not hold). BUG-641: -2..-5 were described here but are never returned.
SOLVER_MEANINGS = {
    -6: "no grounded part",
    -1: "solver error: the joints cannot all be satisfied (over-constrained, conflicting or "
        "redundant joints, or parts too far apart)",
    diagnostics.NOT_HELD: "a joint does not hold where the parts are now",
}


def solver_meaning(code: int) -> str:
    """The reason for a native solver code; an unknown code is quoted, not guessed."""
    if code == 0:
        return "success"
    return SOLVER_MEANINGS.get(code, f"unknown solver result (code {code})")


#: BUG-1671: a 10,000-occurrence exact solve returned -1 once in three runs on an assembly whose
#: joints are consistent (the next runs committed 16/16). A -1 that diagnostics cannot explain by
#: any conflicting or violated joint is retried this many times before it is reported; a -1 that
#: names culprits is a real over-constraint and is reported at once.
UNEXPLAINED_SOLVE_RETRIES = 2


def _explained(assembly) -> bool:
    try:
        found = diagnostics.analyze_assembly(assembly, detail=False)
    except Exception:  # noqa: BLE001 - no diagnosis: treat as explained, do not loop on it
        return True
    return bool(found.get("conflicting_joints") or found.get("violated_joints"))


def missing_part(link, prop="LinkedObject", label=None) -> str:
    """BUG-4081: why a component shows no part, naming the file it was loaded from (*prop* holds the link to it)."""
    import os  # noqa: PLC0415

    label = label or link.Label
    try:
        path = linked_edit.stored_file(link, prop)
    except Exception:  # noqa: BLE001 - a link with no stored target has no file to name
        path = ""
    if not path:
        return f"{label}: its part is gone; choose another part with Replace component"
    if not os.path.isfile(path):
        return (f"{label}: the file of its part is missing: {path}. Put the file back, or choose another part "
                "with Replace component")
    return (f"{label}: its part is no longer in {path}. Open that file and restore the part, or choose another "
            "part with Replace component")


def solve_assembly(ctx: HandlerContext) -> None:
    """Run the native Assembly solver and preserve its diagnostic code."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    assembly = _assembly(ctx)
    solve = getattr(assembly, "solve", None)
    if not callable(solve):
        raise GeometryError(
            "CAD.ASSEMBLY.SOLVE: native AssemblyObject.solve() is unavailable; "
            "headless solving is unsupported without the native solver"
        )
    links = [o for o in getattr(assembly, "OutListRecursive", ())
             if o.TypeId == "App::Link" and o.Document is assembly.Document]
    followed = linked_edit.follow_files(ctx, links)
    missing = [missing_part(link) for link in links if getattr(link, "LinkedObject", None) is None]
    if missing:
        raise GeometryError(f"CAD.ASSEMBLY.SOLVE: {'; '.join(missing)}. Nothing was solved")  # BUG-4081
    refresh_joint_data(ctx, assembly)
    stray = [pair for name, pair in joint_repair.left_over(assembly.Document).items()
             if assembly in assembly.Document.getObject(name).InListRecursive]
    ctx.warnings.extend(joint_repair.left_over_warnings(*(sum((pair[n] for pair in stray), []) for n in (0, 1))))
    # F-16-18: a solve that moves nothing, in an assembly with nothing to rebuild, is no change and no undo step
    settled = not followed and not ctx.modified and not any(
        "Touched" in (getattr(o, "State", None) or ()) for o in (assembly, *getattr(assembly, "OutListRecursive", ())))
    poses = [(part, part.Placement) for part in (*links, *getattr(assembly, "Group", ()))
             if hasattr(part, "Placement")]
    started = time.perf_counter()
    code = int(solve(False))
    retries = 0
    while code == -1 and retries < UNEXPLAINED_SOLVE_RETRIES and not _explained(assembly):
        retries += 1
        code = int(solve(False))
    solved = time.perf_counter()
    reason = solver_meaning(code)
    if retries:
        reason += f" (after {retries} retr{'y' if retries == 1 else 'ies'} of an unexplained solver error)"
    timings = {"solve": round((solved - started) * 1000, 3)}
    culprits: list[str] = []
    note = ""
    try:
        if code == -6:
            note = ("; fix one component (Assembly > Fix / Float) so the solver has "
                    "something to hold fixed")
        elif code not in (0, diagnostics.NOT_HELD):
            found = diagnostics.analyze_assembly(assembly, detail=False)
            culprits = list(found.get("conflicting_joints") or found.get("violated_joints") or [])
            if culprits:
                note = "; these relations cannot all hold: " + ", ".join(culprits)
        else:
            culprits = diagnostics.violated_relations(assembly)
            if culprits:
                # Name the whole set that cannot hold together, not only the
                # relation the native solver happened to drop.
                found = diagnostics.analyze_assembly(assembly, detail=False)
                culprits = list(found.get("conflicting_joints") or culprits)
                # The native solver drops a relation it could not satisfy; do not call that a solved assembly.
                reason = "conflicting relations were dropped by the native solver"
                note = "; these joints are violated after the solve: " + ", ".join(culprits)
    except Exception as exc:  # noqa: BLE001 - diagnostics never mask the solver result
        note = f"; mobility diagnostics unavailable ({exc})"
    timings["diagnose"] = round((time.perf_counter() - solved) * 1000, 3)
    _emit(ctx, "solve", assembly=assembly.Name, code=code, message=reason + note,
          conflicting_joints=culprits, timings_ms=timings, retries=retries)
    if code != 0 or culprits:
        failure = f"native solver returned {code} ({reason}){note}"
        if not followed:
            raise GeometryError(f"CAD.ASSEMBLY.SOLVE: {failure}")
        ctx.warnings.append(f"The parts edited in their files are shown as they are now, but the {failure}")  # D17
    elif settled and all(part.Placement.isSame(pose, 1e-9) for part, pose in poses):
        ctx.no_change = (f"CAD.ASSEMBLY.SOLVE: No change: {assembly.Label} is already solved, so nothing was "
                         f"committed.")
    from . import assembly_couplings as couplings
    for row in couplings.past_limits(assembly, {}):
        if abs(row["value"] - row["limit"]) > 1.0e-2:
            ctx.warnings.append(f"CAD.ASSEMBLY.SOLVE: {row['label']} stands at {couplings.limit_text(row, 'value')}, outside its "
                                f"limit of {couplings.limit_text(row)}. Solve leaves it there; drag the part back, or give the "
                                "joint another limit")
    for row in couplings.out_of_step(assembly):
        ctx.warnings.append(f"CAD.ASSEMBLY.SOLVE: {row['label']} is out of step: {row['parts'][0]} and {row['parts'][1]} no "
                            "longer stand in its ratio. Undo the move, or edit the joint to take the present position")
    recompute_started = time.perf_counter()
    # BUG-751: the solver only moves components, so the assembly's compound is not walked with BRepCheck again
    # (BUG-2188, as an insert): at 10k occurrences that check was the solve's largest cost and its memory peak, and
    # it grew with the faces shown, so 6-face lightweight boxes cost more than the 3-face parts they stood in for.
    # A part followed into its edited file (D17) is new geometry: then the compound is checked as before.
    from .handlers import RIGID

    _recompute(ctx, assembly, unchanged=None if followed else RIGID)
    # The native solver updates component placements in place. Report those
    # links as modified so the Facade's semantic inventory matches the native
    # document mutation rather than hiding it under the assembly container.
    for component in getattr(assembly, "Group", ()):
        if component is assembly or getattr(component, "TypeId", "") == "Assembly::JointGroup":
            continue
        _record(ctx, component, created=False)
    _record(ctx, assembly, created=False)
    timings["recompute"] = round((time.perf_counter() - recompute_started) * 1000, 3)


# Plain tree folders (App::DocumentObjectGroup). Unlike assemblies they hold
# the bodies themselves, not links, and never change geometry or placement.

def _is_folder(obj) -> bool:
    return bool(getattr(obj, "isDerivedFrom", lambda *_: False)("App::DocumentObjectGroup"))


def _folder_parent(obj):
    return next((parent for parent in getattr(obj, "InList", ())
                 if _is_folder(parent) and obj in getattr(parent, "Group", ())), None)


def _folder_ancestors(obj) -> list:
    ancestors, parent = [], _folder_parent(obj)
    while parent is not None and parent not in ancestors:
        ancestors.append(parent)
        parent = _folder_parent(parent)
    return ancestors


#: The name a folder was asked for when FoamCAD's document-unique labels made
#: it "Bodywork001" (BUG-076): a folder of the same name already exists in
#: another container. Resolution matches it like a Label, inside its container.
FOLDER_NAME_PROPERTY = "FoamCADFolderName"


def _geo_owner(obj):
    return getattr(obj, "getParentGeoFeatureGroup", lambda: None)()


def _tree_parent(obj):
    """The folder, assembly or component that shows `obj` as a child; None at root."""
    return _folder_parent(obj) or _geo_owner(obj)


def _tree_path(obj) -> str:
    """'Assembly/Bodywork': labels from the document root down to `obj`."""
    parts, seen = [], set()
    while obj is not None and id(obj) not in seen:
        seen.add(id(obj))
        parts.append(str(obj.Label))
        obj = _tree_parent(obj)
    return "/".join(reversed(parts))


def _answers_to(obj, key: str) -> bool:
    return key in (obj.Label, getattr(obj, FOLDER_NAME_PROPERTY, None))


def _folder_error(role: str, key: str, candidates: list):
    GeometryError, *_ = _helpers()
    paths = [_tree_path(c) for c in candidates]
    listed = "; ".join(f"{c.Name} ({p})" for c, p in zip(candidates, paths))
    example = next((p for p in paths if p != key), candidates[0].Name)
    return GeometryError(
        f"CAD.GROUP.ASSIGN: {role} {key!r} is ambiguous: it matches {len(candidates)} "
        f"folders: {listed}. Pass the object name or a path such as {example!r}"
    )


_ANY = object()


def _folder(ctx: HandlerContext, key, role: str, container=_ANY):
    """Resolve a folder: ``(folder or None, container to create it in, name)``.

    BUG-076: a label used to be looked up across the whole document, so a root
    folder "Bodywork" was picked for assembly links and then refused. Now:

    - ``"Assembly/Bodywork"`` is a path of labels (or object names) from the
      document root; the last segment is created there if it is missing.
    - otherwise folders whose Label (or requested name) matches are filtered to
      `container` (the objects' assembly/component, None = document root) when
      it is known; one match is used, none means "create it in `container`",
      several are an error listing every candidate with its path. With no
      container to prefer, several matches are that same error.
    - an internal object name (``Group001``) addresses one folder exactly.
    """
    GeometryError, _doc, *_ = _helpers()
    if not isinstance(key, str) or not key.strip():
        raise GeometryError(f"CAD.GROUP.ASSIGN: {role} must be a nonempty group label or name")
    doc = _doc(ctx)
    if "/" in key.strip("/"):
        scope = None
        segments = [s for s in key.split("/") if s]
        for depth, segment in enumerate(segments):
            found = [o for o in doc.Objects if _tree_parent(o) is scope
                     and (_answers_to(o, segment) or o.Name == segment)]
            if len(found) > 1:
                raise _folder_error(role, "/".join(segments[:depth + 1]), found)
            if not found:
                if depth == len(segments) - 1:
                    return None, scope, segment
                raise GeometryError(
                    f"CAD.GROUP.ASSIGN: {role} path {key!r}: no {segment!r} in "
                    f"{_tree_path(scope) if scope is not None else 'the document root'}"
                )
            scope = found[0]
        if not _is_folder(scope):
            raise GeometryError(f"CAD.GROUP.ASSIGN: {role} {key!r} is {scope.TypeId}, not a group")
        return scope, _geo_owner(scope), segments[-1]
    folders = [o for o in doc.Objects if _is_folder(o) and _answers_to(o, key)]
    if container is not _ANY:
        local = [f for f in folders if _geo_owner(f) is container]
        if len(local) > 1:
            raise _folder_error(role, key, local)
        if local:
            return local[0], container, key
    elif len(folders) > 1:
        raise _folder_error(role, key, folders)
    elif folders:
        return folders[0], _geo_owner(folders[0]), key
    named = doc.getObject(key)
    if named is not None and any(named is f for f in folders):
        named = None  # a label match outside `container`: create one in it instead
    if named is None and not folders:
        named = next((o for o in doc.Objects if o.Label == key), None)
    if named is not None and not _is_folder(named):
        raise GeometryError(f"CAD.GROUP.ASSIGN: {role} {key!r} is {named.TypeId}, not a group")
    if named is not None:
        return named, _geo_owner(named), key
    return None, (None if container is _ANY else container), key


def _remember_name(folder, name: str) -> None:
    add = getattr(folder, "addProperty", None)
    if add is not None and FOLDER_NAME_PROPERTY not in getattr(folder, "PropertiesList", ()):
        add("App::PropertyString", FOLDER_NAME_PROPERTY, "FoamCAD",
            "Folder name requested from CAD.GROUP.ASSIGN (its Label was made unique)")
    setattr(folder, FOLDER_NAME_PROPERTY, name)


def _move_into(folder, obj) -> None:
    old = _folder_parent(obj)
    if old is folder:
        return
    if old is not None:
        take_out(old, obj)
    folder.addObject(obj)  # a folder in the same part takes nothing else along


#: ``group`` (or ``parent``) value meaning "no folder": the top level of the
#: objects' own container (the document root, or their assembly/component).
ROOT = "/"


def _move_to_top(obj) -> bool:
    """Take `obj` out of its folder, keeping it in its assembly/component."""
    folder = _folder_parent(obj)
    if folder is None:
        return False
    owner = _geo_owner(obj)
    take_out(folder, obj)
    if owner is not None:
        put_in(owner, obj)
    return True


def _leave_component(ctx, obj) -> bool:
    """BUG-3468: take `obj`, filed in no folder, out of its component (App::Part, not an assembly) into the
    component's own container, keeping where it sits in the world."""
    component = _geo_owner(obj)
    if component is None or _is_assembly(component) or obj not in getattr(component, "Group", ()):
        return False
    move_to(ctx, obj, _geo_owner(component))
    return True


def _outside_assembly(ctx: HandlerContext, obj) -> None:
    """An assembly's own part leaves it with its joints only."""
    GeometryError = _helpers()[0]
    owner = _geo_owner(obj)
    if owner is not None and _is_assembly(owner):
        raise GeometryError(f"CAD.GROUP.ASSIGN: {obj.Label} is a part of the assembly {owner.Label}; "
                            "use CAD.ASSEMBLY.REPARENT to move it")


def _leave_all(ctx: HandlerContext, obj) -> bool:
    """Take `obj` out of its folder and of every part, to the top level of the model; it keeps its place."""
    _outside_assembly(ctx, obj)
    left = _move_to_top(obj)
    if _geo_owner(obj) is None:
        return left
    move_to(ctx, obj, None)
    return True


def _assign_root(ctx: HandlerContext, targets) -> None:
    """ISSUE-28: ``group="/"`` moves objects out of every folder; BUG-3468: an object in no folder leaves its
    component (not an assembly) for the component's container."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    if not targets:
        raise GeometryError("CAD.GROUP.ASSIGN: group '/' (top level) needs objects to move")
    if ctx.command.params.get("label") is not None or ctx.command.params.get("parent") is not None:
        raise GeometryError("CAD.GROUP.ASSIGN: group '/' (top level) takes no label or parent")
    if ctx.command.params.get("across_parts"):
        moved = [obj for obj in targets if _leave_all(ctx, obj)]
    else:
        moved = [obj for obj in targets if _move_to_top(obj) or _leave_component(ctx, obj)]
    if not moved:  # BUG-3468: a call that moves nothing said COMMITTED with nothing modified
        raise GeometryError(
            f"CAD.GROUP.ASSIGN: {', '.join(obj.Name for obj in targets)} is in no folder or component "
            "(a part of an assembly stays in its assembly); nothing to move to the top level")
    for obj in moved:
        _recompute(ctx, obj)
        _record(ctx, obj, created=False)
    _emit(ctx, "group_assign", group=None, label=None, path=ROOT, requested=ROOT,
          objects=[obj.Name for obj in moved], parent=None)


def _assign_component(ctx: HandlerContext, component, targets) -> None:
    """F-21-3: move objects into a component; each keeps its place in the model, and everything else stays."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    if not targets:
        raise GeometryError(f"CAD.GROUP.ASSIGN: component {component.Label} needs objects to move")
    if ctx.command.params.get("label") is not None or ctx.command.params.get("parent") is not None:
        raise GeometryError(f"CAD.GROUP.ASSIGN: component {component.Label} takes no label or parent")
    around, above = [component], _geo_owner(component)
    while above is not None:
        around.append(above)
        above = _geo_owner(above)
    for obj in targets:
        if obj in around:
            raise GeometryError(f"CAD.GROUP.ASSIGN: moving {obj.Name} into {component.Name} is cyclic")
        if _geo_owner(obj) is component:
            raise GeometryError(f"CAD.GROUP.ASSIGN: {obj.Label} is in {component.Label} already")
        _outside_assembly(ctx, obj)
    for obj in targets:
        folder = _folder_parent(obj)
        if folder is not None:
            take_out(folder, obj)
        move_to(ctx, obj, component)
    _recompute(ctx, component)
    _record(ctx, component, created=False)
    for obj in targets:
        _record(ctx, obj, created=False)
    _emit(ctx, "group_assign", group=component.Name, label=component.Label, path=_tree_path(component),
          requested=component.Name, objects=[obj.Name for obj in targets],
          parent=getattr(_folder_parent(component), "Name", None))


def assign_group(ctx: HandlerContext) -> None:
    """CAD.GROUP.ASSIGN: find or create a named group, fill, nest or rename it.

    ``group="/"`` moves `objects` to the top level of their container;
    ``parent="/"`` takes the group itself out of its parent folder.
    """
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    params = ctx.command.params
    requested = _require(ctx, "group")
    names = params.get("objects") or []
    if isinstance(names, str):
        names = [names]
    targets = [_object(ctx, str(n)) for n in names]
    geo_owner = _geo_owner
    for obj in targets:
        owner = geo_owner(obj)
        if owner is not None and not _is_container(owner):
            raise GeometryError(
                f"CAD.GROUP.ASSIGN: {obj.Name} belongs to {owner.Name}; move that container instead"
            )
    if isinstance(requested, str) and requested.strip() == ROOT:
        _assign_root(ctx, targets)
        return
    component = _doc(ctx).getObject(str(requested))
    if component is not None and component.isDerivedFrom("App::Part"):
        _assign_component(ctx, component, targets)
        return
    # BUG-076: look for the folder in the container the objects live in.
    across = bool(params.get("across_parts"))
    if across and component is not None and _is_folder(component):  # an internal name, before any label
        group, home, name = component, geo_owner(component), requested
    else:
        group, home, name = _folder(ctx, requested, "group",
                                    geo_owner(targets[0]) if targets and not across else _ANY)
    created = group is None
    if created:
        group = _doc(ctx).addObject("App::DocumentObjectGroup", "Group")
        if home is not None:
            home.addObject(group)
        group.Label = name
        if group.Label != name:
            # Document labels are unique: a same-named folder in another
            # container makes this one "name001"; it keeps the requested name
            # so the next assign to `name` from this container finds it.
            if not any(_is_folder(o) and o is not group and _answers_to(o, name)
                       for o in _doc(ctx).Objects):
                raise GeometryError(f"CAD.GROUP.ASSIGN: label {name!r} is taken by another object")
            _remember_name(group, name)
    moved = []
    for obj in targets:
        if obj is group or obj in _folder_ancestors(group):
            raise GeometryError(f"CAD.GROUP.ASSIGN: moving {obj.Name} into {group.Name} is cyclic")
        owner = geo_owner(obj)
        # A part inside an assembly or component may be filed into a folder in
        # that same container (the folder is transparent to placement and the
        # solver); a new group is created there. Crossing containers is refused.
        if owner is not geo_owner(group) and across:
            _outside_assembly(ctx, obj)
            _move_to_top(obj)
            move_to(ctx, obj, geo_owner(group))
        elif owner is not geo_owner(group):
            where = getattr(geo_owner(group), "Name", "the document root")
            raise GeometryError(
                f"CAD.GROUP.ASSIGN: {obj.Name} belongs to {owner.Name if owner else 'the document root'} "
                f"but {group.Name} is in {where}; group objects within one container"
            )
        _move_into(group, obj)
        moved.append(obj)
    if isinstance(params.get("parent"), str) and params["parent"].strip() == ROOT:
        _move_to_top(group)
    elif params.get("parent") is not None:
        parent = _folder(ctx, params["parent"], "parent",
                         geo_owner(group) if targets or not created else _ANY)[0]
        if parent is None:
            raise GeometryError(f"CAD.GROUP.ASSIGN: no parent group {params['parent']!r}")
        if parent is group or group in _folder_ancestors(parent):
            raise GeometryError(f"CAD.GROUP.ASSIGN: nesting {group.Name} in {parent.Name} is cyclic")
        _move_into(parent, group)
    if params.get("label") is not None:
        label = str(params["label"]).strip()
        if not label:
            raise GeometryError("CAD.GROUP.ASSIGN: label cannot be empty")
        group.Label = label
        if group.Label != label:
            raise GeometryError(f"CAD.GROUP.ASSIGN: label {label!r} is taken by another object")
        if getattr(group, FOLDER_NAME_PROPERTY, None):
            setattr(group, FOLDER_NAME_PROPERTY, "")  # renamed: the label is the name now
    _recompute(ctx, group)
    _record(ctx, group, created=created)
    for obj in moved:
        _record(ctx, obj, created=False)
    _emit(ctx, "group_assign", group=group.Name, label=group.Label, path=_tree_path(group),
          requested=requested, objects=[obj.Name for obj in moved],
          parent=getattr(_folder_parent(group), "Name", None))


def assign_group_detaching(ctx: HandlerContext) -> None:
    """CAD.GROUP.ASSIGN, and ADR-DM-001 point 3 (BUG-3625): a body moved out of a Symmetry / Pattern group is
    independent from then on; the members left stay linked, and a group left with one member dissolves."""
    from .relation_group import detach_moved, group_of  # noqa: PLC0415

    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    names = ctx.command.params.get("objects") or []
    before = {}
    for name in [names] if isinstance(names, str) else names:
        obj = _doc(ctx).getObject(str(name))
        group = group_of(obj) if obj is not None else None
        if group is not None:
            before[obj.Name] = (obj, group, list(group.Group))
    groups = {group.Name for _obj, group, _members in before.values()}
    assign_group(ctx)
    left = [obj for obj, group, _members in before.values() if group_of(obj) is not group]
    changed = detach_moved(_doc(ctx), before)
    for obj in changed:
        if EntityRef("object", obj.Name) not in ctx.modified:
            ctx.modified.append(EntityRef("object", obj.Name))
        _recompute(ctx, obj)
    for name in sorted(groups):
        if _doc(ctx).getObject(name) is None:
            ctx.deleted.append(EntityRef("object", name))
    if left:
        ctx.warnings.append(", ".join(obj.Label for obj in left) + " left its group and is independent now")


def _is_container(obj) -> bool:
    """A tree folder or a component (App::Part): it files bodies, it is not one."""
    return _is_folder(obj) or bool(getattr(obj, "isDerivedFrom", lambda *_: False)("App::Part"))


def _names(ctx: HandlerContext, names, key: str) -> list:
    GeometryError, _doc, _object, *_ = _helpers()
    names = names or []
    if isinstance(names, str):
        names = [names]
    if not names:
        raise GeometryError(f"{ctx.command.command_id}: {key} must name at least one object")
    return [_object(ctx, str(n)) for n in names]


def _consumed_operands(obj) -> list:
    """What `obj` replaces in the model -- a boolean's Base and Tool, recursively."""
    from ..facade.dispatch import _consumes  # noqa: PLC0415

    found, stack = [], [obj]
    while stack:
        parent = stack.pop()
        # BUG-3647: a PartDesign Body's own features build it, they are not operands it replaces; its Tip
        # carries the shape the Body shows, so hiding it left the viewport empty on Show.
        own = (getattr(parent, "Group", ()) or ()) if _is_part_design_body(parent) else ()
        for child in getattr(parent, "OutList", ()) or ():
            if child not in found and child not in own and not _is_container(child) \
                    and _consumes(parent, child) and getattr(child, "Shape", None) is not None:
                found.append(child)
                stack.append(child)
    return found


def _is_part_design_body(obj) -> bool:
    return getattr(obj, "TypeId", "") == "PartDesign::Body"


def _owning_body(obj):
    """The PartDesign Body a solid feature (Pad, Revolution, Boolean...) builds, else None.

    BUG-4582: the Body draws its Tip, so Hide/Show on a feature row changed a flag nothing draws. Sketches and
    datums inside a Body are not solid features; they are shown and hidden on their own.
    """
    if not getattr(obj, "isDerivedFrom", lambda *_: False)("PartDesign::Feature") or _is_part_design_body(obj):
        return None
    owner = getattr(obj, "getParentGeoFeatureGroup", lambda: None)()
    return owner if _is_part_design_body(owner) else None


def _visible_consumers(obj) -> list:
    """The visible objects built from `obj`: what consumes it, recursively up (BUG-4586/4582)."""
    from ..facade.dispatch import _consumes  # noqa: PLC0415

    body = _owning_body(obj)  # a feature's own Body and its later features draw it, they are not built over it
    found, seen, stack = [], set(), [obj]
    while stack:
        child = stack.pop()
        for parent in getattr(child, "InList", ()) or ():
            if id(parent) in seen or _is_container(parent) or getattr(parent, "Shape", None) is None \
                    or (body is not None and (parent is body or _owning_body(parent) is body)) \
                    or not _consumes(parent, child):
                continue
            seen.add(id(parent))
            if getattr(parent, "Visibility", False):
                found.append(parent)
            stack.append(parent)
    return found


def occlusion_note(obj, exclude=()) -> str:
    """BUG-4586: what to say when `obj` is shown under a visible object built from it; "" when nothing covers it."""
    over = [o for o in _visible_consumers(obj) if o not in exclude]
    if not over:
        return ""
    labels = ", ".join(o.Label for o in over)
    return (f"{obj.Label} is shown, but {labels} (built from it) is drawn over it: hide {labels} or make it "
            f"see-through (Display > Translucent) to see {obj.Label}")


def _is_layer(obj) -> bool:
    """A drafting layer: its members follow its visibility, as the layer's view provider does live (BUG-2964)."""
    return getattr(getattr(obj, "Proxy", None), "Type", "") == "Layer"


def _shown_tree(obj) -> list:
    """`obj` and, for a container or a layer, every member below it except origins."""
    result, stack = [], [obj]
    while stack:
        item = stack.pop()
        if item in result or getattr(item, "TypeId", "") == "App::Origin" or hasattr(item, "BoundInput"):
            continue
        result.append(item)
        if _is_container(item) or _is_layer(item):
            stack.extend(getattr(item, "Group", ()) or ())
    return result


def _record_display(ctx: HandlerContext, obj) -> None:
    """Mark *obj* modified by a display-only edit (visibility, appearance) without signing its geometry again.

    BUG-2581: `_record` measures the body (bounding box and volume) for the revision's inventory; a display edit
    leaves the geometry and the inventory entry it inherited as they were, and the first hide of a never-measured
    2172-face body spent 1.8 s on the GUI thread measuring a shape it did not touch.
    """
    ctx.modified.append(EntityRef("object", obj.Name))


def _set_recorded_visibility(obj, value: bool) -> None:
    """Set ``obj.Visibility`` so the command's undo step records it (BUG-2507).

    Visibility carries NoModify, and the document opens the command's transaction only on its first change to a
    property without it: a visibility change alone opened none, so CAD.VISIBILITY.SET left no undo step and Ctrl+Z
    undid the command before it. NoModify is lifted for the write and put back.
    """
    try:
        obj.setPropertyStatus("Visibility", "-NoModify")
    except Exception:  # noqa: BLE001 - a stand-in object without property status
        obj.Visibility = value
        return
    try:
        obj.Visibility = value
    finally:
        obj.setPropertyStatus("Visibility", "NoModify")


def set_visibility(ctx: HandlerContext) -> None:
    """CAD.VISIBILITY.SET: show, hide or isolate bodies, folders and components.

    Showing never shows a boolean's consumed operands (BUG-002): FoamCAD's own
    folder show recurses into every child and brought the solid outer and inner
    tees back over a Cut's hollow wall. `isolate` hides every other shaped
    top-level object. Display state only; geometry is untouched.
    """
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    params = ctx.command.params
    visible = params.get("visible", True)
    isolate = params.get("isolate", False)
    if not isinstance(visible, bool) or not isinstance(isolate, bool):
        raise GeometryError("CAD.VISIBILITY.SET: visible and isolate must be true or false")
    if isolate and not visible:
        raise GeometryError("CAD.VISIBILITY.SET: isolate shows the objects; it cannot hide them")
    named = _names(ctx, _require(ctx, "objects"), "objects")
    targets, features = [], []
    for obj in named:  # BUG-4582: a solid feature row acts on the Body that draws it
        body = _owning_body(obj)
        if body is not None:
            features.append((obj, body))
        target = body or obj
        if target not in targets:
            targets.append(target)
    tree = [item for obj in targets for item in _shown_tree(obj)]
    changed = []
    # BUG-4586: what showed before this command. A folder's stock view provider shows its hidden members itself when
    # the folder is shown (ViewProviderGroupExtension::extensionShow), so those never pass through `put` below.
    shown_before = {id(o) for obj in tree for o in (obj, *_consumed_operands(obj)) if getattr(o, "Visibility", False)}

    def put(obj, value):
        if getattr(obj, "Visibility", value) != value:
            _set_recorded_visibility(obj, value)
            changed.append(obj)

    for obj in tree:
        put(obj, visible)
    if visible:
        chain, pending = {id(obj) for obj in tree}, list(tree)
        while pending:  # a shown object's folders, up to the root, must render it
            obj = pending.pop()
            for parent in getattr(obj, "InList", ()) or ():
                members = getattr(parent, "Group", ()) or ()
                if not _is_container(parent) or obj not in members or id(parent) in chain:
                    continue
                chain.add(id(parent))
                pending.append(parent)
                hidden = [m for m in members if not getattr(m, "Visibility", True)]
                put(parent, True)
                for member in hidden:  # BUG-4626: the folder's stock view provider shows every hidden member with it
                    if id(member) not in chain and getattr(member, "Visibility", False):
                        _set_recorded_visibility(member, False)
        for obj in tree:  # BUG-3647: a shown Body draws its Tip's shape
            tip = getattr(obj, "Tip", None) if _is_part_design_body(obj) else None
            if tip is not None:
                put(tip, True)
        for obj in tree:
            for operand in _consumed_operands(obj):
                # BUG-045: a named body is shown even if another consumes it. BUG-4586: only an operand this Show
                # turned on (a folder's member, an ancestor's) goes back; one the user showed on its own stays.
                if operand not in targets and id(operand) not in shown_before and operand.Visibility:
                    _set_recorded_visibility(operand, False)
                    if operand in changed:
                        changed.remove(operand)
    if isolate:
        from ..facade.dispatch import top_level_objects  # noqa: PLC0415

        keep, bodies = set(tree), top_level_objects(_doc(ctx))
        for obj in bodies:
            if obj not in keep and not _is_container(obj) and getattr(obj, "Shape", None) is not None:
                put(obj, False)
        for obj in _doc(ctx).Objects:  # BUG-034: joint markers drew over the isolated bodies
            if getattr(obj, "TypeId", "") == "Assembly::JointGroup" and obj not in keep:
                put(obj, False)
        for obj in dict.fromkeys([*tree, *bodies]):  # BUG-5040: also an operand the user showed (it filled the hole)
            for operand in _consumed_operands(obj):
                if operand not in keep:
                    put(operand, False)
    for feature, body in features:
        ctx.warnings.append(f"{feature.Label} is a feature of {body.Label}: "
                            f"{'showed' if visible else 'hid'} {body.Label}, which draws it")
    # BUG-4586: a body shown inside an opaque domain built from it looked as if Show did nothing. BUG-4582: hiding a
    # feature's Body left another object built from the feature drawing the same geometry.
    checked = [*targets, *(f for f, _b in features)] if visible else [o for pair in features for o in pair]
    for obj in checked:
        if visible:
            note = occlusion_note(obj, targets)
            if note:
                ctx.warnings.append(note)
            continue
        over = [o for o in _visible_consumers(obj) if o not in targets]
        if over:
            labels = ", ".join(o.Label for o in over)
            ctx.warnings.append(f"{obj.Label} is hidden, but {labels} (built from it) still draws it")
    for obj in changed:
        _record_display(ctx, obj)
    _emit(ctx, "visibility", visible=visible, isolate=isolate,
          objects=[obj.Name for obj in targets],
          shown=[o.Name for o in changed if o.Visibility],
          hidden=[o.Name for o in changed if not o.Visibility])


#: App properties that hold a body's display colour, so it survives headless
#: saves and revision restores; the view provider only mirrors them.
COLOR_PROPERTY = "FoamCADColor"
TRANSPARENCY_PROPERTY = "FoamCADTransparency"
_OUTPUT_NO_RECOMPUTE = 8 | 16  # App::Prop_Output | Prop_NoRecompute: never touches the body


def _parse_color(value):
    """``#RRGGBB``, or ``[r, g, b]`` as 0-1 floats or 0-255 integers, as 0-1 floats."""
    if isinstance(value, str):
        text = value.strip().lstrip("#")
        if len(text) == 6:
            try:
                return tuple(int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
            except ValueError:
                pass
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 3 \
            or not all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in value):
        return None
    scale = 255.0 if any(c > 1 for c in value) else 1.0
    color = tuple(float(c) / scale for c in value)
    return color if all(0.0 <= c <= 1.0 for c in color) else None


#: View-provider properties holding the stored appearance last shown there.
#: Saved with the GUI data, so a reopened document knows the view already
#: showed it and any colour it holds now is a later native choice (BUG-051).
SHOWN_COLOR_PROPERTY = "FoamCADShownColor"
SHOWN_TRANSPARENCY_PROPERTY = "FoamCADShownTransparency"
_HIDDEN = 4  # App::Prop_Hidden


def apply_appearance(objects, force=False) -> list[str]:
    """Show each object's stored colour on its view provider, if it has one.

    Called by CAD.APPEARANCE.SET (``force``) and when the GUI opens a document
    authored headless, whose view providers start at the default colour.
    Without ``force``, a stored appearance the view provider has already shown
    is left alone: a native Set Appearance made since then wins (BUG-051).
    """
    applied = []
    for obj in objects:
        vobj = getattr(obj, "ViewObject", None)
        color = getattr(obj, COLOR_PROPERTY, None)
        if vobj is None or color is None or not hasattr(vobj, "ShapeColor"):
            continue
        rgb = tuple(float(c) for c in tuple(color)[:3])
        transparency = int(getattr(obj, TRANSPARENCY_PROPERTY, 0) or 0)
        if not force and hasattr(vobj, SHOWN_COLOR_PROPERTY) \
                and tuple(tuple(getattr(vobj, SHOWN_COLOR_PROPERTY))[:3]) == tuple(tuple(color)[:3]) \
                and getattr(vobj, SHOWN_TRANSPARENCY_PROPERTY, None) == transparency:
            continue
        if tuple(tuple(vobj.ShapeColor)[:3]) != rgb:
            vobj.ShapeColor = rgb
        if getattr(vobj, "Transparency", transparency) != transparency:
            vobj.Transparency = transparency
        if hasattr(vobj, "addProperty"):
            if not hasattr(vobj, SHOWN_COLOR_PROPERTY):
                vobj.addProperty("App::PropertyColor", SHOWN_COLOR_PROPERTY, "FoamCAD",
                                 "Stored colour last shown here (CAD.APPEARANCE.SET)", _HIDDEN)
                vobj.addProperty("App::PropertyPercent", SHOWN_TRANSPARENCY_PROPERTY, "FoamCAD",
                                 "Stored transparency last shown here", _HIDDEN)
            setattr(vobj, SHOWN_COLOR_PROPERTY, color)
            setattr(vobj, SHOWN_TRANSPARENCY_PROPERTY, transparency)
        _show_faces(obj)  # BUG-3648: the body-wide Transparency write above flattens per-face values
        applied.append(obj.Name)
    return applied


def _rgb(value) -> tuple:
    return tuple(float(c) for c in tuple(value)[:3])


def _same_rgb(a, b) -> bool:
    return all(abs(x - y) <= 0.5 / 255 for x, y in zip(_rgb(a), _rgb(b)))


def native_appearance(obj):
    """``(rgb, transparency)`` a native Set Appearance shows over the stored
    appearance, or None when the view shows the stored one (ISSUE-37).

    Only after the stored appearance was shown (SHOWN_* equal the stored
    values): before that the view still waits for ``apply_appearance``.
    """
    vobj = getattr(obj, "ViewObject", None)
    color = getattr(obj, COLOR_PROPERTY, None)
    shown_color = getattr(vobj, SHOWN_COLOR_PROPERTY, None) if vobj is not None else None
    if color is None or shown_color is None or not hasattr(vobj, "ShapeColor"):
        return None
    transparency = int(getattr(obj, TRANSPARENCY_PROPERTY, 0) or 0)
    if not _same_rgb(shown_color, color) or getattr(vobj, SHOWN_TRANSPARENCY_PROPERTY, None) != transparency:
        return None
    view = (_rgb(vobj.ShapeColor), int(getattr(vobj, "Transparency", 0) or 0))
    # BUG-3648: ShapeColor and Transparency read the first face's material, so a stored Face1 entry is what they show
    from . import appearance_style as style  # noqa: PLC0415

    face_one = style.decode_face_appearance(getattr(obj, style.FACE_COLOR_PROPERTY, ()) or ()).get(1)
    expected = (color, transparency) if face_one is None else face_one
    if _same_rgb(view[0], expected[0]) and view[1] == expected[1]:
        return None
    return view


def appearance_source(obj):
    """The body a new result is made from (BUG-3550): its `TargetBody` (a Pull that joins or cuts, BUG-5144: not the
    sketch area it pulled), its `Base` (a direct edit, Fillet, Boolean target, pattern),
    else its `Source` (Pull result, Mirror), else the one body a replayed feature replaces (BUG-3770: Scale);
    None when that is not a document object."""
    for name in ("TargetBody", "Base", "Source"):
        operand = getattr(obj, name, None)
        if operand is not None and hasattr(operand, "Name") and hasattr(operand, "TypeId"):
            return operand
    try:
        consumed = json.loads(getattr(obj, "Params", "") or "{}").get("consumed") or []
    except (TypeError, ValueError, AttributeError):
        consumed = []
    if len(consumed) == 1 and getattr(obj, "Document", None) is not None:
        operand = obj.Document.getObject(str(consumed[0]))
        if operand is not None and hasattr(operand, "TypeId"):
            return operand
    return None


def carry_appearance(obj, source=None) -> bool:
    """BUG-3550/3575/3770: a result made from a coloured body keeps the colour set with CAD.APPEARANCE.SET.

    Edits make new objects; without this the colour stayed on the hidden operand and the result showed the
    default grey. A result that already has a stored colour of its own keeps it. True when a colour was carried.
    *source*: the body it was made from, when the result does not name it (BUG-3770: a Scale copy consumes nothing).
    """
    source = source if source is not None else appearance_source(obj)
    if source is None or source is obj or not hasattr(source, COLOR_PROPERTY) or hasattr(obj, COLOR_PROPERTY):
        return False
    obj.addProperty("App::PropertyColor", COLOR_PROPERTY, "FoamCAD",
                    "Display colour set by CAD.APPEARANCE.SET", _OUTPUT_NO_RECOMPUTE)
    obj.addProperty("App::PropertyPercent", TRANSPARENCY_PROPERTY, "FoamCAD",
                    "Display transparency set by CAD.APPEARANCE.SET", _OUTPUT_NO_RECOMPUTE)
    setattr(obj, COLOR_PROPERTY, tuple(tuple(getattr(source, COLOR_PROPERTY))[:3]))
    setattr(obj, TRANSPARENCY_PROPERTY, int(getattr(source, TRANSPARENCY_PROPERTY, 0) or 0))
    apply_appearance([obj], force=True)
    return True


def _appearance_snapshot(obj) -> tuple:
    from . import appearance_style as style  # noqa: PLC0415

    return (getattr(obj, COLOR_PROPERTY, None), getattr(obj, TRANSPARENCY_PROPERTY, None),
            tuple(getattr(obj, style.FACE_COLOR_PROPERTY, ()) or ()),
            getattr(obj, style.EDGE_COLOR_PROPERTY, None), getattr(obj, style.LINE_WIDTH_PROPERTY, None),
            tuple(getattr(obj, prop, None) for prop, _kind in style.STORED_STYLE.values()))  # PLAN-028 PB


def _paint_faces(obj, faces, color, transparency=None) -> None:
    """Store a per-face colour and/or transparency on *obj* (``FoamCADFaceColors``); the other faces keep theirs.

    BUG-3648 (owner D19): a transparency given with faces is those faces' own; the body's stays as it was.
    A face with no entry yet starts from the body's colour and transparency.
    """
    from . import appearance_style as style  # noqa: PLC0415
    from .face_values import ensure_colours  # noqa: PLC0415

    ensure_colours(obj)
    setattr(obj, style.FACE_COLOR_PROPERTY,
            style.merge_face_appearance(getattr(obj, style.FACE_COLOR_PROPERTY), faces, rgb=color,
                                        transparency=transparency, face_count=len(obj.Shape.Faces),
                                        base=_rgb(getattr(obj, COLOR_PROPERTY)),
                                        base_transparency=int(getattr(obj, TRANSPARENCY_PROPERTY, 0) or 0)))


def _style_edges(obj, edge_color, line_width) -> None:
    from . import appearance_style as style  # noqa: PLC0415

    if edge_color is not None:
        if not hasattr(obj, style.EDGE_COLOR_PROPERTY):
            obj.addProperty("App::PropertyColor", style.EDGE_COLOR_PROPERTY, "FoamCAD",
                            "Edge colour set by CAD.APPEARANCE.SET", _OUTPUT_NO_RECOMPUTE)
        setattr(obj, style.EDGE_COLOR_PROPERTY, tuple(edge_color))
    if line_width is not None:
        if not hasattr(obj, style.LINE_WIDTH_PROPERTY):
            obj.addProperty("App::PropertyFloat", style.LINE_WIDTH_PROPERTY, "FoamCAD",
                            "Edge line width set by CAD.APPEARANCE.SET", _OUTPUT_NO_RECOMPUTE)
        setattr(obj, style.LINE_WIDTH_PROPERTY, float(line_width))


def _style_view(obj, values) -> None:
    """PLAN-028 PB (AP03, AP08): store shininess and point colour on the body (``appearance_style.STORED_STYLE``)."""
    from . import appearance_style as style  # noqa: PLC0415

    for key, (prop, kind) in style.STORED_STYLE.items():
        if key not in values:
            continue
        if not hasattr(obj, prop):
            obj.addProperty(kind, prop, "FoamCAD", f"{key.replace('_', ' ').capitalize()} set by CAD.APPEARANCE.SET",
                            _OUTPUT_NO_RECOMPUTE)
        setattr(obj, prop, values[key])


def _show_view_style(obj, vobj) -> None:
    """Show the stored shininess (every material of the body) and point colour on the view provider."""
    from . import appearance_style as style  # noqa: PLC0415

    shininess = getattr(obj, style.STORED_STYLE["shininess"][0], None)
    if shininess is not None:
        materials = list(getattr(vobj, "ShapeAppearance", None) or ())
        if materials and any(abs(float(m.Shininess) - float(shininess)) > 1e-6 for m in materials):
            for material in materials:
                material.Shininess = float(shininess)
            vobj.ShapeAppearance = materials
    point = getattr(obj, style.STORED_STYLE["point_color"][0], None)
    if point is not None and hasattr(vobj, "PointColor") and _rgb(vobj.PointColor) != _rgb(point):
        vobj.PointColor = _rgb(point)


def _view_plan(ctx, bodies, view_style) -> dict:
    """{body: {view property: value}} of the view-provider keys (display mode, lighting, draw style, point size),
    checked as CAD.DISPLAY.SET checks them before anything changes; a body without a view is skipped."""
    from . import appearance_style as style  # noqa: PLC0415
    from .display_properties import convert, view_provider  # noqa: PLC0415

    GeometryError = _helpers()[0]
    wanted = {style.VIEW_PROPERTIES[k]: v for k, v in view_style.items() if k in style.VIEW_PROPERTIES}
    plan = {}
    if not wanted:
        return plan
    missing = []
    for obj in dict.fromkeys(bodies):
        vobj, _why = view_provider(obj)
        if vobj is None:
            missing.append(obj.Name)
            continue
        try:
            plan[obj] = {prop: convert(vobj, prop, value) for prop, value in wanted.items()
                         if prop in getattr(vobj, "PropertiesList", ())}
        except ValueError as exc:
            raise GeometryError(f"CAD.APPEARANCE.SET: {obj.Name}: {exc}") from exc
    if missing:
        ctx.warnings.append("CAD.APPEARANCE.SET: " + ", ".join(sorted(wanted)) + " are view properties; "
                            + ", ".join(missing) + " have no view here (a FoamCAD GUI session shows them)")
    return plan


def _show_faces(obj) -> None:
    """Show the stored per-face colours and transparencies on the view provider, if there is one (BUG-3648).

    A face without an entry shows the body's stored colour and transparency. With no entries, per-face
    materials left on the view (file colours, an earlier face transparency) all take the body's transparency:
    the view's Transparency follows Face1 only, so writing it can leave other faces as they were.
    """
    from . import appearance_style as style  # noqa: PLC0415

    vobj = getattr(obj, "ViewObject", None)
    if vobj is None or not (hasattr(vobj, "DiffuseColor") or hasattr(vobj, "ShapeAppearance")):
        return
    items = getattr(obj, style.FACE_COLOR_PROPERTY, None)
    transparency = int(getattr(obj, TRANSPARENCY_PROPERTY, 0) or 0)
    if not items:
        materials = list(getattr(vobj, "ShapeAppearance", None) or ())
        if len(materials) > 1 and any(abs(m.Transparency - transparency / 100.0) > 1e-4 for m in materials):
            style.apply_face_colours(vobj, style.face_colours(vobj), [transparency] * len(materials))
        return
    color = getattr(obj, COLOR_PROPERTY, None)
    base = _rgb(color if color is not None else vobj.ShapeColor)
    rgba = style.face_rgba(base, items, len(obj.Shape.Faces), transparency)
    style.apply_face_colours(vobj, [c[:3] for c in rgba], [int(round((1.0 - c[3]) * 100)) for c in rgba])


def _show_style(obj) -> None:
    """Show the stored edge style on the view provider, if there is one (``apply_appearance`` shows the faces)."""
    from . import appearance_style as style  # noqa: PLC0415

    vobj = getattr(obj, "ViewObject", None)
    if vobj is None:
        return
    edge = getattr(obj, style.EDGE_COLOR_PROPERTY, None)
    if edge is not None and hasattr(vobj, "LineColor"):
        vobj.LineColor = tuple(edge)[:3]
    width = getattr(obj, style.LINE_WIDTH_PROPERTY, None)
    if width and hasattr(vobj, "LineWidth"):
        vobj.LineWidth = float(width)
    _show_view_style(obj, vobj)  # PLAN-028 PB


def set_appearance(ctx: HandlerContext) -> None:
    """CAD.APPEARANCE.SET: colour and transparency of bodies, folders and components.

    A folder or component colours every body below it. The colour is stored on
    the object (``FoamCADColor``, ``FoamCADTransparency``) and shown on its view
    provider when the GUI is up. Display state only; geometry is untouched.
    """
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    params = ctx.command.params
    from ..scene import textures as _textures  # noqa: PLC0415 - PLAN-028 A4: the texture keys

    from . import appearance_style as _view_style  # noqa: PLC0415 - PLAN-028 PB: the view-style keys

    style_keys = ("material", "edge_color", "line_width") + _textures.TEXTURE_KEYS + _view_style.VIEW_STYLE_KEYS
    if params.get("color") is None and params.get("transparency") is None             and all(params.get(k) is None for k in style_keys):
        raise GeometryError("CAD.APPEARANCE.SET: give color, transparency or both "
                            "(or material, edge_color, line_width, texture, texture_scale, texture_rotation, "
                            "texture_fit, default_look, shininess, display_mode, lighting, draw_style, "
                            "point_color, point_size)")
    try:
        view_style = _view_style.check_view_style(params, _parse_color)
    except ValueError as exc:
        raise GeometryError(f"CAD.APPEARANCE.SET: {exc}") from exc
    try:
        texture = _textures.parse_request(params)
    except ValueError as exc:
        raise GeometryError(f"CAD.APPEARANCE.SET: {exc}") from exc
    from . import appearance_style as _style  # noqa: PLC0415

    material = None
    if params.get("material") is not None:
        try:
            material = _style.material_appearance(params["material"], _style.stock_library())
        except ValueError as exc:
            raise GeometryError(f"CAD.APPEARANCE.SET: {exc}") from exc
    edge_color = None
    if params.get("edge_color") is not None:
        edge_color = _parse_color(params["edge_color"])
        if edge_color is None:
            raise GeometryError(f"CAD.APPEARANCE.SET: edge_color {params['edge_color']!r} is not "
                                "'#RRGGBB' or [r, g, b]")
    line_width = None
    if params.get("line_width") is not None:
        try:
            line_width = _style.check_line_width(params["line_width"])
        except ValueError as exc:
            raise GeometryError(f"CAD.APPEARANCE.SET: {exc}") from exc
    color = None
    if params.get("color") is not None:
        color = _parse_color(params["color"])
        if color is None:
            raise GeometryError(
                f"CAD.APPEARANCE.SET: color {params['color']!r} is not '#RRGGBB' or [r, g, b] "
                "(0-1 floats or 0-255 integers)")
    transparency = params.get("transparency")
    if transparency is not None and (isinstance(transparency, bool) or not isinstance(transparency, int)
                                     or not 0 <= transparency <= 100):
        raise GeometryError("CAD.APPEARANCE.SET: transparency must be an integer percentage 0-100")
    if material is not None:  # the library supplies what the call did not
        if color is None:
            color = tuple(material[0])
        if transparency is None:
            transparency = material[1]
    if texture is not None and texture["default_look"]:  # PLAN-028: the look a new body has, no texture
        if params.get("faces") is not None:
            raise GeometryError("CAD.APPEARANCE.SET: default_look sets whole bodies; it takes no faces")
        if color is None:
            color = _default_shape_color()
        if transparency is None:
            transparency = 0
        # PLAN-028 PC (TX23): and the line and point look of a new body, as upstream's Default look
        default_line, default_width, default_point = _default_line_look()
        if edge_color is None:
            edge_color = default_line
        if line_width is None:
            line_width = default_width
    targets = _names(ctx, _require(ctx, "objects"), "objects")
    bodies = [item for obj in targets for item in _shown_tree(obj)
              if not _is_container(item) and getattr(item, "Shape", None) is not None]
    if not bodies:
        raise GeometryError("CAD.APPEARANCE.SET: the objects hold no bodies to colour")
    faces = params.get("faces")
    if faces is not None:
        if color is None and transparency is None:
            raise GeometryError("CAD.APPEARANCE.SET: faces needs color, transparency or material to set on them")
        unique = list(dict.fromkeys(bodies))
        if len(unique) != 1:
            raise GeometryError("CAD.APPEARANCE.SET: faces colours the faces of exactly one body; "
                                f"the objects hold {len(unique)}")
        try:
            faces = _style.check_faces(faces, len(unique[0].Shape.Faces))
        except ValueError as exc:
            raise GeometryError(f"CAD.APPEARANCE.SET: {exc}") from exc
    view_plan = _view_plan(ctx, bodies, view_style)  # PLAN-028 PB: checked before anything changes
    changed = []
    gallery = {}

    def image_for(name):  # one picture per gallery name per call, embedded in each body
        if name not in gallery:
            gallery[name] = _textures.image_for(name)
        return gallery[name]

    for obj in dict.fromkeys(bodies):
        shown = {prop: getattr(obj.ViewObject, prop) for prop in view_plan.get(obj, {})}
        before = _appearance_snapshot(obj) + (_textures.snapshot(obj),)
        if not hasattr(obj, COLOR_PROPERTY):  # start from what the body shows now
            vobj = getattr(obj, "ViewObject", None)
            obj.addProperty("App::PropertyColor", COLOR_PROPERTY, "FoamCAD",
                            "Display colour set by CAD.APPEARANCE.SET", _OUTPUT_NO_RECOMPUTE)
            obj.addProperty("App::PropertyPercent", TRANSPARENCY_PROPERTY, "FoamCAD",
                            "Display transparency set by CAD.APPEARANCE.SET", _OUTPUT_NO_RECOMPUTE)
            setattr(obj, COLOR_PROPERTY, tuple(tuple(getattr(vobj, "ShapeColor", (0.8, 0.8, 0.8)))[:3]))
            setattr(obj, TRANSPARENCY_PROPERTY, int(getattr(vobj, "Transparency", 0) or 0))
        native = native_appearance(obj)
        if native is not None:  # ISSUE-37: the half not given keeps what the view shows
            setattr(obj, COLOR_PROPERTY, native[0])
            setattr(obj, TRANSPARENCY_PROPERTY, native[1])
        if faces is not None:
            _paint_faces(obj, faces, color, transparency)
        else:
            if color is not None:
                setattr(obj, COLOR_PROPERTY, color)
                if hasattr(obj, _style.FACE_COLOR_PROPERTY):  # a whole-body colour replaces face colours
                    setattr(obj, _style.FACE_COLOR_PROPERTY, [])
            if transparency is not None:
                setattr(obj, TRANSPARENCY_PROPERTY, transparency)
                items = getattr(obj, _style.FACE_COLOR_PROPERTY, None)
                if items:  # BUG-3648 (D19): a picked body is transparent as a whole; face colours stay
                    setattr(obj, _style.FACE_COLOR_PROPERTY, _style.merge_face_appearance(
                        items, list(_style.decode_face_appearance(items)), transparency=transparency))
        if edge_color is not None or line_width is not None:
            _style_edges(obj, edge_color, line_width)
        if view_style:
            _style_view(obj, view_style)
        for prop, value in view_plan.get(obj, {}).items():
            setattr(obj.ViewObject, prop, value)
        if texture is not None:
            try:
                _textures.apply_request(obj, texture, image_for, _texture_tile_preference())
            except ValueError as exc:
                raise GeometryError(f"CAD.APPEARANCE.SET: {exc}") from exc
        if texture is not None and texture["default_look"]:
            _show_default_look(obj, default_line, default_point)
        if _appearance_snapshot(obj) + (_textures.snapshot(obj),) != before \
                or any(getattr(obj.ViewObject, prop) != old for prop, old in shown.items()):
            changed.append(obj)
    apply_appearance(bodies, force=True)
    for obj in dict.fromkeys(bodies):
        _show_style(obj)
    for obj in changed:
        _record_display(ctx, obj)
    _emit(ctx, "appearance", objects=[obj.Name for obj in targets],
          bodies=[obj.Name for obj in dict.fromkeys(bodies)],
          color=None if color is None else [round(c, 4) for c in color],
          transparency=transparency, changed=[obj.Name for obj in changed],
          **({} if texture is None else
             {"texture": {obj.Name: _textures.texture_of(obj) for obj in dict.fromkeys(bodies)}}))


def _default_shape_color() -> tuple:
    """The colour a new body gets (the view preference DefaultShapeColor), for default_look (PLAN-028)."""
    try:
        import FoamApp  # noqa: PLC0415

        packed = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetUnsigned(
            "DefaultShapeColor", 0xCCCCCC00)
    except Exception:  # noqa: BLE001 - headless without the parameter store
        packed = 0xCCCCCC00
    return tuple(((packed >> shift) & 255) / 255.0 for shift in (24, 16, 8))


# PLAN-028 PC (TX23): the rest of upstream's Default look -- what the View preferences give a new body
DEFAULT_VIEW_LOOK = {"Lighting": "Two side", "DrawStyle": "Solid"}


def _view_preference(getter: str, name: str, default):
    try:
        import FoamApp  # noqa: PLC0415

        return getattr(FoamApp.ParamGet("User parameter:BaseApp/Preferences/View"), getter)(name, default)
    except Exception:  # noqa: BLE001 - headless without the parameter store
        return default


def _default_line_look() -> tuple:
    """(line colour (r, g, b), line width, point size) a new body has: DefaultShapeLineColor, -LineWidth and
    -PointSize of the View preferences (the line colour is also the point colour, as upstream)."""
    packed = int(_view_preference("GetUnsigned", "DefaultShapeLineColor", 0x191919FF))
    colour = tuple(((packed >> shift) & 255) / 255.0 for shift in (24, 16, 8))
    return (colour, float(_view_preference("GetInt", "DefaultShapeLineWidth", 2)),
            float(_view_preference("GetInt", "DefaultShapePointSize", 2)))


def _show_default_look(obj, point_colour, point_size) -> None:
    """The view-only half of Default look: point colour and size, two-sided lighting, solid lines."""
    vobj = getattr(obj, "ViewObject", None)
    if vobj is None:
        return
    for name, value in (("PointColor", tuple(point_colour)), ("PointSize", point_size), *DEFAULT_VIEW_LOOK.items()):
        if hasattr(vobj, name):
            try:
                setattr(vobj, name, value)
            except Exception:  # noqa: BLE001 - a view provider without that choice
                pass


def _texture_tile_preference() -> float:
    """The tile size of a new texture from the Scene preferences (0: from the object)."""
    from ..scene import model as _scene  # noqa: PLC0415

    try:
        import FoamApp  # noqa: PLC0415

        return float(FoamApp.ParamGet(_scene.PREFERENCES_PATH).GetFloat("TextureTileSize", 0.0))
    except Exception:  # noqa: BLE001 - headless without the parameter store
        return 0.0


def set_face_visibility(ctx: HandlerContext) -> None:
    """CAD.VISIBILITY.FACES: hide or show individual faces of bodies.

    Display state only (PLAN-016 4.1): the hidden face numbers are stored on the
    body (``FoamCADHiddenFaces``), apart from the per-face colours, which are never
    touched, so showing restores them exactly. The geometry is unchanged and
    exports ignore it; the GUI takes the faces out of the view provider
    (``Gui/face_hide.py``). Hidden faces follow their face through an edit of
    the body (``face_values``).
    """
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    from . import face_visibility as hidden  # noqa: PLC0415
    from .face_values import ensure_hidden  # noqa: PLC0415

    params = ctx.command.params
    visible = params.get("visible", False)
    if not isinstance(visible, bool):
        raise GeometryError("CAD.VISIBILITY.FACES: visible must be true or false")

    def face_count(name):
        shape = getattr(_object(ctx, name), "Shape", None)
        if shape is None:
            raise ValueError(f"{name} has no shape")
        return len(shape.Faces)

    try:
        items = hidden.check_items(_require(ctx, "targets"), face_count)
    except ValueError as exc:
        raise GeometryError(f"CAD.VISIBILITY.FACES: {exc}") from exc
    merged: dict = {}
    for name, faces in items:
        merged.setdefault(name, []).append(faces)
    if visible is False and any(faces is None for faces_list in merged.values() for faces in faces_list):
        raise GeometryError("CAD.VISIBILITY.FACES: hiding needs the face numbers of each body; "
                            "hide a whole body with CAD.VISIBILITY.SET")
    from .instances import is_link, source_of  # noqa: PLC0415

    changed, report = [], {}
    for name, faces_list in merged.items():
        obj = _object(ctx, name)
        if visible is False and is_link(obj):
            # BUG-4617/4618: an occurrence draws its source's faces (one shared display node), so they cannot be
            # hidden on it alone
            source = source_of(obj)
            raise GeometryError(
                f"CAD.VISIBILITY.FACES: {name} is an occurrence of {source.Name}: its faces are drawn by "
                f"{source.Name}, so they cannot be hidden on {name} alone; hide them on {source.Name} (every "
                f"occurrence shows that) or make {name} an independent copy first")
        count = len(obj.Shape.Faces)
        hidden.reconcile(obj)  # faces hidden on an older topology are gone, not kept
        before = hidden.hidden_faces(obj)
        current = before
        for faces in faces_list:
            current = hidden.merge(current, faces, visible, count)
        if visible is False and len(current) >= count:
            raise GeometryError(f"CAD.VISIBILITY.FACES: {name}: hiding every face leaves nothing to see; "
                                "hide the body with CAD.VISIBILITY.SET")
        ensure_hidden(obj)
        if current != before:
            setattr(obj, hidden.HIDDEN_FACES_PROPERTY, current)
            setattr(obj, hidden.TOPOLOGY_PROPERTY, hidden.topology_signature(obj.Shape) if current else "")
            changed.append(obj)
        report[name] = current
    for obj in changed:
        _record(ctx, obj, created=False)
    _emit(ctx, "face_visibility", visible=visible, hidden=report, changed=[obj.Name for obj in changed])


def refuse_locked(objects) -> None:
    """F-8-11: a locked Draft layer is not deleted, nor anything on it."""
    from .draft_2d import is_locked_layer, locked_layer  # noqa: PLC0415

    for obj in objects:
        layer = obj if is_locked_layer(obj) else locked_layer(obj)
        if layer is obj:
            raise _helpers()[0](f"CAD.DELETE: layer {obj.Label} is locked; unlock the layer first (Layer Manager)")
        if layer is not None:
            raise _helpers()[0](f"CAD.DELETE: {obj.Name} is on locked layer {layer.Label}; unlock the layer first")


def delete_objects(ctx: HandlerContext) -> None:
    """CAD.DELETE: delete bodies; with ``operands=True`` also the operands only they are built from.

    BUG-032: the only delete was FoamCAD's Std_Delete, outside the facade, so
    an agent could not remove a stale fluid. Refuses while anything outside
    the deletion still links a target, except a fuse of several obstacles:
    the target leaves the fuse and the domain cut from it follows (BUG-033). A region whose members all lay on the
    deleted bodies is retired; one that keeps other members loses these.
    The last obstacle of a fluid domain takes the domain with it and the
    fluid region moves back to the enclosure (ISSUE-29).

    BUG-054: the operands used to go too, silently, so deleting two check
    booleans took the finished part they sliced with them. By default the
    operands nothing else uses are shown again, as Std_Delete does.
    """
    _require = _helpers()[-1]
    targets = _names(ctx, _require(ctx, "objects"), "objects")
    with_operands = bool(ctx.command.params.get("operands", False))
    refuse_locked(targets + [o for t in targets if with_operands for o in _consumed_operands(t)])
    if ctx.command.params.get("remove_from_drawings", False):
        # BUG-594/714: take the bodies (and the operands that go with them) out of every drawing first
        from ..drawing.handlers import release_from_drawings  # noqa: PLC0415

        drawn = list(targets)
        for obj in targets if with_operands else ():
            drawn.extend(o for o in _consumed_operands(obj) if o not in drawn)
        release_from_drawings(ctx, drawn)
    if ctx.command.params.get("replace_with") is None and not with_operands:
        _give_back(ctx, targets)
    joints = []
    if ctx.command.params.get("replace_with") is not None:
        _object = _helpers()[2]
        hand_over(ctx, targets, _object(ctx, str(ctx.command.params["replace_with"])))
    else:  # a replaced part's joints are not lost: they refuse the replacement below
        joints = _own_joints(ctx, targets)
    delete_resolved(ctx, targets, with_operands, joints)


def _give_back(ctx, targets) -> None:
    """PLAN-038 F-10-4: what went along to a result goes back to the body that comes back when it is deleted."""
    from ..facade import succession  # noqa: PLC0415

    for obj in sorted(targets, key=lambda o: -len(o.OutListRecursive)):  # the last feature first
        source = succession.came_from(obj)
        while source is not None and source in targets:
            source = succession.came_from(source)
        if source is not None:
            succession.hand_back(ctx, obj)


def swapped_link(value, old, new):
    """``value`` (a link property's value) with every link to ``old`` pointing at ``new``; the same object when
    nothing changed."""
    if value is old:
        return new
    if isinstance(value, tuple) and len(value) == 2 and value[0] is old:
        return (new, value[1])
    if isinstance(value, list):
        items = [swapped_link(item, old, new) for item in value]
        return items if any(a is not b for a, b in zip(items, value)) else value
    return value


def hand_over(ctx: HandlerContext, targets: list, new) -> None:
    """BUG-4215: CAD.DELETE ``replace_with``: the users of the one deleted object link ``new`` instead (a re-run
    Hole keeps the Fillets on it), so the deletion that follows is not refused."""
    GeometryError = _helpers()[0]
    if len(targets) != 1:
        raise GeometryError("CAD.DELETE: replace_with takes the place of one object; list one in objects")
    old = targets[0]
    if new is old or old in (getattr(new, "OutListRecursive", ()) or ()):
        raise GeometryError(f"CAD.DELETE: {new.Name} is built on {old.Name}, so it cannot take its place")
    for user in list(dict.fromkeys(getattr(old, "InList", ()) or ())):
        if user not in old.InList or user is new or _is_container(user):
            continue  # BUG-5108: an offset of a shell's inner wall goes along with the body it belongs to
        for prop in user.PropertiesList:
            if not str(user.getTypeIdOfProperty(prop)).startswith("App::PropertyLink"):
                continue
            value = getattr(user, prop)
            changed = swapped_link(value, old, new)
            if changed is not value:
                setattr(user, prop, changed)
        ctx.modified.append(EntityRef("object", user.Name))


def delete_resolved(ctx: HandlerContext, targets: list, with_operands: bool = False, joints=()) -> None:
    """The deletion of CAD.DELETE on objects already resolved (CAD.SURFACE.THICKEN `replace` reuses it); ``joints``
    are the targets' own and go with them."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    from .bound_inputs import stand_ins  # noqa: PLC0415
    from .bound_inputs import users as readers  # noqa: PLC0415
    from .link_array import kind_of  # noqa: PLC0415
    from .partdesign import axis_helpers  # noqa: PLC0415
    from .sweep_span import helpers as sweep_helpers  # noqa: PLC0415

    # BUG-2487: a PartDesign Body goes with its features (they were left behind, loose, at the top level), and a
    # revolve or groove with the hidden axis line or binder it made; a Body feature is deleted out of its Body.
    targets = list(dict.fromkeys(targets))
    for obj in list(targets):
        if getattr(obj, "TypeId", "") == "PartDesign::Body":
            targets.extend(m for m in obj.Group if m not in targets)
    for obj in list(targets):
        targets.extend(h for h in (*axis_helpers(obj), *stand_ins(obj), *sweep_helpers(obj)) if h not in targets)
        if kind_of(obj):  # F-3-13: an expanded link array goes with its elements
            targets.extend(e for e in getattr(obj, "ElementList", ()) if e not in targets)
    doomed = [*joints, *targets]
    for obj in targets if with_operands else ():
        doomed.extend(o for o in _consumed_operands(obj) if o not in doomed)

    def holds(parent, obj):  # the Body `obj` is a feature of (its Group and Tip link it)
        return getattr(parent, "TypeId", "") == "PartDesign::Body" and obj in (parent.Group or ())

    def follows(parent, obj):  # the next feature of the same Body, built on `obj` only as its BaseFeature
        return (getattr(parent, "BaseFeature", None) is obj and parent.OutList.count(obj) == 1
                and any(holds(b, parent) and holds(b, obj) for b in parent.InList))

    def users(obj):  # Body.removeObject relinks the next feature's BaseFeature, as a stock PartDesign delete does
        return [p for p in getattr(obj, "InList", ()) or ()
                if p not in doomed and not _is_container(p) and not holds(p, obj) and not follows(p, obj)]

    def shown(user):  # BUG-2487: a hidden axis helper is named by the feature it serves
        if hasattr(user, "BoundInput"):  # F-21-1: as is the stand-in for an input held in another part
            return ", ".join(f.Name for f in readers(user))
        owner = next((f for f in user.InList if user in axis_helpers(f)), None)
        return f"{owner.Name} (its revolve axis)" if owner is not None else user.Name

    while True:  # an operand something else also uses stays
        kept = [o for o in doomed if o not in targets and o not in joints and users(o)]
        if not kept:
            break
        doomed = [o for o in doomed if o not in kept]

    def left(fuse):
        return [s for s in fuse.Shapes if s not in doomed]

    def fuse_member(obj):  # BUG-033: one of several fused obstacles leaves the fuse
        # A fuse of one shape is invalid, so a fuse left with one is replaced
        # by it in the booleans built from it.
        return all(getattr(p, "TypeId", "") == "Part::MultiFuse" and left(p)
                   and (len(left(p)) >= 2 or all(p in (getattr(u, "Base", None), getattr(u, "Tool", None))
                                                 for u in users(p)))
                   for p in users(obj))

    fuses = list(dict.fromkeys(p for o in targets if fuse_member(o) for p in users(o)))
    rev = ctx.revision.rev_id

    def volume_region(obj):  # the fluid region `obj` is, as a whole object
        for (sid, key_rev), membership in ctx.regions.memberships.items():
            region = ctx.regions.regions.get(sid)
            if (key_rev == rev and region is not None
                    and getattr(region.intent, "name", "") == "FLUID_VOLUME"
                    and any(m.object_name == obj.Name and not m.subelement
                            for m in membership.members)):
                return sid
        return None

    def last_obstacle(obj):  # ISSUE-29: (domain, fuse or None) for a fluid's last obstacle
        tool, found = obj, users(obj)
        if (len(found) == 1 and getattr(found[0], "TypeId", "") == "Part::MultiFuse"
                and not left(found[0])):
            tool, found = found[0], users(found[0])
        if len(found) != 1:
            return None
        domain = found[0]
        if (getattr(domain, "TypeId", "") != "Part::Cut" or getattr(domain, "Tool", None) is not tool
                or domain.Base is None or domain.Base in doomed or users(domain)
                or volume_region(domain) is None):
            return None
        return domain, (tool if tool is not obj else None)

    emptied = {o.Name: last_obstacle(o) for o in targets if users(o) and not fuse_member(o)}
    emptied = {name: hit for name, hit in emptied.items() if hit is not None}
    blocked = {o.Name: list(dict.fromkeys(shown(p) for p in users(o))) for o in targets
               if users(o) and not fuse_member(o) and o.Name not in emptied}
    if blocked:
        hint = ""
        if any(str(getattr(_doc(ctx).getObject(n), "TypeId", "")).startswith("TechDraw::")
               for by in blocked.values() for n in by):
            hint = " (or pass remove_from_drawings=true to take the bodies out of the drawings and delete them)"
        raise GeometryError("CAD.DELETE: " + "; ".join(
            f"{name} is used by {', '.join(by)}" for name, by in blocked.items())
            + ". Delete those first" + hint)

    # ISSUE-29: without its last obstacle the fluid domain is the enclosure
    # again. The domain (and an emptied obstacle fuse) goes first; its fluid
    # region moves to the enclosure, and named faces follow to the identical
    # enclosure face.
    domains = list(dict.fromkeys(hit for hit in emptied.values()))
    remap = {}
    for domain, fuse in domains:
        remap[(domain.Name, "")] = (domain.Base.Name, "")
        size = max(float(domain.Base.Shape.BoundBox.DiagonalLength), 1.0)
        for i, face in enumerate(domain.Shape.Faces, 1):
            twin = next((j for j, other in enumerate(domain.Base.Shape.Faces, 1)
                         if abs(other.Area - face.Area) <= 1e-6 * max(face.Area, 1.0)
                         and other.CenterOfMass.distanceToPoint(face.CenterOfMass) <= 1e-6 * size),
                        None)
            if twin is not None:
                remap[(domain.Name, f"Face{i}")] = (domain.Base.Name, f"Face{twin}")
    # Read before removal: a removed Part::Cut no longer links its Base.
    fluids = [(domain.Name, domain.Base,
               ", ".join(n for n, hit in emptied.items() if hit[0] is domain))
              for domain, _fuse in domains]
    lead = [o for domain, fuse in domains for o in (domain, fuse) if o is not None]
    doomed = lead + [o for o in doomed if o not in lead]

    names = {o.Name for o in doomed}
    touched = {}
    for (sid, key_rev), membership in ctx.regions.memberships.items():
        gone = [m for m in membership.members if m.object_name in names]
        if key_rev == rev and gone:
            region = ctx.regions.regions[sid]
            if region.locked:
                raise GeometryError(f"CAD.DELETE: region {region.display_name!r} is locked "
                                    f"and would lose its faces on {', '.join(sorted(names))}")
            touched[sid] = (membership, gone)

    target_names, order = [o.Name for o in (*joints, *targets)], [o.Name for o in doomed]
    _joints_gone(ctx, joints)
    freed = list(dict.fromkeys(
        o for t in targets for o in getattr(t, "OutList", ()) or ()
        if o not in doomed and not _is_container(o) and o in _consumed_operands(t)
        and not [p for p in getattr(o, "InList", ()) or () if p not in doomed and not _is_container(p)]))
    for fuse in fuses:
        if len(left(fuse)) >= 2:
            fuse.Shapes = left(fuse)
            _record(ctx, fuse, created=False)
            continue
        for user in users(fuse):
            for prop in ("Base", "Tool"):
                if getattr(user, prop, None) is fuse:
                    setattr(user, prop, left(fuse)[0])
            _record(ctx, user, created=False)
        order.append(fuse.Name)
    for obj in doomed:
        for parent in list(getattr(obj, "InList", ()) or ()):
            if ((_is_container(parent) or (holds(parent, obj) and parent not in doomed))
                    and obj in (getattr(parent, "Group", ()) or ())):
                take_out(parent, obj)
    # a cut or fuse of several bodies: its volume is none of them (a fluid domain is not its enclosure and obstacle)
    several = {obj.Name for obj in doomed if len(set(freed).intersection(obj.OutListRecursive)) > 1}
    for name in order:
        _doc(ctx).removeObject(name)
        ctx.deleted.append(EntityRef("object", name))
        ctx.revision.body_inventory.pop(name, None)
    for obj in freed:
        obj.Visibility = True
        _record(ctx, obj, created=False)
    if with_operands and len(order) > len(target_names):
        ctx.warnings.append("CAD.DELETE: also deleted the operands only these bodies used: "
                            + ", ".join(n for n in order if n not in target_names))
    _doc(ctx).recompute()

    from ..facade.envelope import SemanticImpact  # noqa: PLC0415

    for domain_name, enclosure, obstacles in fluids:
        enclosure.Visibility = True
        _record(ctx, enclosure, created=False)
        ctx.warnings.append(
            f"CAD.DELETE: {obstacles} was the last obstacle in {domain_name}; deleted "
            f"{domain_name} and the fluid volume is the enclosure {enclosure.Name} again.")
    for sid, (membership, gone) in touched.items():
        moved = kept = 0
        for ref in gone:
            twin = remap.get((ref.object_name, ref.subelement))
            if twin is not None and ref.subelement:
                # A face: the reconciler carries it along this recorded lineage.
                ctx.lineage[str(ref)] = [str(type(ref)(twin[0], twin[1], ref.document_name))]
                moved += 1
                continue
            if freed and twin is None and (ref.subelement or ref.object_name not in several):  # F-11-28: the body below is shown again; the name goes to its own face or body
                kept += 1
                continue
            membership.remove(ref)
            if twin is not None:  # the whole fluid volume: the enclosure, which survives
                membership.add(type(ref)(twin[0], twin[1], ref.document_name))
                moved += 1
        if moved:
            ctx.impacts.append(SemanticImpact(
                sem_id=sid, effect="modified",
                note=f"moved {moved} member(s) to the enclosure, dropped {len(gone) - moved}"))
            continue
        if kept:
            continue
        if membership.members:
            ctx.impacts.append(SemanticImpact(sem_id=sid, effect="modified",
                                              note=f"lost {len(gone)} member(s) to CAD.DELETE"))
            continue
        ctx.regions.regions.pop(sid, None)
        for key in [k for k in ctx.regions.memberships if k[0] == sid]:
            ctx.regions.memberships.pop(key, None)
        ctx.impacts.append(SemanticImpact(sem_id=sid, effect="deleted",
                                          note="its bodies were deleted"))
    _emit(ctx, "delete", objects=target_names, deleted=order, restored=[o.Name for o in freed],
          fluid_enclosures=[enclosure.Name for _name, enclosure, _obstacles in fluids])


def create_component(ctx: HandlerContext) -> None:
    """CAD.COMPONENT.CREATE: file bodies in a new component (App::Part).

    A component, unlike a folder, is a unit the structure panel and
    `document_inspect` report, and it can be isolated or hidden as one. Each
    body brings the operands it consumes, so the Part holds everything its
    shapes depend on and no link leaves its scope.
    """
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    label = str(_require(ctx, "label")).strip()
    if not label:
        raise GeometryError("CAD.COMPONENT.CREATE: label cannot be empty")
    doc = _doc(ctx)
    if any(obj.Label == label for obj in doc.Objects):
        raise GeometryError(f"CAD.COMPONENT.CREATE: label {label!r} is taken by another object")
    bodies = _names(ctx, _require(ctx, "objects"), "objects")
    assembly = _assembly(ctx) if ctx.command.params.get("assembly") else None
    members = []
    for body in bodies:
        if _is_container(body):
            raise GeometryError(f"CAD.COMPONENT.CREATE: {body.Name} is a container; name its bodies")
        owner = getattr(body, "getParentGeoFeatureGroup", lambda: None)()
        if owner is not None:
            raise GeometryError(
                f"CAD.COMPONENT.CREATE: {body.Name} already belongs to {owner.Name}"
            )
        for obj in [body, *_consumed_operands(body)]:
            if obj not in members and _geo_owner(obj) is None:  # an operand held in another part stays there
                members.append(obj)
    part = doc.addObject("App::Part", ctx.command.params.get("name") or "Component")
    part.Label = label
    folder = _folder_parent(bodies[0])
    # Here the group moves together: the new component stands where the top level does, so nothing jumps, and a body's
    # history (sketches, paths) and what is made of it go on moving with it.
    for obj in linked_group(members):
        old = _folder_parent(obj)
        if old is not None:
            take_out(old, obj)
        put_in(part, obj)
    follow(doc)
    if folder is not None:
        folder.addObject(part)
    _recompute(ctx, part)
    _record(ctx, part)
    for obj in members:
        _record(ctx, obj, created=False)
    occurrence = None
    if assembly is not None:
        # BUG-4708: with an assembly named, the component joins it as an occurrence (first one fixed), in this
        # undo step; left at the document root it was a loose body no mate accepts.
        from . import assembly_mate_refs as refs  # noqa: PLC0415
        sub = refs._sub_command(ctx, "CAD.ASSEMBLY.INSERT", {
            "assembly": assembly.Name, "source": part.Name, "fix_first": True})
        HANDLERS[sub.command.command_id](sub)  # by operation id: the sub-command carries its own declared keys
        occurrence = next(a.payload["link"] for a in sub.artifacts if a.payload.get("operation") == "insert")
        refs._merge(ctx, sub)
    _emit(ctx, "component_create", component=part.Name, label=part.Label,
          objects=[obj.Name for obj in bodies], members=[obj.Name for obj in members],
          folder=getattr(folder, "Name", None), assembly=getattr(assembly, "Name", None), occurrence=occurrence)


#: Allowed values of the part ``fidelity`` tag (what the geometry is good for).
FIDELITY_TAGS = ("DESIGNED_REFERENCE", "SUPPLIER_VERIFIED", "PACKAGING_ENVELOPE")


def set_part_metadata(ctx: HandlerContext) -> None:
    """CAD.PART.METADATA.SET: BOM identity of parts (number, revision, material...).

    Stored as ``FoamCAD*`` string properties on each part, so every occurrence
    of a part reports the same row in the CAD.ASSEMBLY.EXPORT BOM. An assembly
    occurrence (link) writes to the part it links. Only the fields given change.
    """
    from .assembly_export import METADATA_FIELDS  # noqa: PLC0415

    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    params = ctx.command.params
    values = {field: params[field] for field in METADATA_FIELDS if params.get(field) is not None}
    if not values:
        raise GeometryError("CAD.PART.METADATA.SET: give at least one of "
                            + ", ".join(METADATA_FIELDS))
    values = {field: str(value).strip() for field, value in values.items()}
    if values.get("fidelity") and values["fidelity"] not in FIDELITY_TAGS:
        raise GeometryError(f"CAD.PART.METADATA.SET: fidelity {values['fidelity']!r} is not one of "
                            + ", ".join(FIDELITY_TAGS))
    parts = []
    for obj in _names(ctx, _require(ctx, "objects"), "objects"):
        part = _linked_definition(obj) if getattr(obj, "TypeId", "") in (
            "App::Link", "Assembly::AssemblyLink") else obj
        if part is None:
            raise GeometryError(f"CAD.PART.METADATA.SET: {obj.Name} links nothing")
        parts.append(part)
    changed = []
    for part in dict.fromkeys(parts):
        before = {field: getattr(part, prop, None) for field, prop in METADATA_FIELDS.items()}
        for field, value in values.items():
            prop = METADATA_FIELDS[field]
            if not hasattr(part, prop):
                part.addProperty("App::PropertyString", prop, "FoamCAD BOM",
                                 f"BOM {field.replace('_', ' ')} set by CAD.PART.METADATA.SET",
                                 _OUTPUT_NO_RECOMPUTE)
            setattr(part, prop, value)
            if field == "material":  # PLAN-034 R4b: the library id follows the name
                from .part_properties import stamp_material_id  # noqa: PLC0415

                stamp_material_id(part)
        if {field: getattr(part, prop, None) for field, prop in METADATA_FIELDS.items()} != before:
            changed.append(part)
    for part in changed:
        _record(ctx, part, created=False)
    _emit(ctx, "part_metadata", parts=[part.Name for part in dict.fromkeys(parts)],
          values=values, changed=[part.Name for part in changed])


def export_assembly_bom(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.EXPORT: one STEP of the assembly plus its manifest and BOM.

    Writes ``<path>`` (.step/.stp), ``<stem>.assembly.json`` (every occurrence
    with its world placement) and ``<stem>.bom.csv`` (one row per part, counted
    over the occurrences, with the CAD.PART.METADATA.SET columns) as one set:
    either all three land or none do.
    """
    from ..facade.history import resume_transaction, suspend_idle_transaction  # noqa: PLC0415
    from .assembly_export import export_assembly  # noqa: PLC0415

    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    params = ctx.command.params
    assembly = _assembly(ctx)
    path = str(_require(ctx, "path"))
    # BUG-4764: the STEP writer reads the whole assembly's shape, which Part caches in a property of the assembly;
    # written inside a transaction, that cache cleared the redo steps
    suspended = suspend_idle_transaction()
    try:
        result = export_assembly(assembly, path, overwrite=bool(params.get("overwrite", False)))
    except (ValueError, FileExistsError, RuntimeError, OSError) as exc:
        raise GeometryError(f"CAD.ASSEMBLY.EXPORT: {exc}") from exc
    finally:
        resume_transaction(suspended)
    from ..publish.model_bodies import say_failed  # noqa: PLC0415 - publish imports the CAD side
    from .assembly_export import assembly_manifest  # noqa: PLC0415

    say_failed(ctx, [assembly])
    bom = assembly_manifest(assembly)["bom"]
    ctx.artifacts.append(OperationArtifact(
        kind="assembly_export", path=result["step"],
        payload={**result, "assembly": assembly.Name, "bom_rows": bom,
                 "unassigned": [row["source_label"] for row in bom if not row.get("part_number")]}))
    if any(not row.get("part_number") for row in bom):
        ctx.warnings.append("CAD.ASSEMBLY.EXPORT: %d BOM row(s) have no part number; set them "
                            "with CAD.PART.METADATA.SET (Part Properties in the GUI)"
                            % sum(1 for row in bom if not row.get("part_number")))


HANDLERS = {
    "CAD.ASSEMBLY.CREATE": create_assembly,
    "CAD.ASSEMBLY.INSERT": insert_component,
    "CAD.ASSEMBLY.DUPLICATE": duplicate_occurrence,
    "CAD.ASSEMBLY.COPY.INDEPENDENT": independent_copy,
    "CAD.ASSEMBLY.REPARENT": reparent_occurrence,
    "CAD.ASSEMBLY.RENAME": rename_occurrence,
    "CAD.ASSEMBLY.DELETE.OCCURRENCE": delete_occurrence,
    "CAD.ASSEMBLY.GROUND": ground_component,
    "CAD.ASSEMBLY.SOLVE": solve_assembly,
    "CAD.ASSEMBLY.DOF": dof_report,
    "CAD.ASSEMBLY.JOINT.CREATE": create_joint,
    "CAD.ASSEMBLY.JOINT.EDIT": edit_joint,
    "CAD.ASSEMBLY.JOINT.REPAIR": repair_joint,
    "CAD.ASSEMBLY.JOINT.REMOVE": remove_joint,
    "CAD.ASSEMBLY.JOINT.QUERY": query_relations,
    "CAD.GROUP.ASSIGN": assign_group_detaching,
    "CAD.VISIBILITY.SET": set_visibility,
    "CAD.APPEARANCE.SET": set_appearance,
    "CAD.VISIBILITY.FACES": set_face_visibility,
    "CAD.DELETE": delete_objects,
    "CAD.COMPONENT.CREATE": create_component,
    "CAD.PART.METADATA.SET": set_part_metadata,
    "CAD.ASSEMBLY.EXPORT": export_assembly_bom,
}

# A8 (parity wave A): first-class mates, interference, patterns, replace, BOM, explode
# steps and native motion live beside this module and register through the same table.
from .assembly_mates import HANDLERS as _MATE_HANDLERS  # noqa: E402

HANDLERS.update(_MATE_HANDLERS)


__all__ = [
    "HANDLERS", "create_assembly", "insert_component", "ground_component",
    "solve_assembly", "create_joint", "edit_joint", "repair_joint", "remove_joint", "query_relations",
    "duplicate_occurrence", "independent_copy", "reparent_occurrence",
    "rename_occurrence", "delete_occurrence", "assign_group", "set_visibility", "delete_objects",
    "create_component", "set_appearance", "apply_appearance", "set_part_metadata",
    "export_assembly_bom", "FIDELITY_TAGS",
]
from .assembly_tools import HANDLERS as _TOOL_HANDLERS  # noqa: E402

HANDLERS.update(_TOOL_HANDLERS)

# H-7 (BUG-1614): a configuration of a part pinned per occurrence.
from .occurrence_config import HANDLERS as _OCCURRENCE_CONFIG_HANDLERS  # noqa: E402

HANDLERS.update(_OCCURRENCE_CONFIG_HANDLERS)

# B8 (parity wave B): in-context (top-down) editing with controlled sibling references (AS-10).
from .context_edit import HANDLERS as _CONTEXT_HANDLERS  # noqa: E402

HANDLERS.update(_CONTEXT_HANDLERS)

# D3 (parity wave D): drag-solve with collision check, flexible sub-assemblies, mass roll-up (AS-3, AS-6, AS-9).
from .assembly_review import HANDLERS as _REVIEW_HANDLERS  # noqa: E402

HANDLERS.update(_REVIEW_HANDLERS)
