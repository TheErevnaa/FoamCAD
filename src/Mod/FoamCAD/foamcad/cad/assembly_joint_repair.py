# SPDX-License-Identifier: LGPL-2.1-or-later
"""Conservative impact planning for native Assembly joint repairs.

The plan contains internal document identities, never display labels.  It is
recomputed immediately before mutation so a stale GUI preview cannot authorize
an unrelated relationship change.
"""

from __future__ import annotations

import json
from uuid import uuid4


_IDENTITY_PROPERTY = "FoamCADStableIdentity"


def _stable_id(obj, *, create=False):
    value = str(getattr(obj, _IDENTITY_PROPERTY, "") or "")
    if not value and create:
        if not hasattr(obj, _IDENTITY_PROPERTY):
            obj.addProperty("App::PropertyString", _IDENTITY_PROPERTY, "FoamCAD",
                            "Persistent object identity for native joint repair")
        value = uuid4().hex
        setattr(obj, _IDENTITY_PROPERTY, value)
    return value or None


def _definition(obj):
    from .assembly_scale import definition  # noqa: PLC0415 - imports the operations, which import this module

    return definition(obj, load=False) or obj


def _local_shape(obj):
    import FoamApp
    shape = obj.Shape.copy()
    shape.Placement = FoamApp.Placement()
    return shape


def joint_group(assembly):
    return next((item for item in getattr(assembly, "Group", ())
                 if getattr(item, "TypeId", "") == "Assembly::JointGroup"), None)


def joints_referencing(document, component):
    found = []
    for assembly in getattr(document, "Objects", ()):
        if not getattr(assembly, "isDerivedFrom", lambda *_: False)("Assembly::AssemblyObject"):
            continue
        group = joint_group(assembly)
        for joint in getattr(group, "Group", ()) if group is not None else ():
            refs = [getattr(joint, "ObjectToGround", None)]
            for name in ("Reference1", "Reference2"):
                ref = getattr(joint, name, None)
                refs.append(ref[0] if isinstance(ref, (tuple, list)) and ref else ref)
            if component in refs:
                found.append((assembly, joint))
    return found


def left_over(document) -> dict:
    """{sub-assembly occurrence name: (copies, others)}: the joints on its parts that no assembly's joint group holds.
    Undo and redo of Rigid / Flexible left such copies in files of 1.1.6 and before (PLAN-038 F-6-13). A copy joins the
    same parts by the same faces, in the same type, as a joint of the occurrence or of the sub-assembly it shows."""
    objects = document.Objects
    occurrences = [o for o in objects if o.TypeId == "Assembly::AssemblyLink"]
    if not occurrences:
        return {}

    def own(container):
        return [joint for group in container.Group if group.TypeId == "Assembly::JointGroup" for joint in group.Group
                if hasattr(joint, "JointType")]

    held = {joint.Name for owner in objects if owner.TypeId in ("Assembly::AssemblyLink", "Assembly::AssemblyObject")
            for joint in own(owner)}
    home = {part.Name: owner for owner in occurrences for part in owner.Group}

    def ends(joint, shown=False):
        refs = [getattr(joint, name, None) for name in ("Reference1", "Reference2")]
        if not all(ref and ref[0] for ref in refs):
            return None
        return joint.JointType, [((getattr(ref[0], "LinkedObject", None) if shown else ref[0]), list(ref[1])) for ref in refs]

    found = {}
    for joint in objects:
        if joint.Name in held or not hasattr(joint, "JointType"):
            continue
        refs = ends(joint)
        owner = home.get(joint.Name) or (home.get(refs[1][0][0].Name) if refs else None)
        if owner is None:
            continue
        copy = refs is not None and (any(ends(other) == refs for other in own(owner)) or any(
            ends(other) == ends(joint, shown=True) for other in own(owner.getLinkedObject(True))))
        found.setdefault(owner.Name, ([], []))[0 if copy else 1].append(joint)
    return found


def left_over_warnings(copies, others, removed=False) -> list:
    """What Solve and Rigid / Flexible say about ``left_over`` joints."""
    warnings = []
    if copies and not removed:
        warnings.append(f"{len(copies)} left-over copies of joints hold nothing. Set the sub-assembly to Rigid or "
                        "Flexible to remove them")
    if others:
        warnings.append(f"The joints {', '.join(j.Label for j in others)} are in no assembly and hold nothing. They "
                        "stay, because no joint was found that they are a copy of")
    return warnings


def remove_left_over(document, joints) -> None:
    """Remove the joints, and a joint group in no assembly that is empty then."""
    groups = [g for joint in joints for g in joint.InList if g.TypeId == "Assembly::JointGroup" and not g.InList]
    for name in [joint.Name for joint in joints]:
        document.removeObject(name)
    for name in {g.Name for g in groups if not g.Group}:
        document.removeObject(name)


def reference_identity(ref, *, create_stable=False):
    if not isinstance(ref, (tuple, list)) or len(ref) != 2 or ref[0] is None:
        return None
    obj, names = ref
    source = _definition(obj)
    source_local = getattr(source, "Document", None) is obj.Document
    value = {"document": obj.Document.Name, "object": obj.Name,
             "subelements": list(names),
             "occurrence_id": _stable_id(obj, create=create_stable),
             "source_id": _stable_id(source, create=create_stable and source_local)}
    if names and names[0]:
        value["signature"] = element_signature(obj, names[0])
    return value


def element_signature(obj, name, *, local_shape=None):
    """Geometric fingerprint for a connector, independent of its FaceN name."""
    if local_shape is None and "." in str(name):
        # A connector inside a sub-assembly ("L_Hub.Face2", BUG-060): the
        # sub-assembly's shape has no such element name; walk the sub-path.
        element = obj.getSubObject(str(name), transform=False)
    else:
        element = (local_shape or _local_shape(obj)).getElement(str(name))
    def rounded(values):
        return [round(float(value), 7) for value in values]
    box = element.BoundBox
    centre = element.Point if element.ShapeType == "Vertex" else element.CenterOfMass  # BUG-4963: a vertex has none
    signature = {"kind": element.ShapeType,
                 "center": rounded(centre),
                 "bounds": rounded((box.XMin, box.YMin, box.ZMin,
                                    box.XMax, box.YMax, box.ZMax))}
    # BREP serialization contains implementation details that can change on
    # save/reopen. Stable geometric invariants are deliberately conservative;
    # equal descriptors on multiple elements refuse automatic repair below.
    if element.ShapeType == "Face":
        signature["surface"] = type(element.Surface).__name__
        u_min, u_max, v_min, v_max = element.ParameterRange
        signature["normal"] = rounded(element.normalAt(
            (u_min + u_max) / 2.0, (v_min + v_max) / 2.0))
    if hasattr(element, "Area"):
        signature["area"] = round(float(element.Area), 7)
    if hasattr(element, "Length"):
        signature["length"] = round(float(element.Length), 7)
    return signature


def _stored_identity(joint, number):
    try:
        value = json.loads(getattr(joint, f"FoamCADConnector{number}", "") or "null")
    except (TypeError, ValueError):
        return None
    if (isinstance(value, dict) and value.get("document")
            and value.get("object") and isinstance(value.get("subelements"), list)):
        return value
    return None


def turned_round(joint):
    """BUG-5020: the solver turned the connectors round after their identities were stored (it wants a face before an
    edge, ...): the part one of them names is now on the other connector."""
    refs = [getattr(joint, f"Reference{number}", None) for number in (1, 2)]
    now = [ref[0].Name if ref and ref[0] is not None else None for ref in refs]
    kept = [(_stored_identity(joint, number) or {}).get("object") for number in (1, 2)]
    return any(now[i] is not None and now[i] == kept[1 - i] != kept[i] for i in (0, 1))


def saved_identity(joint, number):
    kept = _stored_identity(joint, 3 - number if turned_round(joint) else number)
    return kept or reference_identity(getattr(joint, f"Reference{number}", None))


