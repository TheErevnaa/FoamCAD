# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Direct Edit Stack (Master Plan 7.7, FC4) — the RG1 answer.

RG1 asks: how are Pull/Move/Fill represented without destroying FoamCAD
editability? 3.9 sets the constraint:

    Direct operations should create auditable document features or direct-edit
    records rather than irreversibly replacing the entire model without lineage.

SpaceClaim replaces geometry. FoamCAD's value is the parametric graph. This
module is how both are true at once.

**The design.** Each direct edit is an `App::FeaturePython` document object
stacked above the base feature. Not a shape replacement, not a native feature
mapping -- a real document node whose `execute()` recomputes the edited shape
from `(Base, Targets, Distance)` every time the graph recomputes.

That single choice delivers all five RG1 pass criteria structurally:

  1. Editable dimension surviving save/reopen -- `Distance` is an
     App::PropertyDistance, so FoamCAD serialises it and the property editor
     edits it. Nothing of ours needs to persist it.
  2. Undo restores the prior revision -- the object lives in the document, so
     FoamCAD's own transaction stack owns undo. We do not implement it.
  3. Recompute reapplies or fails loudly -- `execute()` runs on every
     recompute; if the target face no longer exists it raises rather than
     silently producing the unedited shape.
  4. Inspectable in the underlying history (7.7) -- it is an ordinary node with
     ordinary properties, so the feature browser and the FoamCAD tree both show
     it with no special-casing.
  5. No full-model replacement without lineage -- `Base` is an App::PropertyLink.
     The original is a child, not a casualty.

**The cost, stated plainly.** Targets are stored as `FaceN` strings, so an edit
is bound to the topology of the revision it was made against. If an upstream
change renumbers faces, `execute()` raises. That is deliberate: 12.18 forbids
`FaceN` from reaching a *published manifest*, and this is authoring state, not
publication. But it means the stack does not yet survive upstream topology
change, which is RG2's problem and WP-E4's job. Until reconciliation exists,
failing loudly is the honest behaviour -- silently reapplying an edit to
whatever face inherited the number would corrupt the model without saying so.

`_compute` is pure and takes plain data, so the edit maths is testable without
constructing a document.
"""

from __future__ import annotations

import math
import time

#: Direct edit kinds. Each maps to one artifact-1 operation.
KIND_PULL_PLANAR = "pull_planar"
KIND_PULL_CYLINDRICAL = "pull_cylindrical"
KIND_MOVE_FACE = "move_face"
KIND_OFFSET_FACE = "offset_face"
KIND_FILL_FACE = "fill_face"
#: Post-V1 kinds (artifact 1: DIRECT.PULL.CONICAL / REVOLVE / SWEEP,
#: DIRECT.SECTION_EDIT). They are ordinary stack nodes -- the point of 3.9 is
#: that a *new* operation does not get a new representation, it gets a new
#: `EditKind`, so lineage, undo, suppression and the feature browser keep
#: working with no per-operation special-casing.
KIND_PULL_CONICAL = "pull_conical"
KIND_PULL_REVOLVE = "pull_revolve"
KIND_PULL_SWEEP = "pull_sweep"
KIND_SECTION_EDIT = "section_edit"
#: TI-A-24: Move Face's rotate variant -- tilt a planar face about an axis.
KIND_ROTATE_FACE = "rotate_face"
#: IA-A-09 / IA-A-06 / IA-A-08: replace a face with a target's plane, resize a
#: round, move a recognised hole or boss, and a shell that survives rounds.
KIND_REPLACE_FACE = "replace_face"
KIND_RESIZE_ROUND = "resize_round"
KIND_MOVE_FEATURE = "move_feature"
KIND_SHELL = "shell"
#: CR-05: several holes/bosses moved in one step, each group by its own vector,
#: so a bore and the faces that keep its design intent (a counterbore, a bolt
#: circle) travel together as one auditable node.
KIND_MOVE_FEATURES = "move_features"
#: PLAN-021 2A.6: pull planar faces up to any face (tilted, curved, another body); Distance stops short of it.
KIND_PULL_UP_TO = "pull_up_to"
#: BUG-3671: Move Face along a chosen direction (a face set along a shaft axis). Its own kind, so the V1 move_face
#: node stays option-free and the documents that hold one keep their shape.
KIND_MOVE_FACE_ALONG = "move_face_along"

KINDS = (
    KIND_PULL_PLANAR,
    KIND_PULL_CYLINDRICAL,
    KIND_MOVE_FACE,
    KIND_OFFSET_FACE,
    KIND_FILL_FACE,
    KIND_PULL_CONICAL,
    KIND_PULL_REVOLVE,
    KIND_PULL_SWEEP,
    KIND_SECTION_EDIT,
    KIND_ROTATE_FACE,
    KIND_REPLACE_FACE,
    KIND_RESIZE_ROUND,
    KIND_MOVE_FEATURE,
    KIND_SHELL,
    KIND_MOVE_FEATURES,
    KIND_PULL_UP_TO,
    KIND_MOVE_FACE_ALONG,
)

#: Axis names accepted wherever an operation names a direction. The same three
#: as CAD.REVOLVE, deliberately: an axis spelling that differs between two rows
#: of the same product is a parameter the caller has to look up.
AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}

#: The document object type. App::FeaturePython gives us a Shape, a Proxy, and
#: FoamCAD's serialisation for free.
FEATURE_TYPE = "Part::FeaturePython"

#: The type of a direct edit inside a PartDesign Body, which holds only
#: PartDesign features (ISSUE-22).
BODY_FEATURE_TYPE = "PartDesign::FeaturePython"

#: Where FoamCAD looks for the Proxy on reload. It stores module+class, so this
#: module must stay importable at exactly this path or saved documents will
#: reopen with a broken stack.
PROXY_MODULE = "foamcad.direct.stack"


class DirectEditError(RuntimeError):
    """A direct edit could not be computed.

    Raised from `execute()` as well as from handlers. On recompute FoamCAD
    marks the feature Invalid, which the Facade turns into a rollback and the
    feature browser reports as a failure (7.7).
    """


class FillUnhealable(DirectEditError):
    """A Fill whose gap no healing method can close (BUG-346): the selection cannot be filled.

    A refusal of the user's selection, not a defect: `_push` (direct/handlers.py) turns it into an
    INVALID_INPUT refusal.  Inside `execute()` FoamCAD would print it as a Python traceback in the Report view
    and mark the node Invalid with no code, so `execute()` hands it to the handler that is recomputing the node
    (`capture_refusal`) instead of raising.  Any other recompute (an upstream edit, a document load) still raises.
    """


_CAPTURING: dict = {}


class capture_refusal:
    """`with capture_refusal(obj) as c:` -- while a handler recomputes `obj`, an unhealable Fill is left in
    `c.refusal` instead of being raised out of `execute()` (BUG-346)."""

    def __init__(self, obj):
        self.name = obj.Name
        self.refusal = None

    def __enter__(self):
        _CAPTURING[self.name] = self
        return self

    def __exit__(self, *exc):
        _CAPTURING.pop(self.name, None)


def _face_index(reference: str) -> int:
    """Parse a `FaceN` target into a 1-based index."""
    if not reference.startswith("Face"):
        raise DirectEditError(
            f"target {reference!r} is not a face reference; expected 'FaceN'"
        )
    try:
        return int(reference[4:])
    except ValueError:
        raise DirectEditError(f"malformed face reference {reference!r}") from None


def _resolve_faces(shape, targets: list[str], signatures: list[str] | None = None):
    """Resolve targets against a shape, relinking by signature if they moved.

    Rungs 5 and 6 of the 12.13 ladder, via `anchor`: an exact index+signature
    match means nothing moved; otherwise a *unique* signature match relinks the
    target to its new index. Anything ambiguous or missing raises.

    Without signatures (an edit authored before anchoring), this degrades to
    index-only resolution, which is FC4's original behaviour.
    """
    from .anchor import AnchorError, resolve_all  # noqa: PLC0415

    for reference in targets:
        index = _face_index(reference)  # validate the form before doing any work
        if not signatures and not 1 <= index <= len(shape.Faces):
            # BUG-2841: a fresh pick has no signature; its missing face is not an edit that "predates anchoring"
            raise DirectEditError(f"{reference} not found: this {len(shape.Faces)}-face body has no face "
                                  f"'{reference}'")

    try:
        resolutions = resolve_all(shape, targets, signatures or [])
    except AnchorError as exc:
        raise DirectEditError(str(exc)) from exc

    return [shape.Faces[r.index - 1] for r in resolutions]


def _relink(obj, shape) -> list:
    """Resolve an edit's targets and write back any relinked references.

    Writing the new references back means the relink happens once, not on every
    recompute, and that the stored state matches what the edit now acts on --
    so the property editor shows the truth.
    """
    from .anchor import AnchorError, resolve_all  # noqa: PLC0415

    targets = list(obj.Targets)
    signatures = list(getattr(obj, "TargetSignatures", []) or [])

    # ISSUE-26: when the base body was moved, follow the move FIRST. The stored
    # signatures are world-frame, so on a symmetric body the world-frame rung
    # finds the face that now sits where the target used to be -- a box moved
    # by its own width puts its -X face at the old +X position, with the same
    # area and centroid -- and would relink onto it without a word.
    frame_moved = "BaseFrame" in getattr(obj, "PropertiesList", ()) and not _same_placement(
        _frame_now(obj), obj.BaseFrame)
    placed = _relink_placed(obj, shape, targets, signatures) if frame_moved else None
    if placed is not None:
        return _adopt_relink(obj, shape, placed)

    try:
        resolutions = resolve_all(shape, targets, signatures)
        if frame_moved and any(r.moved for r in resolutions):
            raise AnchorError(
                f"the base body was moved, and {', '.join(r.relinked_from for r in resolutions if r.moved)} "
                f"matched only a face at its old world position, which after a move is "
                f"another face. Refusing rather than editing the wrong face."
            )
    except AnchorError as exc:
        indices = None if frame_moved else _relink_placed(obj, shape, targets, signatures)
        if indices is None:
            indices = _relink_sketch_regions(obj, shape, targets, signatures)
        if indices is None and not frame_moved:
            indices = _relink_same_cylinder(shape, targets, signatures)
        if indices is None:
            indices = _relink_resized(obj, shape, targets, signatures)
        if indices is None:
            if _source_sketch(obj) is not None:
                # TD-L2-001: say what happened in the user's terms, not the
                # anchor ladder's.
                raise DirectEditError(
                    f"{obj.Label}: the sketch region this edit was made from "
                    f"changed in a way that cannot be followed automatically "
                    f"(it moved off its old centre, was split, or was removed). "
                    f"Undo the sketch change, or delete {obj.Label} and pull the "
                    f"new region again."
                ) from exc
            raise DirectEditError(f"{obj.Name}: {exc}") from exc
        return _adopt_relink(obj, shape, indices)

    if any(r.moved for r in resolutions):
        obj.Targets = [r.reference for r in resolutions]
    if "BaseFrame" in getattr(obj, "PropertiesList", ()) and not _same_placement(
            _frame_now(obj), obj.BaseFrame):
        # The body moved but these faces happen to sit still (a turn about
        # their own axis): re-record, so the next move is measured from here.
        from .anchor import FaceSignature  # noqa: PLC0415

        obj.TargetSignatures = [FaceSignature.of(shape.Faces[r.index - 1]).encode()
                                for r in resolutions]
        _record_frame(obj)
    _record_names(obj, shape)

    return [shape.Faces[r.index - 1] for r in resolutions]


def _adopt_relink(obj, shape, indices) -> list:
    """Write relinked targets back, re-measured in the current frame."""
    from .anchor import FaceSignature  # noqa: PLC0415

    obj.Targets = [f"Face{index}" for index in indices]
    obj.TargetSignatures = [FaceSignature.of(shape.Faces[i - 1]).encode() for i in indices]
    _record_frame(obj)
    _record_names(obj, shape)
    return [shape.Faces[i - 1] for i in indices]


def _record_names(obj, shape) -> None:
    """F-11-27: keep each target's element name, which stays the same when the face only changes its size.

    A face that shares its ancestor with another one (a face cut in two) gets no name: were its twin gone later, the
    name would lead to the wrong one.
    """
    if "TargetNames" not in getattr(obj, "PropertiesList", ()):
        return
    from ..cad import face_follow  # noqa: PLC0415

    names = []
    for reference in obj.Targets:
        known = 1 <= _face_index(reference) <= len(shape.Faces) and face_follow.alone(shape, reference)
        names.append(face_follow.name_of(shape, reference) if known else "")
    if names != list(obj.TargetNames):
        obj.TargetNames = names


def _says_which(doc, name) -> bool:
    """May the face numbers in this name be believed? A primitive always numbers its faces alike and a body with an
    element map has names; an imported or assigned shape has neither, there "Face2" is only a place in a list."""
    from ..cad import face_follow  # noqa: PLC0415

    for ancestor in face_follow.ancestors(name):
        head, tag = (ancestor.split(";") + [""])[:2]
        if face_follow.split_name(head)[0] != "Face" or face_follow.split_name(head)[1] == 0:
            continue
        origin = next((o for o in doc.Objects if tag and f"{o.ID:x}" == tag), None)
        if origin is None or not (origin.isDerivedFrom("Part::Primitive")
                                  or getattr(getattr(origin, "Shape", None), "ElementMapSize", 0)):
            return False
    return True


def _relink_resized(obj, shape, targets, signatures):
    """F-11-27: follow a face that only changed its size, as the end face of a box does when its width is edited.

    By its element name; without one, a flat face by its plane, when that holds one face only and the old centre still
    lies within its outline. A face that was cut in two, or whose name nobody can be sure of, stays refused.
    """
    from .anchor import AnchorError, FaceSignature, resolve  # noqa: PLC0415

    names = list(getattr(obj, "TargetNames", None) or [])
    recorded = getattr(obj, "BaseFrame", None)
    moved = None if recorded is None else _frame_now(obj).multiply(recorded.inverse())
    if moved is not None and moved.isIdentity():
        moved = None
    indices = []
    for position, reference in enumerate(targets):
        encoded = signatures[position] if position < len(signatures) else ""
        if not encoded:
            return None
        signature = FaceSignature.decode(encoded)
        index = None
        if moved is None:
            try:
                index = resolve(shape, reference, signature).index
            except AnchorError:
                pass
        if index is None:
            index = _face_by_name(obj, shape, names[position] if position < len(names) else "", signature, moved)
        if index is None and moved is None:
            index = _face_in_its_plane(shape, signature)
        if index is None or index in indices:
            return None
        indices.append(index)
    return indices


def _face_by_name(obj, shape, name, signature, moved):
    """The number of the one face with the ancestor of `name`, when it is of the old kind and faces the same way."""
    import FoamApp  # noqa: PLC0415

    from ..cad import face_follow  # noqa: PLC0415

    if not name or face_follow.misnamed(shape) or not _says_which(obj.Document, name):
        return None
    found = face_follow._related(name, "Face", shape)
    if len(found) != 1:
        return None
    face = shape.Faces[found[0] - 1]
    if type(face.Surface).__name__ != signature.surface_type:
        return None
    if signature.surface_type == "Plane" and signature.normal is not None:
        normal = FoamApp.Vector(*signature.normal)
        if moved is not None:
            normal = moved.Rotation.multVec(normal)
        if outward_normal(face).dot(normal) < 1.0 - 1e-6:
            return None
    return found[0]


def _face_in_its_plane(shape, signature):
    """The number of the only flat face in the plane of `signature`, when the old centre lies within its outline."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    if signature.surface_type != "Plane" or signature.normal is None:
        return None
    normal, centre = FoamApp.Vector(*signature.normal), FoamApp.Vector(*signature.centroid)
    found = [i for i, face in enumerate(shape.Faces, 1)
             if type(face.Surface).__name__ == "Plane" and abs((face.CenterOfMass - centre).dot(normal)) <= 1e-5
             and outward_normal(face).dot(normal) > 1.0 - 1e-6]
    if len(found) != 1:
        return None
    outline = Part.Face(shape.Faces[found[0] - 1].OuterWire)
    return found[0] if outline.distToShape(Part.Vertex(centre))[0] <= 1e-5 else None


def _frame_now(obj):
    """Placement of the body this stack sits on (the first non-Direct base).

    A Direct node's shape is computed in its base's world frame, so moving or
    placing that body moves every target face rigidly. Nothing about the edit's
    meaning changes; only the stored world-frame signatures go stale.
    """
    return _shape_frame(base_object(obj) or getattr(obj, "Source", None))


def _shape_frame(body, seen=()):
    """The frame the `Shape` of `body` moves with as one piece.

    F-2-4: a Pull with a result choice stands where the body it was made from stands, moved by its own Placement.
    """
    import FoamApp  # noqa: PLC0415

    properties = getattr(body, "PropertiesList", ())
    if body is None or body.Name in seen:
        return FoamApp.Placement()
    seen = (*seen, body.Name)
    if "EditKind" in properties:
        return _shape_frame(base_object(body), seen)
    place = FoamApp.Placement(getattr(body, "Placement", None) or FoamApp.Placement())
    held = (body.TargetBody or body.Source) if "AuthoringFrame" in properties else None
    if held is None:
        return place
    below = _shape_frame(held, seen)
    container = held.getGlobalPlacement().multiply(held.Placement.inverse())
    if body.isDerivedFrom("PartDesign::Feature"):
        return body.getGlobalPlacement().inverse().multiply(container).multiply(below)
    if getattr(body, "InContainerFrame", False):
        outer = held.getParentGeoFeatureGroup()
        in_body = outer is not None and outer.isDerivedFrom("PartDesign::Body")
        return place.multiply(outer.Placement).multiply(below) if in_body else place.multiply(below)
    return place.multiply(body.AuthoringFrame.inverse()).multiply(container).multiply(below)


def _same_placement(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return a.isSame(b, 1e-9)


def _record_frame(obj) -> None:
    """Store the frame the current TargetSignatures were measured in."""
    if "BaseFrame" in getattr(obj, "PropertiesList", ()):
        now = _frame_now(obj)
        if not _same_placement(now, obj.BaseFrame):
            _move_axis_line(obj, now.multiply(obj.BaseFrame.inverse()))
            obj.BaseFrame = now


def _move_axis_line(obj, moved) -> None:
    """Carry a stored revolve axis line with its body's move (ISSUE-26)."""
    stored = decode_axis_line(getattr(obj, "AxisLine", ""))
    if stored is None:
        return
    import FoamApp  # noqa: PLC0415

    hint, point, direction = stored
    point = moved.multVec(FoamApp.Vector(*point))
    direction = moved.Rotation.multVec(FoamApp.Vector(*direction))
    obj.AxisLine = encode_axis_line(hint, point, direction, _identity_text(obj.AxisLine))


def _relink_placed(obj, shape, targets, signatures):
    """Relink after a pure placement change of the base body, or None.

    The stored signatures are carried by the rigid move from the recorded
    frame to the current one; each must then match exactly one face (same
    type, area and radius; centroid within 1e-4 mm). When several faces match
    (coincident twins), the stored index breaks the tie if it is one of them --
    a placement change never renumbers faces -- then the carried normal does
    (ISSUE-26), and otherwise the relink is refused. Old nodes without a recorded frame are assumed authored at the
    identity placement.
    """
    import FoamApp  # noqa: PLC0415

    from .anchor import FaceSignature, break_tie_by_normal  # noqa: PLC0415

    recorded = getattr(obj, "BaseFrame", None) or FoamApp.Placement()
    moved = _frame_now(obj).multiply(recorded.inverse())
    if moved.isIdentity() or not signatures or len(signatures) < len(targets):
        return None
    current = [FaceSignature.of(face) for face in shape.Faces]
    indices = []
    for reference, encoded in zip(targets, signatures[:len(targets)]):
        try:
            old = FaceSignature.decode(encoded)
        except ValueError:
            return None
        centre = moved.multVec(FoamApp.Vector(*old.centroid))
        found = [
            i for i, sig in enumerate(current, 1)
            if sig.surface_type == old.surface_type
            and abs(sig.area - old.area) <= 1e-5 * max(1.0, old.area)
            and (sig.radius is None) == (old.radius is None)
            and (sig.radius is None or abs(sig.radius - old.radius) <= 1e-5)
            and (FoamApp.Vector(*sig.centroid) - centre).Length <= 1e-4
        ]
        text = str(reference)
        hint = int(text[4:]) if text.startswith("Face") and text[4:].isdigit() else None
        if len(found) > 1 and hint in found:
            found = [hint]
        if len(found) > 1 and old.normal is not None:
            # ISSUE-26: the stored index is not among the twins; the moved
            # normal still tells coincident faces apart (they face opposite).
            turned = moved.Rotation.multVec(FoamApp.Vector(*old.normal))
            found = break_tie_by_normal(
                found, dict(enumerate(current, 1)), (turned.x, turned.y, turned.z))
        if len(found) != 1:
            return None
        indices.append(found[0])
    return indices


def _on_sketch(face, sketch_shape) -> bool:
    """Whether every edge of *face* lies on the sketch (an island region)."""
    import Part  # noqa: PLC0415

    return all(
        sketch_shape.distToShape(Part.Vertex(edge.valueAt(
            (edge.FirstParameter + edge.LastParameter) / 2.0)))[0] < 1e-6
        for edge in face.Edges)


def _sketch_region_face(shape, sketch_shape, signature, reference=None):
    """The imprint region a resized sketch loop now bounds, or None.

    Candidates are faces bounded only by sketch edges (an island region, not
    the body face around it) that contain the old region's centroid or have
    it as their own. Faces of one plane do not overlap, so only a holed
    region adds a second one: BUG-4204, a ring's centroid lies in its hole,
    on the disc inside it (a tube O40/O34 edited to O30 became a solid O30
    rod). Of several, the one still named by `reference` wins, else the one
    nearest the old area.
    """
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    point = Part.Vertex(*signature.centroid)
    centre = FoamApp.Vector(*signature.centroid)
    matches = []
    for index, face in enumerate(shape.Faces, 1):
        if type(face.Surface).__name__ != signature.surface_type:
            continue
        if face.distToShape(point)[0] > 1e-6 and (face.CenterOfMass - centre).Length > 1e-6:
            continue
        if _on_sketch(face, sketch_shape):
            matches.append(index)
    if len(matches) <= 1:
        return matches[0] if matches else None
    named = str(reference or "")
    if named.startswith("Face") and named[4:].isdigit() and int(named[4:]) in matches:
        return int(named[4:])
    return min(matches, key=lambda index: abs(shape.Faces[index - 1].Area - signature.area))


def _source_sketch(obj):
    """The sketch whose regions an edit's stack was imprinted from, or None.

    Walks down the Base chain: a second Pull on the same sketch's regions sits
    on the first Pull, not on the imprint (TD-L2-001).
    """
    current = base_object(obj)
    seen = set()
    while current is not None and current.Name not in seen:
        seen.add(current.Name)
        sketch = getattr(current, "SourceSketch", None)
        if sketch is not None:
            return sketch
        current = base_object(current)
    return None


def _relink_sketch_regions(obj, shape, targets, signatures, sketch=None):
    """Follow a sketch edit through an imprint (TI-C-003).

    A region pulled on an imprint changes size when its sketch loop is edited,
    so the signature rung rightly refuses it. The sketch itself still says
    which region it is: the island its loop bounds, at the same place.
    *sketch*: the sketch, when the caller already knows it (BUG-3866: a Pull on a sketch surface).
    """
    from .anchor import AnchorError, FaceSignature, resolve  # noqa: PLC0415

    sketch = sketch if sketch is not None else _source_sketch(obj)
    sketch_shape = getattr(sketch, "Shape", None)
    if sketch_shape is None or sketch_shape.isNull():
        return None
    indices = []
    for position, reference in enumerate(targets):
        encoded = signatures[position] if position < len(signatures) else ""
        if not encoded:
            return None
        signature = FaceSignature.decode(encoded)
        try:
            indices.append(resolve(shape, reference, signature).index)
            continue
        except AnchorError:
            pass
        index = _sketch_region_face(shape, sketch_shape, signature, reference)
        if index is None or index in indices:
            return None
        indices.append(index)
    return indices


def _relink_same_cylinder(shape, targets, signatures):
    """BUG-4092: follow a cylinder wall that an upstream edit trimmed differently.

    The signature rung refuses a face whose area changed. For a cylindrical wall the cylinder itself says which
    wall it is: one face of the same radius whose axis passes within that radius of the stored centre, with the
    stored centre inside its axial extent. On M7 a Pull Radius upstream (BUG-3599: added material no longer closes
    the keyway) left the next Pull's r16 wall with the keyway opening in it; the wall is the same. Several such
    faces (a wall split in two) stay refused.
    """
    from .anchor import AnchorError, FaceSignature, resolve  # noqa: PLC0415

    indices = []
    for position, reference in enumerate(targets):
        encoded = signatures[position] if position < len(signatures) else ""
        if not encoded:
            return None
        signature = FaceSignature.decode(encoded)
        try:
            indices.append(resolve(shape, reference, signature).index)
            continue
        except AnchorError:
            pass
        if signature.surface_type != "Cylinder" or signature.radius is None:
            return None
        index = _same_cylinder_face(shape, signature)
        if index is None or index in indices:
            return None
        indices.append(index)
    return indices


def _same_cylinder_face(shape, signature):
    """The 1-based index of the one cylinder face that `signature`'s wall lies on, else None."""
    import FoamApp  # noqa: PLC0415

    centre = FoamApp.Vector(*signature.centroid)
    tolerance = max(1e-6, 1e-9 * shape.BoundBox.DiagonalLength)
    found = []
    for index, face in enumerate(shape.Faces, start=1):
        surface = face.Surface
        if type(surface).__name__ != "Cylinder" or abs(round(float(surface.Radius), 6) - signature.radius) > 1e-6:
            continue
        along = (centre - surface.Center).dot(surface.Axis)
        off_axis = (centre - surface.Center - surface.Axis * along).Length
        low, high = _axial_extent(face)
        if off_axis <= signature.radius + tolerance and low - tolerance <= along <= high + tolerance:
            found.append(index)
    return found[0] if len(found) == 1 else None


def outward_normal(face):
    """The face's outward normal -- away from the material.

    `Face.normalAt()` already accounts for the face's orientation in its shell,
    so this does NOT flip on `Orientation == "Reversed"`. Verified against
    upstream 1.1.1 on a box and on a bored solid:

        Face1  x=0   Reversed  ->  (-1, 0, 0)   outward, correct
        Face5  z=0   Reversed  ->  ( 0, 0,-1)   outward, correct
        Face6  z=20  Forward   ->  ( 0, 0, 1)   outward, correct
        bore face    Forward   ->  points into the bore, i.e. away from
                                   material, correct

    An earlier version of this function *did* flip on Reversed, on the
    assumption that normalAt returned the raw surface normal. It does not, and
    the flip inverted the direction of every Pull on a reversed face -- while
    still producing a valid solid, so nothing downstream caught it. The
    accessor is kept as the single place this decision is made, and this
    docstring is the evidence for why it makes no correction.
    """
    u0, u1, v0, v1 = face.ParameterRange
    return face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)


#: BUG-3908: a surface kind in the user's words (the rest are the kernel's name in lower case)
_SURFACE_WORDS = {"SurfaceOfRevolution": "revolved surface", "BSplineSurface": "freeform surface",
                  "BezierSurface": "freeform surface", "OffsetSurface": "offset surface", "Toroid": "torus",
                  "SurfaceOfExtrusion": "extruded surface"}


def _require_planar(face, reference: str, op: str = "DIRECT.PULL.PLANAR"):
    # BUG-2841: the message names the operation that refused (Move Face said DIRECT.PULL.PLANAR)
    kind = type(face.Surface).__name__
    if kind != "Plane":
        kind = _SURFACE_WORDS.get(kind, kind.lower())
        raise DirectEditError(f"{reference} is a {kind}, not a plane. {op} is certified for planar faces only.")


def _boolean_material(shape):
    """Use the solid carried by an imprint as the boolean operand.

    Boolean Fragments keeps the sketch's section edges alongside the solid in
    a valid Compound. OCCT cannot fuse that mixed-dimensional compound with an
    extruded face (it reports ``Null shape``), even though the solid itself is
    valid. The source feature and its FaceN targets stay intact; only the
    material operand for the new boolean is reduced to its sole solid.
    """
    solids = shape.Solids
    if len(solids) != 1:
        raise DirectEditError("Pull requires exactly one solid base")
    # Imprints may carry extra section edges, but an independent face or
    # shell is product geometry. Reducing that compound to its solid would
    # silently delete the surface from the new feature.
    if len(shape.Faces) != len(solids[0].Faces):
        raise DirectEditError(
            "Pull cannot reduce a base with independent surface geometry; "
            "select a single solid body"
        )
    return solids[0].copy()


def _faces_by_edge(shape) -> dict:
    """{1-based edge index: the distinct faces holding that edge}, built in one pass over the faces."""
    owners: dict = {}
    for face in shape.Faces:
        for edge in face.Edges:
            try:
                held = owners.setdefault(shape.findSubShape(edge)[1], [])
            except Exception:  # noqa: BLE001 - an edge OCCT cannot place has no owners to compare
                continue
            if not any(face.isSame(other) for other in held):
                held.append(face)
    return owners


def _coplanar_seams(shape):
    """Edges splitting one plane into imprint regions (both sides coplanar)."""
    seams = []
    edges = shape.Edges
    # BUG-2242: one `ancestorsOfType` per edge walks the whole shape each time (8.7 s for the 8151 edges of the
    # 906-face plate, inside a Pull preview). The edge -> faces map comes from one pass over the faces.
    owners = _faces_by_edge(shape)
    # PLAN-021 2A item 3: a face holds several edges; reading its Surface per edge built a B-spline wrapper each
    # time (34236 reads, 10 s of a 2172-face pull). The faces in `owners` are the same objects per face.
    planes = {}

    def plane(face):  # (outward normal, position) of a planar face, else None; once per face
        if id(face) not in planes:
            surface = face.Surface
            planes[id(face)] = ((outward_normal(face), surface.Position)
                                if type(surface).__name__ == "Plane" else None)
        return planes[id(face)]

    for index in sorted(owners):
        edge, faces = edges[index - 1], owners[index]
        if len(faces) != 2:
            continue
        first, second = (plane(f) for f in faces)
        if first is None or second is None:
            continue
        normal = first[0]
        if normal.getAngle(second[0]) > 1e-6:
            continue
        if abs((second[1] - first[1]).dot(normal)) > 1e-7:
            continue
        seams.append(edge)
    return seams


def keep_imprints(base, result):
    """Re-imprint the base's region seams that `removeSplitter` merged away.

    An imprinted face (a sketch's rectangle and circle on a top face) is a set
    of coplanar faces. Fusing a boss and removing splitters merges every
    untouched sibling back into one face, so the next region can no longer be
    picked (TI-C-002). Seams still lying on the result's boundary are imprinted
    again; anything that would change the material keeps the plain result.
    """
    import Part  # noqa: PLC0415

    if len(getattr(result, "Solids", ())) != 1:
        return result
    seams = _coplanar_seams(base)
    if not seams:
        return result
    boundary = Part.Compound(result.Faces)
    lying = []
    for edge in seams:
        first, last = edge.FirstParameter, edge.LastParameter
        points = (edge.valueAt(first), edge.valueAt((first + last) / 2.0), edge.valueAt(last))
        if all(boundary.distToShape(Part.Vertex(p))[0] < 1e-6 for p in points):
            lying.append(edge)
    if not lying:
        return result
    import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415

    try:
        split = SplitAPI.booleanFragments([result, Part.Compound(lying)], "Standard")
    except Exception:  # noqa: BLE001 - the unsplit result is still correct
        return result
    solids = [solid for solid in split.Solids if abs(solid.Volume) > 1e-9]
    if len(solids) != 1 or not solids[0].isValid():
        return result
    if abs(solids[0].Volume - result.Volume) > max(1e-7, abs(result.Volume) * 1e-9):
        return result
    return solids[0]


def _pull_corners(faces, distance_mm: float) -> list:
    """Wedges that close the gap between two pulled faces (TI-A-17).

    Extruding two faces that meet at a convex edge leaves the corner between
    the prisms empty -- a notch -- where offsetting both planes fills it. The
    fill is the cross-section bounded by the edge, both extrusion vectors and
    the point where the two offset planes meet, swept along the shared edge.
    Where three pulled faces meet at a convex vertex, the slab intersection
    {x : 0 <= n_i . (x - p) <= d} closes the remaining corner.
    """
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    corners = []
    convex = set()
    for i, first in enumerate(faces):
        for j in range(i + 1, len(faces)):
            second = faces[j]
            n1, n2 = outward_normal(first), outward_normal(second)
            cos = n1.dot(n2)
            if abs(cos) > 1.0 - 1e-6:
                continue
            for edge in first.Edges:
                if type(edge.Curve).__name__ != "Line" or len(edge.Vertexes) != 2:
                    continue
                if not any(edge.isSame(other) for other in second.Edges):
                    continue
                start, end = edge.Vertexes[0].Point, edge.Vertexes[1].Point
                if (second.CenterOfMass - start).dot(n1) > -1e-9:
                    continue  # concave: the two prisms already overlap
                convex.add((i, j))
                meet = start + (n1 + n2) * (distance_mm / (1.0 + cos))
                ring = [start, start + n1 * distance_mm, meet, start + n2 * distance_mm, start]
                corners.append(Part.Face(Part.makePolygon(ring)).extrude(end - start))

    d = distance_mm
    for i, j, k in (t for t in _triples(len(faces))
                    if {(t[0], t[1]), (t[0], t[2]), (t[1], t[2])} <= convex):
        normals = [outward_normal(faces[n]) for n in (i, j, k)]
        rows = [c for n in normals for c in (n.x, n.y, n.z, 0.0)]
        inverse = FoamApp.Matrix(*rows, 0.0, 0.0, 0.0, 1.0).inverse()
        for vertex in faces[i].Vertexes:
            if not all(any(vertex.isSame(v) for v in faces[n].Vertexes) for n in (j, k)):
                continue
            p = vertex.Point

            def at(a, b, c, p=p):
                return p + inverse.multVec(FoamApp.Vector(a, b, c))

            ring = [at(0, 0, 0), at(d, 0, 0), at(d, d, 0), at(0, d, 0), at(0, 0, 0)]
            corners.append(Part.Face(Part.makePolygon(ring)).extrude(at(0, 0, d) - p))
    return corners


def extends_planar_neighbours(shape, faces) -> bool:
    """True when a normal pull of ``faces`` should continue their neighbours'
    planes (IA-A-01 stage 1) rather than stack a straight slab.

    That holds when every neighbour is planar, at least one is drafted (not
    parallel to the motion -- a square wall already continues as the slab),
    and no two pulled faces touch: each face's column then has a neighbour
    plane on every side. Rounds and other curved neighbours keep the slab
    path, which warns (IA-A-02).
    """
    import Part  # noqa: PLC0415

    drafted = False
    for face in faces:
        normal = outward_normal(face)
        for edge in face.Edges:
            for other in shape.ancestorsOfType(edge, Part.Face):
                if other.isSame(face):
                    continue
                if any(other.isSame(f) for f in faces):
                    return False
                if type(other.Surface).__name__ != "Plane":
                    return False
                if abs(float(outward_normal(other).dot(normal))) > 1e-6:
                    drafted = True
    return drafted


def shaped_neighbours(shape, faces) -> list:
    """Faces next to ``faces`` that a straight slab will not extend: rounds and
    drafted walls (IA-A-02). A wall is fine only when parallel to the motion:
    a plane whose normal is perpendicular to the moved face's, or a cylinder
    (a hole or boss wall) whose axis is along it."""
    import Part  # noqa: PLC0415

    found = []
    for face in faces:
        normal = outward_normal(face)
        for edge in face.Edges:
            for other in shape.ancestorsOfType(edge, Part.Face):
                if any(other.isSame(f) for f in faces) or any(other.isSame(f) for f in found):
                    continue
                surface = type(other.Surface).__name__
                if surface == "Plane" and abs(float(outward_normal(other).dot(normal))) < 1e-6:
                    continue
                if surface == "Cylinder" and abs(
                    abs(float(other.Surface.Axis.dot(normal))) - 1.0
                ) < 1e-6:
                    continue
                found.append(other)
    return found


def _bordering_rounds(solid, faces) -> list:
    """The blend faces along the pulled faces' edges, with the rest of their
    chain: same-radius cylinders and the sphere/torus corner patches between
    them. A round that only touches the face at a corner is still part of
    the ring that must come off for the face to move. A wall along the pull
    (BUG-4298: the bore of a tube whose end is pulled) is no round: it follows."""
    import Part  # noqa: PLC0415

    rounds = []
    for face in faces:
        normal = outward_normal(face)
        for edge in face.Edges:
            for other in solid.ancestorsOfType(edge, Part.Face):
                if (type(other.Surface).__name__ != "Plane" and not _along(other, normal)
                        and not any(other.isSame(f) for f in faces + rounds)):
                    rounds.append(other)
    grown = True
    while grown:
        grown = False
        for blend in list(rounds):
            kind = type(blend.Surface).__name__
            for edge in blend.Edges:
                for other in solid.ancestorsOfType(edge, Part.Face):
                    if any(other.isSame(f) for f in faces + rounds):
                        continue
                    other_kind = type(other.Surface).__name__
                    if other_kind in ("Sphere", "Toroid") or (
                        other_kind == kind == "Cylinder"
                        and abs(other.Surface.Radius - blend.Surface.Radius) < 1e-9
                    ):
                        rounds.append(other)
                        grown = True
    return rounds


