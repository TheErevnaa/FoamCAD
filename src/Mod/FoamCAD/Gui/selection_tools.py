# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-2): selection helpers -- multi-kind filter, edge loop / ring, select similar.

Nothing here edits the model. Every function either answers a question about
the selection ("does the filter let a face through?", "which faces are within
5 % of this area?") or, under the runtime divider, performs a plain
`Gui.Selection` change, the same kind of change as P8's triple click.

The pure half has no FoamCAD and no Qt (`Test/test_selection_tools.py`); the
shape adapters import `Part` lazily and are exercised by
`Test/selection_tools_check.py`.
"""

from __future__ import annotations

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: The vocabulary of the status-bar filter chip (and `toolmode.filter_for`).
CHOICES = ("Smart", "Body", "Component", "Face", "Edge", "Vertex")  # i18n-ok: filter codes
_KINDS = CHOICES[1:]


# ------------------------------------------------------------ filter set

def parse_filter(value) -> tuple:
    """``"Face+Edge"`` -> ``("Face", "Edge")``; a single mode is a one-tuple."""
    parts = [part.strip() for part in str(value or "Smart").split("+") if part.strip()]
    for part in parts:
        if part not in CHOICES:
            raise ValueError(tr("unknown selection filter {part!r}; expected {CHOICES}").format(
                                 part=part, CHOICES=CHOICES))  # i18n-ok: codes in a programming-error message
    return format_tuple(parts)


def format_tuple(modes) -> tuple:
    """Canonical order, no duplicates; ``Smart`` swallows the rest."""
    modes = set(modes)
    if not modes or "Smart" in modes:
        return ("Smart",)  # i18n-ok: filter code
    return tuple(kind for kind in _KINDS if kind in modes)


def format_filter(modes) -> str:
    return "+".join(format_tuple(modes))


def toggle_filter(current, mode) -> str:
    """The label after the user ticks or unticks *mode* in the chip's menu."""
    if mode not in CHOICES:
        raise ValueError(tr("unknown selection filter {mode!r}; expected {CHOICES}").format(
            mode=mode, CHOICES=CHOICES))  # i18n-ok: codes in a programming-error message
    if mode == "Smart":
        return "Smart"  # i18n-ok: filter code
    modes = set(parse_filter(current)) - {"Smart"}
    modes ^= {mode}
    return format_filter(modes)


def filter_accepts(modes, subelement, object_kind) -> bool:
    """Whether a pick of *subelement* on an object of *object_kind* passes *modes*.

    *object_kind* is what `toolmode.kind_of_pick` says for a whole-object pick
    (Body / Component / Folder); it is ignored when a sub-element is named.
    """
    modes = tuple(modes)
    if "Smart" in modes:
        return True
    subelement = str(subelement or "")
    if subelement:
        return any(subelement.startswith(mode) for mode in modes if mode in ("Face", "Edge", "Vertex"))
    return object_kind in modes and object_kind in ("Body", "Component")


# --------------------------------------------------------------- similar

def similar_keys(values, seed, tolerance_percent) -> list:
    """Keys of *values* (key -> number) within *tolerance_percent* of *seed*, in key order."""
    if tolerance_percent < 0:
        raise ValueError(tr("tolerance must be zero or positive"))
    allowed = abs(float(seed)) * float(tolerance_percent) / 100.0
    if float(seed) == 0.0:
        allowed = 0.0
    eps = 1e-9 * max(1.0, abs(float(seed)))
    return [key for key, value in values.items() if abs(float(value) - float(seed)) <= allowed + eps]


def same_colour(a, b) -> bool:
    """Colours equal to one 8-bit step per channel; alpha is not compared."""
    return all(abs(float(x) - float(y)) <= 0.5 / 255 + 1e-9 for x, y in zip(tuple(a)[:3], tuple(b)[:3]))


def same_colour_keys(colours, seed) -> list:
    return [key for key, colour in colours.items() if same_colour(colour, seed)]


# ------------------------------------------------------ loop / ring (pure)

def edge_loop(face_wires, edge, face=None) -> list:
    """The edges of the wire holding *edge*: SolidWorks' Select Loop.

    *face_wires* maps a face to its wires (each a list of edge ids). With no
    *face* given, the first face that holds the edge decides; an edge on no face
    is its own loop.
    """
    faces = [face] if face is not None else [f for f, wires in face_wires.items()
                                             if any(edge in wire for wire in wires)]
    for candidate in faces:
        for wire in face_wires.get(candidate, ()):
            if edge in wire:
                return list(wire)
    return [edge]


def edge_ring(edge, faces_of, edges_of, verts_of) -> list:
    """The edges parallel to *edge* reached across quad faces.

    From each face holding the current edge, a four-edge face contributes the
    edge that shares no vertex with it; a face of any other size ends the walk
    that way. *edge* comes first, then the others in discovery order.
    """
    ring, queue = [edge], [edge]
    while queue:
        current = queue.pop(0)
        mine = verts_of(current)
        for face in faces_of(current):
            edges = list(edges_of(face))
            if len(edges) != 4:
                continue
            for other in edges:
                if other != current and not (verts_of(other) & mine) and other not in ring:
                    ring.append(other)
                    queue.append(other)
    return ring


# ----------------------------------------------------------- shape adapters

class _LocalTopology:
    """BUG-2559: the loop/ring adapters for *shape*, in 0-based indices, built only for the faces and edges a walk
    reaches. The old full-shape table (a linear isSame scan per wire edge) blocked the GUI thread for minutes on
    a 6508-edge body; ``findSubShape`` (an indexed map, orientation-blind like isSame) and ``ancestorsOfType``
    keep each step local."""

    def __init__(self, shape):
        self.shape = shape
        # the face type from the shape itself: GUI code does not import Part (Test/test_layering)
        self.face_type = type(shape.getElement("Face1")) if len(shape.Faces) else None
        self._faces, self._wires, self._verts = {}, {}, {}

    def _id(self, sub):
        return self.shape.findSubShape(sub)[1] - 1

    def faces_of(self, edge):
        if self.face_type is None:
            return []
        if edge not in self._faces:
            sub = self.shape.getElement("Edge%d" % (edge + 1))
            self._faces[edge] = sorted({self._id(f) for f in self.shape.ancestorsOfType(sub, self.face_type)})
        return self._faces[edge]

    def wires(self, face):
        """The face's wires as edge ids, outer wire first."""
        if face not in self._wires:
            sub = self.shape.getElement("Face%d" % (face + 1))
            outer = [self._id(e) for e in sub.OuterWire.Edges]
            wires = [[self._id(e) for e in wire.Edges] for wire in sub.Wires]
            wires.sort(key=lambda ids: ids != outer)
            self._wires[face] = wires
        return self._wires[face]

    def edges_of(self, face):
        wires = self.wires(face)
        return wires[0] if len(wires) == 1 else []

    def verts_of(self, edge):
        if edge not in self._verts:
            sub = self.shape.getElement("Edge%d" % (edge + 1))
            self._verts[edge] = frozenset(self._id(v) for v in sub.Vertexes)
        return self._verts[edge]


def loop_of(shape, edge_index, face_index=None):
    """1-based ``EdgeN`` names of the loop through edge *edge_index* (0-based)."""
    topo = _LocalTopology(shape)
    faces = [face_index] if face_index is not None else topo.faces_of(edge_index)
    return [e + 1 for e in edge_loop({f: topo.wires(f) for f in faces}, edge_index, face_index)]


def ring_of(shape, edge_index):
    topo = _LocalTopology(shape)
    return [e + 1 for e in edge_ring(edge_index, topo.faces_of, topo.edges_of, topo.verts_of)]


def face_colours(obj):
    """Per-face RGB of *obj* as the viewport shows it (list, one entry per face)."""
    shape = getattr(obj, "Shape", None)
    count = len(shape.Faces) if shape is not None else 0
    stored = _stored_face_colours(obj)
    vobj = getattr(obj, "ViewObject", None)
    base = (0.8, 0.8, 0.8)
    colours = None
    if vobj is not None:
        appearance = getattr(vobj, "ShapeAppearance", None)
        if appearance:
            try:
                colours = [tuple(m.DiffuseColor)[:3] for m in appearance]
            except Exception:  # noqa: BLE001 - an older property shape
                colours = None
        if colours is None:
            diffuse = getattr(vobj, "DiffuseColor", None)
            if diffuse:
                colours = [tuple(c)[:3] for c in diffuse]
        base = tuple(getattr(vobj, "ShapeColor", base))[:3]
    if not colours:
        colours = [base]
    if len(colours) == 1:
        colours = colours * count
    colours = (colours + [base] * count)[:count]
    for number, colour in stored.items():
        if 1 <= number <= count:
            colours[number - 1] = colour
    return colours


def _stored_face_colours(obj) -> dict:
    """``{face number: rgb}`` from CAD.APPEARANCE.SET's per-face store."""
    items = getattr(obj, "FoamCADFaceColors", None) or ()
    out = {}
    for item in items:
        number, _, code = str(item).partition(":")
        try:
            out[int(number)] = tuple(int(code[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
        except ValueError:
            continue
    return out


CRITERIA_FACE = ("Area", "Colour")
CRITERIA_EDGE = ("Length",)


def measures(obj, criterion):
    """``{1-based number: value}`` of *obj*'s faces (Area, Colour) or edges (Length)."""
    shape = obj.Shape
    if criterion == "Colour":
        return {n + 1: c for n, c in enumerate(face_colours(obj))}
    if criterion == "Area":
        return {n + 1: f.Area for n, f in enumerate(shape.Faces)}
    if criterion == "Length":
        return {n + 1: e.Length for n, e in enumerate(shape.Edges)}
    raise ValueError(tr("unknown criterion {criterion!r}; expected one of Area, Colour, Length").format(
                         criterion=criterion))  # i18n-ok: codes in a programming-error message


def matching(measure, seeds, criterion, tolerance_percent=5.0):
    """Numbers in *measure* that match any seed value, ascending."""
    found = set()
    for seed in seeds:
        if criterion == "Colour":
            found.update(same_colour_keys(measure, seed))
        else:
            found.update(similar_keys(measure, seed, tolerance_percent))
    return sorted(found)


def similar_faces(obj, seed_faces, criterion="Area", tolerance_percent=5.0):
    """Face numbers (1-based) of *obj* matching any of *seed_faces* by *criterion*."""
    measure = measures(obj, criterion)
    return matching(measure, [measure[n] for n in seed_faces], criterion, tolerance_percent)


def similar_edges(obj, seed_edges, tolerance_percent=5.0):
    measure = measures(obj, "Length")
    return matching(measure, [measure[n] for n in seed_edges], "Length", tolerance_percent)


#: BUG-2892 / BUG-2806: datum planes, lines, points, coordinate systems and origins (and their features).
DATUM_TYPE_PREFIXES = ("Part::Datum", "Part::LocalCoordinateSystem", "PartDesign::Plane", "PartDesign::Line",
                       "PartDesign::Point", "PartDesign::CoordinateSystem", "App::Origin", "App::Plane",
                       "App::Line", "App::Point", "App::LocalCoordinateSystem", "App::CoordinateSystem",
                       "App::DatumElement")


def is_datum_type(type_id) -> bool:
    """True for a datum plane/line/point, a coordinate system or an origin (feature)."""
    return str(type_id or "").startswith(DATUM_TYPE_PREFIXES)


def hover_text(label, subname) -> str:
    """BUG-2890: the status-bar words for what is under the pointer: "Face 3 of Box", or the object's label.

    Link paths and mapped element names (``Lnk.``, ``;g1;SKT.``) are left out.
    """
    label = str(label or "")
    element = str(subname or "").rsplit(".", 1)[-1]
    for kind in ("Face", "Edge", "Vertex"):
        number = element[len(kind):]
        if element.startswith(kind) and number.isdigit() and label:
            return tr("{kind} {number} of {label}").format(kind=tr(kind), number=number, label=label)
    return label


def object_path(subname) -> str:
    """BUG-2892: the object part of a selection sub path ("Origin.X_Axis." of "Origin.X_Axis.Edge1"); "" if none."""
    text = str(subname or "")
    return text[:text.rfind(".") + 1] if "." in text else ""


def _sub_object(obj, path):  # pragma: no cover - GUI
    """The object a sub path names under *obj* (``Origin.X_Axis.`` under a Body), or None."""
    try:
        found = obj.getSubObject(path, retType=1)
    except Exception:  # noqa: BLE001 - a stale path: nothing to resolve
        return None
    found = found[0] if isinstance(found, tuple) and found else found
    return found if hasattr(found, "TypeId") else None


def drop_unmodelled_from_selection():  # pragma: no cover - GUI
    """BUG-5039: take the scene (grid, lights) and the hidden record of the region names out of the selection."""
    import FoamGui
    from foamcad.revision.persistence import UNDO_RECORD_OBJECT
    from foamcad.scene.model import is_scene_object
    for entry in FoamGui.Selection.getSelectionEx("", 0):
        if entry.Object.Name == UNDO_RECORD_OBJECT or is_scene_object(entry.Object):
            FoamGui.Selection.removeSelection(entry.Object)


def drop_datums_from_selection():  # pragma: no cover - GUI
    """BUG-2892: take every datum and origin out of the current selection; returns how many were removed.

    Native select-all maps a Body's children to sub paths of the Body ("Origin.X_Axis."), so each sub path is
    resolved, not only the top-level object."""
    import FoamGui
    removed = 0
    for entry in FoamGui.Selection.getSelectionEx("", 0):
        obj = entry.Object
        if is_datum_type(getattr(obj, "TypeId", "")):
            FoamGui.Selection.removeSelection(obj)
            removed += 1
            continue
        for sub in tuple(getattr(entry, "SubElementNames", ()) or ()):
            path = object_path(sub)
            target = _sub_object(obj, path) if path else None
            if target is not None and is_datum_type(getattr(target, "TypeId", "")):
                FoamGui.Selection.removeSelection(obj.Document.Name, obj.Name, sub)
                removed += 1
    return removed


__all__ = [
    "DATUM_TYPE_PREFIXES", "drop_datums_from_selection", "drop_unmodelled_from_selection", "hover_text", "is_datum_type", "object_path",
    "CHOICES", "CRITERIA_EDGE", "CRITERIA_FACE", "matching", "measures", "edge_loop", "edge_ring", "face_colours", "filter_accepts", "format_filter",
    "loop_of", "parse_filter", "ring_of", "same_colour", "same_colour_keys", "similar_edges",
    "similar_faces", "similar_keys", "toggle_filter",
]
