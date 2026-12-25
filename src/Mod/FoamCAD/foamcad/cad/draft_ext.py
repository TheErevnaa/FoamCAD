# SPDX-License-Identifier: LGPL-2.1-or-later
"""Face selection and neutral-plane helpers for CAD.DRAFT (FT-10).

Pure geometry on a ``Part.Shape`` and 1-based face indices, no document access (except
``PartDraftFeature``, the parametric Part-level draft feature, at the end):

* ``propagate`` grows a face selection to its tangent-continuous neighbours
  ("tangent"), or to every draftable face square to the pull ("all");
* ``split_by_parting`` sorts faces into those above and below a parting plane
  (mould halves release in opposite directions), refusing a face the plane crosses;
* ``pull_vector`` reads a pull direction (X/Y/Z, -X.., or a vector);
* ``neutral_point`` is where a non-planar neutral face's replacement plane sits.
"""

from __future__ import annotations

from ..direct.stack import FollowsOriginal
from .containers import placed

PROPAGATIONS = ("none", "tangent", "all")
DRAFT_MODES = ("neutral", "parting_line", "step")
_AXES = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}


class DraftExtError(Exception):
    """A draft option that cannot be honoured; the message says what to change."""


def pull_vector(value):
    """A unit FoamApp.Vector from "X"/"-Y"/... or three numbers."""
    import FoamApp  # noqa: PLC0415

    if isinstance(value, str):
        key = value.strip().upper()
        sign = -1.0 if key.startswith("-") else 1.0
        key = key.lstrip("+-")
        if key not in _AXES:
            raise DraftExtError(f"pull_direction {value!r} is not X, Y, Z (optionally signed) or a vector")
        v = FoamApp.Vector(*_AXES[key]) * sign
    else:
        v = FoamApp.Vector(*(float(getattr(c, "Value", c)) for c in value))
    if v.Length < 1e-9:
        raise DraftExtError("pull_direction is a zero vector")
    return v * (1.0 / v.Length)


def _surface(face):
    return type(face.Surface).__name__


def _normal(face, point=None):
    p = point if point is not None else face.CenterOfMass
    u, v = face.Surface.parameter(p)
    return face.normalAt(u, v)


def _tangent_across(shape, a, b):
    """Whether faces ``a`` and ``b`` meet tangentially (G1) along a shared edge."""
    for edge in a.Edges:
        if not any(edge.isSame(other) for other in b.Edges):
            continue
        mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
        na, nb = _normal(a, mid), _normal(b, mid)
        if na.getAngle(nb) < 1e-3:
            return True
    return False


def draftable_square_to(face, pull, tol=1e-6):
    """Plane / cylinder / cone whose surface runs along ``pull`` (the faces a draft can taper)."""
    kind = _surface(face)
    if kind == "Plane":
        return abs(_normal(face).dot(pull)) < tol
    if kind in ("Cylinder", "Cone"):
        return abs(face.Surface.Axis.cross(pull).Length) < tol
    return False


def propagate(shape, faces, mode, pull, exclude=()):
    """``faces`` (1-based) grown per ``mode``; the ``exclude`` faces (the neutral one) are never added."""
    mode = str(mode or "none").lower()
    if mode not in PROPAGATIONS:
        raise DraftExtError(f"unknown face propagation {mode!r}; supported: {', '.join(PROPAGATIONS)}")
    chosen = list(dict.fromkeys(int(f) for f in faces))
    if mode == "none":
        return chosen
    count = len(shape.Faces)
    if mode == "all":
        return list(dict.fromkeys(chosen + [i for i in range(1, count + 1) if i not in exclude
                                            and draftable_square_to(shape.Faces[i - 1], pull)]))
    seen, queue = set(chosen), list(chosen)
    while queue:
        here = shape.Faces[queue.pop() - 1]
        for other in range(1, count + 1):
            if other in seen or other in exclude:
                continue
            if _tangent_across(shape, here, shape.Faces[other - 1]):
                seen.add(other)
                queue.append(other)
                chosen.append(other)
    return chosen


