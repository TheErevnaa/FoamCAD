"""Stable, serializable references to CAD support geometry.

FoamCAD's native attachment API still consumes ``(object, "FaceN")``.  That
is a kernel handle, not a complete command reference: it loses the owning
document and makes a GUI click indistinguishable from a hand-written pair of
numbers.  This module keeps the command boundary explicit while deliberately
remaining JSON data so REST, MCP workflows, and saved command history carry
the same selection evidence as the desktop command.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping


_FACE = re.compile(r"^Face([1-9][0-9]*)$")

#: Objects that are a plane in their own right, so a sketch can attach to the
#: whole object (empty subelement) rather than to one of its faces.
#: ``App::Plane`` is an origin plane (XY_Plane, ...) of a Body or Part.
DATUM_PLANE_TYPES = (
    "Part::Plane", "Part::Datum", "PartDesign::Plane", "App::DatumPlane", "App::Plane",
    "Part::DatumPlane",
)


class SupportReferenceError(ValueError):
    """A support reference is malformed or contradicts its legacy fields."""


@dataclass(frozen=True)
class SupportReference:
    """The selected owning document, object, and subelement.

    ``subelement`` is empty for datum-plane object support and ``FaceN`` for a
    planar face.  The schema marker is included in every serialized instance
    so later additions remain distinguishable from arbitrary command mappings.
    """

    document: str
    object_name: str
    subelement: str = ""

    def __post_init__(self) -> None:
        if not self.document or not self.object_name:
            raise SupportReferenceError("support reference needs document and object")
        if self.subelement and not _FACE.fullmatch(self.subelement):
            raise SupportReferenceError(
                "support reference subelement must be FaceN or empty"
            )

    @property
    def face_index(self) -> int | None:
        match = _FACE.fullmatch(self.subelement)
        return int(match.group(1)) if match else None

    def to_dict(self) -> dict[str, str]:
        return {
            "schema": "foamcad.support-reference.v1",
            "document": self.document,
            "object": self.object_name,
            "subelement": self.subelement,
        }

    @classmethod
    def from_value(cls, value: Any) -> "SupportReference":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise SupportReferenceError("support_ref must be an object")
        if value.get("schema") != "foamcad.support-reference.v1":
            raise SupportReferenceError("unsupported support_ref schema")
        document = value.get("document")
        object_name = value.get("object")
        subelement = value.get("subelement", "")
        if not all(isinstance(item, str) for item in (document, object_name, subelement)):
            raise SupportReferenceError("support_ref fields must be strings")
        return cls(document, object_name, subelement)


def support_reference_from_params(params: Mapping[str, Any], document_name: str) -> SupportReference | None:
    """Read a new descriptor or compatible legacy support fields.

    When both forms are sent they must agree.  Refusing a disagreement is
    essential: silently choosing either source can attach a sketch to the
    wrong face after an agent or GUI selection changes between steps.
    """
    raw = params.get("support_ref")
    legacy_object = params.get("support")
    legacy_face = params.get("support_face")
    if raw is None and legacy_object is None:
        return None
    if raw is not None:
        reference = SupportReference.from_value(raw)
        if reference.document != document_name:
            raise SupportReferenceError(
                f"support_ref belongs to document {reference.document!r}, not {document_name!r}"
            )
    else:
        if not isinstance(legacy_object, str) or not legacy_object:
            raise SupportReferenceError("support must be a non-empty object name")
        if legacy_face is None:
            reference = SupportReference(document_name, legacy_object)
        else:
            try:
                face = int(legacy_face)
            except (TypeError, ValueError) as exc:
                raise SupportReferenceError("support_face must be a positive integer") from exc
            reference = SupportReference(document_name, legacy_object, f"Face{face}")
    if legacy_object is not None and legacy_object != reference.object_name:
        raise SupportReferenceError("support and support_ref.object disagree")
    if legacy_face is not None:
        try:
            face = int(legacy_face)
        except (TypeError, ValueError) as exc:
            raise SupportReferenceError("support_face must be a positive integer") from exc
        if reference.face_index != face:
            raise SupportReferenceError("support_face and support_ref.subelement disagree")
    return reference
