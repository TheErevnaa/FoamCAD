# SPDX-License-Identifier: LGPL-2.1-or-later
"""What a joint means, kept with the joint (ADR joint-type-storage, option 1; owner decision D3, 2026-11-24).

A native Assembly joint keeps its solver type only: Tangent, Symmetric and Coincident all read back as Distance,
Flip is a pose the native joint applies once, and a connector is a face number that a source edit can renumber
(BUG-3690, 3685, 3918). Each joint carries one hidden string property, ``FoamCADMate`` (JSON):

``{"version": 1, "mate": "Tangent", "flip": true, "refs": [descriptor, descriptor]}``

``mate`` is the relation the user chose, ``refs`` the geometry of the two picked elements in their component's own
frame. A file without the property is read by inferring the type from the native joint; the first edit of the
assembly's relations stores it, and from then on it is never inferred again. A record of a newer version is read
but never rewritten.
"""

from __future__ import annotations

import json

PROPERTY = "FoamCADMate"
VERSION = 1


# -- pure ------------------------------------------------------------------------------------------------------


def load(raw) -> dict | None:
    """The record in ``raw``, or None (missing, damaged, or without a mate name)."""
    try:
        data = json.loads(raw or "")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("mate"), str) and data["mate"] else None


def writable(record) -> bool:
    """False for a record a newer FoamCAD wrote."""
    return record is None or int(record.get("version", 1)) <= VERSION


def infer_mate(native: str, kinds, distance: float = 0.0, label: str = "") -> str:
    """The mate an old native joint stands for (used only while a joint has no record)."""
    pair = set(kinds)
    if native == "Distance":  # the one native type several mates share
        if label.endswith(("_sym1", "_sym2")):
            return "Symmetric"
        if label.endswith(("_width1", "_width2")):
            return "Width"
        if pair & {"cylinder", "sphere"} and pair <= {"cylinder", "sphere", "plane"}:
            return "Tangent"
        return "Coincident" if abs(distance) < 1e-9 else "Distance"
    return native


def follow(stored: dict, element: str, candidates: dict) -> dict:
    """Where a connector picked on ``stored`` geometry is now: {status: ok | moved | followed | lost, element}.

    The same surface under another name is ``moved``. The same name on a parallel plane (the face was pulled) or
    on the same axis (its radius changed) is still that face: ``followed``.
    """
    from . import assembly_mate_refs as refs  # noqa: PLC0415
    from . import assembly_mates as mates  # noqa: PLC0415

    found = refs.resolve({"element": element.lstrip("?"), "descriptor": stored}, candidates)
    if found["status"] in ("ok", "moved"):
        return {"status": "moved" if found["element"] != element else "ok", "element": found["element"]}
    here = candidates.get(element)  # a name the kernel marked as broken ("?Face20") is not trusted
    if here is not None and here["kind"] == stored["kind"] and stored.get("dir") is not None:
        directed = here["kind"] == "plane"
        same_way = mates.angle_between(stored["dir"], here["dir"], directed=directed) <= refs.ANGLE_TOL
        on_axis = directed or mates.point_to_axis(here["origin"], stored["origin"], stored["dir"]) <= refs.POS_TOL
        if same_way and on_axis and bool(here.get("concave")) == bool(stored.get("concave")):
            return {"status": "followed", "element": element}
    return {"status": "lost", "element": None}


# -- document side -----------------------------------------------------------------------------------------------


def stored(joint) -> dict | None:
    return load(getattr(joint, PROPERTY, ""))


def _write(joint, record: dict) -> None:
    if PROPERTY not in joint.PropertiesList:
        joint.addProperty("App::PropertyString", PROPERTY, "FoamCAD", "The relation this joint holds (JSON)")
        try:
            joint.setEditorMode(PROPERTY, 2)  # hidden: edited through the assembly commands
        except Exception:  # noqa: BLE001 - a headless object has no editor modes
            pass
    setattr(joint, PROPERTY, json.dumps(dict(record, version=VERSION), sort_keys=True))


def update(joint, **values) -> None:
    """Change fields of the joint's record (made from the native joint when it has none yet)."""
    record = stored(joint)
    if writable(record):
        _write(joint, dict(record or {"mate": mate_of(joint), "flip": False}, **values))


def remember(joint, mate: str, flip=False) -> None:
    """Store the user's choice on a joint just made, with the geometry of its two connectors."""
    if writable(stored(joint)):
        _write(joint, {"mate": mate, "flip": bool(flip), "refs": [_descriptor(joint, 1), _descriptor(joint, 2)]})