def split_by_parting(shape, faces, pull, height):
    """(above, below) face lists about the parting plane at ``height`` along ``pull``; refuses a straddler."""
    above, below = [], []
    for index in faces:
        face = shape.Faces[index - 1]
        heights = [v.Point.dot(pull) for v in face.Vertexes]
        low, high = min(heights), max(heights)
        if low < height - 1e-6 and high > height + 1e-6:
            raise DraftExtError(
                f"Face{index} crosses the parting plane (it spans {low:.4g} to {high:.4g} mm along the pull, "
                f"the plane is at {height:.4g}); split it there first (Split Face) so each half is drafted on its own side")
        (above if (low + high) / 2.0 >= height else below).append(index)
    return above, below


def neutral_point(face):
    """The point a non-planar neutral face's stand-in plane passes through."""
    return face.CenterOfMass


def part_draft(shape, faces, point, normal, angle_deg, reverse=False):
    """``shape`` with ``faces`` (Part.Face of it) tapered ``angle_deg`` about the plane (point, normal).

    Straight onto ``TopoShape.makeDraft`` (BRepOffsetAPI_DraftAngle); ``reverse`` flips the taper as
    ``PartDesign::Draft.Reversed`` does. Raises DraftExtError when OCCT cannot build it.
    """
    import Part  # noqa: PLC0415

    signed = -float(angle_deg) if reverse else float(angle_deg)
    try:
        result = shape.makeDraft(list(faces), normal, signed, point, normal)
    except (Part.OCCError, RuntimeError, ValueError, TypeError) as exc:
        raise DraftExtError(f"the draft could not be built ({exc})") from exc
    if result.isNull() or not result.Solids or not result.isValid():
        raise DraftExtError("the taper closes the section before the end of the part, or the neutral plane "
                            "does not meet every drafted face; try a smaller angle or fewer faces")
    return result


def _face_normal(face):
    """Outward normal of ``face`` at its centroid (a plane's is the same everywhere)."""
    u, v = face.Surface.parameter(face.CenterOfMass)
    return face.normalAt(u, v)


