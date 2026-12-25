"""Hidden faces (CAD.VISIBILITY.FACES): the stored state and the index arithmetic.

Gate G-FH (Plan/artifacts/viewport-context-audit-20261021/waveV/V6/gate-GFH.md)
showed that hiding a face is exact when the face's triangles (and the edges that
bound only hidden faces) are taken out of the view provider's scene graph: the
render, the ray pick and a real click then all skip it. The scene-graph half
lives in ``Gui/face_hide.py``. This module holds what is saved with the model:

- ``FoamCADHiddenFaces``: the 1-based face numbers that are hidden. It sits
  beside the per-face colours (``FoamCADFaceColors``) and never touches them,
  so showing restores colours and transparency exactly.
- ``FoamCADHiddenFacesTopology``: a signature of the body's topology when the
  faces were hidden. Face numbers only mean something for that topology:
  ``face_values`` moves them along with an edit, and a body whose topology is
  another one all the same has its hidden faces cleared.

No import from ``Gui/`` and no coin: everything here runs headless.
"""

from __future__ import annotations

HIDDEN_FACES_PROPERTY = "FoamCADHiddenFaces"
TOPOLOGY_PROPERTY = "FoamCADHiddenFacesTopology"


def topology_signature(shape) -> str:
    """Counts of faces, edges and vertices plus each face's surface type, in face order."""
    faces = list(shape.Faces)
    kinds = []
    for face in faces:
        try:
            kinds.append(type(face.Surface).__name__)
        except Exception:  # a face with no surface is a topology of its own
            kinds.append("?")
    return f"F{len(faces)}E{len(shape.Edges)}V{len(shape.Vertexes)}:" + ",".join(kinds)


def own(obj, name) -> bool:
    """BUG-4617: whether *obj* holds the property *name* itself. An App::Link answers a read (and takes a write) of
    a property it lacks with its source's, so a link would report, and change, the source's hidden faces."""
    names = getattr(obj, "PropertiesList", None)
    return names is None or name in names


def hidden_faces(obj) -> list:
    """The hidden face numbers stored on *obj* itself (sorted, 1-based); empty if none."""
    if not own(obj, HIDDEN_FACES_PROPERTY):
        return []
    return sorted(int(n) for n in (getattr(obj, HIDDEN_FACES_PROPERTY, None) or ()))


def check_items(items, face_count_of) -> list:
    """``[(name, [faces] or None), ...]`` from the op's ``targets`` list, validated.

    *face_count_of* maps an object name to its face count (ValueError if it has
    no shape). A missing face list means every face of that object (Show only).
    """
    if isinstance(items, (str, bytes)) or not isinstance(items, (list, tuple)) or not items:
        raise ValueError("targets must be a non-empty list of {object, faces}")
    out = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("object"), str) or not item["object"]:
            raise ValueError(f"{item!r} is not {{object, faces}}")
        unknown = set(item) - {"object", "faces"}
        if unknown:
            raise ValueError(f"{item['object']}: unknown key {sorted(unknown)[0]!r} (use object and faces)")
        count = face_count_of(item["object"])
        faces = item.get("faces")
        if faces is not None:
            if isinstance(faces, (str, bytes)) or not isinstance(faces, (list, tuple)) or not faces:
                raise ValueError(f"{item['object']}: faces must be a non-empty list of face numbers (1 is Face1)")
            for face in faces:
                if isinstance(face, bool) or not isinstance(face, int):
                    raise ValueError(f"{item['object']}: face {face!r} is not a face number")
                if not 1 <= face <= count:
                    raise ValueError(f"{item['object']}: face {face} is out of range: the body has {count} faces")
            faces = sorted(set(faces))
        out.append((item["object"], faces))
    return out


def merge(existing, faces, visible, face_count) -> list:
    """The hidden set after hiding (``visible`` False) or showing *faces* (None means all)."""
    current = set(int(n) for n in (existing or ()) if 1 <= int(n) <= face_count)
    chosen = set(range(1, face_count + 1)) if faces is None else set(faces)
    return sorted(current - chosen if visible else current | chosen)


