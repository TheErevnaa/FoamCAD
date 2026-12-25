# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2188: each object's shape before a facade command, for the BUG-2474 tolerance rule (`Facade._tolerance_rule`).

The kernel side of `Facade._shapes_before`: the facade stays kernel-free, so the document observer lives here."""

from __future__ import annotations


class ShapesBefore:
    """`Facade._shapes_before`: {object name: shape before the command} for the BUG-2474 tolerance rule.

    BUG-2188: in a document FoamApp knows, a document observer takes an object's shape the first time one of its
    properties is about to change or it is about to be deleted, so the cost follows what the command touches, not
    the document's size; an object created by the command has no shape before. Elsewhere (a stand-in document)
    every object's shape is read up front, as before.

    `watched` (BUG-4528): the observer is on, so `new` names every object the command created (the facade's
    headless hide and result-naming passes then look at those, not at the whole document). `created` is not that
    list: an object whose properties were set before its creation was signalled has its (empty) shape taken
    instead."""

    def __init__(self, document) -> None:
        self.document, self.shapes, self.created, self.new = document, {}, set(), set()
        self._name, self._app, self._complete = getattr(document, "Name", None), None, False
        self.watched = False
        self.gone: dict = {}  # F-12-4: {name: id} of the objects the command deleted
        try:
            import FoamApp  # noqa: PLC0415 - only inside a FoamCAD runtime (adapter package)
            watched = self._name is not None and FoamApp.getDocument(self._name) is not None
        except Exception:  # noqa: BLE001 - no runtime, or a document FoamApp does not know
            watched = False
        if watched:
            FoamApp.addDocumentObserver(self)
            self._app, self.watched = FoamApp, True
            return
        self._complete = True
        for obj in getattr(document, "Objects", None) or ():
            shape = getattr(obj, "Shape", None)
            if shape is not None and hasattr(shape, "getTolerance"):
                self.shapes[obj.Name] = shape

    def close(self) -> None:
        if self._app is not None:
            self._app.removeDocumentObserver(self)
            self._app = None

    def get(self, name):
        """The shape object `name` had before the command, or None (none, no tolerance, or created by it)."""
        if name in self.shapes:
            return self.shapes[name]
        if self._complete or name in self.created:
            return None
        obj = self.document.getObject(name) if hasattr(self.document, "getObject") else None
        if obj is None or _derived(obj):
            return None
        shape = getattr(obj, "Shape", None)  # untouched so far: as it was
        return shape if shape is not None and hasattr(shape, "getTolerance") else None

    def _ours(self, obj):
        try:
            return obj.Name if obj.Document.Name == self._name else None
        except Exception:  # noqa: BLE001 - an object being torn down
            return None

    def _take(self, obj) -> None:
        name = self._ours(obj)
        if name is None or name in self.shapes or name in self.created:
            return
        if _derived(obj):
            self.shapes[name] = None
            return
        shape = getattr(obj, "Shape", None)
        self.shapes[name] = (shape if shape is not None and hasattr(shape, "getTolerance") and not shape.isNull()
                             else None)

    def slotCreatedObject(self, obj):  # noqa: N802 - FoamCAD observer slot name
        name = self._ours(obj)
        if name is not None:
            self.new.add(name)
            if name not in self.shapes:
                self.created.add(name)

    def slotBeforeChangeObject(self, obj, prop):  # noqa: N802 - FoamCAD observer slot name
        self._take(obj)

    def slotDeletedObject(self, obj):  # noqa: N802 - FoamCAD observer slot name
        name = self._ours(obj)
        if name is not None and name not in self.new:
            self.gone.setdefault(name, obj.ID)
        self._take(obj)


def _derived(obj) -> bool:
    """A group (an assembly, App::Part, a Body): its Shape is a compound built from its members on every read,
    which costs what the group holds, and the tolerance rule already reads those members through OutList.

    BUG-3679 (PLAN-027 FX): a PartDesign Body is not one: its Shape is stored (its Tip's, placed), so reading it is
    cheap, and a Move of the Body needs its shape before for D20's no-change rule."""
    if getattr(obj, "TypeId", "") == "PartDesign::Body":
        return False
    try:
        return bool(obj.hasExtension("App::GroupExtension"))
    except Exception:  # noqa: BLE001 - no extension API: read the shape as before
        return False