def mate_of(joint) -> str:
    """The relation the joint holds: the stored choice, else the one inferred from the native joint."""
    record = stored(joint)
    if record is not None:
        return record["mate"]
    kinds = [(d or {}).get("kind", "component") for d in (_descriptor(joint, 1), _descriptor(joint, 2))]
    return infer_mate(str(getattr(joint, "JointType", "")), kinds, float(getattr(joint, "Distance", 0.0)),
                      str(getattr(joint, "Label", "")))


def flip_of(joint) -> bool:
    return bool((stored(joint) or {}).get("flip"))


def _element(ref):
    """(component, element) of a connector on an element of the component itself, else None."""
    if not ref or len(ref) != 2 or ref[0] is None or not ref[1]:
        return None
    name = str(ref[1][0])
    return (ref[0], name) if name and "." not in name else None


def _candidates(component, element: str) -> dict:
    from . import assembly_mates as mates  # noqa: PLC0415
    from .assembly_joint_repair import _local_shape  # noqa: PLC0415

    kind = element.lstrip("?").rstrip("0123456789")
    items = getattr(_local_shape(component), {"Face": "Faces", "Edge": "Edges", "Vertex": "Vertexes"}.get(kind, ""),
                    ())
    return {f"{kind}{i}": mates.classify_shape(item) for i, item in enumerate(items, 1)}


def _describe(component, element: str) -> dict | None:
    from .assembly_mate_refs import pack  # noqa: PLC0415
    from . import assembly_mates as mates  # noqa: PLC0415
    from .assembly_joint_repair import _local_shape  # noqa: PLC0415

    if "?" in element:
        return None
    try:
        return pack(mates.classify_shape(_local_shape(component).getElement(element)))
    except Exception:  # noqa: BLE001 - an element that is gone has no descriptor
        return None


def _descriptor(joint, number: int) -> dict | None:
    found = _element(getattr(joint, f"Reference{number}", None))
    return _describe(*found) if found is not None else None


#: BUG-3918: what an old connector reads as when its saved geometry is found nowhere in the edited part. It matches
#: no element, so ``refresh`` suspends the joint with a warning instead of keeping the face that now has its number.
LOST = {"kind": "lost", "origin": None, "dir": None, "radius": None, "concave": False}


def same_signature(a: dict, b: dict, tol: float = 1e-4) -> bool:
    """Whether two element signatures (``assembly_joint_repair.element_signature``) are the same element, allowing
    for the rounding of a save and reopen."""
    if a.get("kind") != b.get("kind") or a.get("surface") != b.get("surface"):
        return False
    for key in ("center", "bounds", "normal"):
        if (a.get(key) is None) != (b.get(key) is None):
            return False
        if a.get(key) is not None and any(abs(x - y) > tol for x, y in zip(a[key], b[key])):
            return False
    return all(abs(a[key] - b[key]) <= tol * max(1.0, abs(a[key])) for key in ("area", "length")
               if a.get(key) is not None and b.get(key) is not None)


def on_axis_of(signature: dict, candidates: dict) -> list:
    """BUG-3918: the cylinders whose axis the saved centre of a cylindrical face lies on. A pull that lengthens a
    hole changes its area and bounds, never its axis; the centre of a whole cylinder face is on that axis."""
    from . import assembly_mates as mates  # noqa: PLC0415
    from .assembly_mate_refs import POS_TOL  # noqa: PLC0415

    return [name for name, cand in candidates.items()
            if cand.get("kind") == "cylinder" and cand.get("dir") is not None
            and mates.point_to_axis(signature["center"], cand["origin"], cand["dir"]) <= POS_TOL]


def _from_signature(joint, number: int) -> dict | None:
    """The descriptor of an old file's connector: its saved signature (a planar face), the one element with that
    signature, the one cylinder on the saved cylinder's axis, else ``LOST``. Never what the number points at now
    when that is another element (BUG-3918: the R3.5 hole's Face18 became a 15 mm2 plane after a pull)."""
    from .assembly_joint_repair import _local_shape, element_signature, saved_identity  # noqa: PLC0415

    found = _element(getattr(joint, f"Reference{number}", None))
    signature = (saved_identity(joint, number) or {}).get("signature")
    if found is None or not signature:
        return _descriptor(joint, number)
    try:
        if "?" not in found[1] and same_signature(element_signature(*found), signature):
            return _descriptor(joint, number)
    except Exception:  # noqa: BLE001 - the element is gone: only its signature is left
        pass
    if signature.get("surface") == "Plane":
        return {"kind": "plane", "origin": signature["center"], "dir": signature["normal"], "radius": None,
                "concave": False}
    kind, shape = str(signature.get("kind")), _local_shape(found[0])
    items = getattr(shape, {"Face": "Faces", "Edge": "Edges", "Vertex": "Vertexes"}.get(kind, ""), ())
    same = [name for name in (f"{kind}{i}" for i in range(1, len(items) + 1))
            if same_signature(element_signature(found[0], name, local_shape=shape), signature)]
    if len(same) == 1:
        return _describe(found[0], same[0])
    if not same and signature.get("surface") == "Cylinder" and signature.get("center") is not None:
        axis = on_axis_of(signature, _candidates(found[0], found[1]))
        if len(axis) == 1:
            return _describe(found[0], axis[0])
    return dict(LOST)


