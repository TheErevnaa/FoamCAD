# SPDX-License-Identifier: LGPL-2.1-or-later
"""One resolver for edits on a linked body (PLAN-027 C): ADR-DM-001 groups and assembly components.

Two kinds of instance show another body's shape:

- a **copy** in a Symmetry / Pattern group (``relation_group``): a Part::Mirroring or a pattern of the group's
  source. ADR-DM-001 point 2: an edit to any member is applied to every member.
- a **component**: an ``App::Link`` to a part. Lead decision (BUG-3686/3687/3882): a direct tool on a component
  face edits the component's source part, so every instance updates.

``resolve`` maps a pick on an instance (the object and its FaceN / EdgeN indices) to the same faces on the source.
The facade runs every edit through ``run`` (``Facade._run``), so the commit and a facade preview resolve alike;
the GUI's pick can call ``resolve`` for the same answer. After the edit, ``propagate`` points every instance at the
edited source: the group's copies, and every link to it. The new feature takes the source's place in the tree and
its visibility, so nothing new appears at the top level. All of it is one command, so it is one undo step.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from . import group_input
from . import relation_group as rg
from .bound_inputs import binding, warn_old_results

#: Ops whose result is an edit of their `base` (its new tip). Mirror, Pattern and the move ops are not: a copy or a
#: placement is not a new shape of the same body.
_EDIT_PREFIX = "DIRECT."
_NOT_EDITS = frozenset({"DIRECT.MOVE.BODY", "DIRECT.MOVE.COMPONENT", "DIRECT.SELECT", "DIRECT.SELECT.RULE",
                        "DIRECT.STACK.REORDER", "DIRECT.SUPPRESS",
                        # BUG-4180: the pieces are new bodies, not a new shape of the copy; redirected, the hidden
                        # source was split and the pattern stayed whole beside its pieces
                        "DIRECT.SPLIT.BODY"})
_CAD_EDITS = frozenset({"CAD.FILLET", "CAD.CHAMFER", "CAD.FILLET.VARIABLE", "CAD.SHELL"})
#: F-6-17: also edits of their `base`, whose parameters hold places in the frame of the instance (`_carry_places`).
_PLACED_EDITS = frozenset({"CAD.HOLE", "CAD.DRAFT"})
#: Ops that combine several bodies: the tool body is not an instance edit, so `base` is not redirected.
_NO_REDIRECT_PREFIX = ("DIRECT.COMBINE.",)
#: Features on a body that cannot be picked on a component. This list only gives the refusal before the work:
#: `refuse_replaced` refuses every other command that would take a body out of its assembly.
_ON_BODIES = frozenset({"CAD.PAD", "CAD.POCKET", "CAD.REVOLVE", "CAD.RIB", "CAD.BODY.MERGE", "CAD.WRAP",
                        "CAD.BOOLEAN.CUT", "CAD.BOOLEAN.FUSE", "CAD.BOOLEAN.COMMON"})

_REGION = "DIRECT.PULL.SKETCH_REGION"  # F-24-8: Join and Cut name the body

#: Matching tolerance for a face / edge found again on the source (mm, and relative for areas / lengths).
_TOL = 1e-4
_REL = 1e-6


def is_edit(command_id: str) -> bool:
    return (command_id.startswith(_EDIT_PREFIX) and command_id not in _NOT_EDITS) \
        or command_id in _CAD_EDITS or command_id in _PLACED_EDITS


# ------------------------------------------------------------------ pure geometry (unit-tested)


def mirror_point(point, base, normal):
    """`point` mirrored in the plane through `base` with `normal` (tuples)."""
    length = sum(n * n for n in normal) ** 0.5 or 1.0
    unit = [n / length for n in normal]
    side = sum((p - b) * u for p, b, u in zip(point, base, unit))
    return tuple(p - 2.0 * side * u for p, u in zip(point, unit))


def match_elements(picked, source, transforms) -> list:
    """For each picked signature, the 1-based index of the source element that some transform maps onto it.

    A signature is ``(centre, size)`` (centre of mass, area or length). `transforms` map a source point into the
    instance's frame. An element that no transform finds is None.
    """
    out = []
    for centre, size in picked:
        found = None
        for transform in transforms:
            for index, (s_centre, s_size) in enumerate(source, start=1):
                if abs(s_size - size) > _TOL + _REL * max(abs(size), 1.0):
                    continue
                moved = transform(s_centre)
                if sum((a - b) ** 2 for a, b in zip(moved, centre)) <= _TOL * _TOL:
                    found = index
                    break
            if found is not None:
                break
        out.append(found)
    return out


# ------------------------------------------------------------------ the resolver


@dataclass
class Redirect:
    """A pick on `instance` resolved to `source`: `params` are the command's parameters on the source."""

    kind: str  # "mirror" | "pattern" | "component"
    instance: object
    source: object
    params: dict
    instances: list = field(default_factory=list)


#: Keys that hold FaceN / EdgeN indices on `base` in ops the recorder table (facade.params.REFERENCES) leaves out
#: (Offset face, Shell, Replace face, Fill...): carried like the listed ones, never left pointing at the copy.
_INDEX_KEYS = ("faces", "seed", "edges", "face", "neutral_face")


def _index_keys(command_id: str) -> list[str]:
    from ..facade.params import REFERENCES  # noqa: PLC0415

    refs = REFERENCES.get(command_id) or {}
    listed = [key for key, form in refs.items() if form == ("index", "base")]
    return listed + [key for key in _INDEX_KEYS if key not in listed]


def _sigs(shape, key: str):
    elements = shape.Edges if key == "edges" else shape.Faces
    out = []
    for element in elements:
        centre = element.CenterOfMass
        out.append(((centre.x, centre.y, centre.z), element.Length if key == "edges" else element.Area))
    return out


def _indices(value) -> list[int] | None:
    if value is None:
        return None
    items = value if isinstance(value, (list, tuple)) else [value]
    try:
        return [int(str(v).replace("Face", "").replace("Edge", "")) for v in items]
    except ValueError:
        return None


def _as_given(value, found: list):
    """The indices `found` in the form `value` had: a list or one, numbers or "FaceN"."""
    items = value if isinstance(value, (list, tuple)) else [value]
    kind = next((k for k in ("Face", "Edge") if str(items[0]).startswith(k)), "") if items else ""
    found = [f"{kind}{n}" if kind else n for n in found]
    return found if isinstance(value, (list, tuple)) else found[0]


