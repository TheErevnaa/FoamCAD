# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-5-1: the faces, edges and vertices a feature was given, found again when an edit of their body gives them
another name or number.

A link reads "?Face6" when the name of its face is gone; a feature that keeps a plain number does not notice at all.
Both took the face that has the old number now. Here every pick is kept with the feature as it was when it was sound:
hidden, ``<property>Kept`` (its shape) and ``<property>Seen`` (its reference and name), and `face_follow.find` looks
for it. A face cut in several goes on as all its pieces; one that is gone is an error, never another face.
"""

from __future__ import annotations

import collections
import functools
import json
import re

from . import face_follow as FF

_PICK = re.compile(r"(\??)((Face|Edge|Vertex)(\d+))")
_LINK, _LINKS = "App::PropertyLinkSub", "App::PropertyLinkSubList"


class LostElement(ValueError):
    """The face, edge or vertex a feature was given is not there any more, or nobody can tell which one it is."""


def followed(*one):
    """Decorator of `execute`: the feature's links to faces, edges and vertices are found again first. `one`: the
    properties that can take one only."""
    def wrap(execute):
        @functools.wraps(execute)
        def run(self, obj):
            follow(obj, one)
            return execute(self, obj)
        return run
    return wrap


def follow(obj, one=()) -> None:
    """Set every link of `obj` to what its picks are now."""
    for prop in _link_properties(obj):
        links = _links_of(obj, prop)
        picks = [(body, sub) for body, subs in links for sub in subs or ("",)]
        now = _now(obj, prop, picks, linked=True)
        if prop in one:
            _one_only(obj, picks, now)
        if now == [[sub] for _body, sub in picks]:
            continue
        fresh = []
        for (body, _sub), subs in zip(picks, now):
            if not fresh or fresh[-1][0] is not body:
                fresh.append((body, []))
            fresh[-1][1].extend(s for s in subs if s not in fresh[-1][1])
        setattr(obj, prop, fresh[0] if obj.getTypeIdOfProperty(prop) == _LINK else fresh)


def numbers(obj, body, prop, kind, picked, one=0) -> list:
    """For each of the numbers `picked` of faces (edges, vertices: `kind`) of `body` that `obj` keeps as `prop`, the
    numbers it has now; the first `one` stand for one each. Other `picked` than those returned last are a new choice."""
    picks = [(body, f"{kind}{int(i)}") for i in picked]
    now = _now(obj, prop, picks)
    _one_only(obj, picks[:one], now)
    return [[FF.split_name(sub)[1] for sub in subs] for subs in now]


def keyed(obj, prop) -> dict:
    """The map {"Body.Face6": value} kept as text in `prop`, by the names its faces have now."""
    mapping = json.loads(getattr(obj, prop, "") or "{}")
    picks = _written(obj, prop)
    now = _now(obj, prop, picks)
    fresh = {f"{body.Name}.{sub}": value
             for (body, _sub), subs, value in zip(picks, now, mapping.values()) for sub in subs}
    if fresh != mapping:
        setattr(obj, prop, json.dumps(fresh))
    return fresh


def texts(obj, prop, bodies=None) -> list:
    """The list of "Body.Face6" (with `bodies`: of "Face6" on each of them; "" for none) kept as text in `prop`, by the
    names its faces have now. Each stands for one face."""
    picks = _written(obj, prop, bodies)
    now = _now(obj, prop, picks)
    _one_only(obj, picks, now)
    fresh = ["" if not subs[0] else subs[0] if bodies else f"{body.Name}.{subs[0]}" for (body, _sub), subs in zip(picks, now)]
    if fresh != list(getattr(obj, prop)):
        setattr(obj, prop, fresh)
    return fresh


def listed(obj, body, prop, kind) -> list:
    """The numbers in the property `prop`, as they are now."""
    before = [int(i) for i in getattr(obj, prop)]
    now = list(dict.fromkeys(i for found in numbers(obj, body, prop, kind, before) for i in found))
    if now != before:
        setattr(obj, prop, now)
    return now


def unrecorded(obj, prop, body) -> bool:
    """Was the file with `obj` saved before its picks were kept?"""
    return prop + "Seen" not in obj.PropertiesList and _shape(body) is not None


def remember(obj, *keys, bodies=None) -> None:
    """When a file is opened that was saved without a record: keep the picks as they are. `keys`: properties of `keyed`
    and `texts`."""
    for prop in [*_link_properties(obj), *keys]:
        if prop + "Seen" in obj.PropertiesList:
            continue
        if prop in keys:
            picks = _written(obj, prop, bodies)
        else:
            picks = [(body, sub) for body, subs in _links_of(obj, prop) for sub in subs or ("",)]
        if any(sub and (sub.startswith("?") or _shape(body) is None) for body, sub in picks):
            continue
        _record(obj, prop, picks)


# ------------------------------------------------------------------ inside


def _link_properties(obj) -> list:
    return [p for p in obj.PropertiesList if obj.getTypeIdOfProperty(p) in (_LINK, _LINKS)]


def _links_of(obj, prop) -> list:
    value = getattr(obj, prop)
    links = [value] if obj.getTypeIdOfProperty(prop) == _LINK else value
    return [(body, list(subs)) for body, subs in (link for link in links or () if link) if body is not None]


def _written(obj, prop, bodies=None) -> list:
    """The picks of a property that keeps them as text: a JSON map with them as keys, or a list."""
    value = getattr(obj, prop, "") or "{}"
    refs = list(json.loads(value) if isinstance(value, str) else value)
    if bodies is not None:
        return list(zip(bodies, refs))
    return [(obj.Document.getObject(name), sub) for name, _, sub in (ref.partition(".") for ref in refs)]


def _shape(body):
    shape = getattr(body, "Shape", None)
    return None if shape is None or not hasattr(shape, "countElement") or shape.isNull() else shape


def _one_only(obj, picks, now) -> None:
    for (body, sub), subs in zip(picks, now):
        if len(subs) > 1:
            raise LostElement(f"The {'face' if 'Face' in sub else 'edge'} of {body.Label} chosen for {obj.Label} "
                              f"is in {len(subs)} pieces now. Pick the one to use.")


def _now(obj, prop, picks, linked=False) -> list:
    entries = json.loads(getattr(obj, prop + "Seen", "") or "[]")
    kept = getattr(obj, prop + "Kept").SubShapes if entries else []
    same = [sub for _body, sub in picks if _PICK.fullmatch(sub)] == [e["pick"][1] for e in entries]  # its body may be another
    shapes, out = {}, []
    for body, sub in picks:
        match = _PICK.fullmatch(sub)
        shape = shapes.setdefault(body.Name, _shape(body)) if match else None
        if shape is None:  # a whole body, or something without faces
            out.append([sub])
            continue
        gone, element, kind, number = match.group(1), match.group(2), match.group(3), int(match.group(4))
        there = not gone and 1 <= number <= shape.countElement(kind)
        name = FF.name_of(shape, element) if there else ""
        entry = None
        if linked or same:
            mine = [(e, k) for e, k in zip(entries, kept) if not linked or e["pick"][0] == body.Name]
            if not linked or gone:
                entry = next((m for m in mine if m[0]["pick"][1] == element), None)
                entry = entry or (mine[0] if gone and len(mine) == 1 else None)
            else:  # the link itself follows a name; with another name it is a new choice
                entry = next((m for m in sorted(mine, key=lambda m: m[0]["pick"][1] != element) if m[0]["name"] == name), None)
        if entry is None:
            if not there:
                _lost(obj, body, kind)
            out.append([element])
            continue
        record, old = entry
        if there and name == record["name"] and FF._unchanged(old, shape.getElement(element)):
            out.append([element])
            continue
        names = _names(obj.Document, record["name"])
        found = next((f for f in (FF.find(n, old, shape, alone=record["alone"]) for n in names) if f), [])
        if not found and record["name"]:  # moved, and more than one could be it: the name decides while names hold
            if shape.ElementMapSize and not FF.misnamed(shape):
                found = [i for i in range(1, shape.countElement(kind) + 1)
                         if FF.name_of(shape, f"{kind}{i}") in names]
            elif there and record["count"] == shape.countElement(kind):
                found = [number]
        if not found and record["count"] == shape.countElement(kind) == 1:
            found = [1]  # the only one the body had and has
        if not found:
            _lost(obj, body, kind)
        out.append([f"{kind}{i}" for i in found])
    _record(obj, prop, list(dict.fromkeys((body, sub) for (body, _sub), subs in zip(picks, out) for sub in subs)))
    return out


#: In the Meta of a preview clone, JSON {object number in the model: number of its copy}, as element names write them.
COPIED = "FoamCADCopiedTags"


def copied_tags(source, staged) -> None:
    """BUG-5215: let the picks in the clone `staged` be found in what it rebuilds: the names then have its numbers."""
    tags = {f"{obj.ID:x}": f"{copy.ID:x}" for copy in staged.Objects
            for obj in (source.getObject(copy.Name),) if obj is not None}
    earlier = json.loads(source.Meta.get(COPIED, "{}"))  # a copy of a copy
    staged.Meta = {**staged.Meta, COPIED: json.dumps({**tags, **{k: tags.get(v, v) for k, v in earlier.items()}})}


def _names(document, name) -> list:
    """`name`, and in a preview clone also as its copies write it."""
    tags = json.loads(document.Meta.get(COPIED, "{}")) if name else {}
    return [name] + ([re.sub(r":H([0-9a-f]+)", lambda m: ":H" + tags.get(m.group(1), m.group(1)), name)] if tags else [])


def _lost(obj, body, kind):
    if kind == "Face":
        raise LostElement(f"{body.Label} no longer has the face chosen for {obj.Label}. Pick the face again.")
    if kind == "Edge":
        raise LostElement(f"{body.Label} no longer has the edge chosen for {obj.Label}. Pick the edge again.")
    raise LostElement(f"{body.Label} no longer has the vertex chosen for {obj.Label}. Pick the vertex again.")


def _record(obj, prop, picks) -> None:
    """Keep `picks` with `obj`; writes nothing when they are as they were."""
    import Part  # noqa: PLC0415

    kept_prop, seen_prop = prop + "Kept", prop + "Seen"
    picks = [(body, sub, _shape(body)) for body, sub in picks if _PICK.fullmatch(sub) and _shape(body) is not None]
    if not picks and seen_prop not in obj.PropertiesList:
        return
    lonely, entries, elements = {}, [], []
    for body, sub, shape in picks:
        kind = FF.split_name(sub)[0]
        if (body.Name, kind) not in lonely:
            lonely[body.Name, kind] = _alone(shape, kind)
        name = FF.name_of(shape, sub)
        entries.append({"pick": [body.Name, sub], "name": name, "alone": lonely[body.Name, kind](name),
                        "count": shape.countElement(kind)})
        elements.append(shape.getElement(sub))
    text = json.dumps(entries)
    if seen_prop not in obj.PropertiesList:
        obj.addProperty("Part::PropertyPartShape", kept_prop, "FoamCAD", f"The elements of {prop} as they were", 0, False, True)
        obj.addProperty("App::PropertyString", seen_prop, "FoamCAD", f"The elements of {prop} by name", 0, False, True)
    elif getattr(obj, seen_prop) == text:
        before = getattr(obj, kept_prop).SubShapes
        if len(before) == len(elements) and all(FF._unchanged(a, b) for a, b in zip(before, elements)):
            return
    kept = Part.Compound(elements)
    kept.ElementMap = {}
    setattr(obj, kept_prop, kept)
    setattr(obj, seen_prop, text)


def _alone(shape, kind):
    """`face_follow.alone` for many elements of one shape: a function of the element's name."""
    if FF.misnamed(shape):
        return lambda name: False
    count = collections.Counter(
        ancestor for i in range(1, shape.countElement(kind) + 1)
        for ancestor in FF.ancestors(FF.name_of(shape, f"{kind}{i}") or "-", False))
    return lambda name: bool(name) and all(count[a] == 1 for a in FF.ancestors(name, False))