def _round_radius(face):
    """A blend face's radius: a cylinder's or sphere's radius, a torus's minor radius (the round of a circular
    edge, BUG-4298); None for any other surface."""
    surface = face.Surface
    kind = type(surface).__name__
    if kind in ("Cylinder", "Sphere"):
        return float(surface.Radius)
    if kind == "Toroid":
        return float(surface.MinorRadius)
    return None


def _moved_plane(shape, face, offset):
    """The planar faces of ``shape`` on ``face``'s plane shifted by ``offset``."""
    normal = outward_normal(face)
    level = float(face.CenterOfMass.dot(normal)) + offset
    return [
        f for f in shape.Faces
        if type(f.Surface).__name__ == "Plane"
        and float(outward_normal(f).dot(normal)) > 1.0 - 1e-6
        and abs(float(f.CenterOfMass.dot(normal)) - level) < 1e-6
    ]


def follow_neighbours(shape, faces, distance_mm: float):
    """IA-A-01 stage 2: pull planar ``faces`` so every neighbour follows.

    OCCT's face offset (``offsetFaces``: BRepOffset_MakeOffset with the picked
    faces at ``distance_mm``, every other face at zero, intersection joins)
    moves the faces and extends or trims each neighbour on its own surface:
    drafted, cylindrical and conical walls, and picked faces that touch.
    OCCT cannot offset next to a round (it returns a null shape), so then the
    rounds along the faces are removed (defeaturing extends their walls back
    to the sharp edge), the sharp body is offset, and the same edges are
    rounded again at the original radius -- the way a round is resized.

    Returns None when OCCT cannot do it, so the caller keeps the slab (which
    then warns): several solids, an imprinted (coplanar) neighbour, rounds of
    mixed radii, or any result that is not one valid solid with the face moved
    by the distance.
    """
    import Part  # noqa: PLC0415

    if len(shape.Solids) != 1 or len(shape.Faces) != len(shape.Solids[0].Faces):
        return None
    solid = shape.Solids[0]
    for face in faces:
        for edge in face.Edges:
            for other in solid.ancestorsOfType(edge, Part.Face):
                if not other.isSame(face) and any(
                        other.isSame(f) for f in _moved_plane(solid, face, 0.0)):
                    return None  # an imprinted region: its sibling would be left as a step
    if not _offset_is_affordable(solid, faces):
        return None
    result = _offset_faces(solid, faces, distance_mm)
    if result is not None:
        return result
    rounds = _bordering_rounds(solid, faces)
    radii = {round(_round_radius(r), 9) for r in rounds if _round_radius(r) is not None}
    if len(radii) != 1:
        return None
    sharp = _defeature_heal(solid, rounds)
    if sharp is None:
        return None
    sharp = sharp.Solids[0]
    picked = []
    from ..cad.closed_shell import _interior_points  # noqa: PLC0415

    for face in faces:
        inside = _interior_points(face, 1)[0]  # BUG-4298: a ring's centre of mass lies in its hole
        matches = [f for f in _moved_plane(sharp, face, 0.0)
                   if f.isInside(inside, 1e-6, True)]
        if len(matches) != 1:
            return None
        picked.append(matches[0])
    boundary = Part.Compound(solid.Faces)
    edges = [e for e in sharp.Edges if boundary.distToShape(
        Part.Vertex(e.valueAt((e.FirstParameter + e.LastParameter) / 2.0)))[0] > 1e-6]
    if not edges:
        return None
    radius = radii.pop()
    try:
        # Only a blend of those edges comes back as itself: a cove cut by a
        # cylinder also defeatures to a sharp edge, but rounding that edge
        # would turn it convex.
        same = sharp.makeFillet(radius, edges)
    except Exception:  # noqa: BLE001
        return None
    if abs(abs(same.Volume) - abs(solid.Volume)) > 1e-6 * max(1.0, abs(solid.Volume)):
        return None
    moved = _offset_faces(sharp, picked, distance_mm)
    if moved is None and not shaped_neighbours(sharp, picked):
        moved = _slab_moved(sharp, picked, distance_mm)  # BUG-4298: OCCT's offset raised on the sharp tube end
    if moved is None:
        return None
    again = _matching_edges(moved, edges, picked, distance_mm)
    if len(again) != len(edges):
        return None
    try:
        result = moved.makeFillet(radius, again)
    except Exception:  # noqa: BLE001 - the round no longer fits; keep the slab
        return None
    return _followed(result, solid, faces, distance_mm, rounds)


def _slab_moved(sharp, picked, distance_mm):
    """``sharp`` with ``picked`` moved by the slab of each face, for faces whose every neighbour runs along the pull
    (nothing to extend or trim, so the slab is exact), refined so the walls stay one face each; or None."""
    try:
        slabs = [face.extrude(outward_normal(face) * distance_mm) for face in picked]
        result = _tight_refined(_apply_slabs(sharp, slabs, distance_mm > 0))
    except Exception:  # noqa: BLE001 - the kernel cannot do it: the caller keeps the slab path
        return None
    if result.isNull() or len(result.Solids) != 1:
        return None
    return _followed(result.Solids[0], sharp, picked, distance_mm)


def _trimmed_pieces(shape, faces, distance_mm: float):
    """BUG-3764: a pull in (``distance_mm`` < 0) whose shaped neighbours OCCT could not trim: the material beyond
    each face's moved plane that touches the face, or None to keep the slab.

    A straight slab cuts only the face's own outline, so a wall that flares out below the face (the drone's
    lofted blade tip: 2.7 mm2 at the tip, 6.4 mm2 10 mm in) left slivers standing to the old height. Cutting
    the whole region beyond the moved plane trims every neighbour on its own surface. The region is used only
    when it is bounded by the moved plane, the picked faces and their direct neighbours: a pull that reaches
    past the neighbours (a boss top pushed into the plate it stands on) keeps the slab, a pocket of its outline.
    """
    import Part  # noqa: PLC0415

    if len(shape.Solids) != 1:
        return None
    solid = shape.Solids[0]
    box = solid.BoundBox
    span = 4.0 * box.DiagonalLength + 4.0 * abs(distance_mm)
    tolerance = max(1e-6, 1e-7 * box.DiagonalLength, _slab_fuzzy(solid))
    pieces = []
    for face in faces:
        normal = outward_normal(face)
        level = face.CenterOfMass + normal * distance_mm
        neighbours = [face] + [other for edge in face.Edges for other in solid.ancestorsOfType(edge, Part.Face)
                               if not other.isSame(face)]
        plates = []
        for edge in [e for near in neighbours for e in near.Edges]:
            plates.extend(wall for wall in solid.ancestorsOfType(edge, Part.Face) if _along(wall, normal)
                          and _stands_on(face, wall, tolerance) and not any(wall.isSame(p) for p in plates))
        beside = neighbours + plates
        neighbours += _side_walls(solid, neighbours, normal)
        try:
            plane = Part.Plane(level, normal).toShape(-span / 2.0, span / 2.0, -span / 2.0, span / 2.0)
            beyond = solid.common(plane.extrude(normal * span))
            for plate in plates:  # BUG-5173: a tab standing on a plate gets shorter, the plate stays
                beyond = beyond.common(_outside(plate, span))
        except Exception:  # noqa: BLE001 - the kernel cannot split it: the slab
            return None
        touching = [s for s in beyond.Solids if s.distToShape(face)[0] <= tolerance]
        if not touching:
            return None
        try:
            front = _outside(face, span)
            ahead = [part for piece in touching for part in piece.common(front).Solids
                     if part.Volume > tolerance * face.Area]
        except Exception:  # noqa: BLE001 - the kernel cannot tell: the slab
            return None
        cuts = [(plate.CenterOfMass, outward_normal(plate)) for plate in plates]
        for part in ahead:  # the body may go on in front of the face only as its own neighbours (the round at a foot)
            for side in part.Faces:
                if not (any(_on_plane(side, point, up, tolerance) for point, up in cuts + [(face.CenterOfMass, normal)])
                        or _lies_on_any(side, beside, tolerance)):
                    return None
        for piece in touching:
            for side in piece.Faces:
                if not (any(_on_plane(side, point, up, tolerance) for point, up in cuts + [(level, normal)])
                        or _lies_on_any(side, neighbours, tolerance)):
                    return None
        pieces.extend(touching)
    return pieces


def _outside(face, span):
    """The half-space (a block of size ``span``) on the outer side of flat ``face``."""
    import Part  # noqa: PLC0415

    normal = outward_normal(face)
    half = span / 2.0
    return Part.Plane(face.CenterOfMass, normal).toShape(-half, half, -half, half).extrude(normal * span)


def _stands_on(face, wall, tolerance) -> bool:
    """Whether flat ``wall`` is what ``face`` stands on (a plate under a tab): all of ``face`` lies outside it."""
    if type(wall.Surface).__name__ != "Plane":
        return False
    normal = outward_normal(wall)
    heights = [float((v.Point - wall.CenterOfMass).dot(normal)) for v in face.Vertexes]
    return min(heights) >= -tolerance and max(heights) > tolerance


def _side_walls(solid, faces, normal) -> list:
    """BUG-4278: the walls running along ``normal`` (planes containing it, cylinders about it) reached from ``faces``
    across edges, through such walls only. An end face with a 1 mm chamfer pulled in 2 mm passes the chamfer: the
    region beyond the moved plane is also bounded by the shaft's wall, a neighbour of the chamfer, and the slab
    left a ring of that wall standing round a pocket. Walls along the pull follow it (the part gets shorter); a
    face across the pull (the plate a boss stands on) stops the region, so that pull keeps the slab."""
    import Part  # noqa: PLC0415

    found, todo = [], list(faces)
    while todo:
        for edge in todo.pop().Edges:
            for other in solid.ancestorsOfType(edge, Part.Face):
                if any(other.isSame(known) for known in faces + found) or not _along(other, normal):
                    continue
                found.append(other)
                todo.append(other)
    return found


def _along(face, normal) -> bool:
    """A plane containing ``normal`` or a cylinder whose axis is ``normal``."""
    surface = face.Surface
    kind = type(surface).__name__
    if kind == "Plane":
        return abs(float(face.normalAt(0, 0).dot(normal))) <= 1e-9
    if kind == "Cylinder":
        return abs(abs(float(surface.Axis.dot(normal))) - 1.0) <= 1e-9
    return False


def _on_plane(face, point, normal, tolerance) -> bool:
    return type(face.Surface).__name__ == "Plane" and all(
        abs(float((v.Point - point).dot(normal))) <= tolerance for v in face.Vertexes)


def _lies_on_any(face, candidates, tolerance) -> bool:
    """Every sample of ``face`` (vertices, edge midpoints, an inner point) lies on one of ``candidates``."""
    import Part  # noqa: PLC0415

    samples = [v.Point for v in face.Vertexes]
    samples += [e.valueAt((e.FirstParameter + e.LastParameter) / 2.0) for e in face.Edges]
    u0, u1, v0, v1 = face.ParameterRange
    for a, b in ((0.5, 0.5), (0.3, 0.6), (0.6, 0.3)):
        u, v = u0 + (u1 - u0) * a, v0 + (v1 - v0) * b
        if face.isPartOfDomain(u, v):
            samples.append(face.valueAt(u, v))
    for other in candidates:
        if all(other.distToShape(Part.Vertex(p))[0] <= tolerance for p in samples):
            return True
    return False


#: BUG-2181: above this many faces OCCT's face offset (which re-intersects every face, including each whole
#: neighbouring wall) is not attempted next to a non-analytic neighbour. The pavilion's door jamb between two
#: B-spline walls (2172 faces) ran it for 262 s and got a solid `_followed` rejects.
FOLLOW_MAX_FACES = 300
_ANALYTIC_SURFACES = frozenset({"Plane", "Cylinder", "Cone", "Sphere", "Toroid"})


def _offset_is_affordable(solid, faces) -> bool:
    """False for a big body whose neighbours of ``faces`` are spline/swept surfaces."""
    if len(solid.Faces) <= FOLLOW_MAX_FACES:
        return True
    return all(type(f.Surface).__name__ in _ANALYTIC_SURFACES for f in shaped_neighbours(solid, faces))


def _offset_faces(solid, picked, distance_mm):
    """``solid`` with ``picked`` offset and every other face extended or
    trimmed to them (intersection joins), or None.

    BUG-4417: OCCT offsets the whole solid, every face at zero but the picked ones, so a feature far from them
    decides the time and the outcome: on the hinge leaf three overlapping countersunk holes 7 mm from a 2.5 x 60
    end face made each offsetFaces run 38 s and fail (twice per Pull, 77 s). So the solid is offset without the
    features away from the picked faces (`_local_offset`); the whole solid, within `KERNEL_OFFSET_BUDGET_S`, only
    when that cannot be done."""
    local = _local_offset(solid, picked, distance_mm)
    if local is False:
        return None
    if local is not None:
        return local
    result = _offset_call(solid, picked, distance_mm)
    return None if result is None else _followed(result, solid, picked, distance_mm)


def _offset_call(solid, faces, distance_mm):
    """The one solid of OCCT's offsetFaces of ``faces`` by the distance within `KERNEL_OFFSET_BUDGET_S`, or None."""
    offsets = {face: float(distance_mm) for face in faces}
    try:
        try:
            result = solid.offsetFaces(offsets, KERNEL_OFFSET_BUDGET_S)
        except TypeError:  # a Part without the budget argument
            result = solid.offsetFaces(offsets)
    except Exception:  # noqa: BLE001 - OCCT cannot offset it (or ran out of time); the caller decides
        return None
    if result is None or result.isNull() or len(result.Solids) != 1:
        return None
    return result.Solids[0]


def _far_features(solid, near) -> list:
    """The faces of ``solid`` defeaturing may take off without touching ``near``: every curved face not in it, and
    a plane every neighbour of which is such a face (a counterbore's floor)."""
    import Part  # noqa: PLC0415

    far = [f for f in solid.Faces
           if type(f.Surface).__name__ != "Plane" and not any(f.isSame(n) for n in near)]
    for face in solid.Faces:
        if type(face.Surface).__name__ != "Plane" or any(face.isSame(n) for n in near):
            continue
        others = [o for e in face.Edges for o in solid.ancestorsOfType(e, Part.Face) if not o.isSame(face)]
        if others and all(any(o.isSame(f) for f in far) for o in others):
            far.append(face)
    return far


def _same_face(shape, face):
    """The face of ``shape`` that is planar ``face`` unchanged (defeaturing rebuilds every face), or None."""
    from ..cad.closed_shell import _interior_points  # noqa: PLC0415

    inside = _interior_points(face, 1)[0]
    found = [f for f in _moved_plane(shape, face, 0.0)
             if abs(f.Area - face.Area) <= 1e-7 * max(1.0, face.Area) and f.isInside(inside, 1e-6, True)]
    return found[0] if len(found) == 1 else None


def _local_offset(solid, picked, distance_mm):
    """BUG-4417: `_offset_faces` on ``solid`` without its far features: None when that does not apply (nothing
    far, a big body, defeaturing cannot take them off, or the material change reaches them), False when the
    offset of the lighter body fails or is not a follow, else the solid with the picked faces moved.

    The faces that share a vertex with a picked face stay; the curved faces away from them (holes, rounds,
    bosses) are taken off by defeaturing, the lighter body is offset, and the material that offset added or
    removed is added to or removed from ``solid``. That is the offset of ``solid`` only when the change does not
    reach a feature taken off, which is checked."""
    import Part  # noqa: PLC0415

    if len(solid.Faces) > FOLLOW_MAX_FACES:
        return None
    near = []
    for face in picked:
        for vertex in face.Vertexes:
            near.extend(f for f in solid.ancestorsOfType(vertex, Part.Face) if not any(f.isSame(n) for n in near))
    far = _far_features(solid, near)
    if not far:
        return None
    try:
        lighter = solid.defeaturing(far)
    except Exception:  # noqa: BLE001 - OCCT cannot take those faces off: the whole solid
        return None
    if lighter is None or lighter.isNull() or len(lighter.Solids) != 1 or len(lighter.Faces) >= len(solid.Faces):
        return None
    lighter = lighter.Solids[0]
    kept = [_same_face(lighter, face) for face in picked]
    if any(face is None for face in kept):
        return None
    moved = _offset_call(lighter, kept, distance_mm)
    if moved is None or _followed(moved, lighter, kept, distance_mm) is None:
        # Not a follow even without the far features (OCCT returned the body unchanged, or moved a whole tangent
        # chain: it does either on the same leaf from run to run): the whole solid's offset meets the same faces.
        return False
    try:
        added, removed = moved.cut(lighter), lighter.cut(moved)
    except Exception:  # noqa: BLE001 - the change cannot be measured: the whole solid
        return None
    change = added.Solids + removed.Solids
    if not change:
        return False
    try:
        apart = Part.Compound(change).distToShape(Part.Compound(far))[0] > max(1e-6, _slab_fuzzy(solid))
    except Exception:  # noqa: BLE001 - the distance cannot be measured: the whole solid
        apart = False
    if not apart:
        return None  # a feature taken off is in the change: only the whole solid's offset knows it
    try:
        result = solid.cut(removed) if removed.Solids else solid
        result = result.fuse(added) if added.Solids else result
        result = keep_imprints(solid, _tight_refined(result))
    except Exception:  # noqa: BLE001 - the kernel cannot carry the change over
        return False
    if result.isNull() or len(result.Solids) != 1:
        return False
    change_mm3 = abs(moved.Volume) - abs(lighter.Volume)
    if abs(abs(result.Volume) - abs(solid.Volume) - change_mm3) > max(
            1e-6, 1e-4 * abs(change_mm3), PULL_BODY_SLACK * abs(solid.Volume)):
        return None  # the change met material the lighter body does not have (or lacks material it has)
    followed = _followed(result.Solids[0], solid, picked, distance_mm)
    return False if followed is None else followed


def _followed(result, solid, moved, distance_mm, rounds=()):
    """``result`` if it is one valid solid with each ``moved`` face moved by
    the distance, every other face of ``solid`` but the ``rounds`` still on
    its own surface, and material changed on the distance's side, else None.

    The surface test is what catches OCCT offsetting more than was asked:
    across a tangent neighbour it offsets the whole tangent chain (a wall
    tangent to a half-cylinder moves the cylinder and the far wall too).
    """
    if result.isNull() or not result.isValid() or len(result.Solids) != 1:
        return None
    if any(not _moved_plane(result, face, distance_mm) for face in moved):
        return None
    for face in solid.Faces:
        if any(face.isSame(f) for f in moved) or any(face.isSame(f) for f in rounds):
            continue
        if not _surface_kept(result, face):
            return None
    if (abs(result.Volume) - abs(solid.Volume)) * distance_mm <= 0.0:
        return None
    return result


def _surface_kept(result, face) -> bool:
    """Whether some face of ``result`` lies on ``face``'s surface (same kind,
    through two of its points), however it was extended or trimmed."""
    u0, u1, v0, v1 = face.ParameterRange
    points = [face.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b) for a, b in ((0.3, 0.4), (0.7, 0.6))]
    kind = type(face.Surface).__name__
    for other in result.Faces:
        if type(other.Surface).__name__ != kind:
            continue
        surface = other.Surface
        try:
            if all((surface.value(*surface.parameter(p)) - p).Length < 1e-6 for p in points):
                return True
        except Exception:  # noqa: BLE001 - a point the surface cannot project
            continue
    return False


def _matching_edges(result, edges, picked, distance_mm):
    """``result``'s edges where the sharp body's ``edges`` went: shifted with a
    picked face they lie on, or still on their line when a neighbour moved."""
    import Part  # noqa: PLC0415

    found = []

    def take(edge):
        if not any(edge.isSame(e) for e in found):
            found.append(edge)

    for edge in edges:
        first, last = edge.FirstParameter, edge.LastParameter
        points = [edge.valueAt(first + (last - first) * k) for k in (0.25, 0.5, 0.75)]
        on = [f for f in picked if all(f.isInside(p, 1e-6, True) for p in points)]
        if on:
            shift = outward_normal(on[0]) * distance_mm
            for other in result.Edges:
                if all(other.distToShape(Part.Vertex(p + shift))[0] < 1e-6 for p in points):
                    take(other)
        elif type(edge.Curve).__name__ == "Line":
            start = edge.Vertexes[0].Point
            direction = edge.Vertexes[1].Point - start
            direction.normalize()
            for other in result.Edges:
                if type(other.Curve).__name__ != "Line":
                    continue
                if all(((v.Point - start) - direction * (v.Point - start).dot(direction)).Length
                       < 1e-6 for v in other.Vertexes):
                    take(other)
    return found


def _triples(count: int):
    return ((i, j, k) for i in range(count) for j in range(i + 1, count)
            for k in range(j + 1, count))


def _apply_slabs(solid, slabs: list, add: bool):
    """Fuse (add) or cut (remove) every slab in ONE Boolean over the solid.

    BUG-2181: one Boolean per pulled face rebuilt the whole solid N times (two cuts, 15 s on the 906-face
    plate); a single n-ary operation intersects the solid with all slabs once. A null or failed n-ary result
    falls back to the one-at-a-time sequence, which is the previous behaviour.

    BUG-2481: the Boolean runs with the body's own tolerance as its fuzzy value (`_slab_fuzzy`). A slab's side
    face is the extrusion of a face edge; where that edge lies on a curved neighbour (the pavilion door jamb's
    B-spline side edges on skin Face3/Face1999) the side face leaves the neighbour at a small angle, and with
    fuzzy 0 the face/face intersection walked along the skin instead of stopping at the shared edge: an edge
    ending 28.27 mm from the slab's far corner, vertex tolerance 29.68 mm, 2.4e6 mm3 of the slab missing.
    """
    fuzzy = _slab_fuzzy(solid)

    def boolean(shape, tools):
        if fuzzy > 0.0:
            return shape.fuse(tools, fuzzy) if add else shape.cut(tools, fuzzy)
        return shape.fuse(tools) if add else shape.cut(tools)

    if len(slabs) > 1:
        try:
            combined = boolean(solid, slabs)
            if not combined.isNull() and combined.Solids:
                return combined
        except Exception:  # noqa: BLE001 - OCCT reports a failed n-ary Boolean by raising
            pass
    result = solid
    for slab in slabs:
        result = boolean(result, [slab] if fuzzy > 0.0 else slab)
    return result


#: BUG-2481: the largest fuzzy value a slab Boolean takes from its body (twice the 0.005 mm a STEP import carries);
#: a body with larger (damaged) tolerances is healed before the edit (`_heal_inherited`), never fused looser.
SLAB_FUZZY_CAP_MM = 0.01


def _slab_fuzzy(solid) -> float:
    """The body's largest edge/vertex tolerance, capped at SLAB_FUZZY_CAP_MM; 0.0 for a stand-in."""
    try:
        from ..cad.tolerance_health import max_tolerance  # noqa: PLC0415
        return min(float(max_tolerance(solid)), SLAB_FUZZY_CAP_MM)
    except Exception:  # noqa: BLE001 - a test double without edges: the plain Boolean
        return 0.0


#: PLAN-021 2A.0 (BUG-2345, BUG-2337): slack on the slab bound of `check_pull_material`. The slab path's
#: volume change can only be smaller than the slabs' own volume (overlap with existing material, a curved
#: neighbour: pavilion Face65 +20 mm measured 563,340 of 587,542 mm3), never larger, so only the upper side is
#: bounded: 5 % of the bound plus 1e-7 of the body for OCCT's volume integration on B-spline bodies. The
#: failures it catches are of the order of the whole body (door jamb -886e9 mm3, slot wall +422e9 mm3).
PULL_BOUND_SLACK = 0.05
PULL_BODY_SLACK = 1.0e-7


def check_pull_material(before_mm3, after_mm3, faces_before, faces_after, area_mm2, distance_mm,
                        bound_mm3=None) -> None:
    """Refuse a planar-pull result that is not the body with the face moved (PLAN-021 2A.0).

    Volumes are magnitudes. A pull out must add material and a pull in remove it; with ``bound_mm3`` (the
    slabs' own volume, slab path only) the change may not exceed it; a pull out must not drop half the body's
    faces (the door jamb fuse returned the 6-face slab alone, which is a valid solid). Kernel-free.
    """
    delta = after_mm3 - before_mm3
    wrong = []
    if delta * distance_mm <= 0.0:
        wrong.append("a pull %s should %s material" % ("out" if distance_mm > 0 else "in",
                                                       "add" if distance_mm > 0 else "remove"))
    if bound_mm3 is not None and abs(delta) > (bound_mm3 * (1.0 + PULL_BOUND_SLACK)
                                               + PULL_BODY_SLACK * before_mm3 + 1.0e-6):
        wrong.append(f"the pulled slab holds only {bound_mm3:,.0f} mm3")
    if distance_mm > 0 and faces_after < faces_before // 2:
        wrong.append(f"the body had {faces_before} faces and the result has {faces_after}")
    if wrong:
        share = 100.0 * delta / before_mm3 if before_mm3 else 0.0
        raise DirectEditError(
            f"the kernel returned a wrong body for this pull and it was refused: the material changed by "
            f"{delta:+,.0f} mm3 ({share:+.3g} % of the body) where {distance_mm:.6g} mm x {area_mm2:,.0f} mm2 "
            f"of face is {abs(distance_mm) * area_mm2:,.0f} mm3, and {'; '.join(wrong)}. "
            f"The previous revision is kept.")


#: How far outside a picked face `require_sound_body` probes the body's own inside/outside test (mm).
SOUND_PROBE_MM = 0.01
#: BUG-3879: a probe point must lie at least this far (mm) from the face's own edges. At the edge the point
#: `SOUND_PROBE_MM` above the face can be ON the neighbouring face (K07_fused_r90: the centre of Face3, the box top
#: around the cylinder, lies on the cylinder's circle, and the point above it on the cylinder wall), which the
#: classifier rightly calls inside: a sound body was refused.
SOUND_EDGE_CLEARANCE_MM = 10.0 * SOUND_PROBE_MM
#: The soundness verdicts of the last few bodies probed: (solid, `_body_key`, reference probed, sound). A solid is
#: the same body state while it shares its TShape (`isPartner`) or its key; a pull makes a new one, so the entry is
#: simply not found.
_SOUND = []
_SOUND_KEEP = 4


def _body_key(body):
    """PLAN-021 3A: the same body state in another document (a preview's staged clone, then the commit's
    replica object: different TShapes, one body), so the 9 s classifier runs once per body per edit: element
    counts, largest tolerance, box and the mean of the vertex points. None for a stand-in it cannot read."""
    try:
        from ..cad.tolerance_health import _fingerprint  # noqa: PLC0415

        points = [v.Point for v in body.Vertexes]
        mean = [round(sum(getattr(p, c) for p in points) / max(len(points), 1), 6) for c in "xyz"]
        key = _fingerprint(body)
        # a document copy writes the tolerance as text: the last bit changes (0.024453333981945307 -> ...453)
        return (*key[:3], float("%.12g" % key[3]), *key[4:], *mean)
    except Exception:  # noqa: BLE001 - only the TShape match then
        return None


def _edge_clearance(face, point) -> float:
    """How far `point` (on `face`) lies from the face's edges, in mm; infinite for a face without edges."""
    edges = getattr(face, "Edges", None) or ()
    if not edges:
        return float("inf")
    import Part  # noqa: PLC0415

    vertex = Part.Vertex(point)
    return min(edge.distToShape(vertex)[0] for edge in edges)


def require_sound_body(shape, face, reference: str) -> None:
    """Refuse at once, before any Boolean, a body whose own inside/outside test fails next to ``face``.

    PLAN-021 2A.3: a body saved to a FoamCAD file by the fixed-point writer (BUG-2351) reopens with lost digits;
    the shape check may still pass, but the kernel classifies points outside it as inside, so every Boolean on
    it returns a wrong body after 15-45 s (2A/pull_spike.log). One point ``SOUND_PROBE_MM`` outside the face
    tells it in about a second (2A/classify_probe_split.log: on the pavilion every point outside Face1303 and
    Face1647 was called inside on the reopened bodies; 2A/classify_probe.log: none on the STEP bodies).
    The probe runs on the solid that owns ``face`` and once per body state: the verdict is kept for that solid
    (preview, precheck and execute of one pull, or the next pull of another face of the unchanged body).
    """
    owners = [solid for solid in shape.Solids if any(f.isSame(face) for f in solid.Faces)]
    if not owners:
        return  # a sheet or a face not on a solid: nothing to classify against
    body = owners[0]
    key = _body_key(body)
    for solid, known, probed, sound in _SOUND:
        if solid.isPartner(body) or (key is not None and key == known):
            if sound:
                return
            reference = probed
            break
    else:
        u0, u1, v0, v1 = face.ParameterRange
        point = None
        for i, j in ((3, 3), (2, 2), (4, 4), (2, 4), (4, 2), (1, 1), (5, 5), (1, 5), (5, 1)):  # 7 x 7 grid, centre first
            u, v = u0 + (u1 - u0) * (i + 0.5) / 7.0, v0 + (v1 - v0) * (j + 0.5) / 7.0
            if face.isPartOfDomain(u, v):
                on_face = face.valueAt(u, v)
                if _edge_clearance(face, on_face) < SOUND_EDGE_CLEARANCE_MM:
                    continue  # BUG-3879: at the boundary the probe can sit on the neighbouring face
                point = on_face + face.normalAt(u, v) * SOUND_PROBE_MM
                break
        # isInside-ok: OCCT's own classifier is what is tested (the Boolean uses it); inside.contains would
        # overrule a wrong OCCT answer only for points inside, and cost a tessellation on every sound body
        sound = point is None or not body.isInside(point, 1.0e-7, True)  # isInside-ok
        _SOUND.insert(0, (body, key, reference, sound))
        del _SOUND[_SOUND_KEEP:]
        if sound:
            return
    raise DirectEditError(
        f"the body's own inside/outside test fails at {reference}: a point {SOUND_PROBE_MM:g} mm outside the face "
        f"is classified as inside the body, so a Boolean on this body cannot give a right result and the pull "
        f"was refused before it ran. Choose Result New body to pull without a Boolean on this body. A body saved by "
        f"an older FoamCAD build can reopen like this (its stored geometry lost digits); re-importing it from its "
        f"STEP or BREP source repairs it. The previous revision is kept.")  # PLAN-027 RW (BUG-3683)


#: PLAN-021 2A item 3: what one commit measured, so the next step of the same commit does not measure it again
#: (each is seconds on a large B-spline body). Keyed by the shape's TShape (`isPartner`): a moved copy is the
#: same material and validity; any edit makes a new TShape, so a stale entry is never found. A few entries only.
_VOLUMES = []    # (shape, |volume|)
_VALID = []      # shapes `isValid` passed on
_FOLLOWS = []    # (shape, faces, distance, follow_neighbours found a result)
_ADAPTIVE = []   # BUG-3764: (shape, adaptive |volume|)
_SLABS = []      # BUG-2403: (slab-path pull result, slabs and corners, adds, |before|, |after|, slab volume, faces before,
#                 the result's Placement when the slabs were built: BUG-4075)
_MEMO_KEEP = 4


def _known(memo, shape):
    """The entry of `memo` for `shape`'s TShape, or None (also for a stand-in without `isPartner`)."""
    try:
        return next((entry for entry in memo
                     if (entry[0] if isinstance(entry, tuple) else entry).isPartner(shape) is True), None)
    except AttributeError:
        return None


def _remember(memo, entry):
    memo.insert(0, entry)
    del memo[_MEMO_KEEP:]


def material_volume(shape) -> float:
    """``abs(shape.Volume)``, measured once per TShape."""
    known = _known(_VOLUMES, shape)
    if known is not None:
        return known[1]
    from ..cad import shape_memo  # noqa: PLC0415
    signed = shape_memo.recall_volume(shape)  # BUG-2372: the host's or the repair's measurement (2 s on the pavilion)
    if signed is None:
        signed = float(shape.Volume)
        shape_memo.remember_volume(shape, signed)  # geometry_signature reads it instead of measuring again
    volume = abs(signed)
    _remember(_VOLUMES, (shape, volume))
    return volume


def known_volume(shape):
    """``abs(shape.Volume)`` if this process measured `shape` (or a moved copy) already, else None."""
    known = _known(_VOLUMES, shape)
    return None if known is None else known[1]


#: BUG-3762: a changed face with at least this many wires is measured by the regions of the wires that changed
#: (`_wire_delta`), not integrated whole.
_WIRE_DELTA_MIN = 4


def _wire_split(after_face, before_face):
    """(kept, changed after, changed before): the wires of ``after_face`` that ``before_face`` has too (the same
    edges), then the wires each has that the other has not. Each wire's edges are read once."""
    theirs = {}
    for wire in before_face.Wires:
        edges = wire.Edges
        theirs.setdefault(frozenset(e.hashCode() for e in edges), []).append((wire, edges))
    kept, changed_after = [], []
    for wire in after_face.Wires:
        edges = wire.Edges
        same = theirs.get(frozenset(e.hashCode() for e in edges), [])
        match = next((k for k, (_, other) in enumerate(same) if len(other) == len(edges)
                      and all(any(e.isSame(x) for x in other) for e in edges)), None)
        if match is None:
            changed_after.append(wire)
        else:
            kept.append(wire)
            same.pop(match)
    return kept, changed_after, [wire for same in theirs.values() for wire, _ in same]


def _wire_delta(after_face, before_face):
    """BUG-3762: faces that stand in for ``after_face`` and ``before_face`` reversed in `volume_from`'s closed set
    of changed faces, for two faces on one surface that share all but a few wires; None when they cannot.

    A face's integral is a sum over its wires, so the two differ only by the wires that changed: each is given as
    the region it bounds on the surface (``Part.Face(wire)``, a few edges), turned to count + for a new outer wire
    or an old hole and - for an old outer wire or a new hole, by the face's normal there. They go into the one
    compound with the other changed faces (OCCT integrates a compound about its own rough barycentre, so only a
    closed set of faces sums to a volume). The 2172-face VentSmall's two skins carry 328 vent holes each; a vent
    offset changes one hole wire in each, and integrating the skins whole took 0.5-0.9 s apiece."""
    import Part  # noqa: PLC0415

    if after_face.Orientation != before_face.Orientation:
        return None
    surface = after_face.Surface
    tolerance = max(1e-6, 1e-7 * after_face.BoundBox.DiagonalLength)
    try:
        corner = before_face.Vertexes[0]  # the other skin of a shell lies off this one's surface: no pass
        if (surface.value(*surface.parameter(corner.Point)) - corner.Point).Length > max(tolerance, corner.Tolerance):
            return None
    except Exception:  # noqa: BLE001 - a point the surface cannot project: the faces are integrated whole
        return None
    kept, changed_after, changed_before = _wire_split(after_face, before_face)
    if not kept or len(changed_after) + len(changed_before) > max(4, len(after_face.Wires) // 4):
        return None
    edge = kept[0].Edges[0]
    probe = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)  # on an unchanged wire: inside the outer only
    regions = []
    for sign, wires in ((1, changed_after), (-1, changed_before)):
        for wire in wires:
            try:
                region = Part.Face(wire)
                u0, u1, v0, v1 = region.ParameterRange
                inside = region.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
                if any((surface.value(*surface.parameter(p)) - p).Length > tolerance
                       for p in [inside] + [v.Point for v in wire.Vertexes]):
                    return None  # the region is not on this face's surface
                facing = region.normalAt((u0 + u1) / 2, (v0 + v1) / 2).dot(
                    after_face.normalAt(*surface.parameter(inside)))
                if abs(facing) < 0.5:
                    return None
                outer = region.isInside(probe, tolerance, True)  # isInside-ok: region is a face (Part.Face)
            except Exception:  # noqa: BLE001 - OCCT cannot make the region: the faces are integrated whole
                return None
            regions.append(region if sign * (1 if outer else -1) * (1 if facing > 0 else -1) > 0 else region.reversed())
    return regions


def volume_from(before_shape, result):
    """BUG-2372: ``result.Volume`` (signed) from the remembered signed volume of ``before_shape``, the body ``result``
    was edited from, integrating only the faces the edit changed: ``result``'s faces that are not ``before_shape``'s
    own, and ``before_shape``'s faces it lost, reversed, close up into the boundary of the material added or removed.
    None when ``before_shape``'s volume is not remembered or most faces changed (then ``result`` is measured whole:
    2.2 s on the 2172-face VentSmall, where the faces a vent offset changes take a few ms). A changed face with many
    wires and its old self are measured by the wires that changed (`_wire_delta`, BUG-3762)."""
    from ..cad import shape_memo  # noqa: PLC0415

    before = shape_memo.recall_volume(before_shape)
    if before is None:
        return None
    old = {}
    for face in before_shape.Faces:
        old.setdefault(face.hashCode(), []).append(face)
    faces = result.Faces
    new = []
    for face in faces:
        same = old.get(face.hashCode(), [])
        match = next((k for k, kept in enumerate(same) if kept.isEqual(face)), None)
        if match is None:
            new.append(face)
        else:
            same.pop(match)
    gone = [face for same in old.values() for face in same]
    if 2 * (len(new) + len(gone)) > len(faces):
        return None
    if not new and not gone:
        return float(before)
    import Part  # noqa: PLC0415

    regions = []
    for after_face in [f for f in new if len(f.Wires) >= _WIRE_DELTA_MIN]:
        for before_face in [f for f in gone if len(f.Wires) >= _WIRE_DELTA_MIN]:
            change = _wire_delta(after_face, before_face)
            if change is not None:
                regions.extend(change)
                new.remove(after_face)
                gone.remove(before_face)
                break
    changed = new + [face.reversed() for face in gone] + regions
    return float(before) + (float(Part.Compound(changed).Volume) if changed else 0.0)


