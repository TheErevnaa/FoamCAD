# SPDX-License-Identifier: LGPL-2.1-or-later
"""A temporary display never reaches a file, and never costs the user a change (F-20-3, F-20-4).

A display that writes into view properties (colours by region, isolation, a form's preview, the ghosts of an edit in
context) calls `hold` right after it wrote, with the values from before. Every way of writing a file then writes those
(``src/App/SavedValues.h``) while the screen stays as it is. What the user changes meanwhile is kept: it is what files
get, and what `take` returns when the display ends, to be written back by the display.

Several displays may lie over each other on one property; each has its own layer, the oldest first.
"""

from __future__ import annotations

from contextlib import contextmanager

import FoamApp


class _Layer:
    def __init__(self, owner, shown, own):
        self.owner, self.shown, self.own = owner, shown, own


_HELD: dict = {}  # id(view) -> (view, {property: [_Layer, ...]})


def hold(owner: str, view, own: dict) -> None:
    """The display *owner* has just written the properties in *own* of *view*; *own* has their values from before."""
    for key, (old, _held) in list(_HELD.items()):
        if not _alive(old):  # its document was closed
            del _HELD[key]
    for name, value in own.items():
        if not hasattr(view, name):
            continue
        home = _home(view, name)
        shown = getattr(home, name)
        layers = _HELD.setdefault(id(home), (home, {}))[1].setdefault(name, [])
        layer = next((old for old in layers if old.owner == owner), None)
        if layer is None:
            layers.append(_Layer(owner, shown, value))
        else:
            layer.shown, layer.own = shown, value
        value = shown
        for layer in reversed(layers):
            value = _users(home, name, value, layer)
        _core("setSavedValue", home, name, value)


def take(owner: str, view) -> dict:
    """The display *owner* of *view* ends: {property: the user's value}, for the display to write back at once."""
    out = _take(owner, view, lambda _name: True)
    source = _source(view)
    if source is not None:
        out.update(_take(owner, source, lambda name: _home(view, name) is source))
    return out


def _take(owner, view, wanted) -> dict:
    held = _HELD.get(id(view), (None, {}))[1]
    out = {}
    for name, layers in list(held.items()):
        if all(layer.owner != owner for layer in layers) or not wanted(name):
            continue
        value, above = getattr(view, name), None
        for layer in reversed(layers):
            value = _users(view, name, value, layer)
            if layer.owner == owner:
                break
            above = layer
        out[name] = value
        layers.remove(layer)
        if above is not None:
            above.own = value
        if not layers:
            del held[name]
            _core("clearSavedValue", view, name)
    if not held:
        _HELD.pop(id(view), None)
    return out


@contextmanager
def writing(owner: str, view, *names):
    """The display *owner* writes the properties *names* of *view* in this block; it gives {property: user's value}."""
    own = take(owner, view)
    for name in names:
        if name not in own and hasattr(view, name):
            own[name] = getattr(view, name)
    if "ShapeAppearance" in own:  # the two are made of it
        own.pop("ShapeColor", None)
        own.pop("DiffuseColor", None)
    try:
        yield own
    finally:
        hold(owner, view, own)


def put_back(owner: str, view) -> None:
    """The display *owner* of *view* is over: the user's values come back."""
    own = take(owner, view)
    for name in sorted(own, key=("Transparency", "ShapeColor", "ShapeAppearance").__contains__):  # the look last
        setattr(view, name, own[name])


def show(owner: str, view, visible: bool, temporary: bool) -> None:
    """Show or hide *view*; *temporary*: for the time of a form, files get what it was before."""
    if temporary:
        with writing(owner, view, "Visibility"):
            view.Visibility = visible
        return
    take(owner, view)
    if bool(view.Visibility) != visible:
        view.Visibility = visible


def _source(view):
    """The view a link's view passes the properties on to that it does not have itself; None if *view* is no link's."""
    obj = getattr(view, "Object", None)
    source = obj.getLinkedObject(True) if hasattr(obj, "getLinkedObject") else obj
    return None if source is None or source is obj else getattr(source, "ViewObject", None)


def _home(view, name):
    """The view that really has the property *name* of *view*."""
    source = None if name in getattr(view, "PropertiesList", ()) else _source(view)
    return source if source is not None and hasattr(source, name) else view


def _alive(view) -> bool:
    try:
        return getattr(view, "Object", True) is not None
    except (ReferenceError, RuntimeError):
        return False


def _users(view, name, live, layer):
    """The user's value under *layer* while the property holds *live*."""
    if name in getattr(view, "PropertiesList", ()):
        return FoamApp.mergedValue(view, name, live, layer.own, layer.shown)
    return layer.own if live == layer.shown else live  # an attribute only


def _core(call, view, name, *value) -> None:
    if name not in getattr(view, "PropertiesList", ()):
        return
    function = getattr(FoamApp, call)
    function(view, name, *value)
    if name == "Visibility":  # the document object has it as well, in Document.xml
        function(view.Object, name, *value)


__all__ = ["hold", "put_back", "show", "take", "writing"]