def _back(transform, point, free=False) -> tuple:
    """The source point that `transform` (a rigid motion or a mirror image) puts at `point`; `free`: a direction."""
    start = transform((0.0, 0.0, 0.0))
    axes = [[a - b for a, b in zip(transform(unit), start)] for unit in ((1.0, 0, 0), (0, 1.0, 0), (0, 0, 1.0))]
    rest = point if free else [p - s for p, s in zip(point, start)]
    return tuple(sum(a * r for a, r in zip(axis, rest)) for axis in axes)


def _carry_places(command_id: str, params: dict, instance, source, transform, element) -> None:
    """The places, directions and references of a hole or draft on `instance`, as they are on `source`.
    `element(kind, number)` finds an edge or face of the instance on the source."""
    if command_id not in _PLACED_EDITS:
        return
    from ..facade.envelope import Quantity  # noqa: PLC0415
    from .units import to_mm  # noqa: PLC0415

    def place(row):
        return [Quantity(v, "mm") for v in _back(transform, [to_mm(p) for p in row])]

    def reference(text):
        name, _dot, sub = str(text).partition(".")
        if name != instance.Name:
            return text
        kind = sub.rstrip("0123456789")
        if kind not in ("Face", "Edge"):
            raise ValueError(f"{text} could not be carried to {source.Label}; pick it on {source.Label}")
        return f"{source.Name}.{kind}{element(kind, int(sub[len(kind):]))}"

    if params.get("position") is not None:
        params["position"] = place(params["position"])
    if params.get("positions"):
        params["positions"] = [place(row) for row in params["positions"]]
    if params.get("up_to"):
        params["up_to"] = reference(params["up_to"])
    if params.get("from_edges"):
        params["from_edges"] = [dict(row, edge=reference(row["edge"])) for row in params["from_edges"]]
    if params.get("steps"):
        params["steps"] = [dict(row, faces=[element("Face", n) for n in _indices(row["faces"])],
                                neutral_face=element("Face", _indices(row["neutral_face"])[0]))
                           for row in params["steps"]]
    if params.get("pull_direction") is not None:
        from .draft_ext import pull_vector  # noqa: PLC0415

        pull = _vec(pull_vector(params["pull_direction"]))
        params["pull_direction"] = list(_back(transform, pull, free=True))
        if params.get("parting_height") is not None:
            height = to_mm(params["parting_height"])
            point = _back(transform, [height * p for p in pull])
            params["parting_height"] = Quantity(sum(a * b for a, b in zip(point, params["pull_direction"])), "mm")


def _vec(v):
    return (v.x, v.y, v.z)


def _mirror_transforms(copy):
    """Source point -> the copy. Part::Mirroring bakes the mirror image in world coordinates and then places it by
    its own Placement (BUG-4167: a copy turned by Move Body, as the tilted fixture row is, keeps that placement on
    top of the mirror; without it no picked face or edge was found on the source)."""
    base, normal = _vec(copy.Base), _vec(copy.Normal)
    placement = getattr(copy, "Placement", None)
    if placement is None or placement.isIdentity():
        return [lambda p: mirror_point(p, base, normal)]
    return [lambda p: _vec(placement.multVec(_vector(mirror_point(p, base, normal))))]


def _array_transforms(copy, source):
    """Source point -> each pattern copy, from the Draft array's own placement rules."""
    try:
        from draftobjects import array as draft_array  # noqa: PLC0415
    except ImportError:
        return []
    kind = getattr(copy, "ArrayType", None)
    pl = source.Placement
    if kind == "ortho":
        pls = draft_array.rect_placements(pl, copy.IntervalX, copy.IntervalY, copy.IntervalZ,
                                          copy.NumberX, copy.NumberY, copy.NumberZ)
    elif kind == "polar":
        pls = draft_array.polar_placements(pl, copy.Center, copy.Angle.Value, copy.NumberPolar, copy.Axis,
                                           getattr(copy, "IntervalAxis", None))
    elif kind == "circular":
        pls = draft_array.circ_placements(pl, copy.RadialDistance, copy.TangentialDistance, copy.Axis,
                                          copy.Center, copy.NumberCircles, copy.Symmetry)
    else:
        return []
    inverse = source.Shape.Placement.inverse()  # Draft takes the base shape out of its own placement
    out = []
    for placement in pls:
        whole = copy.Placement.multiply(placement).multiply(inverse)
        out.append(lambda p, m=whole: _vec(m.multVec(_vector(p))))
    return out


def _vector(p):
    import FoamApp  # noqa: PLC0415

    return FoamApp.Vector(*p)


def _component_source(link):
    from .instances import is_link, source_of  # noqa: PLC0415

    if not is_link(link):
        return None
    source = source_of(link)
    return None if source is link else source


def _link_leaves(link, source):
    """(leaf, subname through the link) of each shape the component shows: the source itself, or the bodies of an
    App::Part definition."""
    if getattr(source, "TypeId", "") != "App::Part":
        return [(source, "")]
    from .context_edit import _shape_objects  # noqa: PLC0415

    out = []
    for leaf in _shape_objects(source):
        chain, owner = [leaf.Name], leaf.getParentGeoFeatureGroup()
        while owner is not None and owner is not source:
            chain.insert(0, owner.Name)
            owner = owner.getParentGeoFeatureGroup()
        out.append((leaf, ".".join(chain) + "."))
    return out


#: BUG-3680 / BUG-3919: face edits that build a Direct Edit Stack node on their base. On the tip feature of a
#: PartDesign Body the node read the feature's shape, which is in the Body's own frame, so the result lost the
#: Body's placement (it jumped to the origin, or turned on its side). They are made on the Body, whose shape is
#: the tip's, face for face, where the Body is.
_BODY_FRAME_OPS = frozenset({"DIRECT.PULL.PLANAR", "DIRECT.PULL.CYLINDRICAL", "DIRECT.PULL.CONICAL",
                             "DIRECT.MOVE.FACE", "DIRECT.OFFSET.FACE", "DIRECT.PULL.EDGE_ROUND",
                             "DIRECT.FILL.HOLE", "DIRECT.FILL.FACE_SET", "DIRECT.FILL.ROUND", "DIRECT.SHELL"})


def _tip_body(instance, command_id: str, params: dict):
    """The PartDesign Body whose tip `instance` is, for a face edit made on the Body (see _BODY_FRAME_OPS)."""
    if command_id not in _BODY_FRAME_OPS:
        return None
    if command_id == "DIRECT.PULL.PLANAR":
        from ..direct.pull_result import has_options  # noqa: PLC0415

        if (params.get("result_policy") or "modify") != "modify" or has_options(params):
            return None  # Join / Cut / New body keep their in-Body path (pull_result, ISSUE-22)
    return body_of_tip(instance)


