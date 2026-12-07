# SPDX-License-Identifier: LGPL-2.1-or-later
"""Signature-anchored targets for the Direct Edit Stack (12.13, 12.15).

FC4 shipped with targets stored as bare `FaceN` strings, so an edit was bound
to the topology of the revision it was authored against: if anything upstream
renumbered the faces, the edit failed. Correct, but brittle -- a Pad length
change upstream could invalidate a Pull that had nothing to do with it.

This module anchors each target to a **geometric signature** as well as an
index, and resolves through the first rungs of the 12.13 ladder:

    5. Exact geometric equivalence
    6. Geometric signatures

The ladder's earlier rungs (modelling history, stack lineage, parent lineage,
imported labels) need the reconciliation engine and are WP-E4's work. What is
implemented here is the tail of the ladder, applied to one narrow question:
"which face in the new shape is the face this edit was authored against?"

**Acceptance is deliberately conservative.** 12.15 is explicit that a geometric
similarity score is not sufficient: acceptance requires a *unique* match with no
competing candidate inside the ambiguity margin. So:

  * exact index + exact signature   -> accept (nothing moved)
  * exactly one signature match     -> accept, and report the relink
  * several matches, or none        -> raise

20.4 sets the tie-break: "incorrect automatic mapping is more dangerous than
asking for review." A wrong relink silently edits the wrong face, which is the
failure this whole design exists to prevent. Ambiguity therefore fails loudly.

**What this does NOT do**, and must not be read as doing: it does not close RG2.
RG2 asks whether *critical semantic regions* can be reconciled conservatively
across target edits, and its bar is zero incorrect automatic remaps across a
certified corpus that does not exist yet. This is a narrower thing -- surviving
renumbering for one authoring-time reference -- and its own limits are listed
in `RESOLUTION_LIMITS`.

Pure Python: signatures are plain tuples, so the matching logic is testable
without FoamCAD.
"""

from __future__ import annotations

from dataclasses import dataclass, field

#: Rounding for signature comparison, in millimetres and mm^2. Chosen well
#: above OCCT's noise but well below any real feature size, so a face that is
#: "the same face" after an unrelated upstream edit still matches, while two
#: genuinely different faces do not collide.
_AREA_PLACES = 6
_POSITION_PLACES = 6

#: Honest limits of this mechanism. Surfaced in errors so a user is told what
#: it cannot do rather than left guessing.
RESOLUTION_LIMITS = (
    "renumbering is survived; a face that changed size, moved, or was split "
    "is not recognised"
)


@dataclass(frozen=True)
class FaceSignature:
    """A face's identity for relinking (12.18 part 4, narrowed).

    Only quantities that are stable under *renumbering* are included. Anything
    that changes when the face itself changes is deliberately in scope: if the
    face changed, this must NOT match, because the edit's meaning is no longer
    known.
    """

    surface_type: str
    area: float
    centroid: tuple[float, float, float]
    radius: float | None
    #: ISSUE-26: the oriented normal at the face's parameter centre. Never part
    #: of equality -- it only breaks a tie between exact twins, such as the two
    #: coincident faces on the joint of a multi-solid compound, which face
    #: opposite ways. None for signatures stored before it existed.
    normal: tuple[float, float, float] | None = field(default=None, compare=False)

    @classmethod
    def of(cls, face) -> "FaceSignature":
        centre = face.CenterOfMass
        surface = face.Surface
        radius = None
        if hasattr(surface, "Radius"):
            radius = round(float(surface.Radius), _POSITION_PLACES)
        normal = None
        try:
            u0, u1, v0, v1 = face.ParameterRange
            n = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
            normal = (round(n.x, _POSITION_PLACES), round(n.y, _POSITION_PLACES),
                      round(n.z, _POSITION_PLACES))
        except Exception:  # noqa: BLE001 - no normal: the tie stays a tie
            normal = None
        return cls(
            surface_type=type(surface).__name__,
            area=round(face.Area, _AREA_PLACES),
            centroid=(
                round(centre.x, _POSITION_PLACES),
                round(centre.y, _POSITION_PLACES),
                round(centre.z, _POSITION_PLACES),
            ),
            radius=radius,
            normal=normal,
        )

    def encode(self) -> str:
        """Serialise into an App::PropertyStringList entry.

        A string because FoamCAD has no property type for a record, and a
        parallel list keeps the stored form legible in the property editor.
        """
        radius = "-" if self.radius is None else f"{self.radius:.6f}"
        fields = [
            self.surface_type,
            f"{self.area:.6f}",
            f"{self.centroid[0]:.6f}",
            f"{self.centroid[1]:.6f}",
            f"{self.centroid[2]:.6f}",
            radius,
        ]
        # A 7th field only when known, so records written before ISSUE-26
        # and records without a normal keep their original 6-field form.
        if self.normal is not None:
            fields.append(",".join(f"{c:.6f}" for c in self.normal))
        return "|".join(fields)

    @classmethod
    def decode(cls, text: str) -> "FaceSignature":
        parts = text.split("|")
        if len(parts) not in (6, 7):
            raise ValueError(f"malformed face signature {text!r}")
        try:
            normal = None
            if len(parts) == 7:
                normal = tuple(float(c) for c in parts[6].split(","))
                if len(normal) != 3:
                    raise ValueError
            return cls(
                surface_type=parts[0],
                area=float(parts[1]),
                centroid=(float(parts[2]), float(parts[3]), float(parts[4])),
                radius=None if parts[5] == "-" else float(parts[5]),
                normal=normal,
            )
        except ValueError:
            raise ValueError(f"malformed face signature {text!r}") from None

    def same_normal(self, other: "FaceSignature") -> bool:
        """True only when both normals are known and point the same way."""
        return _aligned(self.normal, other.normal)