def refresh_ref(joint, number: int) -> None:
    """Store the geometry connector ``number`` is on now (its part was replaced on purpose)."""
    record = stored(joint)
    if record is not None:
        refs = list(record.get("refs") or (None, None))
        refs[number - 1] = _descriptor(joint, number)
        update(joint, refs=refs)


def rebind(joint, number: int, ref, keep: bool = True) -> None:
    """Put connector ``number`` on ``ref`` with its frame where it was, so the parts do not move: the connector's
    offset takes up the difference between the two element frames.

    ``keep=False`` (BUG-3918): the frame was already rebuilt on the element that took the old number (a plane in
    place of a hole), so it is not kept; the connector takes ``ref``'s own frame with its offset unchanged."""
    if not keep:
        setattr(joint, f"Reference{number}", ref)
        setattr(joint, f"Placement{number}", joint.Proxy.findPlacement(joint, ref, number - 1))
        return
    before = getattr(joint, f"Placement{number}").copy()
    offset, now = f"Offset{number}", joint.Proxy.findPlacement(joint, ref, number - 1)
    detached = getattr(joint, f"Detach{number}")
    setattr(joint, f"Detach{number}", True)
    setattr(joint, f"Reference{number}", None)  # with a reference missing, the native joint does not solve
    if not now.isSame(before, 1e-7):
        setattr(joint, offset, getattr(joint, offset).multiply(now.inverse()).multiply(before))
    setattr(joint, f"Reference{number}", ref)
    setattr(joint, f"Placement{number}", before)
    setattr(joint, f"Detach{number}", detached)


def refresh(assembly, warnings: list) -> list:
    """Store missing records and re-find every connector whose source was edited (BUG-3918).

    Returns the joints changed. A connector whose element is gone suspends its joint with a warning; it is never
    left on another face.
    """
    from . import assembly_joint_repair as repair  # noqa: PLC0415
    from .assembly_mate_refs import strict_match  # noqa: PLC0415

    group = repair.joint_group(assembly)
    changed = []
    for joint in list(getattr(group, "Group", ()) or ()):
        if not hasattr(joint, "Reference1") or not hasattr(joint, "Reference2"):
            continue
        record = stored(joint)
        if not writable(record):
            continue
        if record is None:
            record = {"mate": mate_of(joint), "flip": False,
                      "refs": [_from_signature(joint, 1), _from_signature(joint, 2)]}
            _write(joint, record)
            changed.append(joint)
        if getattr(joint, "Suppressed", False):
            continue
        refs = list(record.get("refs") or (None, None))
        for number in (1, 2):
            found, wanted = _element(getattr(joint, f"Reference{number}", None)), refs[number - 1]
            if found is None or (not wanted and "?" not in found[1]):
                continue
            component, element = found
            here = _describe(component, element)
            if here is not None and strict_match(wanted, here):
                continue
            result = (follow(wanted, element, _candidates(component, element)) if wanted
                      else {"status": "lost", "element": None})
            if result["status"] == "ok":
                continue
            if joint not in changed:
                changed.append(joint)
            if result["status"] == "lost":
                joint.Suppressed = True
                joint.recompute()  # a connector the kernel marked broken shows as such now, not as this edit's fault
                warnings.append(f"{joint.Label}: its {element.lstrip('?').rstrip('0123456789').lower()} on "
                                f"{component.Label} is gone after an edit of the part; the joint is suppressed. "
                                "Edit the joint and pick the reference again")
                break
            ref = [component, [result["element"], result["element"]]]
            if result["status"] == "moved":
                # a broken name ("?Face20") keeps its last frame; a live one was rebuilt on the wrong element
                rebind(joint, number, ref, keep="?" in element)
            repair.store_identity(joint, number, ref)
            refresh_ref(joint, number)
    return changed
