# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-3: the values of single faces (colour, transparency, hidden) stay with their face.

They are stored by face number (``FoamCADFaceColors``, ``FoamCADHiddenFaces``), and an edit numbers the faces anew. The
observer here keeps the shape a body had before its recompute and moves the numbers to where ``face_follow.find`` finds
each face afterwards: to all its pieces when it was cut in several, to none (with a message) when it is gone. An undo,
a redo, a file being read and a change set bring numbers and shape together, so nothing is followed there.

``take`` gives a result feature the values of the body it was made from. App-side, so a headless script, a worker and
the window do the same; installed by the module's Init.py.
"""

from __future__ import annotations

from contextlib import contextmanager

from . import appearance_style as style
from . import face_visibility as hidden
from .face_follow import _unchanged, alone, find, name_of

_OUTPUT_NO_RECOMPUTE = 8 | 16
#: Where the messages go while a command runs: to its warnings (``notes_to``), else to the Report view.
_NOTES: list = []


@contextmanager
def notes_to(warnings: list):
    _NOTES.append(warnings)
    try:
        yield
    finally:
        _NOTES.pop()


def _warn(text: str) -> None:
    if _NOTES:
        _NOTES[-1].append(text)
        return
    from .material_names import _warn as report  # noqa: PLC0415 - the Report view, and the status bar in the window

    report("[FoamCAD] %s\n" % text, text)


def _colours(obj) -> dict:
    if not hidden.own(obj, style.FACE_COLOR_PROPERTY):
        return {}
    return style.decode_face_appearance(getattr(obj, style.FACE_COLOR_PROPERTY, ()) or ())


def has_values(obj) -> bool:
    # the plain reads first: they are cheap, and a link answers them with the values of its source
    return bool(getattr(obj, style.FACE_COLOR_PROPERTY, None) and _colours(obj)
                or getattr(obj, hidden.HIDDEN_FACES_PROPERTY, None) and hidden.hidden_faces(obj))


def faces_now(old, new, numbers) -> dict:
    """``{number in *old*: [numbers in *new*]}``: where each face is now; [] when it is gone or nobody can tell."""
    before, after, out = old.Faces, new.Faces, {}
    moved = None if old.Placement == new.Placement else new.Placement.multiply(old.Placement.inverse())
    # without an element map a number is a face's only name, and it says nothing once the topology is another one
    numbered = not new.ElementMapSize and hidden.topology_signature(old) != hidden.topology_signature(new)
    named: dict = {}  # name -> number in *new*, read once: most faces only got another number
    for number in numbers:
        if not 1 <= number <= len(before):
            continue
        element, face = "Face%d" % number, before[number - 1]
        if moved is not None:
            face.Placement = moved.multiply(face.Placement)  # both in one frame
        name = "" if numbered else name_of(old, element)
        if name and number <= len(after) and name == name_of(new, element) and _unchanged(face, after[number - 1]):
            out[number] = [number]
            continue
        if not named:
            named = {name_of(new, "Face%d" % i): i for i in range(1, len(after) + 1)}
        place = named.get(name) if name else None
        if place and _unchanged(face, after[place - 1]):
            out[number] = [place]
        else:
            out[number] = find(name, face, new, alone=bool(name) and alone(old, element))
    return out


def _moved(values: dict, now: dict) -> dict:
    out = {}
    for number in sorted(values):
        for place in now.get(number, ()):
            out.setdefault(place, values[number])  # two faces that became one: the first one's
    return out


def _listed(numbers) -> str:
    numbers = sorted(numbers)
    return ", ".join(map(str, numbers[:8])) + (", ..." if len(numbers) > 8 else "")


def _show(obj, native) -> None:
    """The stored face colours on the view, if there is one; a look set with the native Set Appearance stays."""
    if native is None and getattr(obj, "ViewObject", None) is not None:
        show(obj)


def show(obj) -> None:
    """Every face of the view as it is stored, also when no face has a colour of its own any more."""
    from .assembly_operations import COLOR_PROPERTY, TRANSPARENCY_PROPERTY, _rgb  # noqa: PLC0415

    view = getattr(obj, "ViewObject", None)
    if view is None or not hasattr(view, "ShapeAppearance") or not hasattr(obj, COLOR_PROPERTY):
        return
    rgba = style.face_rgba(_rgb(getattr(obj, COLOR_PROPERTY)), getattr(obj, style.FACE_COLOR_PROPERTY, ()),
                           len(obj.Shape.Faces), int(getattr(obj, TRANSPARENCY_PROPERTY, 0) or 0))
    if rgba:
        style.apply_face_colours(view, [c[:3] for c in rgba], [int(round((1.0 - c[3]) * 100)) for c in rgba])


def follow(obj, old) -> None:
    """Move the face values of *obj* from the faces of *old*, its shape before, to those of its shape now."""
    new = getattr(obj, "Shape", None)
    if new is None or new.isNull() or old.isNull() or old.isPartner(new):
        return
    colours, unseen = _colours(obj), hidden.hidden_faces(obj)
    now = faces_now(old, new, sorted({*colours, *unseen}))
    if colours:
        moved = _moved(colours, now)
        lost = _listed(number for number in colours if now.get(number) == [])
        if lost:
            _warn("The colour of face(s) %s of '%s' was dropped: there is no such face any more." % (lost, obj.Label))
        from .assembly_operations import native_appearance  # noqa: PLC0415

        native = native_appearance(obj)
        if moved != colours:
            setattr(obj, style.FACE_COLOR_PROPERTY, style.encode_face_appearance(moved))
        if moved != colours or old.countElement("Face") != new.countElement("Face"):
            _show(obj, native)
    if unseen:
        moved = sorted(_moved(dict.fromkeys(unseen), now))
        if len(moved) >= new.countElement("Face"):
            moved = []  # nothing would be left to see
        lost = _listed(number for number in unseen if now.get(number) == [])
        if lost:
            _warn("Face(s) %s of '%s' were hidden and are not there any more; nothing is hidden in their place."
                  % (lost, obj.Label))
        if moved != unseen:
            setattr(obj, hidden.HIDDEN_FACES_PROPERTY, moved)
        signature = hidden.topology_signature(new) if moved else ""
        if getattr(obj, hidden.TOPOLOGY_PROPERTY, "") != signature:
            setattr(obj, hidden.TOPOLOGY_PROPERTY, signature)


def take(source, result, *, copy: bool = False) -> bool:
    """Give *result*, made from *source*, the face values of the faces it still has. True when it got some.

    Values *result* already has stay. *copy*: another part (Mirror, Pattern): colours, but no hidden faces."""
    if not has_values(source) or result.Shape.isNull() or has_values(result):
        return False
    colours, unseen = _colours(source), [] if copy else hidden.hidden_faces(source)
    now = faces_now(source.Shape, result.Shape, sorted({*colours, *unseen}))
    colours, unseen = _moved(colours, now), sorted(_moved(dict.fromkeys(unseen), now))
    if colours:
        ensure_colours(result)
        setattr(result, style.FACE_COLOR_PROPERTY, style.encode_face_appearance(colours))
        show(result)
    if unseen and len(unseen) < len(result.Shape.Faces):
        ensure_hidden(result)
        setattr(result, hidden.HIDDEN_FACES_PROPERTY, unseen)
        setattr(result, hidden.TOPOLOGY_PROPERTY, hidden.topology_signature(result.Shape))
    return bool(colours or unseen)


def ensure_colours(obj) -> None:
    if not hasattr(obj, style.FACE_COLOR_PROPERTY):
        obj.addProperty("App::PropertyStringList", style.FACE_COLOR_PROPERTY, "FoamCAD",
                        "Per-face display colours set by CAD.APPEARANCE.SET (N:#RRGGBB, N:#RRGGBBTT with "
                        "TT the transparency percent in hex)", _OUTPUT_NO_RECOMPUTE)


def ensure_hidden(obj) -> None:
    if not hidden.own(obj, hidden.HIDDEN_FACES_PROPERTY):  # BUG-4617: never the source's, through a link
        obj.addProperty("App::PropertyIntegerList", hidden.HIDDEN_FACES_PROPERTY, "FoamCAD",
                        "Face numbers hidden by CAD.VISIBILITY.FACES (1 is Face1)", _OUTPUT_NO_RECOMPUTE)
        obj.addProperty("App::PropertyString", hidden.TOPOLOGY_PROPERTY, "FoamCAD",
                        "Topology the hidden faces were hidden on", _OUTPUT_NO_RECOMPUTE)


class FaceValuesObserver:
    def __init__(self):
        self._before: dict = {}  # (document, object) -> the shape its numbers belong to

    def slotBeforeChangeObject(self, obj, prop):  # noqa: N802 - observer API
        if prop != "Shape":
            return
        doc, key = obj.Document, (obj.Document.Name, obj.Name)
        if doc.Transacting or doc.Restoring or getattr(doc, "ApplyingChangeSet", False):
            self._before.pop(key, None)  # also one that a failed step left, whatever values the object has now
        elif not has_values(obj):
            return
        elif key not in self._before and not obj.Shape.isNull():
            self._before[key] = obj.Shape

    def slotChangedObject(self, obj, prop):  # noqa: N802 - observer API
        if prop == "Shape" and self._before and not obj.Document.Recomputing:
            self._follow(obj)

    def slotRecomputedObject(self, obj):  # noqa: N802 - observer API
        if self._before:
            self._follow(obj)

    def slotDeletedDocument(self, doc):  # noqa: N802 - observer API
        self._before = {key: shape for key, shape in self._before.items() if key[0] != doc.Name}

    def _follow(self, obj):
        key = (obj.Document.Name, obj.Name)
        if key in self._before and not obj.Shape.isNull():  # a failed step: wait for the next good shape
            follow(obj, self._before.pop(key))


_OBSERVER: list = []


def install():  # pragma: no cover - application integration
    if not _OBSERVER:
        import FoamApp  # noqa: PLC0415

        _OBSERVER.append(FaceValuesObserver())
        FoamApp.addDocumentObserver(_OBSERVER[0])
    return _OBSERVER[0]