def store_identity(joint, number, ref):
    name = f"FoamCADConnector{number}"
    if not hasattr(joint, name):
        joint.addProperty("App::PropertyString", name, "FoamCAD",
                          "Original connector document/object/subelement identity")
    setattr(joint, name, json.dumps(reference_identity(ref, create_stable=True), sort_keys=True))


def resolve_identity(document, identity, *, automatic=False):
    if identity is None or not identity.get("object"):
        raise ValueError("connector identity is unavailable")
    # A native joint's owning document scopes its object names. SaveAs may
    # change Document.Name, so the original name is provenance, not a lookup key.
    obj = document.getObject(identity.get("object", ""))
    if obj is None:
        raise ValueError("connector object identity no longer resolves")
    if automatic:
        source = _definition(obj)
        if (not identity.get("occurrence_id") or
                identity["occurrence_id"] != _stable_id(obj) or
                not identity.get("source_id") or
                identity["source_id"] != _stable_id(source)):
            raise ValueError("connector object/source identity changed or lacks provenance; choose an explicit replacement")
    names = identity.get("subelements")
    if not isinstance(names, list) or len(names) != 2:
        raise ValueError("connector subelement identity is incomplete")
    if any("?" in str(name) for name in names):
        raise ValueError("connector subelement identity is ambiguous")
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        raise ValueError("connector object has no valid shape")
    if automatic and names[0]:
        signature = identity.get("signature")
        if not signature:
            raise ValueError("connector has no saved topology signature; choose an explicit replacement")
        if names[0] != names[1]:
            raise ValueError("compound connector needs an explicit replacement")
        kind = signature.get("kind")
        if kind not in ("Face", "Edge", "Vertex"):
            raise ValueError("connector kind cannot be remapped automatically")
        candidates = getattr(shape, {"Face": "Faces", "Edge": "Edges",
                                     "Vertex": "Vertexes"}.get(kind, ""), ())
        local_shape = _local_shape(obj)
        matches = [f"{kind}{number}" for number in range(1, len(candidates) + 1)
                   if element_signature(obj, f"{kind}{number}", local_shape=local_shape) == signature]
        if not matches:
            raise ValueError("connector topology changed with no unique geometric match; choose an explicit replacement")
        if len(matches) > 1:
            raise ValueError("connector geometry is ambiguous; choose an explicit replacement")
        return [obj, [matches[0], matches[0]]]
    for name in set(names):
        if name:
            try:
                shape.getElement(str(name))
            except Exception as exc:
                raise ValueError(f"connector subelement {name!r} no longer resolves") from exc
    return [obj, names]


def connector_plan(document, joint, replacements=None):
    """Describe current and requested connector identities without mutation."""
    replacements = replacements or {}
    rows = []
    for number in (1, 2):
        old = saved_identity(joint, number)
        new = replacements.get(number, old)
        reason = None
        try:
            ref = resolve_identity(document, new, automatic=number not in replacements)
            new = reference_identity(ref)
        except ValueError as exc:
            reason = str(exc)
        rows.append({"connector": number, "old": old, "new": new,
                     "changed": old != new, "unresolved": reason})
    return {"joint": joint.Name, "connectors": rows}


def _chain(ref) -> list:
    """The objects a connector goes through from its assembly down to its part: [component, ..., part]."""
    if not isinstance(ref, (tuple, list)) or len(ref) != 2 or ref[0] is None:
        return []
    names = str(ref[1][0] if ref[1] else "").split(".")[:-1]
    return [ref[0], *(ref[0].Document.getObject(name) for name in names)]


def joints_on(document, component) -> list:
    """(assembly, joint) for every joint of the document that holds ``component`` or a part inside it, also one
    of an assembly further up that reaches it through a sub-assembly."""
    found = []
    for assembly in getattr(document, "Objects", ()):
        if not getattr(assembly, "isDerivedFrom", lambda *_: False)("Assembly::AssemblyObject"):
            continue
        for joint in getattr(joint_group(assembly), "Group", ()):
            if (getattr(joint, "ObjectToGround", None) is component
                    or any(component in _chain(getattr(joint, f"Reference{number}", None)) for number in (1, 2))):
                found.append((assembly, joint))
    return found