def seed_volume(shape, volume: float) -> None:
    """Record |volume| for `shape` as `material_volume` would (a worker's attested measurement, PLAN-021 2A)."""
    _remember(_VOLUMES, (shape, abs(float(volume))))


def mark_valid(shape) -> None:
    """Record that `shape` passed `isValid`."""
    _remember(_VALID, shape)


def known_valid(shape) -> bool:
    """`shape` (or a moved copy of it) passed `isValid` in this process already."""
    return _known(_VALID, shape) is not None


def pull_slabs(result):
    """BUG-2403: what the slab path of `compute_pull_planar` built for `result` (or a moved copy of it), or None:
    `(slabs, adds, before_mm3, after_mm3, slab_mm3, faces_before)`. The exact preview draws the added or removed material from the
    slabs instead of three Booleans of the whole body with the result."""
    known = _known(_SLABS, result)
    if known is None:
        return None
    slabs = known[1]
    built = known[7] if len(known) > 7 else None
    placement = getattr(result, "Placement", None)
    if built is not None and placement is not None:
        # BUG-4075: the slabs sit where the result was when they were built: in the body's own frame, for a body
        # off the identity (`compute_pull_planar` places the result afterwards). They follow the result's move.
        offset = placement.multiply(built.inverse())
        if not offset.isIdentity():
            matrix = offset.toMatrix()
            moved = []
            for slab in slabs:
                slab = slab.copy()
                slab.transformShape(matrix)
                moved.append(slab)
            slabs = tuple(moved)
    return (slabs,) + tuple(known[2:7])


def follows(shape, faces, distance_mm: float) -> bool:
    """`follow_neighbours(shape, faces, distance_mm)` finds a result; the answer of the compute of the same pull
    is reused (the commit's shaped-neighbour warning asked it again: 2.2 s on the pavilion). Drafted flat walls
    are followed unless that ran away (BUG-5211), which only the compute knows."""
    for known, picked, distance, found in _FOLLOWS:
        try:
            if (distance == distance_mm and known.isSame(shape) and len(picked) == len(faces)
                    and all(a.isSame(b) for a, b in zip(picked, faces))):
                return found
        except AttributeError:
            break
    return extends_planar_neighbours(shape, faces) or follow_neighbours(shape, faces, distance_mm) is not None


def adaptive_volume(shape):
    """`cad.volume.volume` as a magnitude, measured once; None where `Shape.Volume` is already exact (no freeform
    face) or the adaptive integration fails. Seconds on a large body: for a refusal's second look only."""
    from ..cad import volume as volumes  # noqa: PLC0415

    known = _known(_ADAPTIVE, shape)
    if known is not None:
        return known[1]
    try:
        if {type(face.Surface).__name__ for face in shape.Faces} <= volumes.ANALYTIC:
            return None
        value = abs(volumes.volume(shape))
    except Exception:  # noqa: BLE001 - not integrable: the plain reading stands
        return None
    _remember(_ADAPTIVE, (shape, value))
    return value


def check_pull_shapes(shape, result, before_mm3, after_mm3, faces, distance_mm, tools=None):
    """`check_pull_material` on shapes; ``tools`` are the slabs that bound the change. Returns the (before, after) it
    passed on.

    BUG-3764, 3665: `Shape.Volume` of a freeform body is off by up to 8 % and changes with the body's own centre, so
    the difference of two readings is noise (the drone airframe's wing tip, +20 mm: -6,706 mm3 read, +299 true).
    A failed check is made again on adaptive volumes before it refuses."""
    area = sum(f.Area for f in faces)
    counts = (len(shape.Faces), len(result.Faces))
    bound = None if tools is None else sum(abs(t.Volume) for t in tools)
    try:
        check_pull_material(before_mm3, after_mm3, *counts, area, distance_mm, bound)
    except DirectEditError:
        if bound is not None:
            bound = sum(adaptive_volume(t) or abs(t.Volume) for t in tools)
        before, after = adaptive_volume(shape), adaptive_volume(result)  # last: the commit asks for them again
        if before is None or after is None:
            raise
        try:
            check_pull_material(before, after, *counts, area, distance_mm, bound)
        except DirectEditError:
            change = exact_change(shape, result)  # D50: the last word before a refusal
            if change is None:
                raise
            check_pull_material(before, before + change, *counts, area, distance_mm, bound)
            return before, before + change
        return before, after
    return before_mm3, after_mm3


def exact_change(shape, result):
    """D50 (owner 2026-11-24, BUG-3663): the material a pull added minus what it removed, from the two differences themselves
    (``result - shape`` and ``shape - result``), or None when the kernel cannot cut them. Two whole-body volume
    integrations of a thin lofted B-spline body (the Propeller tip, +10 mm: 39 mm3 read for a 19.5 mm3 slab) differ
    by more than the change; the differences are as small as the change, so their volumes are exact enough. Run
    only on the refusal path: two Booleans."""
    try:
        return abs(result.cut(shape).Volume) - abs(shape.cut(result).Volume)
    except Exception:  # noqa: BLE001 - not cuttable: the adaptive reading stands
        return None


def _checked_pull(shape, result, faces, distance_mm, tools=None):
    """`result` after `check_pull_shapes` against `shape`."""
    check_pull_shapes(shape, result, material_volume(shape), material_volume(result), faces, distance_mm, tools)
    return result


#: BUG-5211, 5212, 5173: how far a moved face may carry its neighbours before the result counts as a runaway. A
#: neighbour leaning by the angle a against the pull widens the face by distance x tan(a) on each side.
RUNAWAY_LEAN = 4.0       # tan(76 degrees): every neighbour of the face may lean out this far, by volume
RUNAWAY_SWEPT = 3.0      # and the swept face itself counts this often (a long flat neighbour adds up to that)
RUNAWAY_GROWTH = 20.0    # the body's box may grow by this many distances (neighbours 3 degrees apart meet there)


def runs_away(before_mm3, after_mm3, area_mm2, rim_mm, extent_mm, growth_mm, distance_mm) -> bool:
    """Whether an edit that extended the neighbours of a face (area, rim length, box diagonal) to the moved face
    changed the body far beyond that face: neighbours nearly parallel to it meet it metres away, and one that no
    longer meets it leaves the region open. ``growth_mm`` is how far the body's box grew on one side. Kernel-free."""
    far = abs(distance_mm)
    # the face swept by the distance, with every neighbour leaning out (Steiner's formula for a widening prism)
    room = (RUNAWAY_SWEPT * area_mm2 * far + RUNAWAY_LEAN * rim_mm * far ** 2 / 2.0
            + math.pi * RUNAWAY_LEAN ** 2 * far ** 3 / 3.0)
    return (abs(after_mm3 - before_mm3) > room + PULL_BODY_SLACK * before_mm3
            or growth_mm > max(RUNAWAY_GROWTH * far, extent_mm))


def _runs_away(shape, result, faces, distance_mm, before_mm3, after_mm3) -> bool:
    """`runs_away` on shapes: the ``result`` of moving ``faces`` of ``shape``."""
    a, b = shape.BoundBox, result.BoundBox
    growth = max(a.XMin - b.XMin, a.YMin - b.YMin, a.ZMin - b.ZMin, b.XMax - a.XMax, b.YMax - a.YMax, b.ZMax - a.ZMax)
    return runs_away(before_mm3, after_mm3, sum(f.Area for f in faces), sum(f.Length for f in faces),
                     sum(f.BoundBox.DiagonalLength for f in faces), growth, distance_mm)


def _runaway_pull(shape, result, faces, distance_mm) -> bool:
    return _runs_away(shape, result, faces, distance_mm, material_volume(shape), material_volume(result))


def _tight_refined(result):
    """`refined(result)`: refine under the one rule every path shares (`tolerance_health.tight_refined`, BUG-2481:
    on the door jamb removeSplitter left 1.678 mm on vertices whose geometry needs 0.004979 mm)."""
    from ..cad.tolerance_health import refined  # noqa: PLC0415
    return refined(result)


def compute_pull_planar(
    shape, targets: list[str], distance_mm: float, signatures: list[str] | None = None,
    op: str = "DIRECT.PULL.PLANAR",
):
    """`_compute_pull_planar` in the body's own frame (BUG-2497), as `fuzzy_boolean.compute` does for a Boolean:
    the Boolean of a placed body is invalid where the same Boolean computed in its frame and placed back is valid,
    and a world-frame result cannot be brought back exactly. The faces are resolved on the body as placed (the
    signatures are world positions); a body at the identity costs nothing more."""
    split = _pull_in_parts(shape, targets, distance_mm, signatures, op)
    if split is not None:
        return split
    frame = getattr(shape, "Placement", None)
    if frame is None or frame.isIdentity():
        return _compute_pull_planar(shape, targets, distance_mm, signatures, op=op)
    import FreeCAD  # noqa: PLC0415

    if abs(distance_mm) < 1e-9:
        raise DirectEditError("Pull distance must be nonzero")
    indices = [_face_number(shape, face) for face in _resolve_faces(shape, targets, signatures)]
    local = shape.copy(False)
    local.Placement = FreeCAD.Placement()
    result = _compute_pull_planar(local, [f"Face{i}" for i in indices], distance_mm, op=op)
    result.Placement = frame.multiply(result.Placement)
    return result


def _pull_in_parts(shape, targets, distance_mm, signatures, op):
    """BUG-3782: a base that is not one solid, pulled in its parts; None when it is one solid (the normal path).

    A compound of separate solids (an exploded pattern): each picked face is pulled on the solid it bounds and the
    other solids are kept as they are. A single planar face (a surface body): Move Face moves the face along its
    normal. Any other base is refused in words, not with the kernel operand's "exactly one solid base"."""
    import Part  # noqa: PLC0415

    solids = shape.Solids
    if len(solids) == 1 or abs(distance_mm) < 1e-9:
        return None
    resolved = _resolve_faces(shape, targets, signatures)
    if solids and len(shape.Faces) == sum(len(solid.Faces) for solid in solids):
        picked = {}
        for face in resolved:
            for index, solid in enumerate(solids):
                number = next((n for n, own in enumerate(solid.Faces, 1) if own.isSame(face)), None)
                if number is not None:
                    picked.setdefault(index, []).append(f"Face{number}")
                    break
        parts = [compute_pull_planar(solid, picked[index], distance_mm, op=op) if index in picked else solid.copy()
                 for index, solid in enumerate(solids)]
        return Part.makeCompound(parts)
    if not solids and len(shape.Faces) == 1 and op == "DIRECT.MOVE.FACE":
        _require_planar(resolved[0], targets[0], op)
        moved = shape.copy()
        moved.translate(outward_normal(resolved[0]) * distance_mm)
        return moved
    what = "a surface body" if not solids else "a body that mixes solids and loose surfaces"
    raise DirectEditError(
        f"{', '.join(targets)} is on {what} ({len(shape.Faces)} faces, {len(solids)} solids); "
        f"{'Move Face' if op == 'DIRECT.MOVE.FACE' else 'Pull'} changes a face of a solid"
        f"{' or moves a single-face surface' if op == 'DIRECT.MOVE.FACE' else ''}. "
        f"Move the whole body with Move, or offset a surface with Surface > Offset Surface.")


def _face_number(shape, face) -> int:
    for number, candidate in enumerate(shape.Faces, 1):
        if candidate.isSame(face):
            return number
    raise DirectEditError("a picked face is not on the body")


def _compute_pull_planar(
    shape, targets: list[str], distance_mm: float, signatures: list[str] | None = None,
    op: str = "DIRECT.PULL.PLANAR",
):
    """Pull planar faces along their normal.

    Positive adds material, negative removes it. Implemented as extrude then
    fuse/cut, which keeps the result a real solid rather than a patched shell.
    """
    import Part  # noqa: PLC0415

    if abs(distance_mm) < 1e-9:
        raise DirectEditError("Pull distance must be nonzero")

    resolved = _resolve_faces(shape, targets, signatures)
    for reference, face in zip(targets, resolved):
        _require_planar(face, reference, op)
    require_sound_body(shape, resolved[0], targets[0])
    if extends_planar_neighbours(shape, resolved):
        # IA-A-01 stage 1: drafted planar walls continue on their own planes
        # instead of a straight slab being stacked on (or cut into) the face.
        moves = []
        for face in resolved:
            normal = outward_normal(face)
            moves.append((face, normal, face.CenterOfMass + normal * distance_mm, normal))
        extended = _faces_to_planes(shape, moves, 0.0, abs(distance_mm), "DIRECT.PULL.PLANAR")
        within = not _runaway_pull(shape, extended, resolved, distance_mm)
        _remember(_FOLLOWS, (shape, list(resolved), distance_mm, within))
        if within:
            return _checked_pull(shape, extended, resolved, distance_mm)
        # BUG-5211: a neighbour nearly parallel to the face would meet it metres away: side walls instead (below)
    trims = None
    if shaped_neighbours(shape, resolved):
        # IA-A-01 stage 2: rounded, cylindrical or conical walls and touching
        # picks follow the face; the slab below is the fallback, and warns.
        followed = follow_neighbours(shape, resolved, distance_mm)
        if followed is not None and _runaway_pull(shape, followed, resolved, distance_mm):
            followed = None
        _remember(_FOLLOWS, (shape, list(resolved), distance_mm, followed is not None))
        if followed is not None:
            return _checked_pull(shape, followed, resolved, distance_mm)
        if distance_mm < 0:
            for reference, face in zip(targets, resolved):  # F-2-9
                depth = _cut_through(shape, face, distance_mm - 1e-3) if _leaning_neighbour(shape, face) else None
                if depth is not None:
                    raise DirectEditError(
                        f"Pulling {reference} by {distance_mm:g} mm goes right through the body, which is only "
                        f"{depth[0]:.3g} to {depth[1]:.3g} mm thick behind it, and the round or slanted face beside "
                        f"it would be left standing. Use a distance under {depth[0]:.3g} mm.")
            trims = _trimmed_pieces(shape, resolved, distance_mm)  # BUG-3764

    result = _boolean_material(shape)
    faces = []
    slabs = []
    for reference, face in zip(targets, resolved):
        faces.append(face)
        if trims is not None:
            continue

        # Outward, away from material: see outward_normal for why no
        # orientation correction is applied.
        normal = outward_normal(face)
        slabs.append(face.extrude(normal.multiply(distance_mm)))
    if trims is not None:
        slabs = trims

    result = _apply_slabs(result, slabs, distance_mm > 0)
    bound = sum(abs(slab.Volume) for slab in slabs)

    corners = _pull_corners(faces, distance_mm) if distance_mm > 0 else []
    for corner in corners:
        bound += abs(corner.Volume)
        result = result.fuse(corner)

    if result.isNull():
        raise DirectEditError("the pulled result is null")
    if not result.Solids and distance_mm < 0:
        raise DirectEditError(
            "the pull consumed the whole solid; try a smaller negative distance"
        )
    if len(result.Solids) > max(1, len(shape.Solids)):
        # BUG-4298: m8w Fillet005 Face18 -5 cut away the ring that held a post standing in the face's hole; the post
        # was left as a loose second solid. As the radius change does (BUG-3792), the pull is refused in words.
        raise DirectEditError(
            f"pulling {', '.join(targets)} by {distance_mm:g} mm would cut the body into {len(result.Solids)} "
            f"pieces; use a smaller distance, or Split Body to divide it")
    # BUG-2372: the material is measured once, on the shape that is committed: the commit measures that shape's
    # volume anyway (direct.handlers._push, geometry_signature, the worker's attest), and refine changes the
    # volume's last digits, so the raw Boolean's could not stand for it (2 s each on vents50)
    result = keep_imprints(shape, _tight_refined(result))
    before, after = material_volume(shape), material_volume(result)  # about a second each on a large body
    if abs(after - before) < max(1e-8, before * 1e-12):
        raise DirectEditError(
            "Pull does not change the base solid; check direction and intersection"
        )
    # 2A.0: before isValid (seconds on a large body), so a wrong Boolean is refused at once
    check_pull_shapes(shape, result, before, after, faces, distance_mm, slabs + corners)
    from ..cad.tolerance_health import valid_in_own_frame  # noqa: PLC0415

    # BUG-2497: judged in the body's own frame
    if not valid_in_own_frame(result, frame=getattr(shape, "Placement", None)):
        raise DirectEditError(
            "the Boolean of the pulled slab with the body returned an invalid solid, so the pull was "
            "refused. The previous revision is kept."
        )
    mark_valid(result)
    built = getattr(result, "Placement", None)  # BUG-4075: where the slabs are, for `pull_slabs`
    _remember(_SLABS, (result, tuple(slabs + corners), distance_mm > 0, before, after, bound, len(shape.Faces),
                       None if built is None else type(built)(built)))
    return result


def _leaning_neighbour(shape, face) -> bool:
    """Whether a face beside the flat `face` reaches further out than its edge (a round, a draft): material that a
    straight cut below `face` does not take."""
    outward = outward_normal(face)
    for edge in face.OuterWire.Edges:
        middle = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
        for other in shape.ancestorsOfType(edge, type(face)):
            if not other.isSame(face) and other.normalAt(*other.Surface.parameter(middle)).dot(outward) > 1e-3:
                return True
    return False


def compute_pull_cylindrical(
    shape, targets: list[str], distance_mm: float, signatures: list[str] | None = None
):
    """Change a cylindrical face's radius.

    Positive grows the cylinder, negative shrinks it. A boss grows by fusing a
    larger cylinder; a bore grows by cutting one. Which case applies is decided
    from the face's orientation, not guessed.

    **Tool extent.** The tools span the face's *own* axial extent, taken from
    its vertices -- not a span centred on `Surface.Center` and padded to twice
    the bounding-box diagonal, which is what this did originally. That was
    wrong twice over:

      * `Surface.Center` is the underlying cylinder's origin, which for a bore
        cut by an overshooting tool sits far outside the solid. A span centred
        on it could miss most of the face, so a bore grew by only the fraction
        of its depth the tool happened to cover.
      * A *fused* tool that reaches past the face welds material outside the
        feature: growing a boss left a sleeve hanging below it, and shrinking
        a bore left a ring protruding out of both ends of the block.

    So fused tools are flush with the face. A bore's cutting tool is padded to
    reach its trimmed neighbours at an open end; at a closed one (a blind hole's
    bottom, a counterbore's shoulder) it is flush, or the hole would also get
    deeper by the pad (BUG-3791). It can cross an internal cavity, so only
    material fragments touching the picked face may be removed (BUG-2160).
    A boss's cutting tool stays flush: padding it would gouge a ring groove
    into whatever the boss stands on.

    A wall with openings (a cross hole, a keyway, a branch standing on it) is
    resized over its own outline: shrinking a boss does not cut what stands on
    it, and added material does not close a hole in the wall (BUG-3792, 3599).

    A wall that turns less than a full circle is resized over its own angle
    (a D-shaped boss grew a whole ring); halves that share straight sides and
    close the turn are one wall, resized once (BUG-3791).
    """
    import Part  # noqa: PLC0415

    if abs(distance_mm) < 1e-9:
        return shape.copy()

    result = shape.copy()
    resized = []
    for reference, face in zip(targets, _resolve_faces(shape, targets, signatures)):
        if any(face.isSame(done) for done in resized):
            continue
        surface = face.Surface
        if type(surface).__name__ != "Cylinder":
            raise DirectEditError(
                f"{reference} is a {type(surface).__name__}, not a cylinder. "
                f"DIRECT.PULL.CYLINDRICAL is certified for cylindrical faces only."
            )

        radius = surface.Radius
        new_radius = radius + distance_mm
        if new_radius <= 1e-9:
            raise DirectEditError(
                f"{reference}: radius {radius:.6g} mm - {abs(distance_mm):.6g} mm "
                f"would be zero or negative"
            )

        axis = surface.Axis
        centre = surface.Center
        low, high = _axial_extent(face)
        extent = high - low
        if extent <= 1e-9:  # BUG-3792: one corner only (M8's tube wall seen inside a branch): its own skin is the tool
            skin = _wall_skin([face], distance_mm)
            if skin is None and len(targets) > 1:
                continue  # the wall it belongs to is in the same edit
            if skin is None:
                raise DirectEditError(
                    f"{reference} is a patch inside another outline, not a whole cylinder wall, so its radius cannot "
                    f"be changed on its own; pick the wall itself, or use Offset face on the patch"
                )
            result = result.fuse(skin) if (distance_mm > 0) != _is_internal(face) else result.cut(skin)
            resized.append(face)
            continue

        wall = _full_wall(shape, face)
        resized.extend(wall or [face])

        def tools(start: float, height: float):
            # `axis * k` returns a new vector; `axis.multiply(k)` would scale
            # `axis` in place and corrupt every later use of it.
            base = centre + axis * start
            return (
                _sector(face, radius, height, base, not wall),
                _sector(face, new_radius, height, base, not wall),
            )

        # An outward normal means material is outside the surface: a boss.
        # An inward normal means the solid is outside: a bore.
        is_bore = _is_internal(face)
        pad_low, pad_high = _bore_pads(shape, face, low, high) if is_bore and distance_mm > 0 else (0.0, 0.0)
        flush_old, flush_new = tools(low, extent)
        cut_old, cut_new = tools(low - pad_low, extent + pad_low + pad_high)

        if is_bore:
            # Growing a bore removes material; shrinking it fuses a ring back
            # in, flush with the bore so nothing protrudes from the ends.
            if distance_mm > 0:
                # BUG-4265: a bore wall with openings (M8's branch pipes standing into the tube bore) grows by its
                # own skin, like a boss's (BUG-3792): the whole new-radius cylinder removed the branches inside it.
                grown = _remove_skin(result, wall or [face], distance_mm)
                if grown is not None:
                    result = grown
                    continue
                # The padded cylinder can reach a different port on the other
                # side of a plenum. Intersect first, then keep only material
                # connected to this picked wall, rather than cutting that
                # unselected port too. The cavity supplies the separation.
                tolerance = max(1e-7, radius * 1e-8)
                fragments = [solid for solid in result.common(cut_new).Solids
                             if solid.distToShape(face)[0] <= tolerance]
                if not fragments:
                    if len(resized) > len(wall or [face]):
                        continue  # an earlier picked wall's cut took this one's material with it
                    raise DirectEditError(
                        f"{reference}: no material touching the picked cylindrical wall can be removed; "
                        "pick the bore wall again or use a smaller radius change"
                    )
                result = result.cut(Part.makeCompound(fragments))
            else:
                result = _add_ring(result, wall or [face], flush_old.cut(flush_new), distance_mm)
        elif distance_mm > 0:
            result = _add_ring(result, wall or [face], flush_new.cut(flush_old), distance_mm)
        else:
            result = _remove_ring(result, wall or [face], cut_old.cut(cut_new), distance_mm)

    # BUG-3792: the shared refine rule. M8's tube +1 fused but refine failed (its splits are kept); +3.4 refined
    # faces across the tube's seam (7.18 mm needed), so the unrefined result is kept.
    result = _tight_refined(result)
    if not result.isValid() or not result.Solids:
        raise DirectEditError(
            "the radius change produced an invalid solid; it may collide with "
            "adjacent geometry"
        )
    if len(result.Solids) > max(1, len(shape.Solids)):  # BUG-3792: M8's tube -1 mm left the branches loose, 5 solids
        raise DirectEditError(
            f"the radius change would cut the body into {len(result.Solids)} pieces; use a smaller change"
        )
    return result


def _axial_extent(face) -> tuple[float, float]:
    """A cylindrical face's extent along its own axis, relative to the centre.

    Vertex-derived, because the vertices are where the face actually stops.
    `ParameterRange` is the fallback for a seamless face with no vertices; it
    is the same measure in surface parameters.
    """
    surface = face.Surface
    axis = surface.Axis
    centre = surface.Center
    offsets = [(vertex.Point - centre).dot(axis) for vertex in face.Vertexes]
    if not offsets:
        _u0, _u1, v0, v1 = face.ParameterRange
        offsets = [v0, v1]
    return min(offsets), max(offsets)


def _full_wall(shape, face) -> list:
    """The faces of the cylinder wall `face` belongs to across its straight sides, when together they close the
    turn; [] for a part-turn wall."""
    import Part  # noqa: PLC0415

    surface = face.Surface
    wall, todo, turn = [face], [face], 0.0
    while todo:
        current = todo.pop()
        u0, u1, _v0, _v1 = current.ParameterRange
        turn += u1 - u0
        for edge in current.Edges:
            if edge.Degenerated or edge.isSeam(current):
                continue
            if abs(edge.tangentAt(edge.FirstParameter).dot(surface.Axis)) < 1.0 - 1e-6:
                continue
            for other in shape.ancestorsOfType(edge, Part.Face):
                if any(other.isSame(f) for f in wall) or type(other.Surface).__name__ != "Cylinder":
                    continue
                offset = other.Surface.Center - surface.Center
                if (abs(other.Surface.Radius - surface.Radius) < 1e-7
                        and abs(abs(other.Surface.Axis.dot(surface.Axis)) - 1.0) < 1e-9
                        and (offset - surface.Axis * offset.dot(surface.Axis)).Length < 1e-7):
                    wall.append(other)
                    todo.append(other)
    return wall if turn > 2.0 * math.pi - 1e-6 else []


def _wall_skin(wall, distance_mm: float):
    """The wall's own faces thickened radially by `distance_mm` into a solid; None when the wall has no openings (its
    area is the plain cylinder's) or the offset fails."""
    surface = wall[0].Surface
    low, high = _axial_extent(wall[0])
    turn = sum(f.ParameterRange[1] - f.ParameterRange[0] for f in wall)
    area = sum(f.Area for f in wall)
    if abs(area - turn * surface.Radius * (high - low)) <= 1e-6 * area:
        return None
    want = area * abs(distance_mm) * (1.0 + distance_mm / (2.0 * surface.Radius))
    along_normal = -distance_mm if _is_internal(wall[0]) else distance_mm
    skin = None
    for face in wall:
        try:
            piece = face.makeOffsetShape(along_normal, 1e-6, fill=True)
        except Exception:  # noqa: BLE001 - the offset failed: the plain ring is used
            return None
        skin = piece if skin is None else skin.fuse(piece)
    if not skin.Solids or not skin.isValid():
        return None
    # BUG-4326: the plain reading first, then the adaptive one; M8's tube wall seen at a branch floor (Face40) reads
    # 339.84 plain against 346.62 wanted (346.64 adaptive), so Keep relations skipped it and left it at the old radius
    if all(volume is None or abs(volume - want) > 1e-2 * want
           for volume in (abs(skin.Volume), adaptive_volume(skin))):
        return None
    return skin


def _remove_ring(solid, wall, ring, distance_mm: float):
    """`solid` less the skin under the boss `wall`; less the whole `ring` when the wall has no openings or OCCT's cut
    of the skin does not remove it (the skin lies wholly inside the material)."""
    result = _remove_skin(solid, wall, distance_mm)
    return result if result is not None else solid.cut(ring)


def _remove_skin(solid, wall, distance_mm: float):
    """`solid` less the skin of the cylinder `wall` (one with openings); None when the wall has none or the cut does
    not remove the whole skin (it lies wholly inside the material)."""
    skin = _wall_skin(wall, distance_mm)
    if skin is not None:
        try:
            result = solid.cut(skin)
            if result.isValid() and result.Solids:
                # the plain volumes first, then the adaptive ones (BUG-3662: the airframe's plain reading is off by more
                # than the 1 %, so the ring was cut, through the fin roots standing on the boom)
                for volume in (lambda s: abs(s.Volume), adaptive_volume):
                    before, after, wanted = volume(solid), volume(result), abs(skin.Volume)
                    if None not in (before, after) and abs(before - after - wanted) <= 1e-2 * wanted:
                        return result
        except Exception:  # noqa: BLE001 - OCCT's cut failed: the plain ring is used
            pass
    return None


def _add_ring(solid, wall, ring, distance_mm: float):
    """`solid` with `ring` (material to add on the cylinder `wall`) fused, without the ring's parts over an empty
    opening of the wall; a part over something standing on the wall stays, so that it meets the new radius. When OCCT
    cannot fuse the ring, the wall's own skin is fused (M8's tube +1: "Bnd_Box is void")."""
    import Part  # noqa: PLC0415

    from ..cad.inside import contains  # noqa: PLC0415

    skin = _wall_skin(wall, distance_mm)
    if skin is None:
        return solid.fuse(ring)
    try:
        empty = _empty_parts(solid, wall, ring.cut(skin).Solids, contains)
        result = solid.fuse(ring.cut(Part.makeCompound(empty)) if empty else ring)
        if result.isValid() and 0 < len(result.Solids) <= max(1, len(solid.Solids)):
            return result
    except Exception:  # noqa: BLE001 - OCCT's boolean failed
        pass
    return solid.fuse(skin)


def _empty_parts(solid, wall, parts, contains) -> list:
    """The `parts` of an added ring that lie over an empty opening of the cylinder `wall`, or past the wall's end
    (BUG-4169: K06_sweep's mitered end, aligned, kept the part past the miter because the bend's material lies
    under it: dV 4707.74, not the skin's 4241.15)."""
    surface = wall[0].Surface
    axis, centre, radius = surface.Axis, surface.Center, surface.Radius
    beneath = radius - 1e-3 * radius if not _is_internal(wall[0]) else radius + 1e-3 * radius
    low, high = _axial_extent(wall[0])
    empty = []
    for part in parts:
        inner = [f for f in part.Faces if type(f.Surface).__name__ == "Cylinder"
                 and abs(f.Surface.Radius - radius) < 1e-6]
        if not inner:
            continue
        hits = total = past = 0
        for probe in _face_samples(inner[0]):
            along = centre + axis * (probe - centre).dot(axis)
            radial = probe - along
            if radial.Length < 1e-9:
                continue
            total += 1
            on_wall = along + radial * (radius / radial.Length)
            past += _past_wall_end(wall, on_wall, axis, (on_wall - centre).dot(axis), low, high)
            hits += contains(solid, along + radial * (beneath / radial.Length))
        if total and (hits * 2 < total or past * 2 > total):
            empty.append(part)
    return empty


def _past_wall_end(wall, point, axis, at: float, low: float, high: float, steps: int = 12) -> bool:
    """True when `point` (on the wall's cylinder, `at` along the axis) has no wall on one side of it along the axis:
    it lies past the wall's end (a mitered end), not in an opening the wall surrounds."""
    def covered(offsets):
        return any(f.isInside(point + axis * k, 1e-6, True) for k in offsets for f in wall)
    below = [-(at - low) * i / steps for i in range(1, steps + 1)]
    above = [(high - at) * i / steps for i in range(1, steps + 1)]
    return not (covered(below) and covered(above))


def _face_samples(face, steps: int = 6) -> list:
    """Points inside `face`, on a grid of its parameters (BUG-4169: points next to its edges sat on the edge the
    part shares with the wall itself)."""
    u0, u1, v0, v1 = face.ParameterRange
    points = []
    for i in range(1, steps):
        for j in range(1, steps):
            u, v = u0 + (u1 - u0) * i / steps, v0 + (v1 - v0) * j / steps
            if face.isPartOfDomain(u, v):
                points.append(face.valueAt(u, v))
    return points