def body_of_tip(instance):
    """The PartDesign Body whose Tip `instance` is, else None. The Body's shape is the tip's placed in the world:
    the tip's own shape is in the Body's frame, so a face read from it is off in a moved or turned Body."""
    type_id = str(getattr(instance, "TypeId", ""))
    if not type_id.startswith("PartDesign::") or type_id == "PartDesign::Body":
        return None
    getter = getattr(instance, "getParentGeoFeatureGroup", None)
    body = getter() if getter is not None else None
    if getattr(body, "TypeId", "") != "PartDesign::Body" or getattr(body, "Tip", None) is not instance:
        return None
    return body


def resolve(doc, command_id: str, params: dict) -> Redirect | None:
    """The same edit on the source when `params["base"]` is a linked instance, else None.

    Raises ValueError with the reason when the instance is linked but the pick cannot be carried to its source.
    """
    if command_id.startswith(_NO_REDIRECT_PREFIX) or not is_edit(command_id):
        return None
    name = params.get("base")
    instance = doc.getObject(str(name)) if isinstance(name, str) and doc is not None else None
    if instance is None:
        return None
    keys = [k for k in _index_keys(command_id) if params.get(k) is not None]

    body = _tip_body(instance, command_id, params)
    if body is not None:
        moved = dict(params, base=body.Name)
        return resolve(doc, command_id, moved) or Redirect("body", instance, body, moved)

    component = _component_source(instance)
    if component is not None:
        from .assembly_scale import is_lightweight, lightweight_text  # noqa: PLC0415

        if is_lightweight(instance):
            raise ValueError(lightweight_text([instance], "refer"))
        source_doc = getattr(component, "Document", doc)
        if source_doc is not doc:
            raise ValueError(f"{instance.Label} shows part {component.Label} of {file_label(source_doc)}; nothing was "
                             f"changed. Right-click {instance.Label} and choose Open Part to edit the part in its own "
                             "file (Edit in Context edits a part stored in this document)")
        leaves = _link_leaves(instance, component)
        if len(leaves) == 1 and leaves[0][1] == "":
            new = dict(params, base=component.Name)
            if command_id in _PLACED_EDITS:
                _carry_places(command_id, new, instance, component, _motion(instance.Shape, component),
                              lambda _kind, number: number)
            return Redirect("component", instance, component, new, _links_to(doc, component))
        return _redirect_leaf(doc, command_id, params, instance, component, leaves, keys)

    group = rg.group_of(instance)
    source = rg.source_of(instance) if group is not None else None
    if source is None or rg.group_of(source) is not group:
        return None  # not a linked copy: a source, a plain body, or a copy moved out of its group
    kind = rg.relation(group)
    transforms = (_mirror_transforms(instance) if instance.TypeId == "Part::Mirroring"
                  else _array_transforms(instance, source))
    new = dict(params, base=source.Name)
    used = transforms[0] if transforms else None
    for key in keys:
        wanted = _indices(params[key])
        if wanted is None or not transforms:
            raise ValueError(f"{instance.Label} is a linked {kind} copy of {source.Label}, and its picked "
                             f"{key} could not be carried to the source")
        sigs = _sigs(instance.Shape, key)
        picked = [sigs[i - 1] for i in wanted if 1 <= i <= len(sigs)]
        found = match_elements(picked, _sigs(source.Shape, key), transforms)
        if len(picked) != len(wanted) or None in found:
            raise ValueError(f"{instance.Label} is a linked {kind} copy of {source.Label}: the source has no "
                             f"match for the picked {key} (made where copies meet); pick on {source.Label}")
        new[key] = _as_given(params[key], found)
        used = next((t for t in transforms if None not in match_elements(picked, _sigs(source.Shape, key), [t])), used)

    def element(name, number):
        key = "edges" if name == "Edge" else "faces"
        found = match_elements([_sigs(instance.Shape, key)[number - 1]], _sigs(source.Shape, key), transforms)[0]
        if found is None:
            raise ValueError(f"{instance.Label} is a linked {kind} copy of {source.Label}: {name}{number} is not on "
                             f"the source; pick it on {source.Label}")
        return found

    if used is not None:
        _carry_places(command_id, new, instance, source, used, element)
    # BUG-5209: a pattern of a pattern: on to the body all of them come from
    deeper = resolve(doc, command_id, new)
    if deeper is not None and deeper.kind != "body":
        source, new = deeper.source, deeper.params
    return Redirect(kind, instance, source, new, [m for m in group.Group if m is not source])


def _motion(shown, source):
    """Source point -> the component: `shown` is the source's shape as the component places it."""
    whole = shown.Placement.multiply(source.Shape.Placement.inverse())
    return lambda p: _vec(whole.multVec(_vector(p)))


def _redirect_leaf(doc, command_id, params, link, component, leaves, keys):
    """A component that shows several bodies (an App::Part): the body the pick is on, by geometry."""
    import Part  # noqa: PLC0415

    if not keys:
        raise ValueError(f"{link.Label} shows the bodies of part {component.Label}; pick a face on one of them")
    whole = Part.getShape(link, "", needSubElement=False, transform=True)
    for leaf, sub in leaves:
        through = Part.getShape(link, sub, needSubElement=False, transform=True)
        new, ok = dict(params, base=leaf.Name), True
        for key in keys:
            wanted = _indices(params[key])
            sigs = _sigs(whole, key)
            picked = [sigs[i - 1] for i in wanted or () if 1 <= i <= len(sigs)]
            found = match_elements(picked, _sigs(through, key), [lambda p: p])
            if not picked or len(picked) != len(wanted) or None in found:
                ok = False
                break
            new[key] = _as_given(params[key], found)
        if ok:
            def element(kind, number, through=through):
                key = "edges" if kind == "Edge" else "faces"
                return match_elements([_sigs(whole, key)[number - 1]], _sigs(through, key), [lambda p: p])[0]

            if command_id in _PLACED_EDITS:
                _carry_places(command_id, new, link, leaf, _motion(through, leaf), element)
            return Redirect("component", link, leaf, new, _links_to(doc, component))
    raise ValueError(f"the picked faces of {link.Label} are not on one body of part {component.Label}")


def _links_to(doc, source) -> list:
    from .instances import is_link, source_of  # noqa: PLC0415

    return [o for o in getattr(doc, "Objects", ()) if is_link(o) and source_of(o) is source]


# ------------------------------------------------------------------ after the edit


def _new_tip(created, source):
    from ..direct.stack import base_object  # noqa: PLC0415

    tip = None
    for obj in created:
        if base_object(obj) is source:
            tip = obj
    if tip is None:
        # BUG-3549: a result that does not hold its body in `Base` -- a Shell (Part::Thickness links it in `Faces`)
        # or an open shell's Cut of created helpers -- is the last created solid built on `source`.
        for obj in created:
            solid = getattr(getattr(obj, "Shape", None), "Solids", None)
            if solid and source in (getattr(obj, "OutListRecursive", None) or ()):
                tip = obj
    return tip


def repoint(source, tip, doc, warnings=None) -> tuple[list, list]:
    """Point every instance of `source` at `tip`: (copies of its group, links). `tip` takes `source`'s place. An
    instance `tip` itself is made of stays: it would be made of itself."""
    from . import joint_data  # noqa: PLC0415

    copies, links = [], []
    parts = getattr(tip, "OutListRecursive", None) or ()
    follow_source = getattr(joint_data, "follow_source", None)  # PLAN-038 F-6-16: the joints' faces
    group = rg.group_of(source)
    if group is not None:
        members = list(group.Group)
        group.Group = [tip if m is source else m for m in members if m is not tip]
        for member in members:
            name = rg.copy_link(member)
            if member is not source and member is not tip and member not in parts and name and getattr(member, name, None) is source:
                setattr(member, name, tip)
                copies.append(member)
    from .instances import is_link  # noqa: PLC0415

    for obj in list(getattr(doc, "Objects", ())):
        if is_link(obj) and getattr(obj, "LinkedObject", None) is source and obj not in parts:
            obj.LinkedObject = tip
            if follow_source is not None:
                follow_source(obj, source.Shape, tip.Shape, warnings if warnings is not None else [])
            links.append(obj)
    return copies, links


def _assembly_of(obj):
    """The assembly `obj` is a component of (through its groups), else None."""
    from .assembly_export import is_assembly  # noqa: PLC0415

    seen, pending = set(), list(getattr(obj, "InList", ()) or ())
    while pending:
        parent = pending.pop()
        if id(parent) in seen:
            continue
        seen.add(id(parent))
        if is_assembly(parent):
            return parent
        pending.extend(getattr(parent, "InList", ()) or ())
    return None


def refuse_components(doc, command_id: str, params: dict) -> None:
    """BUG-3882: Scale and Combine do not edit a part through its assembly component.

    They build a new top-level body from the component's shape and hide the component: the result left the
    assembly, its joints kept pointing at the hidden component, and the part (in its file or in this document)
    did not change. Raises ValueError naming the component and the way to edit its part (D17)."""
    from .assembly_export import is_occurrence  # noqa: PLC0415

    keys, tool = {SCALE: (("target",), "Scale"), _REGION: (("target_body",), "Pull"),
                  **dict.fromkeys(_ON_BODIES, (("base",), "This tool"))}.get(
        command_id, (("base", "tool", "tools"), "Combine"))
    for key in keys:
        raw = params.get(key)
        for name in [raw] if isinstance(raw, str) else list(raw or ()):
            obj = doc.getObject(str(name)) if isinstance(name, str) else None
            assembly = _assembly_of(obj) if obj is not None and is_occurrence(obj) else None
            if assembly is None:
                continue
            _refuse_component(doc, obj, assembly, tool)


def _refuse_component(doc, obj, assembly, tool: str) -> None:
    from .assembly_scale import definition  # noqa: PLC0415

    part = definition(obj, load=False)
    part_doc = getattr(part, "Document", None)
    if part is not None and part_doc is not doc:
        how = (f"Right-click {obj.Label} and choose Open Part to edit part {part.Label} in its own file "
               f"({file_label(part_doc)})")
    else:
        how = f"Double-click {obj.Label} to edit its part in context"
    raise ValueError(f"{obj.Label} is a component of {assembly.Label}; {tool} changes bodies, not components, "
                     f"so nothing was changed. {how}")


def refuse_replaced(ctx, link) -> None:
    """F-6-17: a command that built a body from an assembly component and hid the component is refused whatever its
    name: the body is outside the assembly, and the part did not change."""
    assembly = _assembly_of(link)
    if assembly is None:
        return
    from .handlers import GeometryError  # noqa: PLC0415

    try:
        _refuse_component(ctx.document, link, assembly, "This tool")
    except ValueError as exc:
        raise GeometryError(f"{ctx.command.command_id}: {exc}") from None


def _refuse_used_up(ctx, links) -> None:
    """F-24-8: the same for a component that the command found itself (the body a sketch is drawn on), of those shown
    before it: one that a new solid is built on and that is hidden now."""
    if not links:
        return
    doc = ctx.document
    created = [doc.getObject(ref.identifier) for ref in ctx.created if ref.kind == "object"]
    solids = {o.Name for o in created if o is not None and o.TypeId != "App::Link"  # an inserted component builds nothing
              and getattr(getattr(o, "Shape", None), "Solids", None)}
    for link in links if solids else ():
        if not link.Visibility and solids & {o.Name for o in link.InListRecursive}:
            refuse_replaced(ctx, link)


#: F-22-14: commands that read the shape of what they are given...
_READS_SHAPE = ("CAD.", "CFD.", "DIRECT.", "PREP.")
#: ...except those that only change how it is shown, listed or arranged, and those that say so themselves.
_READS_NO_SHAPE = (
    "CAD.APPEARANCE.", "CAD.ASSEMBLY.", "CAD.BATCH", "CAD.BIM.CLASSIFICATION", "CAD.BIM.ELEMENT.", "CAD.BIM.HIERARCHY",
    "CAD.BIM.IFC_", "CAD.BIM.LEVEL", "CAD.BIM.SECTION_PLANE", "CAD.CAMERA.", "CAD.CLEARANCE", "CAD.COMPARE.",
    "CAD.COMPONENT.", "CAD.CONTEXT.REPAIR", "CAD.CONTEXT.UPDATE", "CAD.CONTEXT.WHERE_USED", "CAD.DELETE", "CAD.DISPLAY.",
    "CAD.FEATURE.", "CAD.GROUP.", "CAD.HISTORY.", "CAD.INTERFERENCE", "CAD.LAYOUT.", "CAD.MATERIAL.", "CAD.MEASURE",
    "CAD.OBJECT.", "CAD.PART.", "CAD.REFERENCE.", "CAD.RELATION.", "CAD.SCENE.", "CAD.SPREADSHEET.", "CAD.VISIBILITY.",
    "DIRECT.SELECT", "DIRECT.STACK.")
#: ...and those that move or repeat a component: it stays lightweight, its copies are too.
_ON_COMPONENTS = ("CAD.MIRROR", "CAD.PATTERN.", "DIRECT.MOVE.")
_NAMES_NO_SHAPE = frozenset({"name", "label", "title", "assembly", "body", "parent"})


