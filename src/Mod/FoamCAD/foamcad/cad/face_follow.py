# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-5-1: the one finder of a face, edge or vertex whose name or number changed in an edit of its body.

`find(old_name, old_element, shape)` says which elements of `shape` are the old one now. `old_name` is `name_of(old
shape, "Face6")`, kept from the time the element was sound; a mapped name does while its document is open. The name
tells the ancestor (`Face6` of the box, however often it was cut since), the old element where it lay. Neither is
enough alone: the pieces of a face cut in two have one ancestor, and a face that moved lies elsewhere.
"""

from __future__ import annotations

import re

_ELEMENT = re.compile(r"(Face|Edge|Vertex)(\d+)$")
_TAG = re.compile(r":H(-?[0-9a-f]*)")
_HASHED = re.compile(r"#[0-9a-f]+(:[0-9a-f]+)?")
_NEAR = 1e-6


def split_name(text) -> tuple:
    """("Face", 6) of a link's sub-name; a link whose name is gone reads "?Face6"."""
    match = _ELEMENT.search(str(text))
    return (match.group(1), int(match.group(2))) if match else ("", 0)


# ------------------------------------------------------------------ names


def _tokens(name: str) -> list:
    """`name` cut at the semicolons that are not inside brackets."""
    out, depth, start = [], 0, 0
    for i, char in enumerate(name):
        depth += (char == "(") - (char == ")")
        if char == ";" and depth == 0:
            out.append(name[start:i])
            start = i + 1
    return [*out, name[start:]]


def _merged(token: str) -> list:
    """The names in the brackets of ":M2(Face5;:H13,F|...)": the faces that were merged into this one."""
    if not token.endswith(")"):
        return []
    out, depth, start = [], 0, token.index("(") + 1
    for i in range(start, len(token)):
        depth += (token[i] == "(") - (token[i] == ")")
        if depth < 0 or depth == 0 and token[i] == "|":
            out.append(token[start:i])
            start = i + 1
    return out


def ancestors(name: str, pulled: bool = True) -> set:
    """What a name says when all that only modified the element is left out: "Face6;:M;CUT;:Hd:7,F;:H10,F" is Face6 of
    the object with tag d. What was made from something else ("Edge4;:G;FLT;:H12:7,F") stays apart from it. The faces
    merged into it count too. `pulled`: the face at the end of a Pull ("Face6;:G0;XTR;:Hd:8,F") is Face6, moved."""
    head, *rest = _tokens(name)
    tag, kept, more, i = "", [], set(), 0
    while i < len(rest):
        token = rest[i]
        found = _TAG.match(token)
        if found:
            tag = tag or found.group(1)
        else:  # an operation: ":M2", its code "CUT" and the tag of the object it was made on
            steps = [token]
            while i + 1 < len(rest) and not rest[i + 1].startswith(":"):
                i += 1
                steps.append(rest[i])
            made_on = _TAG.match(rest[i + 1]) if i + 1 < len(rest) else None
            if made_on:
                i += 1
                tag = tag or made_on.group(1)
            if token.startswith(":M"):
                for other in _merged(token):
                    more |= ancestors(other, pulled)
            elif not (pulled and token == ":G0" and steps[1:] == ["XTR"] and head.startswith("Face")):
                kept += [*steps, made_on.group(1) if made_on else ""]
        i += 1
    return {";".join([head, tag, *kept])} | more


def name_of(shape, element: str) -> str:
    """The name of an element without the abbreviations of its document, to be kept with a feature; "" when it has none."""
    raw = shape.getElementMappedName(element) or ("" if shape.ElementMapSize else element)  # a box has no map yet
    if not raw or raw == element and not shape.Tag:
        return ""
    name = _in_full(shape, raw)
    return name if ";:H" in name else f"{name};:H{int(shape.Tag):x},{element[0]}"


def _in_full(shape, name: str) -> str:
    """`name` with its leading "#2e:6" written out: a file does not keep the numbers of names no shape uses."""
    for _depth in range(20):
        short = _HASHED.match(name)
        if short is None:
            break
        earlier, seen = name, set()
        while earlier.startswith(short.group(0)) and earlier not in seen:
            seen.add(earlier)
            step = shape.getElementHistory(earlier)
            if not step:
                return name
            earlier = step[1]
        if earlier in seen:
            break
        name = earlier + name[short.end():]
    return name


def _of_its_edges(shape, element: str) -> bool:
    return any(token.startswith(":L") for token in _tokens(shape.getElementMappedName(element) or ""))


def misnamed(shape) -> bool:
    """BUG-5115: names for more faces or edges than there are; then the elements have the names of others."""
    return any((shape.getElementMappedName(name) or name) != name
               for name in (f"{kind}{shape.countElement(kind) + 1}" for kind in ("Face", "Edge")))


# ------------------------------------------------------------------ places


def _size(element) -> float:
    return float({"Face": getattr(element, "Area", 0.0), "Edge": getattr(element, "Length", 0.0)}
                 .get(element.ShapeType, 0.0))


def _middle(element):
    return element.Point if element.ShapeType == "Vertex" else element.CenterOfMass


def _unchanged(old, new) -> bool:
    size = _size(old)
    return abs(size - _size(new)) <= _NEAR * max(size, 1.0) and _middle(old).distanceToPoint(_middle(new)) <= _NEAR


