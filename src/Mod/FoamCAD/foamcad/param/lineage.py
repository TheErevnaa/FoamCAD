# SPDX-License-Identifier: LGPL-2.1-or-later
"""Recompute lineage for parametric regeneration (Master Plan §12.13 rungs 1-2, FC8).

The FC8 audit named the gap precisely: a parametric recompute supplied no
rung 1/2 lineage, so a symmetric part's congruent faces went to review on
every sweep and an unattended study was impossible. It also named the
forbidden fix: "asserting FaceN -> FaceN whenever the face count matches and
no parameter declares a topology change would promote an inference to a
statement about what the operation did".

This module supplies lineage that IS a statement about what the operation did,
from two sources, in order of strength:

1. **The kernel's own element map**, where the build populates it. FoamCAD's
   topological-naming mitigation records, per subelement, a stable element
   name that survives recompute; matching old names to new names is reading
   the recompute's own history. This build ships the API with empty maps
   (``ElementMapSize == 0`` — measured, see ``available_evidence``), so the
   path is written, tested against the API's presence, and honest about
   waiting for a build that fills it.

2. **The primitive constructor contract.** ``Part::Box`` and its siblings are
   rebuilt by the same BRepPrimAPI constructor on every recompute, and those
   constructors enumerate faces in a fixed, documented order — a box's Face1
   is the x-min face before and after a Length change because that is how
   ``BRepPrimAPI_MakeBox`` builds boxes, not because the faces look similar.
   For an object whose TypeId is in ``PRIMITIVE_TYPES``, whose face count is
   unchanged, and whose properties this design point wrote, FaceN -> FaceN is
   the constructor's record of what the rebuild did. This is precisely NOT
   the forbidden inference: the claim rests on the feature type's rebuild
   semantics, never on the count alone — the count is only a guard that the
   rebuild stayed in the same case of the constructor (a cylinder with an
   Angle < 360 has more faces than a full one, and the guard refuses to
   carry lineage across that change).

Everything else — booleans, fillets, imported bodies, feature chains — gets
no lineage from here and falls to the ladder's lower rungs, where §12.15's
uniqueness rule sends ambiguity to review. That boundary is the honest one:
a Cut's face enumeration after a rebuild is NOT a constructor contract, and
pretending otherwise is how an inlet ends up on the wrong face with high
confidence.

Pure logic over duck-typed objects: tests drive it with fakes, the runtime
with FoamCAD documents.
"""

from __future__ import annotations

#: Feature types whose recompute is a single primitive constructor call with
#: fixed face enumeration. Kept deliberately short: every entry is a claim
#: that BRepPrimAPI enumerates this type's faces deterministically, and a
#: wrong entry here auto-accepts a wrong mapping (§20.4). Verified against
#: the built kernel by test evidence in fc8_parametric_check: a Part::Box
#: resize preserves Face1..Face6 as x-min, x-max, y-min, y-max, z-min, z-max.
PRIMITIVE_TYPES: frozenset[str] = frozenset(
    {
        "Part::Box",
        "Part::Cylinder",
        "Part::Sphere",
        "Part::Cone",
        "Part::Torus",
    }
)


def _shape_of(obj):
    shape = getattr(obj, "Shape", None)
    if shape is None:
        return None
    is_null = getattr(shape, "isNull", None)
    if is_null is not None and is_null():
        return None
    return shape


def _mapped_names(shape) -> dict[str, str] | None:
    """``{FaceN: element name}`` from the kernel's element map, or None.

    None means "this build records nothing", which is different from an empty
    mapping — the caller must fall through to the constructor contract, not
    conclude the faces vanished.
    """
    size = getattr(shape, "ElementMapSize", 0) or 0
    if not size:
        return None
    getter = getattr(shape, "getElementMappedName", None)
    if getter is None:
        return None
    names: dict[str, str] = {}
    for index in range(1, len(getattr(shape, "Faces", [])) + 1):
        reference = f"Face{index}"
        try:
            mapped = getter(reference)
        except Exception:  # noqa: BLE001 - an unmappable face is simply absent
            continue
        if mapped:
            names[reference] = str(mapped)
    return names or None


def snapshot(document, object_names) -> dict:
    """What the touched objects look like before the design point is applied.

    Records the two things ``derive`` can turn into lineage: the element-map
    names (source 1) and the type/face-count pair (source 2's precondition).
    """
    state: dict = {}
    if document is None:
        return state
    for name in object_names:
        obj = document.getObject(name)
        if obj is None:
            continue
        shape = _shape_of(obj)
        if shape is None:
            continue
        state[name] = {
            "type_id": str(getattr(obj, "TypeId", "")),
            "face_count": len(getattr(shape, "Faces", [])),
            "mapped_names": _mapped_names(shape),
        }
    return state


def derive(document, before: dict) -> tuple[dict, dict]:
    """Lineage from the recompute, as ``{str(member): [subelement, ...]}``.

    Returns ``(lineage, evidence)``. Keys match the reconciler's rung-2 lookup
    (``doc#Object.FaceN``); values are subelement names on the same object.
    ``evidence`` records, per object, which source justified its lineage —
    §12.15 wants the evidence chain, and "the operation told us" must say how.
    """
    lineage: dict = {}
    evidence: dict = {}
    if document is None:
        return lineage, evidence
    doc_name = getattr(document, "Name", "")

    for name, old in before.items():
        obj = document.getObject(name)
        if obj is None:
            continue  # the object did not survive; the ladder handles loss
        shape = _shape_of(obj)
        if shape is None:
            continue
        face_count = len(getattr(shape, "Faces", []))

        # -- source 1: the kernel's element map ---------------------------
        old_names = old.get("mapped_names")
        new_names = _mapped_names(shape)
        if old_names and new_names:
            by_element = {}
            for reference, element in new_names.items():
                by_element.setdefault(element, []).append(reference)
            mapped = 0
            for reference, element in old_names.items():
                targets = by_element.get(element)
                if targets:
                    lineage[f"{doc_name}#{name}.{reference}"] = sorted(targets)
                    mapped += 1
            if mapped:
                evidence[name] = {
                    "source": "element_map",
                    "faces": mapped,
                }
                continue

        # -- source 2: the primitive constructor contract ------------------
        if (
            old.get("type_id") in PRIMITIVE_TYPES
            and old.get("face_count") == face_count
        ):
            for index in range(1, face_count + 1):
                lineage[f"{doc_name}#{name}.Face{index}"] = [f"Face{index}"]
            evidence[name] = {
                "source": "primitive_constructor",
                "type_id": old["type_id"],
                "faces": face_count,
            }

    return lineage, evidence


def available_evidence(document) -> str:
    """Which lineage source this runtime can offer, for disclosure.

    Measured, not assumed: builds differ, and the FC8 summary should say what
    this one actually recorded.
    """
    if document is None:
        return "none"
    for obj in getattr(document, "Objects", []):
        shape = _shape_of(obj)
        if shape is None:
            continue
        if (getattr(shape, "ElementMapSize", 0) or 0) > 0:
            return "element_map"
    return "primitive_constructor_only"