def refuse_boxes(ctx) -> None:
    """F-22-14: nothing is built from, cut with or checked on the box that a lightweight component shows."""
    command_id = ctx.command.command_id
    if not command_id.startswith(_READS_SHAPE) or command_id.startswith(_READS_NO_SHAPE):
        return
    from .assembly_export import is_occurrence, stand_ins  # noqa: PLC0415
    from .assembly_scale import lightweight_text  # noqa: PLC0415

    doc, found = ctx.document, []

    def look(value):
        if isinstance(value, str):
            obj = doc.getObject(value)
            if obj is None:  # LC.Face1, Asm.LC.Face1
                obj = next((o for o in map(doc.getObject, reversed(value.split("."))) if o is not None), None)
            if obj is not None and obj not in found:
                found.append(obj)
        elif isinstance(value, dict):
            for item in value.values():
                look(item)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                look(item)

    for key, value in ctx.command.params.items():
        if key in _NAMES_NO_SHAPE:
            continue
        if key in ("base", "objects", "target") and command_id.startswith(_ON_COMPONENTS):
            names = [value] if isinstance(value, str) else value if isinstance(value, (list, tuple)) else ()
            if all(is_occurrence(doc.getObject(str(name))) for name in names):
                continue
        look(value)
    light = stand_ins(found)[0] if found else []
    if light:
        from .handlers import GeometryError  # noqa: PLC0415

        raise GeometryError(f"{command_id}: {lightweight_text(light, 'build')}")


def run(ctx, handler) -> None:
    """Run `handler` for ctx's command with the instance resolved to its source, then update every instance."""
    doc = ctx.document
    command_id = ctx.command.command_id
    if hasattr(doc, "getObject") and (command_id == SCALE or command_id in _ON_BODIES
                                      or (command_id == _REGION
                                          and ctx.command.params.get("result_policy") in ("join", "cut"))
                                      or command_id.startswith(_NO_REDIRECT_PREFIX)):
        try:
            refuse_components(doc, command_id, dict(ctx.command.params))
        except ValueError as exc:
            from .handlers import GeometryError  # noqa: PLC0415

            raise GeometryError(f"{command_id}: {exc}") from None
    links = [o for o in doc.findObjects("App::Link") if o.Visibility] if hasattr(doc, "findObjects") else []
    if hasattr(doc, "getObject"):
        refuse_boxes(ctx)
    ctx.command, whole = group_input.members(doc, ctx.command)  # a Symmetry / Pattern group stands for its members
    group_input.bodies(ctx)
    with binding(ctx):  # F-21-1: inputs held in different parts
        _run(ctx, handler, whole)
    _refuse_used_up(ctx, links)
    warn_old_results(ctx)


def _run(ctx, handler, whole=()) -> None:
    doc, command_id = ctx.document, ctx.command.command_id
    if command_id == SCALE and hasattr(doc, "getObject"):
        _run_scale(ctx, handler, whole)
        return
    if command_id == MOVE_BODY and hasattr(doc, "getObject"):
        _run_move(ctx, handler)
        return
    if not hasattr(doc, "getObject") or not is_edit(command_id):
        handler(ctx)
        return
    try:
        redirect = resolve(doc, command_id, dict(ctx.command.params))
    except ValueError as exc:
        from .handlers import GeometryError  # noqa: PLC0415

        raise GeometryError(f"{command_id}: {exc}") from None
    if redirect is not None:
        ctx.command = replace(ctx.command, params=redirect.params)
    shown = {o.Name: bool(getattr(o, "Visibility", True)) for o in getattr(doc, "Objects", ())}
    handler(ctx)
    propagate(ctx, shown)


def join_members(doc, command_id: str, params: dict, later) -> tuple[dict, list]:
    """BUG-4747: a batch holds one step per picked body, and two of the bodies can show one source (a box and its
    mirror copy, two components of one part). Their picks are one edit of that source: made one after the other, the
    second would read its face numbers off a body the first has already changed.

    `later` is the (id, operation, params) of the edits that directly follow. Returns the parameters to run with and
    the ids of the later steps they now include. Raises GeometryError when a later step asks another edit of the
    same source, which cannot be joined."""
    if not hasattr(doc, "getObject") or not is_edit(command_id):
        return params, []

    def on_source(operation, given):
        try:
            redirect = resolve(doc, operation, dict(given))
        except ValueError:
            return None  # said at that step's own turn
        return redirect.params if redirect is not None else given

    first = on_source(command_id, params)
    keys, joined = _index_keys(command_id), []

    def rest(given):
        return {k: v for k, v in given.items() if k != "name" and not (k in keys and isinstance(v, (list, tuple)))}

    for step, operation, given in later:
        if given.get("base") == params.get("base"):
            continue  # the same body again: its edits follow each other, as single commands do
        other = on_source(operation, given)
        if first is None or other is None or other.get("base") is None or other["base"] != first.get("base"):
            continue
        picks, more = ({k: _indices(p[k]) for k in keys if isinstance(p.get(k), (list, tuple))} for p in (first, other))
        if (operation != command_id or rest(other) != rest(first) or picks.keys() != more.keys()
                or None in (*picks.values(), *more.values())):
            from .handlers import GeometryError  # noqa: PLC0415

            label = doc.getObject(first["base"]).Label
            raise GeometryError(f"{command_id}: {doc.getObject(params['base']).Label} and "
                                f"{doc.getObject(given['base']).Label} are linked and both show {label}, and different "
                                f"edits were asked of them; nothing was changed. Make the edits one after the other")
        first = dict(first, **{k: list(dict.fromkeys(picks[k] + more[k])) for k in picks})
        joined.append(step)
    return (first, joined) if joined else (params, [])


def links_left(group, parts, shown: dict) -> bool:
    """Whether a result made of `parts` leaves a member of `group` out, or took the only one on screen (a pattern)."""
    seen = [m for m in group.Group if shown.get(m.Name, True)]
    return len(seen) < 2 or any(m not in parts for m in seen)


def follow_result(ctx, source, result, shown: dict) -> None:
    """F-6-17: every instance of `source` that still shows it shows `result`, whatever command made that."""
    doc = ctx.document
    part, part_links = _definition(source, doc)
    outside = bool(part_links) and part not in result.InListRecursive
    parts = result.OutListRecursive
    group = rg.group_of(source)
    if group is not None and not links_left(group, parts, shown):
        group = None  # a mirrored pair used whole (group_input.bodies): no member is left to follow
    if outside or group is not None or any(link not in parts for link in _links_to(doc, source)):
        _follow(ctx, source, result, shown)