def _sector(face, radius: float, height: float, base, part_turn: bool):
    """A cylinder about the axis of the cylindrical `face` from `base`, over the face's own angle when `part_turn`."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    surface = face.Surface
    axis = surface.Axis
    if not part_turn:
        return Part.makeCylinder(radius, height, base, axis)
    u0, u1, v0, _v1 = face.ParameterRange

    def ray(u):
        out = surface.value(u, v0) - surface.Center
        return out - axis * out.dot(axis)

    start = ray(u0)
    if start.cross(ray(u0 + min(0.1, (u1 - u0) / 2.0))).dot(axis) < 0.0:
        start = ray(u1)  # u runs clockwise about the axis
    tool = Part.makeCylinder(radius, height, FoamApp.Vector(), FoamApp.Vector(0, 0, 1), math.degrees(u1 - u0))
    tool.Placement = FoamApp.Placement(base, FoamApp.Rotation(start, axis.cross(start), axis, "ZXY"))
    return tool


def _bore_pads(shape, face, low: float, high: float) -> tuple[float, float]:
    """How far a tool growing the bore wall `face` may reach past its `low` and `high` end: the wall's length at an
    open end (the next face runs outward at a slant: a curved exit, a countersink), 0 at a closed one (it runs
    inward, or is the same cylinder) and at a square one (a plane across the axis needs no reach)."""
    import Part  # noqa: PLC0415

    surface = face.Surface
    axis, centre, radius = surface.Axis, surface.Center, surface.Radius
    pad, tolerance = high - low, 1e-6 * max(1.0, high - low)
    pads, closed = [0.0, 0.0], [False, False]  # low, high
    for edge in face.Edges:
        if edge.Degenerated or edge.isSeam(face):
            continue
        at = (edge.FirstParameter + edge.LastParameter) / 2.0
        point, tangent = edge.valueAt(at), edge.tangentAt(at)
        if abs(tangent.dot(axis)) > 1.0 - 1e-6:
            continue  # a straight side of a part-turn wall
        along = [(p - centre).dot(axis) for p in (edge.valueAt(edge.FirstParameter), point,
                                                  edge.valueAt(edge.LastParameter))]
        ends = [k for k, met in enumerate((min(along) <= low + tolerance, max(along) >= high - tolerance)) if met]
        if len(ends) != 1:
            continue  # an opening in the wall, not one of its ends
        for other in shape.ancestorsOfType(edge, Part.Face):
            if other.isSame(face):
                continue
            if type(other.Surface).__name__ != "Plane" or abs(other.Surface.Axis.dot(axis)) < 1.0 - 1e-9:
                pads[ends[0]] = pad
            inner = _point_beside(other, point, tangent, 0.02 * radius)
            if inner is not None:
                reach = inner - centre
                off_axis = (reach - axis * reach.dot(axis)).Length
                if off_axis <= radius + 1e-7:
                    closed[ends[0]] = True
    return 0.0 if closed[0] else pads[0], 0.0 if closed[1] else pads[1]


def _point_beside(face, point, tangent, step: float):
    """A point of `face` about `step` away from its boundary `point`, square to the boundary's `tangent` there; None
    when it cannot be told."""
    u, v = face.Surface.parameter(point)
    du, dv = face.Surface.getDN(u, v, 1, 0), face.Surface.getDN(u, v, 0, 1)
    across = du.cross(dv).cross(tangent)
    e, f, g = du.dot(du), du.dot(dv), dv.dot(dv)
    det = e * g - f * f
    if det < 1e-18 or across.Length < 1e-12:
        return None
    across.normalize()
    a, b = across.dot(du), across.dot(dv)
    ku, kv = (g * a - f * b) / det, (e * b - f * a) / det
    for _ in range(8):
        for sign in (step, -step):
            if face.isPartOfDomain(u + sign * ku, v + sign * kv):
                return face.Surface.value(u + sign * ku, v + sign * kv)
        step /= 2.0
    return None


def _is_internal(face) -> bool:
    """Whether a cylindrical face bounds a bore rather than a boss.

    A face's normal points away from material. For a cylinder, comparing the
    normal against the outward radial direction says which side the material
    is on.
    """
    surface = face.Surface
    u0, u1, v0, v1 = face.ParameterRange
    point = face.valueAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
    normal = outward_normal(face)

    radial = point - surface.Center
    # Remove the axial component so `radial` is purely outward.
    radial = radial - surface.Axis.multiply(radial.dot(surface.Axis))
    if radial.Length < 1e-9:
        return False
    radial.normalize()

    return normal.dot(radial) < 0.0


def _move_face_groups(shape, targets, offset_mm, direction, signatures=None) -> dict:
    """{signed normal offset: [(reference, signature)]} for a move along the unit `direction` (BUG-3671)."""
    from .anchor import FaceSignature  # noqa: PLC0415

    groups: dict[float, list] = {}
    for reference, face in zip(targets, _resolve_faces(shape, targets, signatures)):
        _require_planar(face, reference, "DIRECT.MOVE.FACE")
        normal = outward_normal(face)
        along = offset_mm * (normal.x * direction[0] + normal.y * direction[1] + normal.z * direction[2])
        if abs(along) > 1e-9:
            groups.setdefault(round(along, 9), []).append((reference, FaceSignature.of(face).encode()))
    if not groups:
        raise DirectEditError(
            "no picked face moves along this direction: every one is parallel to it, so it slides along itself; "
            "pick faces that cross the direction (a shoulder across a shaft axis), or move along the normals")
    return groups


def _unit(direction):
    """A unit 3-tuple, or None for no direction or a zero one (the move along each face's normal)."""
    if direction is None:
        return None
    length = sum(float(c) * float(c) for c in direction) ** 0.5
    return None if length < 1e-12 else tuple(float(c) / length for c in direction)


def compute_move_face(
    shape,
    targets: list[str],
    offset_mm: float,
    direction=None,
    signatures: list[str] | None = None,
):
    """Move planar faces, extending or trimming the adjacent faces.

    With no direction (or a zero one) this is a pull along the normal, which is
    what "move a face" means for a planar face in practice.

    BUG-3671: with a direction every face translates by `offset_mm` along it, so
    a set of shoulders on a shaft moves along the axis together. A plane moved
    along any direction is the same plane offset along its own normal by
    offset * (normal . direction), so each face is an exact normal pull of that
    signed length: a face turned against the direction removes material where
    one facing it adds. A face parallel to the direction slides along itself and
    does not change. Faces of one length are pulled together; the others follow
    on the result, found again by their signatures.
    """
    direction = _unit(direction)
    if direction is None:
        return compute_pull_planar(shape, targets, offset_mm, signatures, op="DIRECT.MOVE.FACE")
    if abs(offset_mm) < 1e-9:
        raise DirectEditError("Move distance must be nonzero")

    groups = _move_face_groups(shape, targets, offset_mm, direction, signatures)
    result = shape
    for along, picked in groups.items():
        # each group's faces are found again (by signature) on the result of the groups before it
        refs, codes = [r for r, _c in picked], [c for _r, c in picked]
        found = _resolve_faces(result, refs, codes)
        result = compute_pull_planar(result, [f"Face{_face_number(result, face)}" for face in found], along,
                                     op="DIRECT.MOVE.FACE")
    return result


def _sew_heal(shape, keep):
    """Heal by re-sewing the kept faces into a closed shell.

    Cheap and exact where it applies: the neighbours of the removed face
    already close the gap between them (a boss standing on a plane, a face of
    a prism). It cannot *extend* trimmed neighbours, so it fails on a fillet
    (the adjacent planes stop short of the sharp edge), on a pocket (the wall
    tops do not meet), and on a through bore (both end faces are left with an
    open inner loop). Returns None rather than raising: a failure here is a
    signal to try the next method, not the end of the story.
    """
    import Part  # noqa: PLC0415
    from ..cad.safe_solid import solid_from_shell  # noqa: PLC0415

    try:
        shell = Part.Shell(keep)
        shell.sewShape()
        # Sewing faces that share no edge (the two discs left by removing a
        # cylinder's side) gives a compound with no shell. `Part.Solid` of that
        # throws a raw C++ exception that `except Exception` cannot catch: it
        # unwinds through the interpreter and corrupts its frame state
        # (0xC0000374 in the GUI, "unknown opcode" headless). Nothing to heal:
        # `solid_from_shell` refuses it (BUG-345) and the except below says "try the next".
        solid = solid_from_shell(shell)
    except Exception:  # noqa: BLE001 - any kernel failure means "try the next"
        return None
    if not solid.isValid() or not solid.Solids:
        return None
    return solid


def _loop_heal(shape, removed):
    """Heal a through hole by dropping its loop from the faces it pierces (BUG-2460).

    Applies when every edge the removed faces share with the rest of the body lies on *inner* loops of kept
    faces, and those loops are made only of such edges: the removed faces are the walls of a hole that runs
    from one kept face to another (a vent through a shell, a through bore), of a pocket or of a boss standing on a
    face.
    Each pierced face is rebuilt without that loop (same surface and pcurves, so the face simply covers the
    hole), the walls are dropped, and the result must be one closed shell whose solid is valid. Exact and
    cheap: on the pavilion vent Face5-7 it takes about 4 s where defeaturing spent 52 s and returned an
    invalid body. Returns None whenever the precondition fails, so the other heals still run.
    """
    import Part  # noqa: PLC0415

    if not removed:
        return None
    removed_faces = {f.hashCode() for f in removed}
    wall_edges = {e.hashCode() for f in removed for e in f.Edges}
    pairs = []
    for face in shape.Faces:
        if face.hashCode() in removed_faces:
            continue
        if not any(e.hashCode() in wall_edges for e in face.Edges):
            continue
        outer = face.OuterWire
        if any(e.hashCode() in wall_edges for e in outer.Edges):
            return None  # the gap reaches this face's outer boundary: not a through hole
        loops = [w for w in face.Wires if not w.isSame(outer)
                 and any(e.hashCode() in wall_edges for e in w.Edges)]
        if any(e.hashCode() not in wall_edges for w in loops for e in w.Edges):
            return None  # a loop only partly bounded by the walls
        try:
            pairs.append((face, face.removeShape(loops)))
        except Exception:  # noqa: BLE001 - try the next method
            return None
    if not pairs:
        return None
    try:
        healed = shape.replaceShape(pairs).removeShape(list(removed))
        if len(healed.Shells) != 1 or not healed.Shells[0].isClosed():
            return None
        solid = Part.Solid(healed.Shells[0])
        signed = float(solid.Volume)  # 1.3 s on the pavilion: measured once, handed to the handler below
        if signed < 0:
            solid.reverse()
    except Exception:  # noqa: BLE001 - try the next method
        return None
    if not solid.isValid():
        return None
    mark_valid(solid)  # the handler's validity check reads this instead of a second isValid
    seed_volume(solid, signed)  # and its material_volume reads this instead of measuring again
    return solid


def _neighbours_cannot_meet(shape, removed) -> bool:
    """BUG-2460: whether defeaturing is certain not to close the gap, predicted before the kernel call.

    Defeaturing closes a gap by extending the faces around it until they meet. When none of the pairs of those
    faces that do not touch yet has surfaces that intersect anywhere, there is no edge for the heal to build and
    the kernel's answer is a far-reaching body or a failure. The pavilion roof Face4 is that case: its neighbours
    Face993 and Face2 share no edge and their surfaces have no intersection (0.01 s), where defeaturing spent about
    160 s to return a body 110 m tall. A blind hole is the same shape of gap (two parallel planes), so this only
    skips defeaturing; the plug heal still runs. False (no prediction) when it cannot tell: one neighbour, more
    than 12, every pair already touching, or a kernel error.
    """
    try:
        import Part  # noqa: PLC0415

        gone = {f.hashCode() for f in removed}
        around = {}
        for face in removed:
            for edge in face.Edges:
                for other in shape.ancestorsOfType(edge, Part.Face):
                    if other.hashCode() not in gone:
                        around[other.hashCode()] = other
        around = list(around.values())
        if not 2 <= len(around) <= 12:
            return False
        edges = [{e.hashCode() for e in f.Edges} for f in around]
        apart = [(a, b) for i, a in enumerate(around) for j, b in enumerate(around)
                 if i < j and not edges[i] & edges[j]]
        if not apart:
            return False
        return not any(_coplanar(a, b) or a.Surface.intersectSS(b.Surface) for a, b in apart)
    except Exception:  # noqa: BLE001 - cannot tell: let the kernel try
        return False


def _coplanar(a, b) -> bool:
    """BUG-3925: two planar faces on one plane, which defeaturing merges although their surfaces have no intersection.

    A boss that overhangs a side splits that side into two faces on the same plane; removing the boss joins them.
    """
    try:
        pa, pb = a.Surface, b.Surface
        if type(pa).__name__ != "Plane" or type(pb).__name__ != "Plane":
            return False
        na, nb = pa.Axis, pb.Axis
        tol = 1e-6 * max(1.0, a.BoundBox.DiagonalLength, b.BoundBox.DiagonalLength)
        return na.cross(nb).Length <= 1e-9 and abs((pb.Position - pa.Position).dot(na)) <= tol
    except Exception:  # noqa: BLE001 - cannot tell
        return False


def _defeature_heal(shape, removed, strangers: list | None = None):
    """Heal with OCCT's defeaturing, which *can* extend trimmed neighbours.

    This is what makes a fillet, a pocket and a through bore fillable at all
    (`_sew_heal` cannot reconstruct the geometry those need).

    **The guard is the point.** `defeaturing` does not raise when it cannot
    recognise a feature -- it silently returns the input shape. A fused boss is
    exactly that case: OCCT does not see it as removable and hands back all
    eight faces unchanged. Returning that would report a successful fill that
    filled nothing. So the result is accepted only when it is a valid solid
    *and* has strictly fewer faces than the input, which a genuine removal
    always does and a no-op never does.
    """
    if not removed:
        return None
    try:
        result = shape.defeaturing(list(removed))
    except Exception:  # noqa: BLE001 - unsupported feature; try the next method
        return None
    if result is None or result.isNull():
        return None
    if not result.isValid() or not result.Solids:
        return None
    if len(result.Faces) >= len(shape.Faces):
        return None
    if far_faces_lost(shape, removed, result):
        # BUG-3924/3944: on a boss cap or a sweep end cap OCCT "heals" by cutting through the body (a through hole,
        # 58 % of a pipe gone). A real fill only reshapes the removed faces' neighbours.
        return None
    joined = fill_joins_strangers(shape, removed, result)
    if joined:
        # BUG-4085: the K03 box top plus the boss wall "healed" into a box 10 mm taller (V 26324 -> 36000): the side
        # walls were stretched up to the boss cap, two faces that no picked face lay between.
        if strangers is not None:
            strangers.extend(joined)
        return None
    mark_valid(result)  # the handler's validity check reads this instead of a second isValid (3 s on the pavilion)
    return result


def far_faces_lost(shape, removed, result) -> list:
    """1-based indices of the faces of *shape* that neither are in *removed* nor share an edge with one and that
    *result* no longer has unchanged (same area and centre). A fill that touches such a face changed the body away
    from the gap it was asked to close."""
    edges = [e for f in removed for e in f.Edges]
    tol = 1e-6 * max(1.0, shape.BoundBox.DiagonalLength)
    lost = []
    for i, face in enumerate(shape.Faces, 1):
        if any(face.isSame(r) for r in removed) or any(e.isSame(x) for e in face.Edges for x in edges):
            continue
        area, centre = face.Area, face.CenterOfMass
        if not any(abs(g.Area - area) <= 1e-6 * max(1.0, area) and (g.CenterOfMass - centre).Length <= tol
                   for g in result.Faces):
            lost.append(i)
    return lost


def _on_surface_of(face, other, tol) -> bool:
    """Whether *other* lies on the surface that carries *face* (same surface kind, a point of *other* on it)."""
    if type(face.Surface).__name__ != type(other.Surface).__name__:
        return False
    try:
        u0, u1, v0, v1 = other.ParameterRange
        point = other.valueAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        u, v = face.Surface.parameter(point)
        return (face.Surface.value(u, v) - point).Length <= tol
    except Exception:  # noqa: BLE001 - cannot tell; do not claim a match
        return False


def fill_joins_strangers(shape, removed, result) -> list:
    """BUG-4085: pairs ``(i, j)`` (1-based faces of *shape*) that *result* joins along an edge although the two faces
    neither shared an edge nor touched a common removed face.

    A fill closes the gap by extending the faces around it until they meet: a round's two planes meet at the sharp
    edge, a pocket's rim face closes over the opening. Each new edge therefore joins two faces that the removed faces
    lay between. Faces that met only across two removed faces in a row are not the sides of one gap: the box top plus
    a boss wall made the side walls meet the boss cap, a body 10 mm taller instead of a fill."""
    faces_before = shape.Faces
    removed_ids = {i for i, f in enumerate(faces_before, 1) if any(f.isSame(r) for r in removed)}
    by_edge = {}
    for i, face in enumerate(faces_before, 1):
        for edge in face.Edges:
            by_edge.setdefault(edge.hashCode(), set()).add(i)
    adjacent = {i: set() for i in range(1, len(faces_before) + 1)}
    for faces in by_edge.values():
        for i in faces:
            adjacent[i] |= faces
    gap_sides = {i: adjacent[i] & removed_ids for i in adjacent}
    kept = [i for i in adjacent if i not in removed_ids]
    tol = 1e-6 * max(1.0, shape.BoundBox.DiagonalLength)
    measured = {i: (faces_before[i - 1].Area, faces_before[i - 1].CenterOfMass) for i in kept}

    def origin(face):
        area, centre = face.Area, face.CenterOfMass
        same = {i for i, (a, c) in measured.items()
                if abs(a - area) <= 1e-6 * max(1.0, area) and (c - centre).Length <= tol}
        return same or {i for i in kept if gap_sides[i] and _on_surface_of(faces_before[i - 1], face, tol)}

    faces_after = result.Faces
    origins = [origin(face) for face in faces_after]
    result_edges = {}
    for k, face in enumerate(faces_after):
        for edge in face.Edges:
            result_edges.setdefault(edge.hashCode(), set()).add(k)
    joined = set()
    for faces in result_edges.values():
        faces = sorted(faces)
        for n, a in enumerate(faces):
            for b in faces[n + 1:]:
                if not origins[a] or not origins[b]:
                    continue
                if any(i == j or j in adjacent[i] or gap_sides[i] & gap_sides[j]
                       for i in origins[a] for j in origins[b]):
                    continue
                joined.add(tuple(sorted((min(origins[a]), min(origins[b])))))
    return sorted(joined)


def _bounds_void(shape, face) -> bool:
    """Whether a cylindrical face has empty space on its concave side.

    The distinction a fill has to make is hole-or-boss, and `_is_internal`
    (which reads the face's normal) does not make it reliably: a boss fused
    onto a block has its cylindrical face classified internal, which is how
    KNOWN_ISSUES ISSUE-1's first attempt came to plug solid material. This asks
    the solid directly instead -- step just inside the radius, toward the axis,
    and see whether that point is material. Empty means a hole; material means
    a boss.
    """
    surface = face.Surface
    u0, u1, v0, v1 = face.ParameterRange
    point = face.valueAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)

    radial = point - surface.Center
    radial = radial - surface.Axis * radial.dot(surface.Axis)
    if radial.Length < 1e-9:
        return False
    step = min(surface.Radius * 0.5, 1e-3 + surface.Radius * 0.1)
    inward = point - radial.normalize() * step

    try:
        from ..cad.inside import contains  # noqa: PLC0415

        return not contains(shape, inward, 1e-7, True)
    except Exception:  # noqa: BLE001 - cannot tell; do not guess a plug
        return False


def _plug_heal(shape, removed):
    """Heal a cylindrical hole by fusing the solid that fills it.

    The last resort, and the only one that reaches a *blind* hole: re-sewing
    cannot close the opening its flat bottom leaves, and OCCT's defeaturing
    declines the feature when only the wall is named. A plug flush with the
    wall's own axial extent fills the void exactly; `removeSplitter` then
    dissolves the seams against the bottom disc and the entry face.

    Every named face must be a cylinder bounding a void. A boss is refused
    outright, because fusing a plug into material that is already there is a
    no-op that would report success -- ISSUE-1's regression, in one line.
    """
    import Part  # noqa: PLC0415

    if not removed:
        return None

    result = shape.copy()
    for face in removed:
        if type(face.Surface).__name__ != "Cylinder":
            return None
        if not _bounds_void(shape, face):
            return None
        low, high = _axial_extent(face)
        if high - low <= 1e-9:
            return None
        surface = face.Surface
        plug = Part.makeCylinder(
            surface.Radius, high - low, surface.Center + surface.Axis * low, surface.Axis
        )
        try:
            result = result.fuse(plug)
        except Exception:  # noqa: BLE001
            return None

    try:
        result = result.removeSplitter()
    except Exception:  # noqa: BLE001
        return None
    if not result.isValid() or not result.Solids:
        return None
    return result


#: BUG-2460: how far, as a multiple of the body's own size along an axis, a healed body may reach beyond the
#: body's bounding box on that axis before Fill refuses it.
FILL_REACH = 1.0


def check_fill_reach(before_box, after_box, targets) -> None:
    """Refuse a healed body that reaches far beyond the body it was made from (BUG-2460). Kernel-free.

    Rule: on each of the six sides of the body's bounding box, the healed body may stick out by at most
    `FILL_REACH` times the body's size along that axis (plus 1e-6 of its diagonal). A hole, pocket or boss fill
    stays inside the box; a round adds its sharp corner, a fraction of the body. On the pavilion Face4 (the roof's
    outer skin; the body is 4.4 m tall) OCCT's defeaturing extended the two neighbouring faces 109 m above and 111 m
    below the roof and returned a closed, valid solid of 4.448e12 mm3 for a body of 8.869e11: nothing of it is
    a fill of the selected face.
    """
    slack = 1e-6 * before_box.DiagonalLength
    worst = None
    for axis in "XYZ":
        lo, hi = getattr(before_box, axis + "Min"), getattr(before_box, axis + "Max")
        size = hi - lo
        out = max(lo - getattr(after_box, axis + "Min"), getattr(after_box, axis + "Max") - hi)
        if out > FILL_REACH * size + slack and (worst is None or out - size > worst[1] - worst[2]):
            worst = (axis, out, size)
    if worst is not None:
        axis, out, size = worst
        raise FillUnhealable(
            f"Fill was refused: healing the gap left by removing {', '.join(targets)} would make the body reach "
            f"{out:,.0f} mm beyond its own extent along {axis}, where the body is {size:,.0f} mm across -- the "
            f"faces around the gap were extended far past it instead of closing it. These faces are not a "
            f"feature Fill can remove. The body is unchanged.")


def compute_fill_face(shape, targets: list[str], signatures: list[str] | None = None):
    """Remove faces and heal the solid (7.4).

    Four methods, tried in order, because no one of them covers the others'
    cases:

      0. drop the hole's loop from the faces it pierces (`_loop_heal`) --
         exact and cheap for a through hole or a standing boss (BUG-2460);
      1. re-sew the kept faces (`_sew_heal`) -- exact where the neighbours
         already close the gap, notably a fused boss;
      2. OCCT defeaturing (`_defeature_heal`) -- extends trimmed neighbours,
         which is what a fillet, a planar pocket or a through bore needs, and
         which is guarded because it no-ops silently on a boss;
      3. a fused plug (`_plug_heal`) -- the blind hole, whose flat bottom
         defeats both of the above (KNOWN_ISSUES ISSUE-1).

    Reports honestly when none of them yields a valid solid rather than
    returning a shell that looks fine until it is meshed.
    """
    removed = _resolve_faces(shape, targets, signatures)
    removed_hashes = {f.hashCode() for f in removed}
    keep = [f for f in shape.Faces if f.hashCode() not in removed_hashes]

    if not keep:
        raise DirectEditError(
            "Fill cannot remove every face of the body: nothing would be left. "
            "Select only the faces of the feature to remove, such as a hole's "
            "wall, a round, or the faces of a boss.")

    solid = _loop_heal(shape, removed) or _sew_heal(shape, keep)
    strangers = []
    if solid is None and not _neighbours_cannot_meet(shape, removed):
        solid = _defeature_heal(shape, removed, strangers)
    solid = solid or _plug_heal(shape, removed)
    if solid is None and strangers:
        pairs = ", ".join(f"Face{i} to Face{j}" for i, j in strangers[:4])
        if len(strangers) > 4:
            pairs += f" and {len(strangers) - 4} more"
        raise FillUnhealable(
            f"Fill was refused: closing the gap left by removing {', '.join(targets)} would join {pairs}, faces "
            f"that no picked face lies between, and reshape the body instead of filling a feature. Pick every face "
            f"of one feature: a hole's or pocket's walls and floor, a round, or a boss's wall and top. The body is "
            f"unchanged.")
    if solid is None:
        raise FillUnhealable(
            f"Fill could not close the gap left by removing {', '.join(targets)}: "
            f"the faces around it cannot be extended or joined into a closed "
            f"solid. Select the whole feature (every face of the hole, round or "
            f"boss), or remove fewer faces at a time. The body is unchanged."
        )
    check_fill_reach(shape.BoundBox, solid.BoundBox, targets)
    if len(shape.Faces) == len(solid.Faces) and fill_changed_nothing(
            (len(shape.Faces), shape.Area, shape.Volume), (len(solid.Faces), solid.Area, solid.Volume)):
        raise FillUnhealable(
            f"Fill changed nothing: removing {', '.join(targets)} and closing the gap gave back the same body (same "
            f"faces, area and volume), so there was nothing to fill there. Pick the faces of the cavity, hole or "
            f"boss to remove. The body is unchanged.")
    return solid


def fill_changed_nothing(before, after) -> bool:
    """BUG-3895: whether a healed body is the body it came from: ``(face count, area, volume)`` equal within 1e-7
    relative. Committing it added an undo step and a body 'Fill' identical to the source (Grow selection Internal
    on the K08 cavity floor). Kernel-free."""
    if before[0] != after[0]:
        return False
    return all(abs(a - b) <= 1e-7 * max(1.0, abs(a)) for a, b in zip(before[1:], after[1:]))


# ------------------------------------------------------ post-V1 pull kinds
#
# Three more ways to pull a face (7.2), and a section edit (5.2). They share the
# shape of the kinds above: resolve the targets, build a tool from the face, and
# fuse or cut it into a copy of the base. Nothing here replaces a shape in
# place, so 3.9's lineage guarantee is unchanged.


def _single_outer_wire(face, reference: str, operation: str):
    """The face's one boundary loop, refusing a face that has holes.

    A face with an inner loop needs every loop offset or swept consistently,
    and an offset that silently dropped the inner loops would produce a solid
    with the hole filled in -- geometry the caller never asked for, which is
    3.8's prohibition. Refusing says so instead.
    """
    if len(face.Wires) != 1:
        raise DirectEditError(
            f"{reference} has {len(face.Wires)} boundary loops. {operation} is "
            f"certified for faces with a single outer loop; a face with holes "
            f"is not supported (artifact 1: geometry_class=analytic_solid)."
        )
    return face.OuterWire


def _inset_wire(face, reference: str, inset_mm: float, operation: str):
    """The face's boundary, offset *into* the face by `inset_mm` in its plane.

    `Face.makeOffset2D` is the offsetter, and its sign convention is recorded
    here as measurement rather than assumption -- on this runtime, for the
    40 x 30 planar top face of a box:

        makeOffset2D(-2)  ->  area  936.000000   (36 x 26: an inset)
        makeOffset2D(+2)  ->  area 1492.566371   (grown, corners rounded)

    So a *negative* argument insets. The result is checked against that
    expectation before it is used: an offset that silently went the wrong way
    still produces a perfectly valid solid, just one of the wrong size, and a
    wrong answer that looks plausible is exactly what 3.8 exists to stop.
    """
    if abs(inset_mm) < 1e-12:
        return _single_outer_wire(face, reference, operation).copy()

    try:
        offset_face = face.makeOffset2D(-inset_mm)
    except Exception as exc:  # noqa: BLE001 - kernel failure, reported as refusal
        raise DirectEditError(
            f"{reference}: offsetting the boundary by {inset_mm:.6g} mm failed "
            f"({exc}). The taper may consume the face; try a smaller angle or "
            f"a shorter distance."
        ) from exc

    if offset_face is None or offset_face.isNull() or not offset_face.Faces:
        raise DirectEditError(
            f"{reference}: offsetting the boundary by {inset_mm:.6g} mm left "
            f"nothing. The taper consumes the face."
        )

    grew = offset_face.Area > face.Area
    if (inset_mm > 0) == grew:
        raise DirectEditError(
            f"{reference}: the boundary offset moved the wrong way "
            f"({face.Area:.6f} -> {offset_face.Area:.6f} mm^2 for an inset of "
            f"{inset_mm:.6g} mm). Refusing rather than building a solid of the "
            f"wrong size (3.8)."
        )
    return offset_face.OuterWire.copy()


def _finish(result, operation: str, before_solids: int):
    """Clean up a fused/cut result and refuse anything surprising.

    `before_solids` guards the case a tool leaves the body in pieces -- a pull
    that quietly split the model into two bodies is a geometry change nobody
    asked for even though every piece is individually valid.
    """
    result = result.removeSplitter()
    if not result.isValid():
        raise DirectEditError(
            f"{operation}: the result is invalid; the parameters may exceed the "
            f"local geometry."
        )
    if not result.Solids:
        raise DirectEditError(f"{operation}: the result contains no solid")
    if len(result.Solids) > before_solids:
        raise DirectEditError(
            f"{operation}: the edit left {len(result.Solids)} separate solids "
            f"where the base had {before_solids}. The tool does not meet the "
            f"body; refusing rather than silently splitting it."
        )
    return result


def _require_change(shape, result, name: str, hint: str):
    """Refuse an add/cut whose tool missed the material: a no-op is not an edit."""
    if abs(result.Volume - shape.Volume) < max(1e-8, abs(shape.Volume) * 1e-9):
        raise DirectEditError(f"{name} does not change the body: the swept volume "
                              f"lies entirely inside or outside it. {hint}")
    return result


def compute_pull_conical(
    shape,
    targets: list[str],
    distance_mm: float,
    signatures: list[str] | None = None,
    taper_deg: float = 0.0,
):
    """Pull planar faces into a taper (7.2, DIRECT.PULL.CONICAL).

    The tool is a **ruled** loft from the face's own boundary to that boundary
    inset in the face's plane by `t = |distance| * tan(taper)` and translated
    along the outward normal by `distance`. Ruled because a draft angle means
    straight lateral edges; a smoothed loft would bulge them and change the
    volume by an amount no closed form predicts.

    Positive `distance` adds a frustum, negative cuts a tapered pocket;
    positive `taper_deg` narrows the pulled end, negative widens it. The volume
    of the frustum is exactly

        |d| * (A0 - t*P0/2 + (4/3)*t^2 * k)

    for a convex boundary -- for the rectangle the corpus uses, with sides
    `l` and `w`, that is `|d| * (l*w - t*(l+w) + (4/3)*t^2)`. The prismatoid
    rule is exact here because the cross-section area is quadratic in the
    sweep parameter.

    A zero taper is a planar pull, and is delegated to it rather than being
    re-derived: 3.5 forbids a second implementation of the same geometry, and
    that applies inside this module too.
    """
    import math  # noqa: PLC0415

    import Part  # noqa: PLC0415

    if abs(taper_deg) < 1e-12:
        return compute_pull_planar(shape, targets, distance_mm, signatures, op="DIRECT.PULL.CONICAL")
    if abs(distance_mm) < 1e-9:
        return shape.copy()
    if abs(taper_deg) >= 90.0:
        raise DirectEditError(
            f"taper angle {taper_deg:.6g} deg is not a draft angle; it must be "
            f"strictly between -90 and 90 degrees"
        )

    if not shape.Solids:
        # BUG-4543: the fuse onto a surface body failed with the kernel's "Null shape"; said in words, as Pull does
        raise DirectEditError(
            f"{', '.join(targets)} is on a surface body ({len(shape.Faces)} faces, 0 solids); Conical Pull tapers a "
            f"face of a solid. Move the whole body with Move, or offset a surface with Surface > Offset Surface.")

    inset = abs(distance_mm) * math.tan(math.radians(taper_deg))

    result = shape.copy()
    before_solids = len(shape.Solids)
    for reference, face in zip(targets, _resolve_faces(shape, targets, signatures)):
        _require_planar(face, reference, "DIRECT.PULL.CONICAL")
        bottom = _single_outer_wire(face, reference, "DIRECT.PULL.CONICAL")
        top = _inset_wire(face, reference, inset, "DIRECT.PULL.CONICAL")

        # See outward_normal: no orientation correction, deliberately.
        normal = outward_normal(face)
        top.translate(normal * distance_mm)

        try:
            tool = Part.makeLoft([bottom, top], True, True)
        except Exception as exc:  # noqa: BLE001
            raise DirectEditError(
                f"{reference}: the tapered loft failed ({exc}). The taper may "
                f"be too steep for the distance."
            ) from exc

        result = result.fuse(tool) if distance_mm > 0 else result.cut(tool)

    return _finish(result, "DIRECT.PULL.CONICAL", before_solids)


def _axis_key(axis: str, operation: str) -> str:
    """Validate an axis name. Kernel-free, so a refusal needs no FoamCAD.

    Split from `_axis_direction` deliberately: this module's stated design is
    that the edit maths is testable without constructing a document, and a
    refusal that could only be reached through OCCT would not be.
    """
    key = str(axis).upper()
    if key not in AXES:
        raise DirectEditError(
            f"{operation}: unknown axis {axis!r}; supported: {sorted(AXES)}"
        )
    return key


def _axis_direction(axis: str, operation: str):
    from ..cad.handlers import _foamcad  # noqa: PLC0415

    return _foamcad().Vector(*AXES[_axis_key(axis, operation)])


def compute_pull_revolve(
    shape,
    targets: list[str],
    distance_mm: float,
    signatures: list[str] | None = None,
    axis: str = "Z",
    angle_deg: float = 360.0,
    cut: bool = False,
    symmetric: bool = False,
    axis_line: str = "",
):
    """Pull planar faces by revolving them (7.2, DIRECT.PULL.REVOLVE).

    The axis is X, Y or Z through the origin -- CAD.REVOLVE's convention, so
    the two rows spell the same thing the same way -- or EdgeN, a straight
    edge of the base anywhere in space (the usual pick: an edge of the face
    itself). A negative angle revolves the other way; `symmetric` splits the
    angle evenly about the face; `cut` removes the swept volume instead of
    adding it. `distance_mm` is unused:
    this row's editable dimension is the angle, and the node stores it in its
    own `Angle` property.

    Two refusals, both of them the difference between a solid and a mess:

      * the axis must lie **in** the face's plane. Revolving a face about an
        axis merely parallel to its plane sweeps every point on a circle of a
        different radius about a line the face does not touch, which
        self-intersects; and about an axis oblique to the plane it is not a
        solid of revolution at all.
      * the face must lie wholly on one side of that axis. A face straddling
        the axis sweeps through itself, and OCCT will happily return a shape
        whose volume means nothing.

    With both satisfied the swept volume is exactly Pappus's theorem,
    `radians(angle) * R_centroid * area`, which is what the corpus asserts.

    `axis_line` is the node's stored copy of an EdgeN axis (see
    `encode_axis_line`); when it names this `axis`, the stored line is the axis.
    """
    _check_revolve_angle(angle_deg)
    origin, direction, key = _revolve_axis(shape, axis, axis_line)

    resolved = _resolve_faces(shape, targets, signatures)
    # BUG-3799: a surface (no solid) becomes the solid its faces sweep; fusing with the lone face gave "Null shape"
    sheet = not shape.Solids
    if sheet and (cut or len(resolved) != len(shape.Faces)):
        raise DirectEditError(
            "Revolve Pull on a surface turns its faces into a solid: select every face of the surface, and add "
            "material (a surface has none to cut).")
    result = None if sheet else shape.copy()
    before_solids = len(resolved) if sheet else len(shape.Solids)
    for reference, face in zip(targets, resolved):
        _require_planar(face, reference, "DIRECT.PULL.REVOLVE")
        _single_outer_wire(face, reference, "DIRECT.PULL.REVOLVE")

        _check_revolve_frame(face, reference, direction, key, origin)

        try:
            profile = face.copy()
            if symmetric:
                profile.rotate(origin, direction, -float(angle_deg) / 2.0)
            tool = profile.revolve(origin, direction, float(angle_deg))
        except Exception as exc:  # noqa: BLE001
            raise DirectEditError(f"{reference}: the revolve failed ({exc})") from exc

        result = tool if result is None else result.cut(tool) if cut else result.fuse(tool)

    return _require_change(shape, _finish(result, "DIRECT.PULL.REVOLVE", before_solids),
                           "Revolve Pull", "Try the other direction or the other axis.")


def _check_revolve_angle(angle_deg: float) -> None:
    """0 < |angle| <= 360: a negative angle is the other direction. Kernel-free."""
    if not 0.0 < abs(angle_deg) <= 360.0:
        raise DirectEditError(
            f"the revolve angle {angle_deg:.6g} deg is out of range; it must be "
            f"non-zero and at most 360 either way"
        )


def _revolve_axis(shape, axis: str, axis_line: str = ""):
    """(origin, direction, label) of a revolve axis.

    X/Y/Z pass through the origin (CAD.REVOLVE's convention); EdgeN is a
    straight edge of the base, so the axis can sit anywhere (P2 #17).

    ISSUE-26: an EdgeN index is live -- an upstream change can renumber the
    edges and point it at another edge. So a node stores the line it was
    authored with (`axis_line`, hint EdgeN) and that line is the axis whenever
    the hint names this `axis`: the edge now at EdgeN is used only as far as it
    is the same line, and a different edge is never picked up in its place.
    Without a stored line (a precheck, a pre-ISSUE-26 node) the live edge is it.
    """
    from ..cad.handlers import _foamcad  # noqa: PLC0415

    key = str(axis).strip()
    stored = decode_axis_line(axis_line)
    if stored is not None and stored[0] == key:
        _hint, point, direction = stored
        vector = _foamcad().Vector
        return vector(*point), vector(*direction), key
    if key.startswith("Edge") and key[4:].isdigit():
        index = int(key[4:])
        if not 1 <= index <= len(shape.Edges):
            raise DirectEditError(
                f"{key} does not exist; the base has "
                f"{len(shape.Edges)} edges"
            )
        edge = shape.Edges[index - 1]
        if type(edge.Curve).__name__ != "Line":
            raise DirectEditError(
                f"{key} is not straight; a revolve axis "
                f"must be a straight edge"
            )
        start, end = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        direction = end - start
        direction.normalize()
        return start, direction, key
    upper = _axis_key(key, "DIRECT.PULL.REVOLVE")
    return _foamcad().Vector(0.0, 0.0, 0.0), _axis_direction(upper, "DIRECT.PULL.REVOLVE"), upper


def encode_axis_line(key: str, origin, direction, identity: str = "") -> str:
    """`EdgeN|px,py,pz|dx,dy,dz[|identity]`: an EdgeN revolve axis frozen as a line.

    *identity* (`_edge_identity`) is how the edge is found again after an
    upstream change: `nEdges,nFaces,faceA,faceB|mapped element name`.
    """
    text = "|".join((key, ",".join(repr(float(v)) for v in (origin.x, origin.y, origin.z)),
                     ",".join(repr(float(v)) for v in (direction.x, direction.y, direction.z))))
    return f"{text}|{identity}" if identity else text


def decode_axis_line(text: str):
    """(hint, point, direction) from `encode_axis_line`, or None if empty/malformed."""
    parts = str(text or "").split("|", 4)
    if len(parts) not in (3, 5):
        return None
    try:
        point = tuple(float(v) for v in parts[1].split(","))
        direction = tuple(float(v) for v in parts[2].split(","))
    except ValueError:
        return None
    if len(point) != 3 or len(direction) != 3 or not any(direction):
        return None
    return parts[0], point, direction


def _identity_text(text: str) -> str:
    parts = str(text or "").split("|", 4)
    return "|".join(parts[3:]) if len(parts) == 5 else ""


def _axis_identity(text: str):
    """((nEdges, nFaces, faceA, faceB), mapped name) of a stored axis line.

    (None, "") for a line stored before the identity existed (ISSUE-26 round 2).
    """
    parts = str(text or "").split("|", 4)
    if len(parts) != 5:
        return None, ""
    try:
        counts = tuple(int(v) for v in parts[3].split(","))
    except ValueError:
        counts = None
    if counts is not None and len(counts) != 4:
        counts = None
    return counts, parts[4]


def _edge_faces(shape, edge) -> tuple[int, int]:
    """The 1-based indices of the (at most two) faces bounding *edge*, sorted."""
    found = [i for i, face in enumerate(shape.Faces, 1)
             if any(e.isSame(edge) for e in face.Edges)][:2]
    return tuple(sorted(found + [0] * (2 - len(found))))


def _mapped_name(shape, element: str) -> str:
    try:
        mapped = shape.getElementMappedName(element)
    except Exception:  # noqa: BLE001 - a shape without an element map
        return ""
    if isinstance(mapped, (tuple, list)):
        mapped = mapped[0] if mapped else ""
    return str(mapped or "")


def _edge_identity(shape, index: int) -> str:
    """`nEdges,nFaces,faceA,faceB|mapped`: EdgeN's identity in *shape*.

    The mapped name is FoamCAD's topological name, stable across renumbering
    where the producing feature keeps an element map; the counts and bounding
    faces identify it by position where there is no map.
    """
    edge = shape.Edges[index - 1]
    counts = (len(shape.Edges), len(shape.Faces)) + _edge_faces(shape, edge)
    return ",".join(str(v) for v in counts) + "|" + _mapped_name(shape, f"Edge{index}")


def _straight(shape, index: int) -> bool:
    return (1 <= index <= len(shape.Edges)
            and type(shape.Edges[index - 1].Curve).__name__ == "Line")


def _on_line(edge, point, direction, tol: float = 1e-7) -> bool:
    for vertex in (edge.Vertexes[0], edge.Vertexes[-1]):
        offset = vertex.Point - point
        if offset.cross(direction).Length > tol * max(1.0, offset.Length):
            return False
    return True


def _find_axis_edge(shape, key: str, text: str):
    """(index, followed) of the stored axis's edge in *shape*, or None.

    In order: the element map names it; without a map, EdgeN still has the same
    topology around it; or some straight edge still lies on the stored line
    (the axis did not move -- `followed` is False); or, last, the nearest
    straight edge parallel to it (`followed` is "nearest").
    """
    counts, mapped = _axis_identity(text)
    if mapped:
        try:
            name = str(shape.getElementName(mapped) or "")
        except Exception:  # noqa: BLE001
            name = ""
        if name.startswith("Edge") and name[4:].isdigit() and _straight(shape, int(name[4:])):
            return int(name[4:]), True
    elif counts is not None:
        index = int(key[4:])
        if (counts[:2] == (len(shape.Edges), len(shape.Faces)) and _straight(shape, index)
                and counts[2:] == _edge_faces(shape, shape.Edges[index - 1])):
            return index, True
    vector = _foamcad_vector()
    _hint, point, direction = decode_axis_line(text)
    point, direction = vector(*point), vector(*direction)
    direction.normalize()
    for index, edge in enumerate(shape.Edges, 1):
        if type(edge.Curve).__name__ == "Line" and _on_line(edge, point, direction):
            return index, False
    # ISSUE-26: no map and the topology changed -- the axis edge moved and
    # renumbered. A geometric rematch: the straight edge parallel to the
    # authored line and nearest to it (midpoint distance). Equidistant edges on
    # one line are one axis (lowest index is taken); equidistant edges on
    # different lines are a real tie and are refused, never guessed.
    # `followed` is "nearest" so the caller warns with the new edge.
    candidates = []
    for index, edge in enumerate(shape.Edges, 1):
        if type(edge.Curve).__name__ != "Line":
            continue
        start, end = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        along = end - start
        if along.Length < 1e-9 or along.cross(direction).Length > 1e-7 * along.Length:
            continue
        offset = (start + end) * 0.5 - point
        distance = (offset - direction * offset.dot(direction)).Length
        candidates.append((round(distance, 7), index, edge))
    if not candidates:
        return None
    candidates.sort(key=lambda c: c[:2])
    best_distance, best, edge = candidates[0]
    origin = edge.Vertexes[0].Point
    for distance, _index, other in candidates[1:]:
        if distance - best_distance > 1e-6:
            break
        if not _on_line(other, origin, direction):
            return None
    return best, "nearest"


