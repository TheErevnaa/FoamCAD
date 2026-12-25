# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-14-2: the picks of an open tool after its model changed (Undo, Redo, an agent's edit, a background result).

A pick is a name, "Box.Face6", and the edit may have given that name to another face. `Held` keeps the shapes the picks
were made on; `Held.now` says what a pick is called on the shapes as they are now, or None when that is not certain.
"""

import FoamApp

from foamcad.cad import face_follow


def key_of(document, ref) -> tuple:
    """"Asm.Part.Face3" of a field or a list, as the selection names it: (document, object, "Part.Face3")."""
    name, _, sub = str(ref).partition(".")
    return (document.Name, name, sub)


def ref_of(key) -> str:
    return key[1] + ("." + key[2] if key[2] else "")


def as_stamp(keys) -> tuple:
    """`keys` as a selection stamp: ((document, object, ("Face3", "Face5")), ...)."""
    subs = {}
    for document, name, sub in keys:
        subs.setdefault((document, name), []).append(sub)
    return tuple((*of, tuple(sub for sub in found if sub)) for of, found in subs.items())


def refs_in(row) -> list:
    """The entries of a pick-list row that name something of the model: its pick, and a support face beside it."""
    return [name for name, value in row.items() if name == "ref"
            or isinstance(value, str) and "." in value and not value[:1].isdigit()]


def _object(key):
    document = FoamApp.listDocuments().get(key[0])
    find = getattr(document, "getObject", None)   # None: closed (or a test's stand-in without objects)
    return find(key[1]) if find is not None else None


def _shape(obj, path):
    return getattr(obj, "Shape", None) if not path else obj.getSubObject(path + ".")


def _visible(obj) -> bool:
    return bool(getattr(getattr(obj, "ViewObject", None), "Visibility", True))


def _split(key):
    """("Part", "Face3"); the element is "" for a whole object, an axis, a constraint: what has no number to lose."""
    path, _, element = key[2].rpartition(".")
    return path, element if element == "%s%d" % face_follow.split_name(element) else ""


def _in_edit(obj) -> bool:
    """A sketch in edit names its elements by its geometry, not by its shape."""
    editing = obj.ViewObject.Document.getInEdit() if getattr(obj, "ViewObject", None) is not None else None
    return getattr(editing, "Object", None) is obj and obj.isDerivedFrom("Sketcher::SketchObject")


def _drawn(sketch, tags, element):
    """The geometry an edge or vertex name of a sketch in edit stands for, as (tag, position on it); None: gone."""
    kind, number = face_follow.split_name(element)
    index, position = (number - 1, 0) if kind == "Edge" else sketch.getGeoVertexIndex(number - 1)
    return (tags[index], position) if 0 <= index < len(tags) else None


def _tags(sketch) -> list:
    return [geometry.Tag for geometry in sketch.Geometry]


class Held:
    def __init__(self):
        self.clear()

    def clear(self):
        """The model as it is now is the tool's own (its commit): the next `note` starts anew."""
        self.objects = {}   # (document, object, path) -> (visible, shape)
        self.drawn = {}     # key -> `_drawn`
        self.keys = ()

    def note(self, keys):
        """`keys`: what the tool holds, while the model is still the one the picks were made on."""
        if keys == self.keys:
            return
        self.keys = tuple(keys)
        for key in keys:
            path, element = _split(key)
            obj = _object(key)
            if obj is None:
                continue
            if element and _in_edit(obj):
                self.drawn[key] = _drawn(obj, _tags(obj), element)
            if (*key[:2], path) not in self.objects:
                self.objects[(*key[:2], path)] = (_visible(obj), _shape(obj, path) if element else None)
            elif element and self.objects[(*key[:2], path)][1] is None:
                self.objects[(*key[:2], path)] = (_visible(obj), _shape(obj, path))

    def now(self, key):
        """The key under which the pick is found again, or None: gone, hidden, cut in pieces or in doubt."""
        path, element = _split(key)
        obj = _object(key)
        held = self.objects.get((*key[:2], path)) if key in self.keys else None
        if obj is None or held is None or held[0] and not _visible(obj):
            return None
        if not element:
            return key
        if key in self.drawn:
            tags = _tags(obj) if _in_edit(obj) else []
            names = ["%s%d" % (face_follow.split_name(element)[0], i + 1) for i in range(3 * len(tags))]
            found = [name for name in names if self.drawn[key] and _drawn(obj, tags, name) == self.drawn[key]]
            return (*key[:2], found[0]) if found else None   # an arc has the most vertices, three
        old, new = held[1], _shape(obj, path)
        if old is None:   # a drawing view: it has no shape to compare
            return key
        try:
            number = self._find(old, new, element)
        except Exception:  # noqa: BLE001 - a shape that cannot answer: not certain
            return None
        return (*key[:2], (path + "." if path else "") + number) if number else None

    @staticmethod
    def _find(old, new, element) -> str:
        if new.isPartner(old):   # the same shape, perhaps moved
            return element
        was = old.getElement(element)
        way = new.Placement.multiply(old.Placement.inverse())
        if not way.isIdentity():
            was = was.transformed(way.toMatrix())
        name = face_follow.name_of(old, element)
        kind, number = face_follow.split_name(element)
        if number <= new.countElement(kind) and name and name == face_follow.name_of(new, element) \
                and face_follow._unchanged(was, new.getElement(element)):
            return element   # the usual case, without a look at every other element
        found = face_follow.find(name, was, new, alone=face_follow.alone(old, element))
        return "%s%d" % (kind, found[0]) if len(found) == 1 else ""