def propagate(ctx, shown: dict) -> None:
    if ctx.command.command_id in _PLACED_EDITS:
        return  # a hole's result is the Body it makes: facade.succession knows it and calls `follow_result`
    doc = ctx.document
    created = [doc.getObject(ref.identifier) for ref in ctx.created if ref.kind == "object"]
    created = [o for o in created if o is not None]
    name = ctx.command.params.get("base")
    source = doc.getObject(str(name)) if isinstance(name, str) else None
    tip = _new_tip(created, source) if source is not None else None
    if tip is None:
        return
    _follow(ctx, source, tip, shown)


def members_shown(copies, source_shown: bool) -> int:
    """BUG-4178: the bodies on screen that follow an edit of a group's source: every element of a pattern copy
    (a Draft array's ``Count``, which includes the source's own place; the source is hidden behind it), one per
    other copy (a mirror), and the source when it is shown. Counting objects said 2 for a 4-element pattern."""
    return sum(max(1, int(getattr(copy, "Count", 0) or 0)) for copy in copies) + (1 if source_shown else 0)


def _copies_of(copies, doc) -> list:
    """BUG-5209: the copies made from `copies` (a pattern of a pattern), nearest first."""
    out, known = [], list(copies)
    for made in known:
        more = [o for o in made.InList if rg.source_of(o) is made and o not in known and doc.getObject(o.Name) is o]
        known += more  # read on as it grows
        out += more
    return out


def _follow(ctx, source, tip, shown: dict) -> None:
    """Every instance of `source` shows `tip` now; `tip` takes `source`'s place and visibility."""
    from ..facade.envelope import EntityRef  # noqa: PLC0415
    from ..facade.result_names import BODY_LABEL  # noqa: PLC0415
    from .handlers import _recompute  # noqa: PLC0415

    doc = ctx.document
    copies, links = repoint(source, tip, doc, ctx.warnings)
    part, part_links = (source, links) if links else _definition(source, doc)
    if part_links and not links:
        _join_definition(ctx, part, source, tip)
    if not copies and not part_links:
        return
    try:
        tip.Visibility = shown.get(source.Name, True)
        source.Visibility = False
    except Exception:  # noqa: BLE001 - display state never fails an edit
        pass
    later = _copies_of(copies, doc)
    for obj in copies + later + links:
        _recompute(ctx, obj)
        ref = EntityRef("object", obj.Name)
        if ref not in ctx.modified:
            ctx.modified.append(ref)
    group = rg.group_of(tip)
    if copies and group is not None:
        count = members_shown(copies, shown.get(source.Name, True))
        if later:  # a pattern of a pattern: the bodies on screen
            count = sum(len(m.Shape.Solids) for m in group.Group if m.Visibility)
        ctx.warnings.append(f"Applied to the {count} linked members of {group.Label}")
    if part_links:
        # an edit that named its result labelled the replaced body "<name> original"
        label = (getattr(part, BODY_LABEL, None) or [part.Label])[0]
        ctx.warnings.append(f"Edited part {label} ({len(part_links)} instances)")


#: D23 (owner 2026-11-24): CAD.SCALE on a member of a Symmetry / Pattern group scales the group's source about the
#: chosen centre and the copies re-derive from it (ADR-DM-001 point 2). With `copy` (Keep original) it makes an
#: independent scaled body and the group is not touched.
SCALE = "CAD.SCALE"


def scale_targets(doc, params: dict, whole=()) -> tuple[dict, list] | None:
    """(params with each group member's target replaced by its group source, those sources), or None when no target
    is in a relation group or `copy` is set. A group picked twice (source and copy) is scaled once. A target in
    `whole` stands for its whole pattern (BUG-5200): the pattern itself is scaled, its spacing too."""
    if params.get("copy"):
        return None
    raw = params.get("target")
    names = [raw] if isinstance(raw, str) else list(raw or ())
    targets, sources = [], []
    for name in names:
        obj = doc.getObject(str(name))
        group = rg.group_of(obj) if obj is not None and name not in whole else None
        source = rg.group_source(group) if group is not None else None
        if source is not None and source not in sources:
            sources.append(source)
        target = source.Name if source is not None else str(name)
        if target not in targets:
            targets.append(target)
    if not sources:
        return None
    return dict(params, target=targets[0] if isinstance(raw, str) else targets), sources


def _run_scale(ctx, handler, whole=()) -> None:
    """D23: scale the group sources, then point every copy at its source's scaled body (one command, one undo)."""
    doc = ctx.document
    found = scale_targets(doc, dict(ctx.command.params), whole)
    if found is None:
        handler(ctx)
        return
    params, sources = found
    ctx.command = replace(ctx.command, params=params)
    shown = {o.Name: bool(getattr(o, "Visibility", True)) for o in getattr(doc, "Objects", ())}
    handler(ctx)
    results = {row["source"]: row["result"] for artifact in getattr(ctx, "artifacts", ())
               if getattr(artifact, "kind", "") == "scale_report" for row in artifact.payload.get("targets", ())}
    for source in sources:
        tip = doc.getObject(results.get(source.Name, ""))
        if tip is not None:
            _follow(ctx, source, tip, shown)


#: BUG-4282: Move Body on a linked mirror copy (ADR-DM-001 point 2) moves the group's source so that the copy lands
#: where it was asked and stays its mirror image; the other members follow. BUG-4286: the same for a pattern copy (a
#: Draft array) when the move can be made by moving the source; otherwise it is refused. A move with `copy` makes
#: independent bodies and is left alone.
MOVE_BODY = "DIRECT.MOVE.BODY"


def _matmul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def mirror_matrix(base, normal):
    """The 4x4 reflection in the plane through `base` with `normal` (rows)."""
    length = sum(n * n for n in normal) ** 0.5 or 1.0
    n = [v / length for v in normal]
    d = sum(b * u for b, u in zip(base, n))
    return [[(1.0 if i == j else 0.0) - 2.0 * n[i] * n[j] for j in range(3)] + [2.0 * d * n[i]] for i in range(3)] \
        + [[0.0, 0.0, 0.0, 1.0]]


def mirrored_motion(local, base, normal):
    """The rigid motion of the source that moves its mirror image by `local` (4x4 rows): M . local . M."""
    m = mirror_matrix(base, normal)
    return _matmul(_matmul(m, local), m)


def _linked_mirror(obj) -> bool:
    if obj is None or getattr(obj, "TypeId", "") != "Part::Mirroring":
        return False
    group = rg.group_of(obj)
    source = rg.source_of(obj) if group is not None else None
    return source is not None and rg.group_of(source) is group