def _foamcad_vector():
    from ..cad.handlers import _foamcad  # noqa: PLC0415

    return _foamcad().Vector


def _sync_axis_line(obj, shape) -> None:
    """Keep AxisLine on the edge the user picked (ISSUE-26).

    Captured when the node first computes, and again when the user points Axis
    at another edge (the hint no longer names Axis): both are moments the edge
    number means what the user meant. On any other recompute the edge is found
    again by `_find_axis_edge` and the line follows it; an edge that cannot be
    found keeps the line as authored, with a warning, and is never swapped for
    whatever edge now has the number.
    """
    if "AxisLine" not in obj.PropertiesList:
        return
    key = str(obj.Axis).strip()
    if not (key.startswith("Edge") and key[4:].isdigit()):
        if obj.AxisLine:
            obj.AxisLine = ""
        return
    stored = decode_axis_line(obj.AxisLine)
    if stored is None or stored[0] != key:
        origin, direction, _key = _revolve_axis(shape, key)
        obj.AxisLine = encode_axis_line(key, origin, direction,
                                        _edge_identity(shape, int(key[4:])))
        return
    found = _find_axis_edge(shape, key, obj.AxisLine)
    if found is None:
        import FoamApp  # noqa: PLC0415

        FoamApp.Console.PrintWarning(
            f"{obj.Label}: the revolve Axis {key} can no longer be identified after "
            f"an upstream change; the axis stays on the line it was authored on.\n"
        )
        return
    index, followed = found
    vector = _foamcad_vector()
    point, direction = vector(*stored[1]), vector(*stored[2])
    if followed:
        edge = shape.Edges[index - 1]
        start, end = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        new = end - start
        new.normalize()
        if new.dot(direction) < 0:  # keep the authored sense of the angle
            new = -new
        if followed == "nearest":
            import FoamApp  # noqa: PLC0415

            offset = start - point
            moved = (offset - direction * offset.dot(direction)).Length
            FoamApp.Console.PrintWarning(
                f"{obj.Label}: the revolve Axis {key} was not found by name or "
                f"topology after an upstream change; it now follows Edge{index}, "
                f"the nearest parallel straight edge ({moved:.6g} mm from the "
                f"authored line). Re-pick Axis if that is not the intended edge.\n"
            )
        point, direction = start, new
    text = encode_axis_line(key, point, direction, _edge_identity(shape, index))
    if text != obj.AxisLine:
        obj.AxisLine = text


def compute_pull_sweep(
    shape,
    targets: list[str],
    distance_mm: float,
    signatures: list[str] | None = None,
    path_shape=None,
    frenet: bool = False,
    cut: bool = False,
    from_face: bool = False,
):
    """Pull faces along a path (7.2, DIRECT.PULL.SWEEP).

    The path is any shape whose edges form one connected wire -- a line, an
    arc, a polyline. `distance_mm` is unused: the path carries the dimension.

    A curved face (SM-62) has no plane to cap the sweep with, so its swept
    walls are closed by the face itself and by the face moved rigidly onto the
    sweep's end (`sweep_laws.capped_pipe`).

    `frenet` is exposed rather than chosen here, and matches CAD.SWEEP's
    parameter of the same name. Picking it silently from the path's curvature
    would mean the same command produced two different solids depending on a
    property the caller never stated.

    `from_face`: only the path's shape and direction count, the sweep starts at
    the face (PLAN-038 F-2-16). Off for an edit saved before that, which keeps
    the body it was saved with.
    """
    drawn = _sweep_spine(path_shape)

    result = shape.copy()
    before_solids = len(shape.Solids)
    for reference, face in zip(targets, _resolve_faces(shape, targets, signatures)):
        profile = _single_outer_wire(face, reference, "DIRECT.PULL.SWEEP")
        spine, start = _path_at_face(drawn, path_shape, face) if from_face else (drawn, 0)
        corner = from_face and _turns_sideways(spine, start, face)

        try:
            if type(face.Surface).__name__ == "Plane":
                tool = spine.makePipeShell([profile], True, bool(frenet), 1 if corner else 0)
            else:
                from ..cad.sweep_laws import capped_pipe  # noqa: PLC0415

                if start:
                    spine = spine.copy()
                    spine.reverse()
                    start = 0
                tool = capped_pipe(spine, [face], [face], "frenet" if frenet else "corrected",
                                   None, None, "Right corner" if corner else "Transformed")
        except Exception as exc:  # noqa: BLE001
            raise DirectEditError(
                f"{reference}: the sweep failed ({exc}). Artifact 1 records "
                f"this row's limit: a path whose curvature is tighter than the "
                f"profile is wide has no swept solid."
            ) from exc
        if tool is None or tool.isNull() or not tool.Solids:
            raise DirectEditError(
                f"{reference}: the sweep produced no solid. The profile must be "
                f"a closed loop and the path must not double back through it."
            )
        if from_face and not _sweeps_the_path(tool, spine, start, face):
            raise DirectEditError(
                f"{reference}: the sweep would not run from the face to the end of the path, so nothing was changed. "
                f"Use a path with wider bends."
            )

        result = result.cut(tool) if cut else result.fuse(tool)

    return _require_change(shape, _finish(result, "DIRECT.PULL.SWEEP", before_solids),
                           "Sweep Pull", "Check the path's direction and Add/Cut.")


def _section_extent(shape, key: str, offset_mm: float) -> tuple[float, float]:
    """The body's extent along `key`, refusing a plane that does not cut it.

    A plane outside the bounding box either changes nothing or deletes
    everything, and both are refused: a section edit that silently returned the
    model untouched is a command the user believes ran, and one that silently
    returned nothing is 3.8's worst case. 5.2 permits reporting failure.
    """
    box = shape.BoundBox
    low = {"X": box.XMin, "Y": box.YMin, "Z": box.ZMin}[key]
    high = {"X": box.XMax, "Y": box.YMax, "Z": box.ZMax}[key]
    if not (low + 1e-7 < offset_mm < high - 1e-7):
        raise DirectEditError(
            f"the section plane {key} = {offset_mm:.6g} mm does not cut the "
            f"body, whose extent along {key} is {low:.6g} .. {high:.6g} mm. A "
            f"section that keeps everything or nothing is not an edit; move the "
            f"plane inside the body."
        )
    return low, high


def _check_revolve_frame(face, reference: str, direction, key: str, origin=None) -> None:
    """Refuse a revolve whose axis does not lie in the face's plane.

    Two failures, both the difference between a solid and a mess:

      * an axis merely parallel to (or oblique to) the plane sweeps every point
        on a circle about a line the face does not touch, which is not a solid
        of revolution;
      * a face straddling the axis sweeps through itself, and OCCT will return
        a shape whose volume means nothing.

    With both satisfied the swept volume is exactly Pappus's theorem,
    `radians(angle) * R_centroid * area` -- which is what the corpus asserts,
    so this function is what makes that assertion true rather than lucky.
    """
    normal = outward_normal(face)
    if abs(normal.dot(direction)) > 1e-7:
        raise DirectEditError(
            f"{reference}: the {key} axis is not parallel to the face's plane "
            f"(normal . axis = {normal.dot(direction):.3e}). A revolve about an "
            f"axis oblique to the face is not a solid of revolution."
        )

    # The axis passes through `origin` (the world origin for X/Y/Z), so it
    # lies in the plane exactly when that point does.
    centre = face.CenterOfMass if origin is None else face.CenterOfMass - origin
    offset = centre.dot(normal)
    if abs(offset) > 1e-7:
        raise DirectEditError(
            f"{reference}: the {key} axis is parallel to the face's plane but "
            f"{abs(offset):.6g} mm outside it. Revolving about it would sweep "
            f"the face through itself. Pick a straight edge of the face (EdgeN) "
            f"as the axis instead."
        )

    radial = normal.cross(direction)
    if radial.Length < 1e-9:  # pragma: no cover - excluded by the dot test
        raise DirectEditError(f"{reference}: degenerate revolve frame")
    radial.normalize()
    offsets = [(vertex.Point if origin is None else vertex.Point - origin).dot(radial)
               for vertex in face.Vertexes]
    if not offsets or (min(offsets) < -1e-7 and max(offsets) > 1e-7):
        raise DirectEditError(
            f"{reference} straddles the {key} axis (radius {min(offsets):.6g} .. "
            f"{max(offsets):.6g} mm). A revolve of a face that crosses its own "
            f"axis sweeps through itself."
        )


def _sweep_spine(path_shape):
    """The path's edges as one connected wire, or a refusal saying why not.

    The "there is no path" refusal is reached before the kernel import, on
    purpose: it takes no OCCT to know a command was given nothing to sweep
    along, and a refusal that could only be produced inside FoamCAD could not be
    tested outside it.
    """
    if path_shape is None or path_shape.isNull() or not path_shape.Edges:
        raise DirectEditError(
            "the sweep path has no edges. Pass path=<object> whose shape is a "
            "wire, an arc or a line."
        )

    import Part  # noqa: PLC0415

    try:
        return Part.Wire(Part.__sortEdges__(path_shape.Edges))
    except Exception as exc:  # noqa: BLE001
        raise DirectEditError(
            f"the sweep path's edges do not form one connected wire ({exc})"
        ) from exc


def _path_at_face(spine, path_shape, face):
    """(path, start): the path moved, not turned, so that it starts at `face`; `start` is the end there, 0 or -1.

    A path with one end on the face stays where it is, also one that starts beside the face in its plane: there the
    distance decides how wide a bend becomes. Any other is moved until its first point as drawn meets the face.
    """
    import Part  # noqa: PLC0415

    near = 1e-6 * max(spine.BoundBox.DiagonalLength, face.BoundBox.DiagonalLength) + 1e-7
    if type(face.Surface).__name__ == "Plane":
        centre, normal = face.CenterOfMass, face.normalAt(*face.Surface.parameter(face.CenterOfMass))

        def way(point):
            return normal * (centre - point).dot(normal)
    else:
        def way(point):
            return face.distToShape(Part.Vertex(point))[1][0][0] - point

    ends = [spine.OrderedVertexes[0].Point, spine.OrderedVertexes[-1].Point]
    if spine.isClosed():
        ways = [way(point) for point in spine.discretize(200)]
        if any(a.dot(b) <= near * near for a, b in zip(ways, ways[1:])):
            return spine, 0  # a ring that passes through the face starts there
    for start, end in ((0, ends[0]), (-1, ends[1])):
        if way(end).Length <= near:
            return spine, start
    first = path_shape.Edges[0]
    if len(path_shape.Edges) == 1:
        held = [first.firstVertex(True).Point]
    else:
        held = [vertex.Point for vertex in first.Vertexes]
    start = min((0, -1), key=lambda k: min((ends[k] - point).Length for point in held))
    moved = spine.copy()
    moved.translate(way(ends[start]))
    return moved, start


def _turns_sideways(spine, start: int, face) -> bool:
    """Whether a corner of the path sends the unturned section along its own plane or back.

    At a corner the section keeps its direction, so such a leg would be a skin without a volume; the corner is
    mitred instead.
    """
    import FoamApp  # noqa: PLC0415

    section = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
    legs = [(edge, edge.Orientation == "Reversed") for edge in spine.OrderedEdges]
    if start:
        legs = [(edge, not back) for edge, back in reversed(legs)]
    side = 0.0
    for edge, back in legs:
        first, last = edge.ParameterRange
        ways = [edge.tangentAt(first + (last - first) * k / 16) * (-1 if back else 1) for k in range(17)]
        ways = ways[::-1] if back else ways
        lean = section.dot(ways[0])
        side = side or (1.0 if lean >= 0.0 else -1.0)
        if lean * side < 0.05:
            return True
        for a, b in zip(ways, ways[1:]):
            section = FoamApp.Rotation(a, b).multVec(section)
    return False


def _sweeps_the_path(tool, spine, start: int, face) -> bool:
    """Whether the swept `tool` begins at `face` and brings the face to the other end of the path."""
    import Part  # noqa: PLC0415

    near = 1e-4 * max(spine.BoundBox.DiagonalLength, face.BoundBox.DiagonalLength)
    if any(tool.distToShape(Part.Vertex(point))[0] > near for point in face.OuterWire.discretize(12)):
        return False
    if spine.isClosed():
        return True
    begin, end = (spine.OrderedVertexes[k].Point for k in ((-1, 0) if start else (0, -1)))
    arm = (face.CenterOfMass - begin).Length  # the section is carried as a rigid piece, so its arm stays
    return any(abs(cap.Area - face.Area) <= 1e-4 * face.Area
               and abs((cap.CenterOfMass - end).Length - arm) <= near for cap in tool.Faces)


#: A distance beyond this multiple of the body's size (and beyond the floor)
#: is a typo, not an edit: a 1e9 mm pull committed a 1000 km slab (IF-04).
REACH_FACTOR = 1000.0
REACH_FLOOR_MM = 10_000.0


def check_reach(shape, distance_mm: float) -> None:
    """Refuse a pull/move/offset distance out of all proportion to the body."""
    if abs(distance_mm) <= REACH_FLOOR_MM:
        return
    size =shape.BoundBox.DiagonalLength if shape is not None and not shape.isNull() else 0.0
    limit = max(REACH_FACTOR * size, REACH_FLOOR_MM)
    if abs(distance_mm) > limit:
        raise DirectEditError(
            f"distance {distance_mm:.6g} mm is out of range: the limit is {limit:.6g} mm "
            f"({REACH_FACTOR:g} times the body's {size:.6g} mm size, at least "
            f"{REACH_FLOOR_MM:g} mm)"
        )


#: kind -> (surface the op works on, the op's name as the ribbon shows it,
#: what to use instead). P2 #19: a wrong face type was only caught inside
#: execute(), which FoamCAD reports as a Python traceback.
_FACE_TYPE_RULES = {
    KIND_PULL_CYLINDRICAL: ("Cylinder", "Pull Radius",
                            "Select the wall of a hole or boss, or use Pull for flat faces."),
}

_SURFACE_NOUNS = {
    "Plane": "a flat face",
    "Cylinder": "a cylindrical face",
    "Cone": "a conical face",
    "Sphere": "a spherical face",
    "Toroid": "a toroidal face",
    "BSplineSurface": "a freeform face",
    "BezierSurface": "a freeform face",
}


def _check_face_type(kind: str, reference: str, surface_type: str) -> None:
    """Refuse a face the operation cannot act on, in plain words. Kernel-free."""
    wanted, name, instead = _FACE_TYPE_RULES[kind]
    if surface_type == wanted:
        return
    raise DirectEditError(
        f"{name} works on {_SURFACE_NOUNS[wanted][2:]}s only, and {reference} is "
        f"{_SURFACE_NOUNS.get(surface_type, 'a ' + surface_type + ' face')}. {instead}"
    )


#: (shape, targets, distance, result, time, kind, target) of the last planar-pull or pull-up-to precheck; consumed by
#: the next matching execute (target: the up-to target shape and face, else None).
_PRECHECKED: list = [None]
_PRECHECKED_TTL_S = 120.0


def _same_placed(a, b) -> bool:
    """`a` and `b` are the same shape where it stands: `isSame`, or the same TShape and orientation under an equal
    placement. BUG-2403: the preview clone hands the node its base under a new, equal identity location, which
    `isSame` (it compares location objects) refuses, so the preview recomputed the whole Pull (15 s on the floor)."""
    if a.isSame(b):
        return True
    try:
        return (a.isPartner(b) and a.Orientation == b.Orientation
                and tuple(a.Placement.toMatrix().A) == tuple(b.Placement.toMatrix().A))
    except Exception:  # noqa: BLE001 - no placement to compare: not the same
        return False


def _take_prechecked(shape, targets, distance_mm, kind=KIND_PULL_PLANAR, target=None):
    """The result `precheck` already computed for exactly this base shape, targets and distance (and up-to
    target), once; else None."""
    held, _PRECHECKED[0] = _PRECHECKED[0], None
    if held is None:
        return None
    held_shape, held_targets, held_distance, result, stamp, *rest = held
    held_kind, held_target = rest or (KIND_PULL_PLANAR, None)
    try:
        if (time.monotonic() - stamp <= _PRECHECKED_TTL_S and held_kind == kind and held_targets == list(targets)
                and held_distance == float(distance_mm) and _same_placed(held_shape, shape)
                and (target is None) == (held_target is None)
                and (target is None or (held_target[1] == target[1] and _same_placed(held_target[0], target[0])))):
            return result
    except Exception:  # noqa: BLE001 - a shape that cannot be compared is simply recomputed
        pass
    return None


def seed_prechecked(shape, targets: list[str], distance_mm: float, result) -> None:
    """Hand the next planar-pull execute a result computed elsewhere (the offload worker, BUG-2181) for exactly
    this base shape, targets and distance: the same slot `precheck` fills, so the node does not recompute it."""
    _PRECHECKED[0] = (shape, list(targets), float(distance_mm), result, time.monotonic(), KIND_PULL_PLANAR, None)


def precheck(kind: str, shape, targets: list[str], distance_mm: float, options: dict) -> None:
    """Refuse, before a node exists, anything decidable without building it.

    The same reasoning `_push` gives for resolving faces up front: FoamCAD
    catches exceptions raised inside a feature's `execute()` and marks the
    object Invalid, so "the plane Z = 99 mm does not cut the body" would be
    swallowed and the user would see only "failed to recompute". Every refusal
    worth reading is decidable from the base shape and the parameters, so it is
    decided here -- and the *rules* are the very functions the compute uses, so
    there is no second implementation to drift (3.5).
    """
    if kind != KIND_SECTION_EDIT:  # a section offset is a position, checked below
        check_reach(shape, distance_mm)

    if kind == KIND_PULL_PLANAR:
        # BUG-2242: the node's first `execute` repeats this exact computation (two Boolean cuts, 15 s on the
        # 906-face plate), so its result is kept for that one call.
        _PRECHECKED[0] = (shape, list(targets), float(distance_mm), compute_pull_planar(shape, targets, distance_mm),
                          time.monotonic(), KIND_PULL_PLANAR, None)
        return

    if kind == KIND_OFFSET_FACE:
        # BUG-2442: curved faces are offset by the kernel; refused here with the reason, kept for the execute
        _PRECHECKED[0] = (shape, list(targets), float(distance_mm), compute_offset_face(shape, targets, distance_mm),
                          time.monotonic(), KIND_OFFSET_FACE, None)
        return

    if kind == KIND_PULL_UP_TO:
        # as the planar pull: the node's first execute takes this result instead of a second Boolean
        target = (getattr(options.get("target_shape"), "Shape", options.get("target_shape")),
                  options.get("target_face", ""))
        _PRECHECKED[0] = (shape, list(targets), float(distance_mm),
                          compute_pull_up_to(shape, targets, distance_mm, target_shape=target[0],
                                             target_face=target[1]),
                          time.monotonic(), KIND_PULL_UP_TO, target)
        return

    if kind in (KIND_MOVE_FACE, KIND_MOVE_FACE_ALONG):
        # BUG-2841: refused here, by name, not as "MoveFace failed to recompute" from inside the node
        for reference, face in zip(targets, _resolve_faces(shape, targets)):
            _require_planar(face, reference, "DIRECT.MOVE.FACE")
        direction = _unit(options.get("direction"))
        if direction is not None:  # BUG-3671: a set that all slides along the direction is refused by name too
            _move_face_groups(shape, targets, distance_mm, direction)
        return

    if kind in _FACE_TYPE_RULES:
        for reference, face in zip(targets, _resolve_faces(shape, targets)):
            _check_face_type(kind, reference, type(face.Surface).__name__)
        return

    if kind == KIND_SECTION_EDIT:
        form = section_plane(options.get("axis", "Z"), distance_mm, options.get("keep_positive", False),
                             options.get("normal"))
        if form[0] == "axis":
            _section_extent(shape, form[1], form[2])
        else:
            _oblique_extent(shape, form[1], form[2])
        return

    if kind == KIND_PULL_CONICAL:
        taper = float(options.get("taper_deg", 0.0))
        if abs(taper) >= 90.0:
            raise DirectEditError(
                f"taper angle {taper:.6g} deg is not a draft angle; it must be "
                f"strictly between -90 and 90 degrees"
            )
        for reference, face in zip(targets, _resolve_faces(shape, targets)):
            _require_planar(face, reference, "DIRECT.PULL.CONICAL")
            _single_outer_wire(face, reference, "DIRECT.PULL.CONICAL")
        return

    if kind == KIND_PULL_REVOLVE:
        # The whole compute: a revolve is cheap, and "does not change the
        # body" is only knowable from the result.
        _check_revolve_angle(float(options.get("angle_deg", 360.0)))
        compute_pull_revolve(shape, targets, 0.0, **options)
        return

    if kind == KIND_PULL_SWEEP:
        values = dict(options)
        path = values.get("path_shape")
        values["path_shape"] = getattr(path, "Shape", path)
        _sweep_spine(values["path_shape"])
        compute_pull_sweep(shape, targets, 0.0, **values)
        return

    if kind == KIND_ROTATE_FACE:
        compute_rotate_face(shape, targets, distance_mm, **options)
        return

    if kind in (KIND_REPLACE_FACE, KIND_RESIZE_ROUND, KIND_MOVE_FEATURE, KIND_SHELL,
                KIND_MOVE_FEATURES):
        values = dict(options)
        if "target_shape" in values:
            values["target_shape"] = getattr(values["target_shape"], "Shape", values["target_shape"])
        _COMPUTE[kind](shape, targets, distance_mm, **values)
        return


def compute_section_edit(
    shape,
    targets: list[str],
    offset_mm: float,
    signatures: list[str] | None = None,
    axis: str = "Z",
    keep_positive: bool = False,
    normal=None,
):
    """Remove the material on one side of a section plane (5.2, SECTION_EDIT).

    The plane is `axis = offset` and `keep_positive` says which half survives.
    With a `normal` (PLAN-021 A2-25) the plane is {p : p . n = offset} for the unit normal n, and
    `keep_positive` keeps the side n points to; a normal along a world axis is the axis form exactly.
    `targets` is unused -- a section acts on the whole body, not on named
    faces -- and is accepted only so every kind shares one compute signature.

    The plane must actually cut the body; `_section_extent` says why.
    """
    import Part  # noqa: PLC0415

    from ..cad.handlers import _foamcad  # noqa: PLC0415

    FoamApp = _foamcad()
    form = section_plane(axis, offset_mm, keep_positive, normal)
    if form[0] == "plane":
        return _section_oblique(shape, form[1], form[2], form[3])
    _form, key, offset_mm, keep_positive = form
    direction = _axis_direction(key, "DIRECT.SECTION_EDIT")
    _section_extent(shape, key, offset_mm)

    box = shape.BoundBox

    # A half-space, built as a box large enough to swallow the body from the
    # plane outward. `2 * diagonal` is comfortably beyond the far side whatever
    # the body's placement, and the tool's own size never reaches the result:
    # only the plane it presents to the body matters.
    reach = 2.0 * max(box.DiagonalLength, 1.0)
    corner = FoamApp.Vector(box.XMin, box.YMin, box.ZMin) - FoamApp.Vector(
        reach, reach, reach
    )
    size = FoamApp.Vector(
        box.XLength + 2 * reach, box.YLength + 2 * reach, box.ZLength + 2 * reach
    )
    tool = Part.makeBox(size.x, size.y, size.z, corner)

    # Move the discarded half so its cutting plane sits exactly at the offset.
    # Keeping the +side means discarding everything below the plane, and vice
    # versa.
    if keep_positive:
        shift = offset_mm - (corner.dot(direction) + size.dot(direction))
    else:
        shift = offset_mm - corner.dot(direction)
    tool.translate(direction * shift)

    result = shape.copy().cut(tool)
    return _finish(result, "DIRECT.SECTION_EDIT", len(shape.Solids))


def section_plane(axis, offset_mm: float, keep_positive: bool, normal=None) -> tuple:
    """The section's plane in one of two forms (PLAN-021 A2-25). Pure.

    ("axis", key, offset along +key, keep_positive) when there is no normal, or when it lies along a world
    axis (either sign: a -Z normal is the Z axis with the offset negated and the kept side swapped), so that
    form runs the axis code unchanged; else ("plane", unit normal, offset along it, keep_positive). A zero
    normal (the property's default on a node made with an axis) means "no normal".
    """
    vector = tuple(float(c) for c in normal) if normal is not None else (0.0, 0.0, 0.0)
    length = sum(c * c for c in vector) ** 0.5
    if length < 1e-12:
        return "axis", _axis_key(axis, "DIRECT.SECTION_EDIT"), float(offset_mm), bool(keep_positive)
    unit = tuple(c / length for c in vector)
    for key, direction in AXES.items():
        along = sum(a * b for a, b in zip(unit, direction))
        if abs(abs(along) - 1.0) < 1e-12:
            if along > 0:
                return "axis", key, float(offset_mm), bool(keep_positive)
            return "axis", key, -float(offset_mm), not bool(keep_positive)
    return "plane", unit, float(offset_mm), bool(keep_positive)


def _oblique_extent(shape, unit, offset_mm: float) -> tuple[float, float]:
    """The body's extent along `unit` (its bounding box corners projected), refusing a plane outside it."""
    box = shape.BoundBox
    values = [x * unit[0] + y * unit[1] + z * unit[2]
              for x in (box.XMin, box.XMax) for y in (box.YMin, box.YMax) for z in (box.ZMin, box.ZMax)]
    low, high = min(values), max(values)
    if not (low + 1e-7 < offset_mm < high - 1e-7):
        raise DirectEditError(
            f"the section plane (normal {tuple(round(c, 6) for c in unit)}, {offset_mm:.6g} mm from the origin) "
            f"does not cut the body, whose extent along that normal is {low:.6g} .. {high:.6g} mm. A section "
            f"that keeps everything or nothing is not an edit; move the plane inside the body."
        )
    return low, high


def _section_oblique(shape, unit, offset_mm: float, keep_positive: bool):
    """`compute_section_edit` for a plane at any angle: a half-space box on the discarded side, cut away."""
    import Part  # noqa: PLC0415

    from ..cad.handlers import _foamcad  # noqa: PLC0415

    FoamApp = _foamcad()
    _oblique_extent(shape, unit, offset_mm)
    n = FoamApp.Vector(*unit)
    box = shape.BoundBox
    reach = 2.0 * max(box.DiagonalLength, 1.0)
    centre = box.Center
    origin = centre - n * (centre.dot(n) - offset_mm)  # the plane point nearest the body's centre
    # Local Z is the normal; the tool fills local z >= 0 (discarding the +side) or z <= 0 (discarding the -side).
    tool = Part.makeBox(2 * reach, 2 * reach, reach,
                        FoamApp.Vector(-reach, -reach, -reach if keep_positive else 0.0))
    tool.Placement = FoamApp.Placement(origin, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), n))
    result = _require_change(shape, shape.copy().cut(tool), "the section",
                             "The plane crosses the bounding box but not the material; move it.")
    return _finish(result, "DIRECT.SECTION_EDIT", len(shape.Solids))


def _rotate_axis(shape, face, axis: str):
    """(origin, direction) of a face-rotate axis: X/Y/Z through the face centre, or EdgeN."""
    import FoamApp  # noqa: PLC0415

    key = str(axis).strip()
    if key.upper() in AXES:
        centre = getattr(face, "CenterOfMass", None)
        if centre is None:  # a compound (the moved feature tool) has no centre of its own
            solids = face.Solids
            volume = sum(abs(s.Volume) for s in solids) or 1.0
            centre = sum((s.CenterOfMass * (abs(s.Volume) / volume) for s in solids), FoamApp.Vector())
        return centre, FoamApp.Vector(*AXES[key.upper()])
    if key.startswith("Edge") and key[4:].isdigit():
        index = int(key[4:])
        if not 1 <= index <= len(shape.Edges):
            raise DirectEditError(f"{key} does not exist; the base has {len(shape.Edges)} edges")
        edge = shape.Edges[index - 1]
        if type(edge.Curve).__name__ != "Line":
            raise DirectEditError(f"{key} is not straight; a rotation axis must be a line")
        start, end = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        return start, end - start
    raise DirectEditError(f"unknown rotation axis {axis!r}; use X, Y, Z or EdgeN")


def compute_rotate_face(
    shape,
    targets: list[str],
    distance_mm: float = 0.0,
    signatures: list[str] | None = None,
    angle_deg: float = 0.0,
    axis: str = "X",
):
    """Tilt planar faces about an axis, re-solving their neighbours.

    Each face moves onto its rotated plane. The material between the old and
    the new plane is added or removed inside the face's column, whose side
    walls continue the neighbour faces' own planes (a drafted wall stays on
    its draft), so material above the old face (an overhang or a boss) is
    kept. X/Y/Z pass through the centre of all picked faces, so coplanar
    faces stay coplanar.
    """
    import FoamApp  # noqa: PLC0415

    if abs(angle_deg) < 1e-9:
        raise DirectEditError("the rotation angle must be nonzero")
    if abs(angle_deg) >= 89.0:
        raise DirectEditError(
            f"a face tilt of {angle_deg:.6g} deg is too steep; keep it within +/-89 deg"
        )
    faces = _resolve_faces(shape, targets, signatures)
    for reference, face in zip(targets, faces):
        _require_planar(face, reference, "DIRECT.MOVE.FACE")
    area = sum(face.Area for face in faces)
    centre = sum((face.CenterOfMass * (face.Area / area) for face in faces), FoamApp.Vector())
    origin, direction = _rotate_axis(shape, faces[0], axis)
    if str(axis).strip().upper() in AXES:
        origin = centre
    direction = FoamApp.Vector(direction).normalize()
    rotation = FoamApp.Rotation(direction, angle_deg)
    moves = []
    for reference, face in zip(targets, faces):
        normal = outward_normal(face)
        if abs(direction.dot(normal)) > 1.0 - 1e-6:
            raise DirectEditError(
                f"axis {axis} is the normal of {reference}; that spins the face in "
                f"its own plane. Choose an axis in the face's plane."
            )
        new_normal = rotation.multVec(normal)
        point = origin + rotation.multVec(face.CenterOfMass - origin) + new_normal * distance_mm
        moves.append((face, normal, point, new_normal))
    return _faces_to_planes(shape, moves, abs(angle_deg), abs(distance_mm), "DIRECT.MOVE.FACE")


def _neighbour_normal(shape, face, edge, normal):
    """Normal of the plane a face's side wall continues along past ``edge``.

    A planar neighbour continues along its own plane. A curved or coplanar
    neighbour (an imprint seam) has no plane to follow; it is continued
    straight along the face's old normal. None when ``edge`` is curved.
    """
    import Part  # noqa: PLC0415

    if type(edge.Curve).__name__ not in ("Line", "LineSegment"):
        return None
    others = [f for f in shape.ancestorsOfType(edge, Part.Face) if not f.isSame(face)]
    if len(others) == 1 and type(others[0].Surface).__name__ == "Plane":
        other = outward_normal(others[0])
        if other.cross(normal).Length > 1e-6:
            return other
    tangent = edge.Vertexes[-1].Point - edge.Vertexes[0].Point
    return tangent.cross(normal).normalize()


def _vertex_lines(shape, face, normal):
    """Per wire, each vertex with the line its side walls meet along, or None.

    A polygonal face with planar neighbours is a polyhedron corner at each
    vertex: two side-wall planes meet along a line through it. Tracing every
    vertex along that line to a level ``t`` (measured along the old normal)
    gives the face's section of the neighbour-extended column there.
    """
    wires = []
    for wire in face.Wires:
        edges = wire.Edges
        lines = []
        for vertex in wire.OrderedVertexes:
            touching = [e for e in edges if any(v.isSame(vertex) for v in e.Vertexes)]
            if len(touching) != 2:
                return None
            first = _neighbour_normal(shape, face, touching[0], normal)
            second = _neighbour_normal(shape, face, touching[1], normal)
            if first is None or second is None:
                return None
            line = first.cross(second)
            if line.Length < 1e-9:  # collinear edges: slide in their shared wall
                line = normal - first * normal.dot(first)
            line.normalize()
            if abs(line.dot(normal)) < 1e-6:
                return None
            lines.append((vertex.Point, line * (1.0 / line.dot(normal))))
        wires.append(lines)
    return wires


def _traced_solid(lines, low, high):
    """The prismatoid between levels ``low`` and ``high`` of one traced wire."""
    import Part  # noqa: PLC0415

    bottom = [point + step * low for point, step in lines]
    top = [point + step * high for point, step in lines]
    faces = [Part.Face(Part.makePolygon(bottom + bottom[:1])),
             Part.Face(Part.makePolygon(top + top[:1]))]
    count = len(lines)
    for i in range(count):
        j = (i + 1) % count
        faces.append(Part.Face(Part.makePolygon([bottom[i], bottom[j], top[j], top[i], bottom[i]])))
    solid = Part.makeSolid(Part.makeShell(faces))
    if solid.Volume < 0:
        solid.complement()
    return solid


def _face_columns(shape, face, normal, point, new_normal, reach):
    """(above, below): the face's column on each side of its old plane.

    The column's walls continue the neighbour planes when the face is a
    polygon (exact for square and drafted walls alike); otherwise they run
    straight along the old normal. ``above`` reaches just past the new plane.
    """
    lines = _vertex_lines(shape, face, normal)
    if lines:
        levels = []
        for point_k, step in (pair for wire in lines for pair in wire):
            rate = step.dot(new_normal)
            if abs(rate) < 1e-9:
                lines = None
                break
            levels.append(abs((point - point_k).dot(new_normal) / rate))
        if lines:
            span = max(levels) * 1.05 + 1e-3
            columns = []
            for low, high in ((0.0, span), (-span, 0.0)):
                try:
                    solid = _traced_solid(lines[0], low, high)
                    for inner in lines[1:]:
                        solid = solid.cut(_traced_solid(inner, low, high))
                    if not solid.isValid() or solid.Volume <= 1e-12:
                        raise ValueError("degenerate column")
                except Exception:  # noqa: BLE001 - the walls cross before `span`
                    # BUG-4278: a chamfer pulled out past its corner: its two walls meet 1.41 mm out, so the traced
                    # column crossed itself and the straight column below stood a slab of the chamfer face out past
                    # both walls (a fin). A convex face's column is the walls' half-spaces (up to where they meet).
                    solid = _convex_column(shape, face, normal, (1.0 if high > 0 else -1.0) * reach)
                columns.append(solid)
            if all(column is not None for column in columns):
                return _beside(face, columns[0]), _beside(face, columns[1])
    above = face.extrude(normal * reach)
    below = face.copy()
    below.translate(normal * -reach)
    return above, below.extrude(normal * reach)


def _beside(face, column):
    """BUG-5216: the part of ``column`` that starts at the face. Past the point where its walls meet, planes that
    are not parallel to that line open again on the other side: a loose piece far from the body."""
    import Part  # noqa: PLC0415

    solids = column.Solids
    if len(solids) < 2:
        return column
    near = [solid for solid in solids if solid.distToShape(face)[0] < 1e-6]
    return Part.makeCompound(near) if near else column


def _convex_column(shape, face, normal, height):
    """BUG-4278: the column of a convex polygon ``face`` from its plane to ``height`` along ``normal`` (negative:
    behind the face), bounded by its side walls' planes (`_neighbour_normal`), or None (not convex, an inner wire,
    a curved edge). Where the walls meet before ``height`` the column ends there: a chamfer's column is the
    triangular prism up to the corner it replaced."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    if len(face.Wires) != 1:
        return None
    points = [vertex.Point for vertex in face.OuterWire.OrderedVertexes]
    count = len(points)
    if count < 3:
        return None
    turns = [(points[(i + 1) % count] - points[i]).cross(points[(i + 2) % count] - points[(i + 1) % count]).dot(normal)
             for i in range(count)]
    if not (all(t > 1e-12 for t in turns) or all(t < -1e-12 for t in turns)):
        return None
    reach = abs(height) + face.BoundBox.DiagonalLength + 1.0
    size = 4.0 * reach

    def beyond(point, out):
        """Everything on the `out` side of the plane through `point`."""
        box = Part.makeBox(size, size, size, FoamApp.Vector(-size / 2.0, -size / 2.0, 0.0))
        box.Placement = FoamApp.Placement(point, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), out))
        return box

    direction = normal * (1.0 if height > 0 else -1.0)
    column = beyond(face.CenterOfMass, direction).common(beyond(face.CenterOfMass + direction * abs(height),
                                                               direction * -1.0))
    for edge in face.OuterWire.Edges:
        out = _neighbour_normal(shape, face, edge, normal)
        if out is None:
            return None
        # the wall's outward side is away from the face's centre
        if out.dot(face.CenterOfMass - edge.CenterOfMass) > 0:
            out = out * -1.0
        column = column.cut(beyond(edge.CenterOfMass, out))
    if not column.Solids or column.Volume <= 1e-12:
        return None
    return column


def _face_to_plane(shape, face, normal, point, new_normal, tilt_deg, extra_mm, operation):
    """Move one planar face onto the plane (point, new_normal); see _faces_to_planes."""
    return _faces_to_planes(shape, [(face, normal, point, new_normal)], tilt_deg,
                            extra_mm, operation)


def _faces_to_planes(shape, moves, tilt_deg, extra_mm, operation):
    """Move planar faces onto new planes, re-solving their neighbours.

    ``moves`` holds (face, old normal, point, new normal). Between the old and
    the new plane, the face's column is filled where the new plane lies
    outside the old one and cut where it lies inside. Nothing above the old
    plane is removed, so an overhang or a boss standing on the face stays.
    Move Face's rotate variant and Replace Face to a target share this.
    """
    import math

    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    size = max([shape.BoundBox.DiagonalLength, 1.0]
               + [move[0].BoundBox.DiagonalLength for move in moves])
    reach = size * (2.0 + math.tan(math.radians(tilt_deg))) + extra_mm
    adds, cuts = [], []
    for face, normal, point, new_normal in moves:
        above, below = _face_columns(shape, face, normal, point, new_normal, reach)
        # `half` is everything beyond (outside) the new plane.
        half = Part.makeBox(4.0 * reach, 4.0 * reach, 4.0 * reach,
                            FoamApp.Vector(-2.0 * reach, -2.0 * reach, 0.0))
        half.Placement = FoamApp.Placement(
            point, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), new_normal))
        adds.append(above.cut(half))
        cuts.append(below.common(half))
    result = _boolean_material(shape)
    for add in adds:
        if add.Volume > 1e-12:
            result = result.fuse(add)
    for cut in cuts:
        if cut.Volume > 1e-12:
            result = result.cut(cut)
    return keep_imprints(shape, _finish(result, operation, len(shape.Solids)))


def compute_replace_face(
    shape,
    targets: list[str],
    distance_mm: float = 0.0,
    signatures: list[str] | None = None,
    target_shape=None,
    target_face: str = "",
):
    """IA-A-09: replace a planar face with a target face's plane (plus an offset).

    The true Replace Face: the source face moves onto the plane of another
    face, of this body or another, whatever its orientation, and its
    neighbours are extended or trimmed to meet it.
    """
    import math

    if target_shape is None or target_shape.isNull():
        raise DirectEditError("the replace-face target is missing; its object was deleted")
    index = _face_index(target_face)
    if not 1 <= index <= len(target_shape.Faces):
        raise DirectEditError(
            f"target {target_face} does not exist; the target has "
            f"{len(target_shape.Faces)} faces"
        )
    target = target_shape.Faces[index - 1]
    _require_planar(target, target_face, "DIRECT.REPLACE_FACE.ANALYTIC")
    faces = _resolve_faces(shape, targets, signatures)
    if len(faces) != 1:
        raise DirectEditError("replace one face at a time with a target")
    face = faces[0]
    _require_planar(face, targets[0], "DIRECT.REPLACE_FACE.ANALYTIC")
    normal = outward_normal(face)
    new_normal = outward_normal(target)
    if new_normal.dot(normal) < 0:
        new_normal = new_normal * -1.0
    cosine = max(-1.0, min(1.0, float(new_normal.dot(normal))))
    if cosine < math.cos(math.radians(89.0)):
        raise DirectEditError(
            f"{target_face} is perpendicular to {targets[0]}; a face cannot be "
            f"replaced by a plane that meets it edge-on"
        )
    point = target.CenterOfMass + new_normal * distance_mm
    extra = abs(float((face.CenterOfMass - point).dot(new_normal)))
    return _face_to_plane(shape, face, normal, point, new_normal,
                          math.degrees(math.acos(cosine)), extra,
                          "DIRECT.REPLACE_FACE.ANALYTIC")


def _extended_face(face, reach: float):
    """``face``'s whole surface as a face; an unbounded parameter is cut to ``reach`` around the face."""
    surface = face.Surface
    bounds = list(surface.bounds())
    centre = surface.parameter(face.CenterOfMass)
    for k in range(4):
        if abs(bounds[k]) > 1.0e20:
            bounds[k] = centre[k // 2] + (reach if k % 2 else -reach)
    return surface.toShape(*bounds)


def up_to_tool(shape, targets: list[str], distance_mm: float, signatures, target_shape, target_face: str):
    """The prism from planar faces of ``shape`` along their normal up to ``target_face`` of ``target_shape``.

    Returns ``(tool, faces, ahead)``: ``ahead`` > 0 when the target lies in front of the faces (the
    tool is added), < 0 when it lies behind them, inside the body (the tool is removed).
    """
    import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415

    if target_shape is None or target_shape.isNull():
        raise DirectEditError("the pull-up-to target is missing; its object was deleted")
    index = _face_index(target_face)
    if not 1 <= index <= len(target_shape.Faces):
        raise DirectEditError(
            f"target {target_face} does not exist; the target has {len(target_shape.Faces)} faces")
    target = target_shape.Faces[index - 1]
    faces = _resolve_faces(shape, targets, signatures)
    for reference, face in zip(targets, faces):
        _require_planar(face, reference, "DIRECT.PULL.UP_TO")
    normal = outward_normal(faces[0])
    level = float(faces[0].CenterOfMass.dot(normal))
    for reference, face in zip(targets, faces):
        if (outward_normal(face).getAngle(normal) > 1e-7
                or abs(float(face.CenterOfMass.dot(normal)) - level) > 1e-7):
            raise DirectEditError(f"{reference} is not on the plane of {targets[0]}; pull coplanar faces "
                                  f"up to a target together")
    ahead = float(target.CenterOfMass.dot(normal)) - level
    if abs(ahead) < 1e-9:
        raise DirectEditError(f"{target_face} lies on the plane of the pulled face; there is nothing to pull up to")
    direction = normal * (1.0 if ahead > 0 else -1.0)
    box = target.BoundBox
    reach = (max(abs(float(box.getPoint(i).dot(normal)) - level) for i in range(8))
             + shape.BoundBox.DiagonalLength + box.DiagonalLength + abs(distance_mm) + 1.0)
    # BUG-3878: an unbounded target plane is cut to `reach` around the target face, so the distance from the target
    # to the pulled faces counts too. Without it a body farther aside (K03..K13 vs K01, same target) was "not covered".
    reach += max((face.BoundBox.Center - box.Center).Length for face in faces)
    try:
        stop = _extended_face(target, reach)
        if abs(distance_mm) > 0.0:
            u, v = stop.Surface.parameter(target.CenterOfMass)
            toward = 1.0 if float(stop.normalAt(u, v).dot(direction)) > 0 else -1.0
            stop = stop.makeOffsetShape(-distance_mm * toward, 1e-7)
    except Exception as exc:  # noqa: BLE001 - OCCT cannot extend or offset this surface
        raise DirectEditError(f"the surface of {target_face} cannot be extended or offset to stop the pull "
                              f"({type(exc).__name__}: {exc})") from exc
    for reference, face in zip(targets, faces):
        if stop.distToShape(face)[0] < 1e-7:
            raise DirectEditError(f"the surface of {target_face} crosses {reference}; the pull has no single "
                                  f"end there")
    pieces = []
    for reference, face in zip(targets, faces):
        prism = face.extrude(direction * reach)
        try:
            split = SplitAPI.slice(prism, [stop], "Split")
        except Exception as exc:  # noqa: BLE001 - OCCT cannot split the prism by this surface
            raise DirectEditError(f"the surface of {target_face} cannot split the pull of {reference} "
                                  f"({type(exc).__name__}: {exc})") from exc
        # the pieces between the face and the surface are those with a face on the pulled face's plane
        kept = [s for s in split.Solids
                if any(type(f.Surface).__name__ == "Plane"
                       and abs(abs(float(outward_normal(f).dot(normal))) - 1.0) < 1e-9
                       and abs(float(f.CenterOfMass.dot(normal)) - level) < 1e-6 for f in s.Faces)]
        end = float(face.CenterOfMass.dot(direction)) + reach
        if not kept or max(float(v.Point.dot(direction)) for s in kept for v in s.Vertexes) >= end - 1e-6:
            raise DirectEditError(f"the surface of {target_face} does not lie across the whole path of "
                                  f"{reference}; pick a target that covers it")
        pieces.extend(kept)
    tool = pieces[0] if len(pieces) == 1 else pieces[0].fuse(pieces[1:])
    if ahead < 0:
        through_far_side(shape, faces, ahead, target_face, targets[0], tool)
    return tool, faces, ahead


def through_far_side(shape, faces, behind_mm: float, target_face: str, reference: str, tool=None) -> None:
    """BUG-3937: refuse a pull up to a target behind the faces that lies past the body's far side.

    Such a target is reached by cutting, and the cut would run out through the body (K08_shell_tilt's rim up to
    K07's top 34.6 mm below left only the floor). `tool` is the cut (default: the faces' prism of `behind_mm`)."""
    if len(shape.Solids) != 1:
        return
    if tool is None:
        prisms = [face.extrude(outward_normal(face) * behind_mm) for face in faces]
        tool = prisms[0] if len(prisms) == 1 else prisms[0].fuse(prisms[1:])
    outside = abs(tool.cut(shape.Solids[0]).Volume)
    if outside > max(1e-6, 1e-2 * abs(tool.Volume)):
        raise DirectEditError(
            f"{target_face} lies {abs(behind_mm):.4g} mm behind {reference}, past the far side of the body, so a "
            f"pull up to it would cut through the body ({outside:.4g} mm3 of the cut lies outside it). Pick a "
            f"target in front of the face or inside the body, or use Pull with a distance.")


def compute_pull_up_to(
    shape,
    targets: list[str],
    distance_mm: float = 0.0,
    signatures: list[str] | None = None,
    target_shape=None,
    target_face: str = "",
):
    """PLAN-021 2A.6 (BUG-2339): pull planar faces along their normal up to any face.

    The target may be a plane at any angle, a curved face, of this body or another. The faces are
    extruded past the target, the prism is split by the target's surface (extended beyond the face along
    that surface), and the part between the faces and the surface is added (target ahead of the faces)
    or removed (target inside the body). ``distance_mm`` stops that far short of the surface; negative
    goes past it.
    """
    tool, faces, ahead = up_to_tool(shape, targets, distance_mm, signatures, target_shape, target_face)
    require_sound_body(shape, faces[0], targets[0])
    material = _boolean_material(shape)
    result = material.fuse(tool) if ahead > 0 else material.cut(tool)
    if result.isNull() or not result.Solids:
        raise DirectEditError("the pull up to the target left no solid")
    result = keep_imprints(shape, result.removeSplitter())
    area = sum(f.Area for f in faces)
    mean = abs(tool.Volume) / area * (1.0 if ahead > 0 else -1.0)  # the message's "distance": prism volume / area
    _checked_pull(shape, result, faces, mean, [tool])
    if not result.isValid():
        raise DirectEditError("the Boolean of the pulled prism with the body returned an invalid solid, so "
                              "the pull up to the target was refused. The previous revision is kept.")
    return result


def compute_resize_round(
    shape, targets: list[str], radius_mm: float, signatures: list[str] | None = None
):
    """IA-A-09: change a round's radius on a dumb solid.

    Defeature the round faces (OCCT extends the trimmed walls back to the
    sharp edge), find the new sharp edges -- those lying off the original
    boundary -- and fillet them at the new radius. Radius 0 leaves them sharp.
    """
    import Part  # noqa: PLC0415

    if radius_mm < 0.0:
        raise DirectEditError(f"a round radius must be positive, not {radius_mm:.6g} mm")
    rounds = _resolve_faces(shape, targets, signatures)
    for reference, face in zip(targets, rounds):
        if type(face.Surface).__name__ == "Plane":
            raise DirectEditError(f"{reference} is planar, not a round")
    if len(rounds) == 1 and type(rounds[0].Surface).__name__ == "Cone" and len(shape.Solids) == 1:
        # BUG-3630: a drafted corner round is rebuilt locally, its rim blend with it
        from .drafted_round import resize  # noqa: PLC0415

        solid = shape.Solids[0]
        face = next((f for f in solid.Faces if f.isSame(rounds[0])), rounds[0])
        return resize(solid, face, radius_mm, targets[0])
    sharp = _defeature_heal(shape, rounds)
    if sharp is None:
        raise DirectEditError(
            f"the round {targets} could not be removed to re-apply it; OCCT "
            f"defeaturing does not recognise it as a blend"
        )
    if radius_mm <= 1e-9:
        return sharp
    boundary = Part.Compound(shape.Faces)
    edges = [
        edge for edge in sharp.Edges
        if boundary.distToShape(
            Part.Vertex(edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0))
        )[0] > 1e-6
    ]
    if not edges:
        raise DirectEditError("no sharp edge was left where the round was")
    try:
        result = sharp.makeFillet(radius_mm, edges)
    except Exception as exc:  # noqa: BLE001 - the kernel's reason is terse
        raise DirectEditError(
            f"a {radius_mm:.6g} mm round does not fit there ({exc}); try a smaller radius"
        ) from exc
    return _finish(result, "DIRECT.PULL.EDGE_ROUND", len(shape.Solids))


def _feature_tool(shape, targets: list[str], signatures: list[str] | None = None):
    """(material, filled, is_hole, tool): the solid difference the faces `targets` make."""
    material = _boolean_material(shape)
    filled = compute_fill_face(shape, targets, signatures)
    hole = abs(filled.Volume) > abs(material.Volume) + 1e-9
    tool = filled.cut(material) if hole else material.cut(filled)
    if not tool.Solids or abs(tool.Volume) < 1e-9:
        raise DirectEditError(f"{targets} do not bound a hole or boss that can be moved")
    return material, filled, hole, tool


def feature_rotation_frame(shape, targets: list[str], axis: str = "Z",
                           signatures: list[str] | None = None):
    """(origin, direction) a feature rotation turns about (the same frame
    `compute_move_feature` uses), so a caller can predict the result (BUG-530)."""
    tool = _feature_tool(shape, targets, signatures)[3]
    return _rotate_axis(shape, tool, axis)


def compute_move_feature(
    shape,
    targets: list[str],
    distance_mm: float = 0.0,
    signatures: list[str] | None = None,
    translation=(0.0, 0.0, 0.0),
    angle_deg: float = 0.0,
    axis: str = "Z",
    copy: bool = False,
):
    """IA-A-06: move, rotate or copy a recognised hole or boss.

    Fill the feature's faces (the same healing Fill uses), so the difference
    between the filled and the original body *is* the feature: a hole when
    filling added material, a boss when it removed some. Transform that tool
    and cut or fuse it back -- into the filled body to move, into the original
    to copy. `distance_mm` is unused: the motion is the Translation vector.
    """
    import FoamApp  # noqa: PLC0415

    offset = FoamApp.Vector(*translation)
    if offset.Length < 1e-9 and abs(angle_deg) < 1e-9:
        raise DirectEditError("the feature move is zero; give a translation or an angle")
    material, filled, hole, tool = _feature_tool(shape, targets, signatures)
    if abs(angle_deg) > 1e-9:
        origin, direction = _rotate_axis(shape, tool, axis)
        tool = tool.rotated(origin, direction, angle_deg)
    tool = tool.translated(offset)
    host = material if copy else filled
    result = _finish(host.cut(tool) if hole else host.fuse(tool),
                     "DIRECT.MOVE.FACE", len(shape.Solids))
    expected = abs(host.Volume) + (-1.0 if hole else 1.0) * abs(tool.Volume)
    if abs(abs(result.Volume) - expected) > 1e-6 * max(1.0, abs(host.Volume)):
        raise DirectEditError(
            "the moved feature would not sit wholly in the body (it would change "
            "size or overlap another feature); move it less far"
        )
    return result


def _parse_groups(targets: list[str], groups: str, offsets: str) -> list:
    """[(target positions, (dx, dy, dz)), ...] from the stored option strings."""
    try:
        members = [[int(i) for i in g.split(",") if i != ""] for g in str(groups).split(";")]
        vectors = [tuple(float(c) for c in v.split(",")) for v in str(offsets).split(";")]
    except ValueError as exc:
        raise DirectEditError(f"the stored feature groups are malformed ({exc})") from exc
    if len(members) != len(vectors) or any(len(v) != 3 for v in vectors):
        raise DirectEditError("the stored feature groups and offsets do not match")
    for group in members:
        if not group or any(not 0 <= i < len(targets) for i in group):
            raise DirectEditError("a stored feature group names a target that is not there")
    return list(zip(members, vectors))


def encode_groups(groups: list) -> tuple[str, str]:
    """(Groups, Offsets) option strings for [(target positions, (dx, dy, dz)), ...]."""
    return (";".join(",".join(str(i) for i in positions) for positions, _v in groups),
            ";".join(",".join(repr(float(c)) for c in v) for _p, v in groups))


def compute_move_features(
    shape,
    targets: list[str],
    distance_mm: float = 0.0,
    signatures: list[str] | None = None,
    groups: str = "",
    offsets: str = "",
    intent: str = "",
):
    """CR-05: move several holes/bosses at once, each group by its own vector.

    Like `compute_move_feature`, but the targets are the faces of every moving
    feature (walls, steps, floors) and `groups`/`offsets` say which of them
    travel together and how far. One fill removes all the features, each void
    (or boss) is attributed to its group by a probe point on its wall, and the
    translated tools are cut (or fused) back. A tool that would not sit wholly
    in the body, or two that would overlap, change the volume and are refused. `distance_mm` is unused: the motion is the Offsets.
    """
    import FoamApp  # noqa: PLC0415
    from foamcad.cad import inside  # noqa: PLC0415

    plan = _parse_groups(targets, groups, offsets)
    if all(FoamApp.Vector(*v).Length < 1e-9 for _g, v in plan):
        raise DirectEditError("the feature move is zero; give a translation")
    faces = _resolve_faces(shape, targets, signatures)
    material = _boolean_material(shape)
    filled = compute_fill_face(shape, targets, signatures)
    voids = filled.cut(material).Solids
    bosses = material.cut(filled).Solids
    wanted = {}  # (is_hole, solid index) -> vector
    for positions, vector in plan:
        group_faces = [faces[i] for i in positions]
        walls = [f for f in group_faces if type(f.Surface).__name__ == "Cylinder"] or group_faces
        for wall in walls:
            probe = wall.CenterOfMass
            hit = None
            for is_hole, solids in ((True, voids), (False, bosses)):
                for k, solid in enumerate(solids):
                    if inside.contains(solid, probe, 1e-6, True):
                        hit = (is_hole, k)
            if hit is None:
                raise DirectEditError(
                    "a feature wall does not bound a hole or boss that can be moved")
            vec = FoamApp.Vector(*vector)
            have = wanted.get(hit)
            if have is not None and (have - vec).Length > 1e-9:
                raise DirectEditError(
                    "one hole or boss is asked to move by two different vectors; its faces "
                    "belong to two groups")
            wanted[hit] = vec
    expected = abs(filled.Volume)
    result = filled
    for is_hole, solids in ((True, voids), (False, bosses)):
        moved = [solid.translated(wanted[(is_hole, k)]) for k, solid in enumerate(solids)
                 if (is_hole, k) in wanted]
        unmoved = [solid for k, solid in enumerate(solids) if (is_hole, k) not in wanted]
        if unmoved:
            raise DirectEditError(
                "filling the features left a void or boss that no group claims; select its "
                "faces too or leave it out")
        if not moved:
            continue
        sign = -1.0 if is_hole else 1.0
        expected += sign * sum(abs(t.Volume) for t in moved)
        import Part  # noqa: PLC0415

        tool = Part.makeCompound(moved)
        result = result.cut(tool) if is_hole else result.fuse(tool)
    result = _finish(result, "DIRECT.MOVE.FACE", len(shape.Solids))
    if abs(abs(result.Volume) - expected) > 1e-6 * max(1.0, abs(filled.Volume)):
        raise DirectEditError(
            "the moved features would not sit wholly in the body (one would change size, "
            "leave the body, or overlap another); move them less far"
        )
    return result


class ShellSplitError(DirectEditError):
    """The shell is sound but the opening cuts its wall into separate pieces."""


class ShellFaceError(DirectEditError):
    """One face of the body cannot take the wall (its curvature is tighter than the thickness)."""


class ShellSlowError(DirectEditError):
    """The face-by-face wall ran out of its time budget (BUG-4009: hours of cuts on a body whose faces cross)."""


class ShellPutOffError(ShellSlowError):
    """BUG-5044: the cuts of the face-by-face wall were not started; another method goes first (`column_put_off`)."""


#: BUG-4009: CPU seconds (wall cap: thicken_robust.WALL_CAP_FACTOR times) column_shell may spend on its cuts
COLUMN_SHELL_BUDGET_S = 120.0
#: BUG-5044: poles of a freeform face from which on one cut of column_shell takes minutes, and the kernel cannot be
#: stopped inside it. The P911 body (209 x 19 and 95 x 9 poles, ERE-2): 314 s and 56 s for those two, invalid after 13
#: of 47 cuts, while CAD.SHELL's closed shell hollows it in 158 s. The parts the wall was made for have at most 20.
SLOW_CUT_POLES = 500
_PUT_OFF = [False]


class column_put_off:
    """`with column_put_off():` a face-by-face wall that would cut such a face raises ShellPutOffError instead, for a
    caller with another method to try first."""

    def __enter__(self):
        self.saved, _PUT_OFF[0] = _PUT_OFF[0], True

    def __exit__(self, *exc):
        _PUT_OFF[0] = self.saved


def _slow_to_cut(material) -> bool:
    surfaces = (face.Surface for face in material.Faces)
    return any(type(s).__name__ == "BSplineSurface" and s.NbUPoles * s.NbVPoles >= SLOW_CUT_POLES for s in surfaces)


def _tiny_wall(t: float) -> float:
    """BUG-3664: the wall a face must take for its refusal not to be about the thickness at all."""
    return min(1e-3, t / 100.0)


def _closes_on_axis(face) -> bool:
    """BUG-3664: a revolved face whose profile ends on its axis (the drone's boom tail caps): the kernel cannot
    offset it there at any thickness (GeomAdaptor_Surface::EvalD0 at the pole)."""
    try:
        surface = face.Surface
        axis = surface.Direction.normalize()
        u0, _u1, v0, v1 = face.ParameterRange
        size = max(1.0, face.BoundBox.DiagonalLength)
        for v in (v0, v1):
            arm = surface.value(u0, v) - surface.Location
            if (arm - axis * arm.dot(axis)).Length <= 1e-6 * size:
                return True
    except Exception:  # noqa: BLE001 - an unreadable profile is not named as a pole
        pass
    return False


def _face_words(face) -> str:
    kind = type(face.Surface).__name__
    words = _SURFACE_WORDS.get(kind, kind.lower())
    if kind == "SurfaceOfRevolution" and _closes_on_axis(face):
        words += " that closes to a point on its axis"
    return words


def _face_verdict(face, t: float) -> str:
    """BUG-3664: why a face refused a ``t`` wall: "thinner" (a tenth of it offsets), "smaller" (only a tiny wall
    does) or "any" (not even a tiny wall: the face, not the thickness, is the cause)."""
    for wall, verdict in ((t / 10.0, "thinner"), (_tiny_wall(t), "smaller")):
        try:
            slab = face.copy().makeOffsetShape(-wall, 1e-6, fill=True)  # BUG-298: a copy, never the body's face
            if slab.Solids and slab.isValid():
                return verdict
        except Exception:  # noqa: BLE001 - the kernel refused this wall too
            pass
    return "any"


def _tight_faces_text(entries, t: float) -> str:
    """BUG-3906 / BUG-3664: the faces that refuse a ``t`` wall and the one next step that is true (pure).

    ``entries`` are (index, words, verdict, radius): verdict "radius" (a round tighter than the wall, radius
    set), "thinner", "smaller" or "any" (`_face_verdict`). "Use a thinner wall" is said only when every face
    takes one; the drone airframe's tail caps fail at 0.001 mm, and the hint sent the user round in circles."""
    clauses = []
    for index, words, verdict, radius in entries:
        if verdict == "radius":
            clauses.append(f"Face{index} (a {words} of radius {radius:.4g} mm) is tighter than the {t:.4g} mm wall")
    for verdict, said in (("thinner", f"cannot be offset inward by {t:.4g} mm (a {t / 10.0:.4g} mm wall offsets "),
                          ("smaller", f"cannot be offset inward by {t:.4g} mm, nor by {t / 10.0:.4g} mm"),
                          ("any", "cannot be offset inward at any thickness (")):
        group = [(i, w) for i, w, v, _r in entries if v == verdict]
        if not group:
            continue
        parts = []
        for words in dict.fromkeys(w for _i, w in group):  # faces of one kind share their words
            same = [f"Face{i}" for i, w in group if w == words]
            listed = same[0] if len(same) == 1 else ", ".join(same[:-1]) + " and " + same[-1]
            parts.append(f"{listed} ({'' if len(same) == 1 else 'each '}a {words})")
        names = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
        if verdict == "thinner":
            said += "it)" if len(group) == 1 else "them)"
        elif verdict == "any":
            said += f"{'it fails' if len(group) == 1 else 'they fail'} at {_tiny_wall(t):.4g} mm too)"
        clauses.append(f"{names} {said}")
    one = len(entries) == 1
    those = "that face" if one else "those faces"
    verdicts = {v for _i, _w, v, _r in entries}
    if verdicts == {"radius"}:
        hint = f"use a wall under {min(r for *_rest, r in entries):.4g} mm, or open {those} too"
    elif verdicts <= {"radius", "thinner"}:
        hint = f"use a thinner wall, or open {those} too"
    else:
        hint = (f"a thinner wall does not help: {'that face' if one else 'those faces'}, not the thickness, "
                f"{'is' if one else 'are'} the cause. Shell a simpler body (for example each part before they "
                f"were joined) or replace {those}")
    return "; ".join(clauses) + "; " + hint


def _tight_face(face, index: int, t: float, verdict: str | None = None) -> str:
    """BUG-3906: which face refuses a ``t`` wall, and the thickness that fits it (BUG-3664: only when one does)."""
    return _tight_faces_text([_tight_entry(face, index, t, verdict)], t)


def _tight_entry(face, index: int, t: float, verdict: str | None = None):
    surface = face.Surface
    kind = type(surface).__name__
    radius = getattr(surface, "MinorRadius", None) if kind == "Toroid" else getattr(surface, "Radius", None)
    if radius is not None and float(radius) <= t * 1.01:
        return index, _SURFACE_WORDS.get(kind, kind.lower()), "radius", float(radius)
    return index, _face_words(face), verdict or _face_verdict(face, t), None


def _normal_at(face, point):
    """The face's outward normal at ``point`` (on the face)."""
    return face.normalAt(*face.Surface.parameter(point))


def _concave(edge, one, two) -> bool:
    """Whether the edge between faces ``one`` and ``two`` is concave (material angle above 180 degrees)."""
    import Part  # noqa: PLC0415

    u = (edge.FirstParameter + edge.LastParameter) / 2.0
    middle = edge.valueAt(u)
    step = max(1e-4, edge.Length * 1e-3)
    across = edge.tangentAt(u).cross(_normal_at(two, middle))
    if two.distToShape(Part.Vertex(middle + across * step))[0] > step * 1e-2:
        across = across * -1.0
    return float(across.dot(_normal_at(one, middle))) > 1e-2  # a tangent (blend) edge needs no tube


def _edge_tube(edge, t: float):
    """The solid within ``t`` of an edge's curve: a cylinder on a line, a swept disc otherwise."""
    import Part  # noqa: PLC0415

    start, end = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
    if type(edge.Curve).__name__ == "Line":
        return Part.makeCylinder(t, (end - start).Length, start, end - start)
    begin = edge.valueAt(edge.FirstParameter)
    disc = Part.Wire(Part.makeCircle(t, begin, edge.tangentAt(edge.FirstParameter)))
    return Part.Wire([edge]).makePipeShell([disc], True, True)


def _face_key(face):
    return (round(face.Area, 6), *(round(c, 5) for c in face.CenterOfMass))


def _faces_on(solid, faces):
    """``faces`` as faces of ``solid``, matched by geometry (each to exactly one), or None."""
    found = []
    for face in faces:
        matches = [own for own in solid.Faces if _face_key(own) == _face_key(face)]
        if len(matches) != 1:
            return None
        found.append(matches[0])
    return found


def column_shell(material, opened, t: float, before_solids: int = 1):
    """BUG-3906 / BUG-3664: an inward shell without offsetting the whole body.

    The wall is the body's points within ``t`` of a kept face: each flat kept face swept inward by
    ``t``, each curved one with the slab to its own inward offset, a radius-``t`` tube on each concave
    edge and on each edge of an opening (where the sweeps leave a gap), and a ball on their ends. The
    core is the body minus that, and the shell the body minus the core, so the opened faces have no
    wall and the cavity runs out through them. Concave edges come out rounded (OCCT's arc join). OCCT
    8.0.1 offsets each face of the House and machined parts but not the whole body.
    """
    import Part  # noqa: PLC0415

    keys = {_face_key(o) for o in opened}

    def is_open(face):  # by geometry: the picked faces may come from the compound, not this solid
        return _face_key(face) in keys

    if sum(map(is_open, material.Faces)) != len(opened):
        raise DirectEditError("the faces to open were not found on the body")
    tools, tight = [], []
    for index, face in enumerate(material.Faces, 1):
        if is_open(face):
            continue
        if type(face.Surface).__name__ == "Plane":
            tools.append(face.extrude(outward_normal(face) * -t))
            continue
        try:
            slab = face.copy().makeOffsetShape(-t, 1e-6, fill=True)  # BUG-298: never offset the body's own face
        except Exception:  # noqa: BLE001 - said in words below
            slab = None
        if slab is None or not slab.Solids or not slab.isValid():
            tight.append(_tight_entry(face, index, t))  # BUG-3664: every such face, so one answer names them all
            continue
        tools += slab.Solids
    if tight:
        raise ShellFaceError(_tight_faces_text(tight, t))
    if _PUT_OFF[0] and _slow_to_cut(material):
        raise ShellPutOffError  # without a text: the caller that asked for it answers it, no user reads it
    corners = {}
    for edge in material.Edges:
        pair = material.ancestorsOfType(edge, Part.Face)
        if len(pair) != 2 or all(is_open(f) for f in pair):
            continue
        opening = any(is_open(f) for f in pair)
        curved = any(type(f.Surface).__name__ != "Plane" for f in pair)
        concave = _concave(edge, *pair) if not opening or curved else False
        if not (opening or concave):
            continue
        # BUG-4174: on a curved face the concave edge's tube, and the ball on a curved edge's end, touch the faces'
        # inward offsets tangentially; those cuts came back invalid (K06_sweep turned 90 deg, empty when tilted) and
        # over-cut by 3.8 mm3 aligned. 1e-5 thinner they cross them instead: one answer in every orientation, the
        # round short by under 1 um
        thin = t * (1.0 - 1e-5)
        tools.append(_edge_tube(edge, thin if concave and curved else t))
        for vertex in edge.Vertexes:
            key = tuple(round(c, 7) for c in vertex.Point)
            corners[key] = (vertex.Point, min(corners.get(key, (None, t))[1], thin if curved else t))
    tools += [Part.makeSphere(radius, p) for p, radius in corners.values()]
    from ..cad.thicken_robust import Deadline  # noqa: PLC0415 - CPU-time budget with a wall cap (BUG-344)

    deadline = Deadline(COLUMN_SHELL_BUDGET_S)
    core = material
    # one tool at a time: fusing them, or one cut with all of them, fails on M7 and M11
    for done, tool in enumerate(tools):
        if deadline.expired():
            # BUG-4009: on the M8 walk (faces crossing, nothing stored) each cut grew slower (737 faces after 60 of 111): about 8 h in all
            raise ShellSlowError(
                f"the face-by-face wall was stopped after {COLUMN_SHELL_BUDGET_S:g} s with {done} of {len(tools)} "
                f"cuts made; cuts this slow mean the body's faces may cross each other. Run Check "
                f"Self-Intersection (Surface > Analyse): it names the step that made them, and Shell then answers "
                f"at once")
        cut = core.cut(tool)
        core = cut if cut.isValid() else core.cut(tool, 1e-4)  # a tube on M11 needs the fuzzy cut
    if not core.Solids:
        raise DirectEditError(f"a {t:.6g} mm wall fills the whole body; use a thinner wall")
    result = material.cut(core)
    if not result.isValid():
        result = material.cut(core, 1e-4)
    result = result.removeSplitter()
    if result.isValid() and len(result.Solids) > before_solids:
        raise ShellSplitError(
            f"the opening leaves the wall in {len(result.Solids)} separate pieces (it runs all round the "
            f"body); open a face that leaves the wall in one piece")
    result = _finish(result, "DIRECT.SHELL", before_solids)
    if abs(result.Volume) >= abs(material.Volume) - 1e-6:
        raise DirectEditError("shelling removed no material")
    return result


_ANALYTIC_SURFACES = ("Plane", "Cylinder", "Cone", "Sphere", "Toroid")


def compute_shell(
    shape, targets: list[str], thickness_mm: float, signatures: list[str] | None = None
):
    """IA-A-08: hollow a solid inward, robustly on filleted bodies.

    OCCT's thickness with intersection joins first -- accepted only when it
    removed material, because on a filleted box it returns the input
    unchanged. Otherwise: offset the whole solid inward (arc joins keep rounds
    round), extend the inner solid out through each opened planar face, and
    cut that from the body. Then (BUG-3906) the wall built face by face
    (column_shell): first for a body of flat faces, last for any other.
    """
    t = abs(thickness_mm)
    if t <= 1e-9:
        raise DirectEditError("the wall thickness must be positive")
    material = _boolean_material(shape)
    opened = _resolve_faces(shape, targets, signatures)
    before = abs(material.Volume)
    own = _faces_on(material, opened)  # BUG-4010: makeThickness takes faces of the solid it offsets, a copy
    # BUG-4173: intersection joins on a free-form face (K05_loft's B-spline walls) never return (OCCT ran 700+ s and
    # cannot be interrupted); arc joins answer at once there, and the offset method below takes over
    join = 1 if all(type(f.Surface).__name__ in _ANALYTIC_SURFACES for f in material.Faces) else 0
    try:
        result = material.makeThickness(own, -t, 1e-3, False, False, 0, join) if own else None
        # BUG-4172: a positive volume: a wall as thick as the body's own (K08_shell's 3 mm side, shelled 3 mm) comes
        # back inside out (V -8064) and still passes isValid
        if (result is not None and result.isValid() and len(result.Solids) == 1
                and 1e-9 < result.Volume < before - 1e-6 and wall_fits(material, own, result, t)):
            return result
    except Exception:  # noqa: BLE001 - fall back below
        pass
    planar = all(type(f.Surface).__name__ == "Plane" for f in material.Faces)
    if planar:
        try:
            return _fitting(material, opened, column_shell(material, opened, t, len(shape.Solids)), t)
        except ShellSplitError:
            raise
        except Exception:  # noqa: BLE001 - DirectEditError or the kernel's; the offset method below may still work
            pass
    try:
        return _fitting(material, opened, _offset_shell(material, targets, opened, t, len(shape.Solids)), t)
    except Exception as exc:  # noqa: BLE001 - DirectEditError or the kernel's
        if planar:
            raise
        try:  # BUG-3906: OCCT offsets each face of the M7/M11 parts but not the whole body
            return _fitting(material, opened, column_shell(material, opened, t, len(shape.Solids)), t)
        except (ShellSplitError, ShellFaceError, ShellSlowError):
            raise
        except Exception:  # noqa: BLE001 - the offset method's reason is the one to give
            raise exc from None


def wall_fits(shape, opened, result, thickness_mm: float) -> bool:
    """Whether every inner face of the shell `result` is a whole wall away from the faces kept (F-2-15)."""
    from ..cad.closed_shell import too_near  # noqa: PLC0415

    opened = _faces_on(shape, opened) or opened  # the picked faces may be those of the body `shape` is a copy of
    walls = [face for face in shape.Faces if not any(face.isSame(other) for other in opened)]
    return too_near(walls, result.Faces, thickness_mm, opened) is None


def _fitting(shape, opened, result, thickness_mm: float):
    if not wall_fits(shape, opened, result, thickness_mm):
        raise DirectEditError(f"the body has no room for a {thickness_mm:g} mm wall")
    return result


def _offset_shell(material, targets, opened, t: float, before_solids: int):
    """Offset the whole solid inward, extend it out through each opened planar face, cut it from the body."""
    import Part  # noqa: PLC0415

    before = abs(material.Volume)
    for reference, face in zip(targets, opened):
        _require_planar(face, reference, "DIRECT.SHELL")
    try:
        inner = material.makeOffsetShape(-t, 1e-3, join=0, fill=False)
        inner = inner.Solids[0] if inner.Solids else Part.Solid(inner.Shells[0])
    except Exception as exc:  # noqa: BLE001
        raise DirectEditError(
            f"the body cannot be offset inward by {t:.6g} mm ({exc}); the wall "
            f"may be thicker than the body allows"
        ) from exc
    if not inner.isValid() or abs(inner.Volume) < 1e-9:
        raise DirectEditError(f"offsetting the body inward by {t:.6g} mm left nothing")
    tool = inner
    for reference, face in zip(targets, opened):
        normal = outward_normal(face)
        level = float(face.CenterOfMass.dot(normal)) - t
        caps = [
            f for f in inner.Faces
            if type(f.Surface).__name__ == "Plane"
            and float(outward_normal(f).dot(normal)) > 1.0 - 1e-6
            and abs(float(f.CenterOfMass.dot(normal)) - level) < 1e-6
        ]
        if not caps:
            raise DirectEditError(f"no inner face lies under {reference} to open")
        for cap in caps:
            tool = tool.fuse(cap.extrude(normal * (2.0 * t)))
    result = _finish(material.cut(tool.removeSplitter()), "DIRECT.SHELL", before_solids)
    if abs(result.Volume) >= before - 1e-6:
        raise DirectEditError("shelling removed no material")
    return result


#: BUG-3762: (result, its Placement, [(face, box)]) of the last result `_skin_distance` measured within a reach.
_SKIN_BOXES = []


def _skin_distance(result, point, within=None):
    """(distance, face, (u, v) or None) from ``point`` to the nearest boundary face of ``result``. Measured to its
    shells: `distToShape` on a solid counts the solid as filled, so a point inside it reads 0.

    ``within`` (a caller that only asks "is it within this distance") measures only the faces whose bounding box,
    grown by it, holds the point, and reads (inf, None, None) when none does: the same answer for that question.
    BUG-3762: on the 2172-face VentSmall each distance to the whole shell was 0.08 s, 36 of them per Offset."""
    import Part  # noqa: PLC0415

    best = (float("inf"), None, None)
    if within is not None:
        # the same TShape under the same Placement: a result moved in place after an earlier check is another
        # body (pull_curved_face_check Freeform read stale boxes keyed on the Python object)
        boxes = next((faces for shape, place, faces in _SKIN_BOXES
                      if shape.isPartner(result) and place.isSame(result.Placement, 1e-12)), None)
        if boxes is None:
            # an OffsetSurface face's box is its basis surface's (the Freeform +5 mm face: z to 23.7 for points
            # at 25.5): no box, always measured
            boxes = [(face, None if type(face.Surface).__name__ == "OffsetSurface" else face.BoundBox)
                     for face in result.Faces]
            _SKIN_BOXES[:] = [(result, result.Placement, boxes)]
        near = []
        for face, box in boxes:
            if box is None:
                near.append(face)
                continue
            grown = box.DiagonalLength * 1e-3 + within
            if (box.XMin - grown <= point.x <= box.XMax + grown and box.YMin - grown <= point.y <= box.YMax + grown
                    and box.ZMin - grown <= point.z <= box.ZMax + grown):
                near.append(face)
        if not near:
            return best
        distance, _points, supports = Part.Compound(near).distToShape(Part.Vertex(point))
        kind, index, parameters = supports[0][:3]
        return (distance, near[index] if kind == "Face" else None, parameters if kind == "Face" else None)
    for shell in result.Shells:
        distance, _points, supports = shell.distToShape(Part.Vertex(point))
        if distance < best[0]:
            kind, index, parameters = supports[0][:3]
            best = (distance, shell.Faces[index] if kind == "Face" else None,
                    parameters if kind == "Face" else None)
    return best


def _offset_points_land(result, face, distance_mm, tolerance) -> bool:
    """Every sample of ``face`` moved by ``distance_mm`` along its own outward normal there lies on a face of
    ``result`` that still faces the same way: an inward offset past the centre of curvature (a 10 mm ball by
    -12 mm) lands on a turned-inside-out face, which is no offset of it."""
    u0, u1, v0, v1 = face.ParameterRange
    for a, b in ((0.5, 0.5), (0.3, 0.6), (0.7, 0.3)):
        u, v = u0 + (u1 - u0) * a, v0 + (v1 - v0) * b
        normal = face.normalAt(u, v)
        target = face.valueAt(u, v) + normal * distance_mm
        distance, landed, parameters = _skin_distance(result, target, tolerance)
        if distance > tolerance:
            return False
        if landed is not None and landed.normalAt(*parameters).dot(normal) <= 0.0:
            return False
        if _past_centre(face, u, v, distance_mm):
            return False  # the hole wall on the other side of the axis faces the same way
    # F-2-13: where only a part of the face is that tight (the narrow end of a cone), nothing may come out beyond it
    for edge in face.Edges:
        for point in () if edge.Degenerated else edge.discretize(5):
            u, v = face.Surface.parameter(point)
            if _past_centre(face, u, v, distance_mm):
                distance, landed, _at = _skin_distance(result, point + face.normalAt(u, v) * distance_mm, tolerance)
                if distance <= tolerance and landed is not None and (
                        type(landed.Surface).__name__ in (type(face.Surface).__name__, "OffsetSurface")):
                    return False
    return True


def _tip_distance(solid, face, distance_mm):
    """BUG-5219: the distance (mm) at which the offset of a cone face that ends on a flat end face reaches its own
    tip there, when ``distance_mm`` narrows the cone, else None. Further on the cone turns inside out: two cones that
    meet in one point (kernel and band route), or a groove round a spindle (slab route)."""
    cone = face.Surface
    if type(cone).__name__ != "Cone":
        return None
    u0, u1, v0, v1 = face.ParameterRange
    point, normal = face.valueAt((u0 + u1) / 2.0, (v0 + v1) / 2.0), face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
    out = point - cone.Apex
    out = out - cone.Axis * out.dot(cone.Axis)              # from the axis to the wall
    if normal.dot(out) * distance_mm >= 0.0:
        return None                                         # the cone widens
    tips = []
    for other in _ring(solid, [face]):
        if type(other.Surface).__name__ != "Plane" or abs(abs(outward_normal(other).dot(cone.Axis)) - 1.0) > 1e-9:
            continue
        height = (other.CenterOfMass - cone.Apex).dot(cone.Axis)   # of the end above the tip, signed
        if height * (point - cone.Apex).dot(cone.Axis) > 0.0:
            tips.append(abs(height) * abs(math.sin(cone.SemiAngle)))
    return min(tips) if tips else None


def _past_centre(face, u, v, distance_mm) -> bool:
    """Whether the point of `face` at (u, v), moved by ``distance_mm`` along the outward normal, goes past a centre
    of curvature: there the offset turns inside out."""
    try:
        curvatures = face.curvatureAt(u, v)
    except Exception:  # noqa: BLE001 - no curvature there (the tip of a cone)
        return False
    along = -distance_mm if face.Orientation == "Reversed" else distance_mm
    return any(along * float(k) >= 1.0 - 1e-9 for k in curvatures)


#: BUG-3762: the last `_ring` asked, (solid, picked, ring). One Offset asks it of the same body three times (the
#: band's two passes, then `_checked_offset`), 0.3 s each on the 2172-face VentSmall.
_LAST_RING = [None]


def _ring(solid, picked):
    """The faces of ``solid`` that share an edge with a ``picked`` face, the picked ones excluded."""
    last = _LAST_RING[0]
    if (last is not None and last[0] is solid and len(last[1]) == len(picked)
            and all(a.isSame(b) for a, b in zip(last[1], picked))):
        return list(last[2])
    edges = [e for f in picked for e in f.Edges]
    hashes = {e.hashCode() for e in edges}  # BUG-3762: hashCode buckets as isSame does; 1.6 s of scans on VentSmall
    ring = [f for f in solid.Faces if any(e.hashCode() in hashes for e in f.Edges)
            and not any(f.isSame(p) for p in picked) and any(e.isSame(x) for e in f.Edges for x in edges)]
    _LAST_RING[0] = (solid, list(picked), ring)
    return list(ring)


def _on_some_surface(result, point, tolerance) -> bool:
    """``point`` lies on ``result``'s boundary, or on the (unbounded) surface of one of its faces."""
    if _skin_distance(result, point, tolerance)[0] <= tolerance:
        return True  # the cheap case: that part of the neighbour is still there
    for other in result.Faces:
        try:
            surface = other.Surface
            if (surface.value(*surface.parameter(point)) - point).Length <= tolerance:
                return True
        except Exception:  # noqa: BLE001 - a point the surface cannot project: try the next face
            continue
    return False


def _stays_on(result, face, tolerance) -> bool:
    """Two points inside ``face`` still lie on a surface of ``result``: the neighbour was extended or trimmed (a
    trimmed part may be covered by the grown face), not offset with the picked face (OCCT offsets a whole tangent
    chain). Not by surface kind: the kernel hands an extended freeform neighbour back as an OffsetSurface of zero
    offset (the pavilion, BUG-2442)."""
    u0, u1, v0, v1 = face.ParameterRange
    inside = []
    for a in (0.5, 0.3, 0.7, 0.2, 0.8):
        for b in (0.5, 0.4, 0.6, 0.2, 0.8):
            point = face.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b)
            if face.isInside(point, tolerance, True):
                inside.append(point)
            if len(inside) == 2:
                return all(_on_some_surface(result, p, tolerance) for p in inside)
    return all(_on_some_surface(result, p, tolerance) for p in inside)


#: Above this many faces the kernel's offsetFaces is not tried: its time grows with the whole body (407-538 s on
#: the 2172-face pavilion, then an invalid result), so the band route is chosen up front (BUG-2442).
_KERNEL_OFFSET_FACE_LIMIT = 400


def _surface_closed(surface, box, tolerance):
    """(closed in u, closed in v): the surface meets itself across that parameter direction (a seam)."""
    u0, u1, v0, v1 = box
    in_u = all((surface.value(u0, v) - surface.value(u1, v)).Length < tolerance for v in (v0, (v0 + v1) / 2, v1))
    in_v = all((surface.value(u, v0) - surface.value(u, v1)).Length < tolerance for u in (u0, (u0 + u1) / 2, u1))
    return in_u, in_v


def _approximated(surface, box, grow_u, grow_v, count, tolerance):
    """A BSpline through samples of ``surface`` over ``box`` grown by the given fractions (it extrapolates)."""
    import Part  # noqa: PLC0415

    u0, u1, v0, v1 = box
    du, dv = (u1 - u0) * grow_u, (v1 - v0) * grow_v
    points = [[surface.value(u0 - du + (u1 - u0 + 2 * du) * i / (count - 1),
                             v0 - dv + (v1 - v0 + 2 * dv) * j / (count - 1)) for j in range(count)]
              for i in range(count)]
    made = Part.BSplineSurface()
    made.approximate(Points=points, DegMin=3, DegMax=7, Continuity=2, Tolerance=tolerance)
    return made, made.bounds()


def _extended_surface(face, margin, tolerance, size):
    """(surface, parameter box) reaching past ``face``'s boundary by ``margin`` of its span, never across a seam.
    A ruled BSpline direction (degree 1, two pole rows) is extended exactly; other freeform directions by an
    approximation; analytic surfaces by their own unbounded geometry."""
    import math  # noqa: PLC0415

    surface = face.Surface
    kind = type(surface).__name__
    u0, u1, v0, v1 = face.ParameterRange
    if kind == "BSplineSurface":
        closed_u, closed_v = _surface_closed(surface, surface.bounds(), max(tolerance, 1e-7 * size))
        grow_u = 0.0 if (closed_u or surface.isUPeriodic()) else margin
        grow_v = 0.0 if (closed_v or surface.isVPeriodic()) else margin
        ruled_u = surface.UDegree == 1 and surface.NbUPoles == 2
        ruled_v = surface.VDegree == 1 and surface.NbVPoles == 2
        if (grow_u and not ruled_u) or (grow_v and not ruled_v):
            return _approximated(surface, face.ParameterRange, grow_u, grow_v, 60, tolerance)
        surface = surface.copy()
        if grow_u:
            for j in range(1, surface.NbVPoles + 1):
                a, b = surface.getPole(1, j), surface.getPole(2, j)
                surface.setPole(1, j, a - (b - a) * margin)
                surface.setPole(2, j, b + (b - a) * margin)
        if grow_v:
            for i in range(1, surface.NbUPoles + 1):
                a, b = surface.getPole(i, 1), surface.getPole(i, 2)
                surface.setPole(i, 1, a - (b - a) * margin)
                surface.setPole(i, 2, b + (b - a) * margin)
        return surface, surface.bounds()
    if kind == "Plane":  # about the face: the surface's own origin can lie anywhere on the plane (BUG-5212)
        u, v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
        return surface, (u - size, u + size, v - size, v + size)
    if kind == "Cylinder":
        return surface, (0.0, 2 * math.pi, v0 - size, v1 + size)
    if kind == "Cone":
        return surface, (0.0, 2 * math.pi, v0 - (v1 - v0), v1 + (v1 - v0))
    if kind in ("Sphere", "Toroid"):
        return surface, surface.bounds()
    closed_u, closed_v = _surface_closed(surface, face.ParameterRange, max(tolerance, 1e-7 * size))
    return _approximated(surface, face.ParameterRange, 0.0 if closed_u else margin, 0.0 if closed_v else margin,
                         30, tolerance)


def _open_edges(face, tolerance):
    """(edge, midpoint) for the boundary edges of ``face``, without seams (an edge used twice, or two coincident
    edges of one closed face)."""
    edges = face.Edges
    mids = [e.valueAt((e.FirstParameter + e.LastParameter) / 2) for e in edges]
    return [(e, mids[i]) for i, e in enumerate(edges)
            if not e.isSeam(face)
            and not any(j != i and (mids[j] - mids[i]).Length < tolerance
                        and abs(edges[j].Length - e.Length) < tolerance for j in range(len(edges)))]


def _offset_band(face, low, high, tolerance, size):
    """The solid between ``face``'s surface offset by ``low`` and by ``high``, over a box grown past the face."""
    import Part  # noqa: PLC0415

    surface, box = _extended_surface(face, 0.1, tolerance, size)
    u0, u1, v0, v1 = face.ParameterRange
    um, vm = (u0 + u1) / 2, (v0 + v1) / 2
    side = 1.0 if face.Surface.normal(um, vm).dot(face.normalAt(um, vm)) > 0 else -1.0  # a reversed face
    skins = [(Part.OffsetSurface(surface, h * side) if h else surface).toShape(*box) for h in (low, high)]
    seam = max(tolerance, 1e-6 * size)
    far = _open_edges(skins[1], seam)
    sides = []
    for edge, middle in _open_edges(skins[0], seam):
        match = min(far, key=lambda x: x[0].distToShape(Part.Vertex(middle))[0])[0]
        ruled = Part.makeRuledSurface(edge, match)
        sides.append(ruled if ruled.ShapeType == "Face" else ruled.Faces[0])
    shell = Part.Shell(skins + sides)
    shell.sewShape()
    from ..cad.safe_solid import NoShellError, solid_from_shell  # noqa: PLC0415

    try:
        band = solid_from_shell(shell)  # sewing can leave no shell (BUG-345): a catchable refusal, not a crash
    except NoShellError as exc:
        raise DirectEditError(f"The offset band of this face does not close: {exc}") from exc
    if band.Volume < 0:
        band.reverse()
    return band


def _tight_copy(solid):
    """The un-repaired-body guard for the band Boolean (BUG-2442); shared with PREP.FIX_INEXACT_EDGES' repair in
    `foamcad.cad.tolerance_health` (BUG-2474)."""
    from ..cad.tolerance_health import tight_copy  # noqa: PLC0415

    return tight_copy(solid)


def _loosened(shape):
    """Undoes `_tight_copy`'s vertex hold (`foamcad.cad.tolerance_health.loosened`)."""
    from ..cad.tolerance_health import loosened  # noqa: PLC0415

    return loosened(shape)


class PickRefusal(DirectEditError):
    """BUG-4002: the band route's refusal of the pick itself (a tangent neighbour left behind, curved picks that
    touch), not a kernel failure; no later route (the BUG-3818 slab) may turn it into a stepped body."""


#: What a picked blend face is called in a refusal, by surface kind.
_BLEND_KIND = {"Cone": "a drafted round", "Cylinder": "a round", "Toroid": "a round", "Sphere": "a round"}


def tangent_chain_refusal(names, surface_kind, face_count, touching=False) -> str:
    """BUG-3630: why the band route refuses a face in a tangent chain, and what the user can do (pure).

    Within the kernel's face limit the whole chain goes to the kernel offset, so picking it is the way out. Over
    the limit the band route is the only one, and it refuses picked faces that touch: picking the whole chain
    fails too (Schenkel Face318, a drafted corner round on a 409-face body), so the message must not send the
    user there."""
    if face_count <= _KERNEL_OFFSET_FACE_LIMIT:
        if touching:
            return f"Offset of {names}: picked curved faces that touch go through the kernel only."
        return (f"Offsetting {names} alone would leave a tangent neighbouring face behind (a tangent chain moves "
                f"together); pick the whole chain.")
    kind = _BLEND_KIND.get(surface_kind, "a curved face")
    return (f"{names} ({kind} in a tangent chain) cannot be offset or resized here: this body has {face_count} "
            f"faces, over the {_KERNEL_OFFSET_FACE_LIMIT} the kernel offset takes, and the other route cannot move a "
            f"face that is tangent to its neighbours, alone or with its whole chain. Use Fillet or Defeature on the "
            f"tangent rim chain first, then edit the face.")


def _kept_pieces(pieces, probes, thin, contains) -> list:
    """The pieces of the split band that hold a probe point. BUG-4130: a piece of volume ``thin`` or less (the
    tolerance over the face: the drone spinner's offset-surface faces split into a zero-volume sheet) holds no
    region and is not tested; its point test meshed the band's skins at 0.1 mm for 154-1090 s before the same
    refusal."""
    return [s for s in pieces if abs(s.Volume) > thin and any(contains(s, p, 1e-7, True) for p in probes)]


def _reaches_moved(pieces, face, tool, distance_mm) -> bool:
    """Whether the moved ``face`` on ``pieces`` (the offset region) ends on the neighbour's extended surface ``tool``:
    an edge of the region at the full distance from the face's surface lies on it."""
    import Part  # noqa: PLC0415

    surface = face.Surface
    for piece in pieces:
        for edge in piece.Edges:
            if edge.Degenerated:
                continue
            middle = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
            off = (surface.value(*surface.parameter(middle)) - middle).Length
            if abs(off - abs(distance_mm)) <= 1e-4 and tool.distToShape(Part.Vertex(middle))[0] <= 1e-4:
                return True
    return False


#: BUG-3762: surface kinds FaceUniter (`removeSplitter`) never merges: it groups planes, cylinders and B-splines only.
_UNMERGED_SURFACES = frozenset(("Cone", "Sphere", "Toroid", "SurfaceOfRevolution", "SurfaceOfExtrusion",
                                "OffsetSurface", "BezierSurface"))


def _may_merge(one, two, surfaces=None) -> bool:
    """Whether `removeSplitter` could unite faces ``one`` and ``two``: a superset of FaceUniter's own test (equal
    planes, coaxial cylinders of one radius, B-splines with the same poles and knots), at ten times its tolerance.
    Any other kind it might group, and faces under different locations (it compares their surfaces without them),
    count as yes. ``surfaces`` (id(face) -> its Surface) saves reading a face's surface again for each neighbour."""
    if surfaces is None:
        surfaces = {}
    a = surfaces.get(id(one))
    if a is None:
        a = surfaces[id(one)] = one.Surface
    b = surfaces.get(id(two))
    if b is None:
        b = surfaces[id(two)] = two.Surface
    kind = type(a).__name__
    if kind != type(b).__name__ or kind in _UNMERGED_SURFACES:
        return False
    try:
        if not one.Placement.isSame(two.Placement, 1e-12):
            return True
        if kind == "Plane":
            n1, n2 = a.Axis, b.Axis
            return (n1.cross(n2).Length <= 1e-6 * n1.Length * n2.Length
                    and abs((b.Position - a.Position).dot(n1)) <= 1e-6 * n1.Length)
        if kind == "Cylinder":
            axis = a.Axis
            return (abs(a.Radius - b.Radius) <= 1e-6
                    and axis.cross(b.Axis).Length <= 1e-6 * axis.Length * b.Axis.Length
                    and (b.Center - a.Center).cross(axis).Length <= 1e-6 * axis.Length)
        if kind == "BSplineSurface":
            if [(s.UDegree, s.VDegree, s.NbUPoles, s.NbVPoles, s.isURational(), s.isVRational(), s.isUPeriodic(),
                 s.isVPeriodic(), s.isUClosed(), s.isVClosed()) for s in (a, b)].count(
                    (a.UDegree, a.VDegree, a.NbUPoles, a.NbVPoles, a.isURational(), a.isVRational(),
                     a.isUPeriodic(), a.isVPeriodic(), a.isUClosed(), a.isVClosed())) != 2:
                return False
            if any((p - q).Length > 1e-6 for row_a, row_b in zip(a.getPoles(), b.getPoles())
                   for p, q in zip(row_a, row_b)):
                return False
            return all(len(x) == len(y) and all(abs(u - v) <= 1e-9 for u, v in zip(x, y))
                       for x, y in ((a.getUKnots(), b.getUKnots()), (a.getVKnots(), b.getVKnots())))
    except Exception:  # noqa: BLE001 - a surface that cannot be read: refine decides
        return True
    return True


def _refined_edit(made, body, refined):
    """`refined(made)`, the refine of an Offset's band or slab result; on a body over `_KERNEL_OFFSET_FACE_LIMIT`
    faces, a refine of the edit alone. BUG-3762: on the 2172-face VentSmall `removeSplitter` ran 8-20 s on the
    whole body and failed ("Removing splitter failed", as it does on the body before the edit), so the commit got
    ``made`` back unchanged, 20 s later. There only the faces the Boolean made are united with the neighbours
    `_may_merge` allows, by OCCT's UnifySameDomain with every other edge kept, and the united body is taken only
    when it is one solid of the same volume; else ``made`` stays as it is. Splits elsewhere in the body stay."""
    if len(getattr(made, "Faces", ())) <= _KERNEL_OFFSET_FACE_LIMIT:  # a test stand-in has no faces
        return refined(made)
    import Part  # noqa: PLC0415

    kept = {}
    for face in body.Faces:
        kept.setdefault(face.hashCode(), []).append(face)
    faces = made.Faces
    fresh = [f for f in faces if not any(f.isSame(k) for k in kept.get(f.hashCode(), ()))]
    by_edge = {}
    for face in faces:
        for edge in face.Edges:
            by_edge.setdefault(edge.hashCode(), []).append((edge, face))
    free, surfaces = {}, {}
    for face in fresh:
        for edge in face.Edges:
            for other_edge, other in by_edge.get(edge.hashCode(), ()):
                if (other is not face and other_edge.isSame(edge) and not other.isSame(face)
                        and _may_merge(face, other, surfaces)):
                    free[edge.hashCode()] = edge
    if not free:
        return made  # nothing the edit made can be united with a face next to it
    try:
        unify = Part.ShapeUpgrade.UnifySameDomain(made, False, True, False)
        unify.keepShapes([e for e in made.Edges if e.hashCode() not in free or not e.isSame(free[e.hashCode()])])
        unify.build()
        merged = unify.shape()
    except Exception:  # noqa: BLE001 - OCCT cannot unite them: the split faces stay
        return made
    solids = merged.Solids
    if len(solids) != 1 or len(solids[0].Faces) >= len(faces):
        return made
    before = abs(made.Volume)
    if abs(abs(solids[0].Volume) - before) > 1e-9 * max(before, 1.0):
        return made
    from ..cad.tolerance_health import tight_refined  # noqa: PLC0415

    return tight_refined(solids[0], made)


def _band_offset(solid, picked, distance_mm, names):
    """The second offset route (BUG-2442), for faces the kernel cannot offset (a face with holes; a body too big
    for offsetFaces): a band from the face to its offset, cut to the face's own region by its neighbours'
    surfaces extended (hole walls included), then added (+) or removed (-). Overlapping the face by half the
    distance on the material side keeps the Boolean clear of coincident faces."""
    import Part  # noqa: PLC0415
    from BOPTools.SplitAPI import slice as split_by  # noqa: PLC0415

    face_count = len(solid.Faces)
    for face in picked:
        if any(other is not face and any(e.isSame(x) for e in face.Edges for x in other.Edges) for other in picked):
            raise PickRefusal(tangent_chain_refusal(names, type(face.Surface).__name__, face_count, touching=True))
        for other in _ring(solid, [face]):
            for edge in (e for e in face.Edges if any(e.isSame(x) for x in other.Edges)):
                middle = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
                normals = [f.normalAt(*f.Surface.parameter(middle)) for f in (face, other)]
                if abs(normals[0].dot(normals[1])) > 1.0 - 1e-6:
                    raise PickRefusal(tangent_chain_refusal(names, type(face.Surface).__name__, face_count))
    size = solid.BoundBox.DiagonalLength
    tolerance = max(1e-5, 1e-8 * size)
    half = abs(distance_mm) * 0.5
    low, high = (-half, distance_mm) if distance_mm > 0 else (distance_mm, half)
    pieces = []
    for face in picked:
        band = _offset_band(face, low, high, tolerance, size)
        ring = _ring(solid, [face])
        tools = []
        for other in ring:
            surface, box = _extended_surface(other, 0.1, tolerance, size)
            tools.append(surface.toShape(*box))
        u0, u1, v0, v1 = face.ParameterRange
        probes = []
        for a, b in ((0.5, 0.5), (0.3, 0.7), (0.7, 0.3), (0.25, 0.25), (0.75, 0.75)):
            point = face.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b)
            if face.isInside(point, tolerance, True):
                probes.append(point + face.normalAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b) * (distance_mm / 2))
        from ..cad.inside import contains  # noqa: PLC0415 - BUG-300: solid decisions go through cad.inside
        kept = _kept_pieces(split_by(band, tools, "Split").Solids, probes, tolerance * face.Area, contains)
        if not kept:
            raise DirectEditError(f"Offset of {names}: the face's neighbours do not bound a region to offset.")
        if type(face.Surface).__name__ in ("Cylinder", "Cone", "Sphere", "Toroid") and not all(
                _reaches_moved(kept, face, tool, distance_mm) for tool in tools):
            # BUG-5212: the extended surface runs on round its axis past a wall it no longer meets
            raise DirectEditError(f"Offset of {names}: the face's neighbours do not bound a region to offset.")
        pieces.extend(kept)
    tool = pieces[0] if len(pieces) == 1 else pieces[0].fuse(pieces[1:])
    body = _tight_copy(solid)
    made = body.fuse(tool) if distance_mm > 0 else body.cut(tool)
    if made is None or made.isNull() or len(made.Solids) != 1:
        raise DirectEditError(f"Offsetting {names} by {distance_mm:g} mm does not leave one solid.")
    from ..cad.tolerance_health import refined  # noqa: PLC0415

    # the neighbour and its extension as one face again, unless refining would inflate tolerances (BUG-2474)
    result = _refined_edit(made.Solids[0], body, refined)
    return _loosened(result) if body is not solid else result


def _turned_slab(face, distance_mm):
    """BUG-5212: the slab between a cylinder or cone face bounded by its own parameter lines and its offset, made by
    turning its section about the axis, or None (another face). Its flat sides are planes, which join the body's flat
    faces; `makeOffsetShape` makes them B-splines, which stay as separate faces."""
    import Part  # noqa: PLC0415

    surface = getattr(face, "Surface", None)
    if type(surface).__name__ not in ("Cylinder", "Cone"):
        return None
    u0, u1, v0, v1 = face.ParameterRange
    if abs(surface.toShape(u0, u1, v0, v1).Area - face.Area) > 1e-6 * face.Area:
        return None
    low, high = surface.value(u0, v0), surface.value(u0, v1)
    step = face.normalAt(u0, (v0 + v1) / 2.0) * float(distance_mm)
    section = Part.Face(Part.makePolygon([low, high, high + step, low + step, low]))
    centre = surface.Center if type(surface).__name__ == "Cylinder" else surface.Apex
    slab = section.revolve(centre, surface.Axis, math.degrees(u1 - u0))
    slab = slab.Solids[0]
    if slab.Volume < 0:
        slab.reverse()
    return slab


def _slab_offset(solid, picked, distance_mm, why):
    """The third offset route (BUG-3818): the slab between each picked face and its offset, bounded by the face's
    own edges, added (+) or removed (-). For the drone's prop spinner, whose blades are fused through it, the
    band's cut by the blades' extended B-spline surfaces keeps no piece; the slab leaves each blade standing on
    the new skin. OCCT returns the slab as a shell, inside out for an outward offset, and the exact Boolean with
    it falls apart (4 solids), so a fuzzy one is tried next. ``why`` (the band route's refusal) is raised when no
    Boolean gives one solid whose change is no more than the slab; `_checked_offset` still judges the result."""
    from ..cad.safe_solid import solid_from_shell  # noqa: PLC0415

    size = solid.BoundBox.DiagonalLength
    tolerance = max(1e-5, 1e-8 * size)
    body = _tight_copy(solid)
    made = body
    try:
        for face in picked:
            slab = _turned_slab(face, distance_mm) or face.copy().makeOffsetShape(
                float(distance_mm), tolerance, fill=True)
            if not slab.Solids:
                if not slab.Shells:
                    raise why
                shell = slab.Shells[0].copy()
                if shell.Volume < 0:
                    shell.reverse()
                slab = solid_from_shell(shell)
            slab = slab.Solids[0] if slab.Solids else slab
            room = abs(slab.Volume) * 1.05
            before, step = abs(made.Volume), None
            for fuzz in (None, max(1e-3, 1e-7 * size)):
                attempt = (made.fuse(slab) if distance_mm > 0 else made.cut(slab)) if fuzz is None else \
                    (made.fuse(slab, fuzz) if distance_mm > 0 else made.cut(slab, fuzz))
                one = attempt is not None and not attempt.isNull() and len(attempt.Solids) == 1
                if one and 0.0 < (abs(attempt.Volume) - before) * distance_mm <= room * abs(distance_mm):
                    step = attempt
                    break
                if one:
                    # BUG-4130: the fuzzy Boolean is for an exact one that falls apart; one solid with the wrong
                    # change (P10 spinner Face12 at -1.7: -1840 mm3) came back as wrong from it, 14 s later
                    break
            if step is None:
                raise why
            made = step
    except DirectEditError:
        raise
    except Exception as exc:  # noqa: BLE001 - OCCT's failure: the band route's reason stands
        raise why from exc
    from ..cad.tolerance_health import refined  # noqa: PLC0415

    result = _refined_edit(made.Solids[0], body, refined)
    return _loosened(result) if body is not solid else result


#: BUG-4130: seconds the kernel route may run before the band and slab routes take over. On the P10 spinner's
#: OffsetFace.Face12 offsetFaces ran 80 s for a result the checks refused; the spinner's offsets that pass take
#: about 2 s. OCCT stops at its next step, up to 4 s after the budget.
KERNEL_OFFSET_BUDGET_S = 5.0


def _kernel_offset(solid, picked, distance_mm, names):
    """The kernel route: OCCT's offsetFaces, which also extends or trims every neighbour, within
    `KERNEL_OFFSET_BUDGET_S` (a Part without the budget argument runs it unbounded)."""
    faces = {face: float(distance_mm) for face in picked}
    try:
        try:
            made = solid.offsetFaces(faces, KERNEL_OFFSET_BUDGET_S)
        except TypeError:
            made = solid.offsetFaces(faces)
    except Exception as exc:  # noqa: BLE001 - OCCT's own failure, reported in words
        raise DirectEditError(f"The kernel cannot offset {names} by {distance_mm:g} mm: {exc}") from exc
    if made is None or made.isNull() or len(made.Solids) != 1:
        raise DirectEditError(f"Offsetting {names} by {distance_mm:g} mm does not leave one solid.")
    return made.Solids[0]


def _offset_route(solid, picked) -> str:
    """'band' or 'kernel', decided before any work: this is the time bound. The kernel is never started on a face
    with holes (its hole walls come back unorientable) nor on a body over _KERNEL_OFFSET_FACE_LIMIT faces."""
    if len(solid.Faces) > _KERNEL_OFFSET_FACE_LIMIT or any(len(face.Wires) > 1 for face in picked):
        return "band"
    return "kernel"


def _valid_given(result, trusted, frame=None) -> bool:
    """``result.isValid()``, checking only what is new when ``trusted`` operands were proven valid (P1's local
    check, BUG-2185: faces copied from them are not checked again), in ``frame`` -- the body's Placement
    (BUG-2497, `tolerance_health.valid_in_own_frame`)."""
    from ..cad.tolerance_health import valid_in_own_frame  # noqa: PLC0415

    if known_valid(result):
        return True
    return valid_in_own_frame(result, trusted, frame=frame)


def _checked_offset(solid, picked, targets, distance_mm, result, names):
    """``result`` when it is a valid offset of ``picked``; DirectEditError with the reason otherwise.

    The body is trusted when it passed isValid here before and the Boolean ran on it, not on a tight copy
    (`_tight_copy` is a no-op at 0.1 mm or less). Its volume is the memo's when an earlier edit measured it;
    the result's is measured once and remembered for the next edit and the preview."""
    from ..cad.occt_threads import side_by_side  # noqa: PLC0415

    trusted = [solid] if known_valid(solid) and solid.getTolerance(1) <= 0.1 else []
    tolerance = max(1e-4, 1e-6 * solid.BoundBox.DiagonalLength)

    def moved_as_asked():
        """The reason the offset moved the wrong faces, else None; an exception is returned, not raised, so an
        invalid body is named first, as it was when this ran after the validity check."""
        try:
            for reference, face in zip(targets, picked):
                if not _offset_points_land(result, face, distance_mm, tolerance):
                    return (f"The offset did not move {reference} by {distance_mm:g} mm along its normal (past its "
                            f"centre of curvature the face turns inside out). Try a smaller distance.")
            for face in _ring(solid, picked):
                if not _stays_on(result, face, tolerance):
                    return (f"Offsetting {names} also moved a neighbouring face (a tangent chain moves together); "
                            f"pick the whole chain or use a smaller distance.")
        except Exception as error:  # noqa: BLE001 - raised below, after the validity verdict
            return error
        return None

    def volumes():
        """``(before, after)``, or the exception (raised below, after the checks before it)."""
        try:
            # before: a 2000-face freeform body takes seconds; usually the last edit's after. after: BUG-2372, only
            # the changed faces are integrated
            return material_volume(solid), volume_from(solid, result)
        except Exception as error:  # noqa: BLE001
            return error

    # BUG-3762: the validity check (isValid releases the GIL: 1.1 s on the VentSmall vent offset) runs while the
    # moved faces are checked (0.8 s) and the volumes measured (0.4 s), not before them
    valid, wrong, measured = side_by_side(lambda: _valid_given(result, trusted, getattr(solid, "Placement", None)),
                                          moved_as_asked, volumes)
    if not valid:
        raise DirectEditError(
            f"Offsetting {names} by {distance_mm:g} mm makes an invalid body: the offset face crosses itself or a "
            f"neighbour cannot be extended to meet it. Try a smaller distance.")
    if isinstance(wrong, BaseException):
        raise wrong
    if wrong:
        raise DirectEditError(wrong)
    from ..cad import shape_memo  # noqa: PLC0415

    if isinstance(measured, BaseException):
        raise measured
    before, after = measured
    if after is None:
        after = float(result.Volume)
    seed_volume(result, after)
    shape_memo.remember_volume(result, after)
    if after * before <= 0.0:
        raise DirectEditError(
            f"Offsetting {names} by {distance_mm:g} mm goes past the face's centre of curvature and turns the body "
            f"inside out. Use a distance smaller than the face's radius of curvature.")
    if (abs(after) - abs(before)) * distance_mm <= 0.0:
        raise DirectEditError(f"Offsetting {names} by {distance_mm:g} mm did not change material on that side.")
    if _runs_away(solid, result, picked, distance_mm, abs(before), abs(after)):
        raise DirectEditError(_too_far(names, distance_mm, abs(after) - abs(before), picked))
    holes = sum(len(face.Wires) - 1 for face in picked)
    if holes and sum(len(f.Wires) - 1 for f in result.Faces) < holes:
        raise DirectEditError(f"Offsetting {names} by {distance_mm:g} mm closed a hole in the face.")
    return result


def _too_far(names: str, distance_mm: float, change_mm3: float, picked) -> str:
    """BUG-5212: the refusal of a runaway offset (`runs_away`)."""
    swept = sum(f.Area for f in picked) * abs(distance_mm)
    return (f"Offsetting {names} by {distance_mm:g} mm would change the body far beyond the face: by "
            f"{change_mm3:+,.0f} mm3, where the face itself sweeps {swept:,.0f} mm3. Its neighbours do not meet the "
            f"moved face nearby. Try a smaller distance.")


def _unextendable(names: str, distance_mm: float) -> str:
    """BUG-4127: the band route's kernel failure in words (pure). The band extends the face's surface past its
    edges by fitting a new surface through samples of it; on an offset of a freeform face (the drone spinner's
    OffsetFace) that fit fails, and the face offset alone (the slab route) did not join the body either."""
    return (f"Offset of {names} by {distance_mm:g} mm could not be built: the face could not be extended past its "
            f"edges to meet its neighbours (no surface could be fitted to its extension), and the face offset on its "
            f"own did not join the body. Offset the face it was made from instead (one offset by the summed "
            f"distance), or rebuild the face as a simpler surface.")


def _bevel_offset(solid, picked, targets, distance_mm):
    """BUG-4278: an outward offset of one cone face that bevels a corner (a chamfer on a round edge: a cylinder end),
    or None (not such a face: the other routes). The kernel offset of a chamfer cone
    refused 1 and 2 mm with "past its centre of curvature" and returned a lopsided body at 1.41 (the chamfer's
    size) and a cone standing out past the end at 5. The material an outward offset adds is the part of the corner
    Fill puts back that lies within the distance of the face; at or past the corner's distance the face is gone
    and the result is the filled (sharp) corner."""
    if distance_mm <= 0 or len(picked) != 1 or type(picked[0].Surface).__name__ != "Cone":
        return None
    import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415
    import Part  # noqa: PLC0415

    face = picked[0]
    try:
        filled = compute_fill_face(solid, [targets[0]])
        added = filled.cut(solid)
    except Exception:  # noqa: BLE001 - Fill cannot restore this face: not a bevel
        return None
    if not added.Solids or len(filled.Solids) != 1:
        return None
    tolerance = max(1e-6, 1e-7 * solid.BoundBox.DiagonalLength)
    if any(piece.distToShape(face)[0] > tolerance for piece in added.Solids):
        return None     # Fill also changed material away from the face
    corner = max(face.distToShape(vertex)[0] for vertex in added.Vertexes)
    if distance_mm >= corner - max(tolerance, 1e-3):  # a face left under a micron wide is the corner (1.414 of 1.4142)
        return _tight_refined(filled)
    u0, u1, v0, v1 = face.ParameterRange
    reach = solid.BoundBox.DiagonalLength
    surface = Part.OffsetSurface(face.Surface, -distance_mm if face.Orientation == "Reversed" else distance_mm)
    try:
        stop = surface.toShape(u0, u1, v0 - reach, v1 + reach)
        pieces = SplitAPI.slice(added, [stop], "Split").Solids
    except Exception:  # noqa: BLE001 - the offset surface cannot split the corner: the other routes
        return None
    kept = [piece for piece in pieces if piece.distToShape(face)[0] <= tolerance
            and all(face.distToShape(v)[0] <= distance_mm + 1e-6 for v in piece.Vertexes)]
    if not kept:
        return None
    return _tight_refined(solid.fuse(kept))


#: Where on a picked face `_cut_through` measures the material behind it (fractions of its parameter range; the
#: band route's probes).
_DEPTH_PROBES = ((0.5, 0.5), (0.3, 0.7), (0.7, 0.3), (0.25, 0.25), (0.75, 0.75))


def _cut_through(solid, face, distance_mm):
    """BUG-4342: ``(thinnest, thickest)`` material depth (mm) behind ``face`` when an inward offset by
    ``distance_mm`` reaches past the body's far side at every probe, else None (outward, or the body is that thick
    somewhere). The moved face would lie outside the body everywhere: no route can give a valid result, and the
    band route took 287 s to say so on a 1-3 mm propeller blade at -10 mm (meshing the split band for its point
    test). One Boolean of a line segment per probe; it stops at the first probe with the depth."""
    if distance_mm >= 0:
        return None
    import Part  # noqa: PLC0415

    reach = -distance_mm
    tolerance = max(1e-5, 1e-8 * solid.BoundBox.DiagonalLength)
    u0, u1, v0, v1 = face.ParameterRange
    depths = []
    for a, b in _DEPTH_PROBES:
        u, v = u0 + (u1 - u0) * a, v0 + (v1 - v0) * b
        point = face.valueAt(u, v)
        if not face.isInside(point, tolerance, True):
            continue
        inward = face.normalAt(u, v) * -1.0
        try:
            material = solid.common(Part.LineSegment(point, point + inward * reach).toShape())
        except Exception:  # noqa: BLE001 - the kernel cannot tell: the routes decide
            return None
        depth = sum(edge.Length for edge in material.Edges)
        if depth >= reach - tolerance:
            return None
        depths.append(depth)
    return (min(depths), max(depths)) if depths else None


def compute_offset_face(shape, targets: list[str], distance_mm: float, signatures: list[str] | None = None):
    """DIRECT.OFFSET.FACE. Flat faces go as a planar pull; any other face (cone, sphere, torus, freeform) is offset
    along its own normal by the kernel, every neighbour extended or trimmed to it (BUG-2442).

    A result is kept only when it is one valid solid, the picked faces moved by the distance, every other face is
    still on its own surface and material changed on the distance's side; otherwise the edit is refused with the
    reason and the body is left as it was.
    """
    if abs(distance_mm) < 1e-9:
        raise DirectEditError("Offset distance must be nonzero")
    resolved = _resolve_faces(shape, targets, signatures)
    if all(type(face.Surface).__name__ == "Plane" for face in resolved):
        return compute_pull_planar(shape, targets, distance_mm, signatures)
    names = ", ".join(targets)
    if len(shape.Solids) != 1:
        raise DirectEditError(f"Offset of {names} needs one solid body; the base has {len(shape.Solids)} solids.")
    solid = shape.Solids[0]
    picked = [next((f for f in solid.Faces if f.isSame(face)), face) for face in resolved]
    for reference, face in zip(targets, picked):
        thin = _cut_through(solid, face, distance_mm)
        if thin is not None:
            raise DirectEditError(
                f"Offsetting {reference} by {distance_mm:g} mm cuts through the body: behind the face it is only "
                f"{thin[0]:.3g} to {thin[1]:.3g} mm thick. Use a distance under {thin[0]:.3g} mm.")
        tip = _tip_distance(solid, face, distance_mm)
        if tip is not None and abs(distance_mm) >= tip:
            raise DirectEditError(
                f"Offsetting {reference} by {distance_mm:g} mm pushes the cone past its own tip and turns it inside "
                f"out. Use a distance under {tip:.3g} mm.")
    result = None
    bevel = _bevel_offset(solid, picked, targets, distance_mm)
    if bevel is not None:
        # built from Fill's corner, so exact by construction; `_checked_offset`'s landing test samples the old face's
        # edge points, which lie past the narrower moved face (or, once it vanished, past the restored corner)
        result = bevel
        if not _valid_given(result, [solid] if known_valid(solid) else [], getattr(solid, "Placement", None)):
            raise DirectEditError(f"Offsetting {names} by {distance_mm:g} mm makes an invalid body.")
        mark_valid(result)
        return result
    if _offset_route(solid, picked) == "kernel":
        try:
            result = _kernel_offset(solid, picked, distance_mm, names)
        except DirectEditError:
            result = None
        tolerance = max(1e-4, 1e-6 * solid.BoundBox.DiagonalLength)
        frame = getattr(solid, "Placement", None)
        if result is not None and not (_valid_given(result, [solid] if known_valid(solid) else [], frame) and all(
                _offset_points_land(result, face, distance_mm, tolerance) for face in picked)):
            result = None  # no valid result, or the face did not move: the band route below; other refusals stand
        if result is not None:
            after = volume_from(solid, result)
            if _runs_away(solid, result, picked, distance_mm, material_volume(solid),
                          abs(result.Volume if after is None else after)):
                result = None  # BUG-5212
        if result is not None:
            mark_valid(result)  # checked once: `_checked_offset` does not repeat it
    if result is None:
        try:
            result = _band_offset(solid, picked, distance_mm, names)
        except PickRefusal:
            raise
        except DirectEditError as exc:
            result = _slab_offset(solid, picked, distance_mm, exc)
        except Exception:  # noqa: BLE001 - BUG-4127: the kernel's own text ("Surface not done"), never shown raw
            result = _slab_offset(solid, picked, distance_mm, DirectEditError(_unextendable(names, distance_mm)))
    _checked_offset(solid, picked, targets, distance_mm, result, names)
    mark_valid(result)
    return result


#: kind -> compute function. Pure functions of (shape, targets, params).
_COMPUTE = {
    KIND_PULL_PLANAR: compute_pull_planar,
    KIND_PULL_CYLINDRICAL: compute_pull_cylindrical,
    KIND_MOVE_FACE: compute_move_face,
    KIND_MOVE_FACE_ALONG: compute_move_face,
    KIND_OFFSET_FACE: compute_offset_face,
    KIND_FILL_FACE: compute_fill_face,
    KIND_PULL_CONICAL: compute_pull_conical,
    KIND_PULL_REVOLVE: compute_pull_revolve,
    KIND_PULL_SWEEP: compute_pull_sweep,
    KIND_SECTION_EDIT: compute_section_edit,
    KIND_ROTATE_FACE: compute_rotate_face,
    KIND_REPLACE_FACE: compute_replace_face,
    KIND_PULL_UP_TO: compute_pull_up_to,
    KIND_RESIZE_ROUND: compute_resize_round,
    KIND_MOVE_FEATURE: compute_move_feature,
    KIND_SHELL: compute_shell,
    KIND_MOVE_FEATURES: compute_move_features,
}

#: kind -> extra document properties, beyond (Base, Targets, Distance).
#:
#: One table, read by `DirectEdit.__init__` (which declares them), by `create`
#: (which writes them) and by `_option_values` (which reads them back on every
#: recompute). Three places that must agree; a kind whose option is declared in
#: one and forgotten in another is a node that recomputes into different
#: geometry than it was authored with, which is 3.11's stale state with extra
#: steps.
#:
#: Each entry is (property name, FoamCAD type, compute keyword, tooltip).
_OPTIONS = {
    KIND_PULL_CONICAL: (
        ("TaperAngle", "App::PropertyAngle", "taper_deg",
         "Draft angle. Positive narrows the pulled end."),
    ),
    KIND_PULL_REVOLVE: (
        ("Axis", "App::PropertyString", "axis",
         "Revolution axis: X, Y or Z through the origin, or EdgeN (a straight edge of the base)"),
        ("Angle", "App::PropertyAngle", "angle_deg",
         "Revolution angle. This row's editable dimension, not Distance. Negative reverses."),
        ("Cut", "App::PropertyBool", "cut",
         "Remove the swept volume instead of adding it"),
        ("Symmetric", "App::PropertyBool", "symmetric",
         "Split the angle evenly on both sides of the face"),
        ("AxisLine", "App::PropertyString", "axis_line",
         "The EdgeN axis as captured (EdgeN|point|direction); used instead of "
         "the live edge, so renumbered edges do not move the axis"),
    ),
    KIND_PULL_SWEEP: (
        ("Path", "App::PropertyLink", "path_shape",
         "The object whose edges form the sweep path"),
        ("Frenet", "App::PropertyBool", "frenet",
         "Rotate the profile with the path's Frenet frame (as CAD.SWEEP)"),
        ("Cut", "App::PropertyBool", "cut",
         "Remove the swept volume instead of adding it"),
        ("FromFace", "App::PropertyBool", "from_face",
         "The sweep starts at the face wherever the path was drawn"),
    ),
    KIND_SECTION_EDIT: (
        ("Axis", "App::PropertyString", "axis",
         "Section-plane normal: X, Y or Z"),
        ("KeepPositive", "App::PropertyBool", "keep_positive",
         "Keep the material on the +normal side of the plane"),
        ("Normal", "App::PropertyVector", "normal",
         "Section-plane normal for a plane at any angle (A2-25); Distance is then the plane's signed distance "
         "from the origin along the unit normal. (0, 0, 0) uses Axis"),
    ),
    KIND_ROTATE_FACE: (
        ("Angle", "App::PropertyAngle", "angle_deg",
         "Tilt angle about Axis (right-hand rule)"),
        ("Axis", "App::PropertyString", "axis",
         "X, Y or Z through the faces' area centre, or EdgeN (a straight edge of the base)"),
    ),
    KIND_REPLACE_FACE: (
        ("Target", "App::PropertyLink", "target_shape",
         "The object carrying the face to replace with"),
        ("TargetFace", "App::PropertyString", "target_face",
         "FaceN of Target whose plane the edited face moves onto"),
    ),
    KIND_PULL_UP_TO: (
        ("Target", "App::PropertyLink", "target_shape",
         "The object carrying the face the pull goes up to"),
        ("TargetFace", "App::PropertyString", "target_face",
         "FaceN of Target whose surface ends the pull; Distance stops that far short of it"),
    ),
    KIND_MOVE_FACE_ALONG: (
        ("Direction", "App::PropertyVector", "direction",
         "BUG-3671: unit direction every face translates along by Distance; (0, 0, 0) moves each face along "
         "its own normal"),
    ),
    KIND_MOVE_FEATURE: (
        ("Translation", "App::PropertyVector", "translation",
         "Move of the hole or boss, applied after the rotation"),
        ("Angle", "App::PropertyAngle", "angle_deg",
         "Rotation of the feature about Axis"),
        ("Axis", "App::PropertyString", "axis",
         "X, Y or Z through the feature centre, or EdgeN (a straight edge of the base)"),
        ("Copy", "App::PropertyBool", "copy",
         "Keep the original feature and add a moved copy"),
    ),
    KIND_MOVE_FEATURES: (
        ("Groups", "App::PropertyString", "groups",
         "Which Targets move together: target positions per group, ',' within and ';' between"),
        ("Offsets", "App::PropertyString", "offsets",
         "Translation in mm of each group, 'x,y,z' per group, ';' between"),
        ("Intent", "App::PropertyString", "intent",
         "The relations this move was planned to keep (ids), for the audit trail; not read"),
    ),
}


def shape_seen_from(base, other):
    """The shape of the object `other` in the frame `base.Shape` is given in: the component of `base`."""
    frame = base.getGlobalPlacement().multiply(base.Placement.inverse()).inverse()
    frame = frame.multiply(other.getGlobalPlacement()).multiply(other.Placement.inverse())
    if frame.isIdentity(1e-12):
        return other.Shape
    shape = other.Shape.copy()
    shape.transformShape(frame.toMatrix())
    return shape


def _option_values(obj) -> dict:
    """Read one node's kind-specific compute options back off the document.

    Values, not properties: `Path` is stored as a link and the compute function
    wants the shape, and the angle properties carry a unit the maths does not.
    """
    values = {}
    for name, _type, keyword, _doc in _OPTIONS.get(obj.EditKind, ()):
        if name not in obj.PropertiesList:
            # A document saved before this option existed: the compute
            # function's default is what that document was authored with.
            continue
        stored = getattr(obj, name, None)
        if keyword in ("path_shape", "target_shape"):
            if stored is None:
                raise DirectEditError(
                    f"{obj.Name}: the linked {name} is missing. It was deleted, or "
                    f"the link was cleared; the edit's meaning is unknown."
                )
            values[keyword] = shape_seen_from(obj.Base, stored) if getattr(obj, "FromFace", False) else stored.Shape
        elif _type == "App::PropertyVector":
            values[keyword] = (stored.x, stored.y, stored.z)
        elif _type == "App::PropertyAngle":
            values[keyword] = float(stored.Value)
        elif _type == "App::PropertyBool":
            values[keyword] = bool(stored)
        else:
            values[keyword] = str(stored)
    return values


def _assign(obj, shape):
    """Set the node's shape keeping its Location (BUG-946).

    A FeaturePython replaces the Location of an assigned shape with its own Placement during a
    recompute, so a copy of a moved body would jump back to the origin; it also leaves the old
    Placement standing for the next, baked, result. Setting Placement from the shape fixes both.
    A PartDesign feature is placed the same way: its base feature (a Revolution and every feature after it) can
    carry its profile's Placement, and a node left at the identity turned the body on its side and lost every
    relation (PLAN-027 BUG-3921/3736/3639: Pull on the M5 hub top, the feature at Roll 90).
    """
    from ..cad.containers import placed  # noqa: PLC0415

    global _carrying
    placement, held = placed(obj, shape.Placement), _carrying
    _carrying = True  # F-24-7: this is the edit following its original body, not a move
    try:
        obj.Shape = shape
        obj.Placement = placement
    finally:
        _carrying = held


#: The window sets this to a function that shows a text to the user; without it the text goes to the console.
tell_user = None
_carrying = False  # a Placement is being handed on: the changes that makes are not moves of their own


def why_not_carried(obj, body, chain) -> str:
    """Why `obj` cannot be moved by moving `body`, the original it follows ("" when it can)."""
    for original, links in [(body, chain[1:]), *((other, []) for other in _replacements(body, chain))]:
        others = [other for link in [*links, original] for other in dict.fromkeys(link.InList)
                  if other not in chain and other.isDerivedFrom("Part::Feature")
                  and not other.isDerivedFrom("Part::Part2DObject")]
        if others:
            return (f"{obj.Label} cannot be moved alone: {original.Label} is also the original body of "
                    f"{', '.join(o.Label for o in others)}. Move {original.Label}, or make a copy of {obj.Label} first.")
    return ""


def why_not_moved(obj) -> str:
    """Why a Placement written to `obj` cannot be handed on to its original body ("" when it can, or has none)."""
    from ..cad.features import driven_placement  # noqa: PLC0415

    if not follows_base(obj) or obj.isDerivedFrom("PartDesign::Feature"):
        return ""
    body, chain = _original(obj)
    for original in (body, *_replacements(body, chain)):
        if original.isDerivedFrom("PartDesign::Feature"):
            return f"{obj.Label} cannot be moved: it takes its place from {original.Label}. Move that body."
        if driven_placement(original):
            return driven_placement(original)
    return why_not_carried(obj, body, chain)


def _put_there(obj) -> bool:
    """Is a change of `obj` now somebody's act, and not a recompute, an undo or a file being read?"""
    doc = obj.Document
    return not (_carrying or obj.isDerivedFrom("PartDesign::Feature")
                or {"Restore", "Importing", "Recompute"} & set(obj.State)
                or doc.Transacting or doc.Restoring or getattr(doc, "ApplyingChangeSet", False)) and follows_base(obj)


def _say(text) -> None:
    if tell_user is not None:
        tell_user(text)
        return
    import FoamApp  # noqa: PLC0415

    FoamApp.Console.PrintWarning(f"[FoamCAD] {text}\n")


def hand_on_move(obj, before) -> None:
    """F-24-7: a Placement written to `obj` from outside (property editor, a joint, a script) moves its original body.

    `obj` takes its place from that body at every recompute, so it would jump back. In the same transaction, so one
    undo takes both back. What the original cannot do is put back and said.
    """
    global _carrying
    if before is None or not _put_there(obj) or obj.Placement.isSame(before, 1e-9):
        return
    body, chain = _original(obj)
    reason, step = why_not_moved(obj), obj.Placement.multiply(before.inverse())
    _carrying = True
    try:
        if reason:
            obj.Placement = before
        else:
            for link in chain:  # an edit that left the part of its original shows it moved by InputsShift
                if hasattr(link, "InputsShift"):
                    step = link.InputsShift.inverse() * step * link.InputsShift
            for original in (body, *_replacements(body, chain)):
                original.Placement = step.multiply(original.Placement)
    finally:
        _carrying = False
    if reason:
        _say(reason)


def place_only(obj, placement) -> None:
    """Write the Placement of `obj` and move nothing it is made of: `obj` goes to another part, not to another place."""
    global _carrying
    held, _carrying = _carrying, True
    try:
        obj.Placement = placement
    finally:
        _carrying = held


def expression_goes_to(obj) -> str:
    body = _original(obj)[0]
    return (f"{obj.Label} takes its place from {body.Label}, so its own placement cannot be set by an "
            f"expression. Set the expression on the placement of {body.Label}.")


def refuse_own_expression(obj) -> None:
    """F-24-7: an expression on the Placement of `obj` would be overruled by its original body: taken off, and said."""
    global _carrying
    paths = [path for path, _ in obj.ExpressionEngine if str(path).lstrip(".").startswith("Placement")]
    if not paths or not _put_there(obj):
        return
    _carrying = True
    try:
        for path in paths:
            obj.setExpression(path, None)
    finally:
        _carrying = False
    _say(expression_goes_to(obj))


class FollowsOriginal:
    """Proxy base of a feature that stands where the body it was made on stands."""

    _before = None

    def onBeforeChange(self, obj, prop):
        if prop == "Placement":
            self._before = obj.Placement.copy()

    def onChanged(self, obj, prop):
        if prop == "Placement":
            before, self._before = self._before, None
            hand_on_move(obj, before)
        elif prop == "ExpressionEngine":
            refuse_own_expression(obj)


class DirectEdit(FollowsOriginal):
    """Proxy for a Direct Edit Stack node.

    FoamCAD serialises this class's module and name, so it must remain
    importable at `foamcad.direct.stack.DirectEdit`. Renaming or moving it
    breaks every saved document that contains a direct edit.
    """

    #: execute reads only the properties and the Base shape (history purge, BUG-3632)
    STATE_IN_PROPERTIES = True

    def __init__(self, obj, kind: str):
        if kind not in KINDS:
            raise DirectEditError(f"unknown direct edit kind {kind!r}; known: {KINDS}")

        obj.Proxy = self

        obj.addProperty(
            "App::PropertyLink", "Base", "DirectEdit",
            "The feature this edit is applied to. Lineage, per 3.9.",
        )
        obj.addProperty(
            "App::PropertyString", "EditKind", "DirectEdit",
            "Which direct operation this node represents",
        )
        obj.addProperty(
            "App::PropertyStringList", "Targets", "DirectEdit",
            "Subelements the edit applies to, in the base's topology",
        )
        obj.addProperty(
            "App::PropertyStringList", "TargetSignatures", "DirectEdit",
            "Geometric signature of each target, so the edit survives an "
            "upstream renumbering (12.13 rungs 5-6)",
        )
        _add_names_property(obj)
        obj.addProperty(
            "App::PropertyDistance", "Distance", "DirectEdit",
            "The edit's dimension. Editable: this is RG1 criterion 1.",
        )
        _add_frame_property(obj)
        if "Suppressed" not in obj.PropertiesList:  # a PartDesign feature has its own
            obj.addProperty(
                "App::PropertyBool", "Suppressed", "DirectEdit",
                "Skip this edit without deleting it (7.7, DIRECT.STACK.SUPPRESS)",
            )
        # Kind-specific options. Declared only for the kind that needs them, so
        # an existing saved document (whose kinds have none) restores with
        # exactly the property set it was written with.
        for name, _type_id, _keyword, _tooltip in _OPTIONS.get(kind, ()):
            _add_option(obj, name, kind)

        obj.EditKind = kind
        obj.Suppressed = False

    def execute(self, obj):
        """Recompute the edited shape.

        Runs on every document recompute, which is RG1 criterion 3: an upstream
        parameter change reapplies the edit, or fails loudly if the edit can no
        longer be interpreted.
        """
        base = getattr(obj, "Base", None)
        if base is None:
            raise DirectEditError(f"{obj.Name} has no Base; the stack is broken")

        base_shape = base.Shape
        if base_shape is None or base_shape.isNull():
            raise DirectEditError(f"{obj.Name}: the base shape is null")

        if obj.Suppressed:
            # 7.7: a suppressed operation is skipped, not deleted. The stack
            # passes the base through unchanged.
            _assign(obj, base_shape.copy())
            return

        kind = obj.EditKind
        compute = _COMPUTE.get(kind)
        if compute is None:
            raise DirectEditError(f"{obj.Name}: unknown EditKind {kind!r}")

        # Relink first: an upstream change may have renumbered the faces, and
        # the edit should survive that rather than failing on an index.
        try:
            _relink(obj, base_shape)
        except DirectEditError:
            # TD-L2-001: never leave the old result standing as if it still
            # applied. The node shows its base unchanged and stays Invalid.
            _assign(obj, base_shape.copy())
            raise
        targets = list(obj.Targets)
        signatures = list(getattr(obj, "TargetSignatures", []) or [])
        if kind == KIND_PULL_REVOLVE:
            _sync_axis_line(obj, base_shape)

        if kind == KIND_FILL_FACE:
            try:
                _assign(obj, compute(base_shape, targets, signatures=signatures))
            except FillUnhealable as exc:
                capture = _CAPTURING.get(obj.Name)
                if capture is None:
                    raise
                capture.refusal = exc  # BUG-346: the handler refuses it; no traceback, the node is removed
                _assign(obj, base_shape.copy())
        else:
            prechecked = (_take_prechecked(base_shape, targets, obj.Distance.Value)
                          if kind == KIND_PULL_PLANAR and not _option_values(obj) else None)
            if kind == KIND_OFFSET_FACE:
                prechecked = _take_prechecked(base_shape, targets, obj.Distance.Value, KIND_OFFSET_FACE)
            if kind == KIND_PULL_UP_TO:
                values = _option_values(obj)
                prechecked = _take_prechecked(base_shape, targets, obj.Distance.Value, KIND_PULL_UP_TO,
                                              (values.get("target_shape"), values.get("target_face", "")))
            _assign(obj, prechecked if prechecked is not None else compute(
                base_shape, targets, obj.Distance.Value, signatures=signatures,
                **_option_values(obj),
            ))

    def onDocumentRestored(self, obj):
        """Re-bind the proxy after a reload.

        FoamCAD reconstructs the object and calls this; without it the node
        would restore without behaviour and silently stop recomputing.
        """
        obj.Proxy = self
        if "BaseFrame" not in obj.PropertiesList:
            # A node saved before BaseFrame existed: its signatures match the
            # body where it was saved, so that is the frame to move from.
            _add_frame_property(obj)
            obj.BaseFrame = _frame_now(obj)
        restore_names(obj)
        if obj.EditKind == KIND_PULL_REVOLVE and "AxisLine" not in obj.PropertiesList:
            # Saved before ISSUE-26: the next recompute captures the axis.
            _add_option(obj, "AxisLine", KIND_PULL_REVOLVE)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        return None


def _add_option(obj, name: str, kind: str) -> None:
    """Add one of *kind*'s `_OPTIONS` properties to *obj*."""
    for option, type_id, _keyword, tooltip in _OPTIONS[kind]:
        if option == name:
            obj.addProperty(type_id, name, "DirectEdit", tooltip)
            if name == "AxisLine":
                obj.setEditorMode(name, 1)  # captured, not typed
            return


def _add_names_property(obj) -> None:
    obj.addProperty(
        "App::PropertyStringList", "TargetNames", "DirectEdit",
        "Element name of each target, so the edit follows a face that changed its size",
    )
    obj.setEditorMode("TargetNames", 2)


def restore_names(obj) -> None:
    """F-11-27: names for the targets of an edit saved without them, as far as they still fit the body it is on."""
    if "TargetNames" in obj.PropertiesList:
        return
    _add_names_property(obj)
    below = base_object(obj) or getattr(obj, "Source", None)
    if "AuthoringFrame" in getattr(below, "PropertiesList", ()):
        # F-2-4: the frame of such a body was once read as its Placement alone; the file holds the edit as it fitted
        obj.BaseFrame = _frame_now(obj)
    shape = getattr(below, "Shape", None)
    if shape is None or shape.isNull():
        return
    from .anchor import AnchorError, resolve_all  # noqa: PLC0415

    try:
        found = resolve_all(shape, list(obj.Targets), list(obj.TargetSignatures))
    except (AnchorError, ValueError):
        return
    if not any(r.moved for r in found):
        _record_names(obj, shape)


def _add_frame_property(obj) -> None:
    obj.addProperty(
        "App::PropertyPlacement", "BaseFrame", "DirectEdit",
        "Placement of the base body when TargetSignatures were recorded, so a "
        "move or place of that body is followed rather than read as a changed face",
    )
    obj.setEditorMode("BaseFrame", 2)


def create(
    doc,
    base,
    kind: str,
    targets: list[str],
    distance_mm: float = 0.0,
    name: str = "",
    options: dict | None = None,
):
    """Push a direct edit onto the stack above `base`.

    Returns the new feature. The base is hidden but retained: 3.9 requires
    lineage, and 7.7 requires the user be able to roll back to it.

    The targets' signatures are captured at authoring time. That is the only
    moment their meaning is unambiguous -- the user just pointed at them -- so
    it is the only honest moment to record what they were.

    `options` carries the kind-specific dimensions (a taper angle, a revolve
    axis, a sweep path) keyed by the compute keyword named in `_OPTIONS`. An
    option a kind does not declare is rejected rather than dropped: silently
    ignoring `taper=15` on a planar pull would produce an untapered solid the
    caller believes is tapered.
    """
    from .anchor import FaceSignature  # noqa: PLC0415

    # ISSUE-22: the edit's shape is in the base's frame, so it sits in the
    # base's group. Inside a PartDesign Body it is a PartDesign feature, the
    # next one after its base, and the Body's Tip when the base was.
    home = base.getParentGeoFeatureGroup()
    in_body = home is not None and home.isDerivedFrom("PartDesign::Body")
    obj = doc.addObject(BODY_FEATURE_TYPE if in_body else FEATURE_TYPE, name or "DirectEdit")
    DirectEdit(obj, kind)
    obj.Base = base
    obj.Targets = targets
    if in_body:
        insert_in_body(home, obj, base)
    elif home is not None:
        home.addObject(obj)

    encoded = []
    for reference in targets:
        index = _face_index(reference)
        if 1 <= index <= len(base.Shape.Faces):
            encoded.append(FaceSignature.of(base.Shape.Faces[index - 1]).encode())
        else:
            encoded.append("")
    obj.TargetSignatures = encoded
    obj.BaseFrame = _frame_now(obj)
    _record_names(obj, base.Shape)

    obj.Distance = distance_mm

    declared = {keyword: name for name, _t, keyword, _d in _OPTIONS.get(kind, ())}
    given = dict(options or {})
    unknown = sorted(set(given) - set(declared))
    if unknown:
        doc.removeObject(obj.Name)
        raise DirectEditError(
            f"{kind} does not take option(s) {unknown}; it takes "
            f"{sorted(declared) or 'none'}"
        )
    for keyword, property_name in declared.items():
        if keyword in given:
            setattr(obj, property_name, given[keyword])

    # No view provider is attached here. Contract 7: foamcad must never import
    # the Gui side, not even lazily -- the Worker build loads foamcad alone
    # (19.5), and a rule with an exception is a rule that erodes. The Gui
    # attaches its own view provider after the Facade returns; see
    # Gui/commands.py:_decorate_direct_edits.
    return obj


def insert_in_body(body, obj, base) -> None:
    """Put *obj* into a PartDesign *body* right after *base* (ISSUE-22).

    The Body links it after *base* (its BaseFeature) and relinks the next
    feature onto it; it becomes the Tip when *base* was the Tip.
    """
    was_tip = body.Tip == base
    body.insertObject(obj, base, True)
    if was_tip:
        body.Tip = obj


def base_object(obj):
    """The document object *obj*'s ``Base`` links to, or None.

    BUG-3554/3548: ``Base`` is not always a link. On Part::Mirroring and Part::Revolution it is a point (a
    ``Base.Vector``), and on a PartDesign dress-up (Fillet, Chamfer, Draft) it is a link-sub, ``(feature,
    [elements])``. Reading ``.Name`` off those raised "'Base.Vector' / 'tuple' object has no attribute
    'Name'" in every Pull, Move and Offset on such a body. A link-sub gives its feature; a point gives None.
    """
    base = getattr(obj, "Base", None)
    if isinstance(base, (tuple, list)):
        base = base[0] if base else None
    return base if base is not None and isinstance(getattr(base, "Name", None), str) else None


def follows_base(obj) -> bool:
    """Does `obj` take its place from the body it was made on at every recompute? (a direct edit, a replaced face, a draft)"""
    names = getattr(obj, "PropertiesList", ())
    return ("EditKind" in names or "Replacement" in names or "NeutralPoint" in names and "FaceCentres" in names) \
        and base_object(obj) is not None


def _original(obj):
    """`(body, chain)`: the body `obj` takes its place from, and the edits in between, `obj` first."""
    body, chain = obj, []
    while body not in chain and follows_base(body):
        chain.append(body)
        body = base_object(body)
    return body, chain


def _replacements(body, chain) -> list:
    """The surfaces that replaced a face on the way from `body`: they stand by themselves and must move with it."""
    found = [_original(link.Replacement)[0] for link in chain if getattr(link, "Replacement", None) is not None]
    return [other for other in dict.fromkeys(found) if other is not body and body not in other.OutListRecursive]


def carried(obj, anchor=()):
    """F-2-1: `(body, anchor, chain)`: the body whose Placement moves `obj`, and the `anchor` (mm) in its coordinates.

    A direct edit takes its place from the body it was made on at every recompute, so a Placement written to it is
    lost: the original body is moved, and every edit on it follows. `chain` holds the edits in between, `obj` first.
    Any other object carries itself, and so does a body with a replaced face, or one that left the part of its original:
    `hand_on_move` moves all it is made of.
    """
    body, chain = _original(obj)
    if _replacements(body, chain) or any(hasattr(link, "InputsShift") for link in chain):
        return obj, anchor, []
    if chain and anchor:
        import FoamApp  # noqa: PLC0415

        point = obj.Placement.multVec(FoamApp.Vector(*anchor))
        anchor = tuple(body.Placement.inverse().multVec(point))
    return body, anchor, chain


def stack_of(obj) -> list:
    """Walk a direct edit back to its base feature (7.7).

    Returns the chain from `obj` down to the original, so the UI can show what
    an edited body is made of and offer a rollback point.
    """
    chain = []
    current = obj
    seen = set()
    while current is not None:
        if current.Name in seen:
            raise DirectEditError(f"cyclic direct edit stack at {current.Name}")
        seen.add(current.Name)
        chain.append(current)
        current = base_object(current)
    return chain


def is_direct_edit(obj) -> bool:
    return isinstance(getattr(obj, "Proxy", None), DirectEdit)


# ---------------------------------------------------------------- reordering
#
# DIRECT.STACK.REORDER (7.7). Artifact 1 records this row's limitation in four
# words -- "Safe only when independent" -- and those four words are the whole
# design problem. Reordering two edits that are *not* independent changes the
# geometry while reporting that it merely moved a list entry, which is exactly
# the silent modification 3.8 forbids. So this does not reorder and hope:
#
#   1. a structural refusal, before the document is touched, when the upper
#      edit's targets cannot be interpreted against the shape below the lower
#      edit -- 3.11, stale references reinterpreted against new state;
#   2. a structural refusal when the two edits name the same face, which is
#      order-dependent by construction;
#   3. and, having swapped, a *measured* verification that the body is the same
#      body. If it is not, the swap is undone and the command refuses, quoting
#      what moved.
#
# Step 3 is the guarantee; steps 1 and 2 exist so the common dependent case is
# refused with a diagnosis rather than with a measurement.


#: What `same_body` compares. Volume alone is not identity -- two different
#: shapes can share a volume -- so the fingerprint adds area, the topology
#: counts and the bounding box. It remains an *observational* test: it can
#: prove two shapes differ, never that they are identical. That limit is real
#: and is reported with the evidence rather than papered over.
FINGERPRINT_FIELDS = ("volume_mm3", "area_mm2", "solids", "faces", "edges", "bbox_mm")


def fingerprint(shape) -> dict:
    """Measure a shape for before/after comparison.

    **Material, not signed volume.** `Shape.Volume` is a signed integral, and a
    solid whose orientation OCCT flipped during a boolean reports a negative
    number of the same magnitude. Differencing the signed values reads that
    flip as a material change of twice the part -- a false alarm that hides
    every real one behind it. The magnitude is what "how much material is
    there" means, so the magnitude is what is compared.
    """
    box = shape.BoundBox
    return {
        "volume_mm3": abs(round(shape.Volume, 9)),
        "area_mm2": abs(round(shape.Area, 9)),
        "solids": len(shape.Solids),
        "faces": len(shape.Faces),
        "edges": len(shape.Edges),
        "bbox_mm": [
            round(box.XMin, 6), round(box.YMin, 6), round(box.ZMin, 6),
            round(box.XMax, 6), round(box.YMax, 6), round(box.ZMax, 6),
        ],
    }


def fingerprint_delta(before: dict, after: dict, tol_rel: float = 1e-9) -> list[str]:
    """Which fingerprint fields moved. Empty means the bodies match."""
    moved = []
    for field in FINGERPRINT_FIELDS:
        a, b = before[field], after[field]
        if field in ("volume_mm3", "area_mm2"):
            scale = max(abs(a), abs(b), 1.0)
            if abs(a - b) / scale > tol_rel:
                moved.append(f"{field} {a:.9g} -> {b:.9g}")
        elif field == "bbox_mm":
            if any(abs(x - y) > 1e-6 for x, y in zip(a, b)):
                moved.append(f"{field} {a} -> {b}")
        elif a != b:
            moved.append(f"{field} {a} -> {b}")
    return moved


def reorder_blocker(upper, lower) -> str | None:
    """Why `upper` may not be swapped below `lower`, or None if it may.

    Structural only, and deliberately: this runs before the document is
    touched, so it can afford to be certain and cheap. What it cannot see is
    caught afterwards by comparing the bodies.
    """
    from .anchor import AnchorError, resolve_all  # noqa: PLC0415

    if not is_direct_edit(upper) or not is_direct_edit(lower):
        return "both entries must be direct edits"
    if getattr(upper, "Base", None) is not lower:
        return f"{upper.Name} is not stacked directly above {lower.Name}"

    root = getattr(lower, "Base", None)
    if root is None:
        return f"{lower.Name} has no base; the stack is broken"
    root_shape = getattr(root, "Shape", None)
    if root_shape is None or root_shape.isNull():
        return f"{root.Name} has no shape to reinterpret the edits against"

    # 1. The upper edit must still mean something one rung lower. If its
    #    targets only exist because the lower edit ran, the swap does not move
    #    an entry -- it destroys the entry's meaning.
    upper_targets = list(upper.Targets)
    if upper_targets:
        try:
            resolve_all(
                root_shape,
                upper_targets,
                list(getattr(upper, "TargetSignatures", []) or []),
            )
        except AnchorError as exc:
            return (
                f"{upper.Name} depends on {lower.Name}: its target(s) "
                f"{upper_targets} cannot be resolved against {root.Name}, the "
                f"shape below {lower.Name} ({exc})"
            )

    # 2. Two edits on the same face are order-dependent by construction: the
    #    second one acts on whatever the first one left.
    shared = set(_signature_set(upper)) & set(_signature_set(lower))
    if shared:
        return (
            f"{upper.Name} and {lower.Name} act on the same face(s); their "
            f"order is part of their meaning"
        )
    return None


def _signature_set(obj) -> list[str]:
    return [s for s in (list(getattr(obj, "TargetSignatures", []) or [])) if s]


def swap(upper, lower) -> None:
    """Exchange two adjacent stack entries, repairing what pointed at them.

    Order matters here for a reason FoamCAD enforces: writing `lower.Base` up
    first would, for the instant before `upper.Base` is rewritten, describe a
    cycle. Rebasing `upper` onto the root first never does -- the graph is
    briefly a fork, which is legal -- so the document is at no point invalid.
    """
    root = lower.Base
    dependents = [
        obj for obj in upper.InList
        if is_direct_edit(obj) and getattr(obj, "Base", None) is upper
    ]

    upper.Base = root
    lower.Base = upper
    for obj in dependents:
        # Whatever stood on the pair still stands on the pair; only which of
        # the two is on top has changed.
        obj.Base = lower
