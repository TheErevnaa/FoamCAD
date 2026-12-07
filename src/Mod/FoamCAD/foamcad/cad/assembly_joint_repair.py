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
    return getattr(obj, "LinkedObject", None) or obj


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
    signature = {"kind": element.ShapeType,
                 "center": rounded(element.CenterOfMass),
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


def saved_identity(joint, number):
    raw = getattr(joint, f"FoamCADConnector{number}", "")
    if raw:
        try:
            value = json.loads(raw)
            if (isinstance(value, dict) and value.get("document")
                    and value.get("object") and isinstance(value.get("subelements"), list)):
                return value
        except (TypeError, ValueError):
            pass
    return reference_identity(getattr(joint, f"Reference{number}", None))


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


def reparent_plan(document, assembly, destination, component):
    """Only a grounded relationship can migrate with a single occurrence."""
    impacts = joints_referencing(document, component)
    actions = []
    refusals = []
    for owner, joint in impacts:
        if owner is not assembly:
            refusals.append(f"{joint.Name} belongs to another assembly {owner.Name}")
        elif getattr(joint, "ObjectToGround", None) is component and not any(
                getattr(joint, name, None) for name in ("Reference1", "Reference2")):
            actions.append({"joint": joint.Name, "action": "move_ground_to_destination",
                            "from_assembly": owner.Name, "to_assembly": destination.Name,
                            "target": component.Name})
        else:
            refusals.append(f"{joint.Name} is a paired/unsupported relationship")
    return {"target": component.Name, "from_assembly": assembly.Name,
            "to_assembly": destination.Name, "actions": actions,
            "refusals": refusals}