def _linked_pattern(obj) -> bool:
    if obj is None or getattr(obj, "TypeId", "") == "Part::Mirroring":
        return False
    group = rg.group_of(obj)
    source = rg.source_of(obj) if group is not None else None
    return source is not None and rg.group_of(source) is group


def _invert(m):
    """The inverse of a rigid 4x4 motion (rows)."""
    r = [[m[j][i] for j in range(3)] for i in range(3)]
    t = [-sum(r[i][k] * m[k][3] for k in range(3)) for i in range(3)]
    return [r[i] + [t[i]] for i in range(3)] + [[0.0, 0.0, 0.0, 1.0]]


def pattern_motion(delta, array, steps):
    """BUG-4286: the motion of a pattern's source that moves the whole pattern by `delta` (world, 4x4 rows), or None.

    A Draft array places copy i of its source S at A . G_i . S (A the array's own placement, G_i the pattern step:
    a shift for a linear pattern, a turn about the pattern axis for a circular one). Moving S by L moves copy i by
    A . G_i . L . G_i^-1 . A^-1, which is `delta` for every copy only when L = A^-1 . delta . A and L commutes with
    every step: any shift of a linear pattern, a shift along or a turn about the axis of a circular one."""
    motion = _matmul(_matmul(_invert(array), delta), array)
    for step in steps:
        a, b = _matmul(step, motion), _matmul(motion, step)
        if any(abs(a[i][j] - b[i][j]) > _TOL for i in range(3) for j in range(4)):
            return None
    return motion


def _pattern_steps(array) -> list | None:
    """The steps G_i of a pattern copy (4x4 rows), from its own placement rules, or None for a pattern whose steps
    change when the source moves (path, point, up-to, driven)."""
    import json  # noqa: PLC0415

    import FoamApp  # noqa: PLC0415

    try:
        from draftobjects import array as draft_array  # noqa: PLC0415
    except ImportError:
        return None
    kind = getattr(array, "ArrayType", None)
    axis, center = getattr(array, "Axis", None), getattr(array, "Center", None)
    reference = getattr(array, "AxisReference", None)
    if reference is not None and hasattr(reference, "Placement"):
        axis, center = reference.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1)), reference.Placement.Base
    identity = FoamApp.Placement()
    if type(getattr(array, "Proxy", None)).__name__ == "ShapePattern":
        # a feature pattern with options (pattern_ext): world steps. An up-to reference or a driven layout changes
        # with the source (its count or points), so only a plain linear or circular one maps
        link = getattr(array, "Reference", None)
        if (link and link[0] is not None) or json.loads(array.Spec).get("kind") not in ("linear", "circular"):
            return None
        pls = [identity] + list(array.Proxy._placements(array, None, None))
    elif kind == "ortho":
        pls = draft_array.rect_placements(identity, array.IntervalX, array.IntervalY, array.IntervalZ,
                                          array.NumberX, array.NumberY, array.NumberZ)
    elif kind == "polar":
        pls = draft_array.polar_placements(identity, center, array.Angle.Value, array.NumberPolar, axis,
                                           getattr(array, "IntervalAxis", None))
    elif kind == "circular":
        pls = draft_array.circ_placements(identity, array.RadialDistance, array.TangentialDistance, axis, center,
                                          array.NumberCircles, array.Symmetry)
    else:
        return None
    return [_rows(placement.toMatrix()) for placement in pls]


def _refuse_pattern_move(member, source) -> None:
    from .handlers import GeometryError  # noqa: PLC0415

    kind = getattr(member, "ArrayType", "")
    if kind == "ortho":
        how = "A linear pattern moves with its source by a shift; a turn would change the pattern's rows"
    elif kind in ("polar", "circular"):
        how = ("A circular pattern moves with its source only along its axis or turned about its axis; any other "
               "move would put the copies off the pattern's circle")
    else:
        how = f"{member.Label} is not a linear or circular pattern, so its placements cannot be worked back"
    raise GeometryError(f"{MOVE_BODY}: {member.Label} is a linked pattern of {source.Label}, and this move cannot "
                        f"be made by moving {source.Label}; nothing was moved. {how}. Move {source.Label} itself, "
                        f"or take {member.Label} out of its group to move it alone")


def _rows(matrix):
    return [[getattr(matrix, f"A{i}{j}") for j in range(1, 5)] for i in range(1, 5)]


def _move_member(member, delta):
    """Move `member` by the world motion `delta` (a Placement); a linked mirror copy passes it on to its source,
    mirrored, so the copy's shape moves by `delta`. Returns the object whose Placement changed."""
    import FoamApp  # noqa: PLC0415

    if _linked_mirror(member):
        source = rg.source_of(member)
        placement = member.Placement
        local = placement.inverse().multiply(delta).multiply(placement)
        if plane_moves_with(member, source):
            # the mirror plane is a face of the source: moving the source carries the plane, so the image moves
            # by the source's own motion, not by its mirror
            return _move_member(source, local)
        moved = mirrored_motion(_rows(local.toMatrix()), _vec(member.Base), _vec(member.Normal))
        return _move_member(source, FoamApp.Placement(FoamApp.Matrix(*sum(moved, []))))
    if _linked_pattern(member):
        source = rg.source_of(member)
        steps = _pattern_steps(member)
        moved = pattern_motion(_rows(delta.toMatrix()), _rows(member.Placement.toMatrix()), steps)             if steps is not None else None
        if moved is None:
            _refuse_pattern_move(member, source)
        return _move_member(source, FoamApp.Placement(FoamApp.Matrix(*sum(moved, []))))
    type_id = str(getattr(member, "TypeId", ""))
    if type_id.startswith("PartDesign::") and type_id != "PartDesign::Body":
        from .handlers import GeometryError  # noqa: PLC0415

        raise GeometryError(f"{MOVE_BODY}: the linked copies are made from {member.Label}, a feature inside a Body, which "
                            f"has no placement of its own to move; nothing was moved. Move the Body, or take the "
                            f"copy out of its group to move it alone")
    member.Placement = delta.multiply(member.Placement)
    return member


def plane_moves_with(copy, source) -> bool:
    """Whether `copy`'s mirror plane is taken from `source` (a face of it, or of the Body it is the tip of)."""
    plane = getattr(copy, "MirrorPlane", None)
    obj = plane[0] if isinstance(plane, (list, tuple)) and plane else plane
    return obj is not None and (obj is source or obj is body_of_tip(source))