def lies_there(old, new) -> bool:
    """Do the two share more than half of the smaller one?"""
    if old.ShapeType == "Vertex":
        return _unchanged(old, new)
    try:
        if not old.BoundBox.intersect(new.BoundBox):
            return False
        return _unchanged(old, new) or _size_of_common(old, new) > 0.5 * min(_size(old), _size(new))
    except Exception:  # noqa: BLE001 - OCCT gives up on the pair: not the same element
        return False


def _size_of_common(old, new) -> float:
    common = old.common(new)
    return sum(e.Length for e in common.Edges) if old.ShapeType == "Edge" else common.Area


def _beside(old, new) -> bool:
    """Is `new` another piece of the surface or line `old` lies on, or of another kind? Then it is not `old`, moved."""
    if old.ShapeType == "Vertex":
        return False
    kind = "Surface" if old.ShapeType == "Face" else "Curve"
    a, b = getattr(old, kind, None), getattr(new, kind, None)
    if type(a) is not type(b):
        return True
    try:
        if kind == "Curve":
            point = new.valueAt((new.FirstParameter + new.LastParameter) / 2.0)
            return a.value(a.parameter(point)).distanceToPoint(point) <= _NEAR
        u0, u1, v0, v1 = new.ParameterRange
        point = new.valueAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        same = a.value(*a.parameter(point)).distanceToPoint(point) <= _NEAR
        return same and (old.normalAt(0, 0).cross(new.normalAt(0, 0)).Length <= _NEAR
                         if type(a).__name__ == "Plane" else True)
    except Exception:  # noqa: BLE001 - no answer: nothing says that it is another piece
        return False


# ------------------------------------------------------------------ the finder


def alone(shape, element: str) -> bool:
    """Is `element` the only one of its ancestor in `shape`, so that every later descendant is a piece of it?"""
    if misnamed(shape):
        return False
    name = name_of(shape, element)
    return bool(name) and _related(name, split_name(element)[0], shape) == [split_name(element)[1]]


def _related(name: str, kind: str, shape) -> list:
    """The elements with an ancestor of `name`. The end of an extrusion of a face counts only when the face itself is no
    longer there: it was pulled then, not extruded from."""
    names = [name_of(shape, f"{kind}{i}") or "-" for i in range(1, shape.countElement(kind) + 1)]
    for pulled in (False, True):
        wanted = ancestors(name, pulled)
        found = [i for i, other in enumerate(names, 1) if wanted & ancestors(other, pulled)]
        if found:
            break
    return found


def find(old_name: str, old_element, shape, *, alone: bool = False) -> list:
    """The numbers of the faces (edges, vertices: as `old_element`) of `shape` that are the old one now.

    All its pieces when it was cut in several; [] when it is gone or nobody can tell. `alone`: what `alone(old shape,
    "Face6")` said; without it a piece that lies elsewhere is taken only when nothing speaks against it."""
    kind = old_element.ShapeType
    elements = {"Face": shape.Faces, "Edge": shape.Edges, "Vertex": shape.Vertexes}[kind]

    def lying(element, among):
        return [i for i in among if lies_there(element, elements[i - 1])]

    everywhere = range(1, len(elements) + 1)
    if not old_name or misnamed(shape):
        return lying(old_element, everywhere)
    related = _related(_in_full(shape, old_name), kind, shape)
    # a face that Refine made of two is named after its own edges: only its place says what it was
    if not related and shape.ElementMapSize:
        return lying(old_element, [i for i in everywhere if _of_its_edges(shape, f"{kind}{i}")])
    there = lying(old_element, related)
    if not there and not shape.ElementMapSize:
        # no names but numbers, which a rebuild may give to others: where it lay is surer
        there = lying(old_element, everywhere)
    if alone and shape.ElementMapSize:
        return related
    if there:
        return there
    moved = [i for i in related if not _beside(old_element, elements[i - 1])]
    over = [i for i in moved if lies_there(_shifted(old_element, elements[i - 1]), elements[i - 1])]
    if not over and not shape.ElementMapSize:  # a number alone: Face2 of a box is not Face2 of the cylinder put there
        moved = [i for i in moved if _alike(old_element, elements[i - 1])]
    return over or (moved if len(moved) == 1 else [])


def _alike(old, new) -> bool:
    """As large as before (the body was turned), or facing the same way (it was resized)."""
    size = _size(old)
    if abs(size - _size(new)) <= _NEAR * max(size, 1.0):
        return True
    try:
        if old.ShapeType == "Face":
            return old.normalAt(0, 0).cross(new.normalAt(0, 0)).Length <= _NEAR
        ways = [edge.tangentAt((edge.FirstParameter + edge.LastParameter) / 2.0) for edge in (old, new)]
        return ways[0].cross(ways[1]).Length <= _NEAR
    except Exception:  # noqa: BLE001 - no normal: nobody can tell
        return False


def _shifted(old, new):
    """`old` moved square to itself into the plane (onto the line) of `new`: a face 10 mm higher lies over the old one."""
    try:
        if old.ShapeType == "Face" and type(new.Surface).__name__ == "Plane":
            normal = old.normalAt(0, 0)
            way = normal * (new.Surface.Position - old.CenterOfMass).dot(normal)
        elif old.ShapeType == "Edge" and type(new.Curve).__name__ == "Line":
            way = new.Curve.Location - old.CenterOfMass
            way -= new.Curve.Direction * way.dot(new.Curve.Direction)
        else:
            return old
        return old.translated(way)
    except Exception:  # noqa: BLE001 - no normal: nothing to move along
        return old