def _way_down(top, assembly) -> list | None:
    """The sub-assemblies from ``top`` down to ``assembly`` (without ``top``), or None when it is not inside it."""
    way = []
    while assembly is not None and assembly is not top:
        way.insert(0, assembly)
        assembly = next((parent for parent in assembly.InList if assembly in getattr(parent, "Group", ())
                         and getattr(parent, "TypeId", "") == "Assembly::AssemblyObject"), None)
    return way if assembly is top else None


def _twin(joint, joints):
    """The other joint of a Symmetric or Width mate, which holds nothing without it."""
    for suffix, other in (("_sym1", "_sym2"), ("_sym2", "_sym1"), ("_width1", "_width2"), ("_width2", "_width1")):
        if joint.Label.endswith(suffix):
            label = joint.Label[:-len(suffix)] + other
            return next((item for item in joints if item.Label == label), None)
    return None


def reparent_plan(document, assembly, destination, component):
    """What becomes of the joints when ``component`` goes from ``assembly`` to ``destination`` (F-6-24): a grounding
    goes with it; a joint whose two parts are in ``destination`` afterwards goes on there; any other is suppressed.
    ``refs``: where the two connectors are found from the assembly the joint is in then, None = as they are."""
    actions = []
    for owner, joint in joints_on(document, component):
        row = {"joint": joint.Name, "from_assembly": owner.Name, "to_assembly": destination.Name,
               "target": component.Name}
        if getattr(joint, "ObjectToGround", None) is component:
            actions.append({**row, "action": "move_ground_to_destination"})
            continue
        chains = [_chain(getattr(joint, f"Reference{number}", None)) for number in (1, 2)]
        there = []
        for chain in chains:
            if component in chain:
                there.append(chain[chain.index(component):])
            elif destination in chain[:-1]:
                there.append(chain[chain.index(destination) + 1:])
            else:
                there.append(chain if owner is destination else [])
        parts = [chain[-1].Label if chain else "?" for chain in chains]
        if all(there):
            actions.append({**row, "action": "move_with_component", "parts": parts,
                            "refs": [[obj.Name for obj in chain] for chain in there]})
            continue
        way = _way_down(owner, destination)
        refs = [[obj.Name for obj in (*way, *chain[chain.index(component):])]
                if way is not None and component in chain else None for chain in chains]
        actions.append({**row, "action": "suppress", "to_assembly": owner.Name, "parts": parts, "refs": refs})
    joints = [document.getObject(row["joint"]) for row in actions]
    crossing = [joint for joint, row in zip(joints, actions) if row["action"] == "suppress"]
    for joint, row in zip(joints, actions):
        if row["action"] == "move_with_component" and _twin(joint, crossing) is not None:
            row.update(action="suppress", to_assembly=row["from_assembly"], refs=[None, None])
    return {"target": component.Name, "from_assembly": assembly.Name,
            "to_assembly": destination.Name, "actions": actions}


def set_part(joint, number: int, names) -> None:
    """Name the way to a connector's part anew after the part changed its assembly; the element stays the same."""
    from . import joint_data  # noqa: PLC0415

    old = getattr(joint, f"Reference{number}")
    if names is None:
        return
    way = "".join(name + "." for name in names[1:])
    ref = [joint.Document.getObject(names[0]), [way + str(name).rpartition(".")[2] for name in old[1]]]
    if ref[0] is old[0] and ref[1] == list(old[1]):
        return
    placement = getattr(joint, f"Placement{number}").copy()
    setattr(joint, f"Reference{number}", ref)
    setattr(joint, f"Placement{number}", placement)
    store_identity(joint, number, ref)
    joint_data.refresh_ref(joint, number)