def _run_move(ctx, handler) -> None:
    """BUG-4282 / BUG-4286: run the move on the copy, then hand that motion to the source and put the copy back."""
    import FoamApp  # noqa: PLC0415

    from ..facade.envelope import EntityRef  # noqa: PLC0415
    from .handlers import _recompute  # noqa: PLC0415

    doc = ctx.document
    params = ctx.command.params
    name = params.get("base", params.get("target"))
    copy = doc.getObject(name) if isinstance(name, str) else None
    if params.get("copy") or not (_linked_mirror(copy) or _linked_pattern(copy)):
        handler(ctx)
        return
    before = FoamApp.Placement(copy.Placement)
    handler(ctx)
    delta = copy.Placement.multiply(before.inverse())
    if delta.isIdentity():
        return
    copy.Placement = before
    moved = _move_member(copy, delta)
    group = rg.group_of(copy)
    for obj in [moved] + [m for m in group.Group if m is not moved]:
        _recompute(ctx, obj)
        ref = EntityRef("object", obj.Name)
        if ref not in ctx.modified:
            ctx.modified.append(ref)
    ctx.warnings.append(f"Moved {moved.Label}, the source of {group.Label}; the {len(group.Group)} linked members "
                        f"follow, so {copy.Label} is where it was asked and stays "
                        f"{'its mirror image' if _linked_mirror(copy) else 'its pattern'}")


def file_label(document) -> str:
    """How a document is named in a message: its file, else its label."""
    path = str(getattr(document, "FileName", "") or "")
    return path.replace("\\", "/").rsplit("/", 1)[-1] or str(getattr(document, "Label", "") or document.Name)


def current_body(source):
    """The body that stands for `source` after edits in its own file: an edit that replaces a body records its result
    on it (`facade.result_names`)."""
    from ..facade.result_names import BODY_LABEL  # noqa: PLC0415

    seen = set()
    while BODY_LABEL in (getattr(source, "PropertiesList", None) or ()) and source.Name not in seen:
        seen.add(source.Name)
        results = [source.Document.getObject(name) for name in getattr(source, BODY_LABEL)[1:]]
        results = [obj for obj in results if obj is not None]
        if len(results) != 1:
            break
        source = results[0]
    return source


#: Hidden on a link that followed its part to a new body: the part's file, then the names of the bodies it showed
#: before, oldest first. An undo in the part's file deletes the new body and clears the link.
FOLLOWED = "FoamCADFollowed"


def stored_file(link, prop="LinkedObject") -> str:
    """The absolute path of the file a link's part is stored in, read from the link itself ('' for this document)."""
    import io  # noqa: PLC0415
    import os  # noqa: PLC0415
    import zipfile  # noqa: PLC0415
    from xml.etree import ElementTree  # noqa: PLC0415

    with zipfile.ZipFile(io.BytesIO(bytes(link.dumpPropertyContent(prop)))) as content:
        xlink = ElementTree.fromstring(content.read("Persistence.xml")).find("XLink")
    path = xlink.get("file", "") if xlink is not None else ""
    return os.path.abspath(os.path.join(os.path.dirname(link.Document.FileName), path)) if path else ""


def _earlier_body(link):
    """The body a link showed before its present one was undone in the part's file, or None."""
    import os  # noqa: PLC0415
    from .assembly_operations import _open_documents  # noqa: PLC0415

    recorded = getattr(link, FOLLOWED, None)
    if not recorded:
        return None
    paths = {os.path.normcase(os.path.abspath(path)) for path in (stored_file(link), recorded[0]) if path}
    for doc in _open_documents():
        if doc.FileName and os.path.normcase(os.path.abspath(doc.FileName)) in paths:
            return next((obj for name in reversed(recorded[1:]) if (obj := doc.getObject(name)) is not None), None)
    return None


def follow_files(ctx, links) -> bool:
    """D17: point each of `links` at the current body of its part, when the part was edited in another file. True
    when one changed."""
    from ..facade.envelope import EntityRef  # noqa: PLC0415
    from . import joint_data  # noqa: PLC0415
    from .handlers import _recompute  # noqa: PLC0415

    followed = False
    for link in links:
        source = getattr(link, "LinkedObject", None) or _earlier_body(link)
        if source is None or source.Document is link.Document:
            continue
        current = current_body(source)
        if current is not link.LinkedObject:
            if FOLLOWED not in link.PropertiesList:
                link.addProperty("App::PropertyStringList", FOLLOWED, "FoamCAD", "Earlier bodies of the part shown", 8)
                link.setEditorMode(FOLLOWED, 2)
            earlier = [name for name in getattr(link, FOLLOWED)[1:] if name not in (source.Name, current.Name)]
            setattr(link, FOLLOWED, [source.Document.FileName] + earlier + [source.Name])
            shown = link.LinkedObject
            link.LinkedObject = current
            if shown is not None:  # PLAN-038 F-6-16: its joints stay on their faces
                link.recompute()  # until then a link to another file answers with the body it showed before
                joint_data.follow_source(link, shown.Shape, current.Shape, ctx.warnings)
        elif "Touched" not in link.State:
            continue
        followed = True
        _recompute(ctx, link)
        ctx.modified.append(EntityRef("object", link.Name))
    return followed


def definition_of(source):
    """The App::Part that holds `source` (through its Body), or None."""
    owner = source.getParentGeoFeatureGroup() if hasattr(source, "getParentGeoFeatureGroup") else None
    while owner is not None and getattr(owner, "TypeId", "") != "App::Part":
        owner = owner.getParentGeoFeatureGroup() if hasattr(owner, "getParentGeoFeatureGroup") else None
    return owner


def _definition(source, doc):
    """(part, links to it) when `source` is a body of a component definition (an App::Part with links)."""
    part = definition_of(source)
    return (part, _links_to(doc, part)) if part is not None else (None, [])


def _join_definition(ctx, part, source, tip) -> None:
    """The edit of a body of a component definition stays in the definition, in place of the edited body, so every
    instance shows it and nothing appears outside the assembly (BUG-3882). A PartDesign feature's Body is what the
    part showed: it is hidden as its feature would be."""
    from ..facade.envelope import EntityRef  # noqa: PLC0415

    if tip.getParentGeoFeatureGroup() is None:
        part.Group = list(part.Group) + [tip]  # not addObject: a GeoFeatureGroup would pull in tip's link closure
        ctx.modified.append(EntityRef("object", part.Name))
    holder = source.getParentGeoFeatureGroup()
    if holder is not None and holder is not part and getattr(holder, "TypeId", "") == "PartDesign::Body":
        try:
            holder.Visibility = False
        except Exception:  # noqa: BLE001
            pass