def _aligned(a, b) -> bool:
    if a is None or b is None:
        return False
    la = sum(c * c for c in a) ** 0.5
    lb = sum(c * c for c in b) ** 0.5
    if la < 1e-12 or lb < 1e-12:
        return False
    return sum(x * y for x, y in zip(a, b)) / (la * lb) > 1.0 - 1e-6


def break_tie_by_normal(matches, signatures, normal):
    """ISSUE-26: of several exact-signature twins, keep the one facing `normal`.

    Returns the narrowed list when exactly one twin faces that way, otherwise
    `matches` unchanged -- a tie that the normal cannot break stays a tie.
    """
    if normal is None or len(matches) < 2:
        return matches
    aligned = [m for m in matches if _aligned(signatures[m].normal, normal)]
    return aligned if len(aligned) == 1 else matches


@dataclass(frozen=True)
class Resolution:
    """How a target was resolved. Evidence, per 12.15."""

    reference: str  # the reference actually used now
    index: int
    method: str  # "index" | "signature"
    relinked_from: str | None = None

    @property
    def moved(self) -> bool:
        return self.relinked_from is not None


class AnchorError(RuntimeError):
    """A target could not be resolved unambiguously."""


def signatures_of(shape) -> list[FaceSignature]:
    return [FaceSignature.of(face) for face in shape.Faces]


def resolve(
    shape,
    reference: str,
    signature: FaceSignature | None,
) -> Resolution:
    """Find the face `reference` names, using `signature` if the index moved.

    Returns the resolution and its evidence. Raises rather than guessing.
    """
    index = int(reference[4:]) if reference.startswith("Face") else -1
    faces = shape.Faces

    # Rung 5: exact equivalence. The index still points at a face whose
    # signature is unchanged, so nothing moved and there is nothing to decide.
    if signature is not None and 1 <= index <= len(faces):
        if FaceSignature.of(faces[index - 1]) == signature:
            return Resolution(reference=reference, index=index, method="index")

    # No signature stored (an edit authored before anchoring existed): fall
    # back to the index alone, which is FC4's original behaviour.
    if signature is None:
        if 1 <= index <= len(faces):
            return Resolution(reference=reference, index=index, method="index")
        raise AnchorError(
            f"{reference} no longer exists: the shape has {len(faces)} faces, "
            f"and this edit stores no signature to relink by (it predates "
            f"signature anchoring). Recreate the edit."
        )

    # Rung 6: geometric signature. 12.15 requires a unique match.
    current = {i: FaceSignature.of(face) for i, face in enumerate(faces, start=1)}
    matches = [i for i, sig in current.items() if sig == signature]
    matches = break_tie_by_normal(matches, current, signature.normal)

    if len(matches) == 1:
        found = matches[0]
        return Resolution(
            reference=f"Face{found}",
            index=found,
            method="signature",
            relinked_from=reference,
        )

    if not matches:
        raise AnchorError(
            f"{reference} cannot be relinked: no face in the current shape "
            f"({len(faces)} faces) matches the signature this edit was authored "
            f"against ({signature.surface_type}, area {signature.area:.3f} mm^2 "
            f"at {signature.centroid}). The face was changed or removed "
            f"upstream, so the edit's meaning is unknown. Note: {RESOLUTION_LIMITS}."
        )

    raise AnchorError(
        f"{reference} is ambiguous: {len(matches)} faces match the signature "
        f"(Face{', Face'.join(str(m) for m in matches)}). 12.15 requires a "
        f"unique match, and 20.4 makes a wrong automatic relink worse than "
        f"asking. Recreate the edit against the face you mean."
    )


def resolve_all(
    shape, references: list[str], encoded: list[str]
) -> list[Resolution]:
    """Resolve every target of one edit.

    `encoded` may be shorter than `references` for edits authored before
    anchoring; those entries resolve by index alone.
    """
    resolutions = []
    for position, reference in enumerate(references):
        signature = None
        if position < len(encoded) and encoded[position]:
            try:
                signature = FaceSignature.decode(encoded[position])
            except ValueError as exc:
                raise AnchorError(f"{reference}: {exc}") from exc
        resolutions.append(resolve(shape, reference, signature))
    return resolutions