def reconcile(obj, shape=None):
    """Clear *obj*'s hidden faces if its topology is no longer the one they were hidden on.

    Returns the cleared face numbers (empty when nothing changed). ``face_values`` has
    moved them and the signature along when it saw the edit; what is left here are faces
    nobody can follow.
    """
    stored = hidden_faces(obj)
    if not stored:
        return []
    shape = shape if shape is not None else getattr(obj, "Shape", None)
    if shape is None:
        return []
    if getattr(obj, TOPOLOGY_PROPERTY, "") == topology_signature(shape):
        return []
    setattr(obj, HIDDEN_FACES_PROPERTY, [])
    setattr(obj, TOPOLOGY_PROPERTY, "")
    return stored


def _face_edge_count(shape) -> int:
    """How many distinct edges the faces of *shape* hold; an edge on no face is not counted."""
    import Part  # noqa: PLC0415

    return Part.Compound(shape.Faces).countElement("Edge")


def hidden_only_edges(shape, faces) -> list:
    """1-based edges whose every adjacent face is in *faces*: they bound nothing visible."""
    hidden = set(faces)
    if not hidden:
        return []
    total = shape.countElement("Edge")
    if _face_edge_count(shape) == total:
        # BUG-2582: every edge lies on a face, so the hidden-only edges are those no shown face holds; only the shown
        # faces' edges are looked up. The whole-shape adjacency below took 0.3-0.4 s on the 2172-face pavilion on the
        # GUI thread at each focus start; a focus on a few faces now takes about 35 ms.
        shown = set()
        for number in range(1, shape.countElement("Face") + 1):
            if number not in hidden:
                for edge in shape.getElement("Face%d" % number).Edges:
                    shown.add(shape.findSubShape(edge)[1])
        return [n for n in range(1, total + 1) if n not in shown]
    edge_number = {edge.hashCode(): i + 1 for i, edge in enumerate(shape.Edges)}
    adjacent: dict = {}
    for j, face in enumerate(shape.Faces):
        for edge in face.Edges:
            number = edge_number.get(edge.hashCode())
            if number is not None:
                adjacent.setdefault(number, set()).add(j + 1)
    return sorted(n for n, owners in adjacent.items() if owners <= hidden)


def drop_faces(coord_index, part_index, hidden):
    """The face set's ``coordIndex`` / ``partIndex`` without the triangles of the *hidden* faces.

    ``coordIndex`` holds four ints per triangle, ``partIndex`` the triangle count
    per face; a hidden face keeps a part of zero triangles so the numbering holds.
    """
    out_index, out_part, offset = [], [], 0
    for face, triangles in enumerate(part_index):
        chunk = coord_index[offset:offset + 4 * triangles]
        offset += 4 * triangles
        if face + 1 in hidden:
            out_part.append(0)
        else:
            out_part.append(triangles)
            out_index.extend(chunk)
    return out_index, out_part


def drop_edges(coord_index, hidden_edges):
    """The edge set's ``coordIndex`` with each *hidden_edges* segment cut to a zero-length line (its first point twice).

    The coordinate index is one ``-1``-terminated segment per edge, in edge order,
    so the other edges keep their numbers.

    BUG-4294: a hidden segment keeps two indices. Coin's ``SoIndexedLineSet::generatePrimitives`` (every ray pick:
    a click, a probe, a zoom at the cursor) reads the second index of each polyline without checking for ``-1``, so a
    one-point segment made it read ``coords[-1]``: on a body whose coordinate array starts a page (the 2172-face
    pavilion) that is an access violation, elsewhere a garbage vertex that ran into the next edge and shifted every
    later EdgeN. A zero-length line draws nothing (SoBrepEdgeSet's own renderer, and GL rasterises no fragment).
    """
    out, segment, number = [], [], 1
    for value in coord_index:
        if value == -1:
            out.extend(segment[:1] * 2 if number in hidden_edges else segment)
            out.append(-1)
            segment, number = [], number + 1
        else:
            segment.append(value)
    return out