class PartDraftFeature(FollowsOriginal):
    """FeaturePython proxy: ``Base`` with the faces at ``FaceCentres`` tapered ``Angle`` about a neutral plane.

    A draft of a plain Part solid needs no PartDesign Body: the faces are held by their centroid and area
    in Base's frame (so they survive a re-pick of the Base), the neutral plane as a point and normal in
    the same frame, and Angle / Reversed stay editable.
    """

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, base, faces, point, normal, angle_deg, reverse):
        """``faces`` are Part.Face of ``base.Shape``; ``point`` / ``normal`` are world coordinates."""
        local = base.Shape.Placement.inverse()
        obj.addProperty("App::PropertyLink", "Base", "Draft")
        obj.addProperty("App::PropertyVectorList", "FaceCentres", "Draft", "Centroids of the drafted faces, in Base's frame")
        obj.addProperty("App::PropertyFloatList", "FaceAreas", "Draft", "Areas of the drafted faces")
        obj.addProperty("App::PropertyVectorList", "FaceNormals", "Draft",
                        "Outward normals at the drafted faces' centroids, in Base's frame")
        obj.addProperty("App::PropertyVector", "NeutralPoint", "Draft", "A point of the neutral plane, in Base's frame")
        obj.addProperty("App::PropertyVector", "NeutralNormal", "Draft", "Normal of the neutral plane = pull direction, in Base's frame")
        obj.addProperty("App::PropertyAngle", "Angle", "Draft", "Draft angle")
        obj.addProperty("App::PropertyBool", "Reversed", "Draft", "Taper the other way")
        obj.Base = base
        obj.FaceCentres = [local.multVec(f.CenterOfMass) for f in faces]
        obj.FaceAreas = [float(f.Area) for f in faces]
        obj.FaceNormals = [local.Rotation.multVec(_face_normal(f)) for f in faces]
        obj.NeutralPoint = local.multVec(point)
        obj.NeutralNormal = local.Rotation.multVec(normal)
        obj.Angle = angle_deg
        obj.Reversed = bool(reverse)
        PartDraftFeature(obj)
        PartDraftFeature.keep(obj, base, faces)

    @staticmethod
    def keep(obj, base, faces):
        """Store the drafted faces as they are now, with their element names, for the next edit (PLAN-038 F-3-4)."""
        import Part  # noqa: PLC0415

        from .face_follow import alone, name_of  # noqa: PLC0415

        if "FaceNames" not in obj.PropertiesList:  # Hidden + Output (+ NoRecompute): records, not inputs
            obj.addProperty("App::PropertyStringList", "FaceNames", "Draft", "Element names of the drafted faces", 4 | 8)
            obj.addProperty("App::PropertyBoolList", "FacesAlone", "Draft", "No other face shares the name", 4 | 8)
            obj.addProperty("Part::PropertyPartShape", "DraftedFaces", "Draft", "The drafted faces, in Base's frame",
                            4 | 8 | 16)
        shape = base.Shape
        local = shape.Placement.inverse()
        subs = ["Face%d" % next(i for i, f in enumerate(shape.Faces, 1) if f.isSame(face)) for face in faces]
        obj.FaceNames = [name_of(shape, sub) for sub in subs]
        obj.FacesAlone = [alone(shape, sub) for sub in subs]
        obj.DraftedFaces = Part.Compound([face.transformed(local.toMatrix(), True) for face in faces])
        obj.FaceCentres = [local.multVec(f.CenterOfMass) for f in faces]
        obj.FaceAreas = [float(f.Area) for f in faces]
        obj.FaceNormals = [local.Rotation.multVec(_face_normal(f)) for f in faces]

    def execute(self, obj):
        from .face_follow import find  # noqa: PLC0415

        base = getattr(obj, "Base", None)
        if base is None or not obj.FaceCentres:
            return
        shape = base.Shape
        frame = shape.Placement
        picked = []
        normals = list(getattr(obj, "FaceNormals", None) or [])
        names, single = list(getattr(obj, "FaceNames", None) or []), list(getattr(obj, "FacesAlone", None) or [])
        old = obj.DraftedFaces.Faces if names else []
        for index, (centre, area) in enumerate(zip(obj.FaceCentres, obj.FaceAreas)):
            if len(names) == len(old) == len(obj.FaceCentres) and names[index]:
                found = find(names[index], old[index].transformed(frame.toMatrix(), True), shape, alone=single[index])
                if found:
                    picked.extend(f for f in (shape.Faces[n - 1] for n in found) if not any(f.isSame(p) for p in picked))
                    continue
            here = frame.multVec(centre)
            face = min(shape.Faces, key=lambda f: (f.CenterOfMass - here).Length)
            if (face.CenterOfMass - here).Length > 1e-4 or abs(face.Area - area) > max(1e-4, 1e-5 * area):
                # The Base was edited and the face moved or resized: follow it by its normal, provided
                # exactly one face of the Base still faces that way.
                face = None
                if len(normals) == len(obj.FaceCentres) and not names:
                    want = frame.Rotation.multVec(normals[index])
                    same = [f for f in shape.Faces if _face_normal(f).getAngle(want) < 1e-3]
                    if len(same) == 1 and same[0] not in picked:
                        face = same[0]
                if face is None:
                    raise DraftExtError(f"a drafted face of {base.Name} at {centre} is gone; re-pick the faces")
            picked.append(face)
        result = part_draft(shape, picked, frame.multVec(obj.NeutralPoint),
                            frame.Rotation.multVec(obj.NeutralNormal), float(obj.Angle.Value), obj.Reversed)
        # A recompute puts the object's own Placement on the shape it is handed, so carry Base's frame over first.
        obj.Placement = placed(obj, result.Placement)
        obj.Shape = result
        self.keep(obj, base, picked)

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass
