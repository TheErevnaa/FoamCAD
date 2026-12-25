# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5054: files whose shapes were saved without the texts their element names refer to.

A mapped name holds numbers of strings ("#2b;:M;FUS"). Up to 1.1.6 a shape computed by a worker could arrive, and be
saved, without those strings. Such a file looks healthy, but nobody can read the names, and the next edit loses every
round whose edge has one. On opening, those shapes are computed again: the geometry stays as it was, the names can be
read. A file in which every name can be read is left alone. So is one whose shapes would take long: its user is told how
to do it. The process that opens the file repairs it, not the workers that hold a copy of its document.

BUG-5115: up to 1.1.6 a Combine whose refining merged faces kept the names of the faces before, so its elements had the
names of others. The links on it still show the right ones, but the next edit moved them. Such a file is repaired in the
same way.

The shells of the file whose inner wall was left behind are marked at the same moment (BUG-5100, `closed_shell`).
"""

from __future__ import annotations

import os
import re

_NUMBER = re.compile("#([0-9a-f]+)")
#: How far a point of the shape computed again may lie from the saved one (mm).
TOLERANCE = 1e-6
_KINDS = ("Vertex", "Edge", "Face")
#: The numbers asked first: counting the elements of a large file takes longer than asking for these names.
_SOME = [2 ** power for power in range(14)]
#: Shapes that take more memory than this together are not computed again while a file opens. Measured (BUG-5054): 0.1 to 0.3 s
#: per MB in three models, 1.5 s per MB in the slowest (cuts with 2000 faces, 137 s in all): 8 s at the worst.
BYTES_AT_ONCE = 5e6
#: Set in the workers that hold a copy of a document (``Host/worker_pool.py``): they start from the file as it was saved
#: and are sent what has changed since it was opened, the repaired shapes among it.
_COPY = "FOAMCAD_PARENT_PID"


def _unreadable(shape, names) -> bool:
    known = shape.Hasher.getID
    return any(known(int(number, 16)) is None
               for name in names for number in _NUMBER.findall(str(shape.getElementMappedName(name))))


def _shaped(doc) -> list:
    out = []
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        if getattr(shape, "Hasher", None) is not None and not shape.isNull():
            out.append((obj, shape))
    return out


def unreadable_shapes(doc, thorough=True) -> list:
    """The objects whose shape has a name nobody can read; not `thorough`: judged by some of its names."""
    out = []
    for obj, shape in _shaped(doc):
        if _unreadable(shape, (f"{kind}{number}" for kind in _KINDS
                               for number in (range(1, shape.countElement(kind) + 1) if thorough else _SOME))):
            out.append(obj)
    return out


def misnamed(shape) -> bool:
    """BUG-5115: has the shape names for more faces or edges than it has? Then its elements have the names of others
    (the kernel asks the same: ``ElementNameChange::isMisnamed``)."""
    return any((shape.getElementMappedName(name) or name) != name
               for name in (f"{kind}{shape.countElement(kind) + 1}" for kind in ("Face", "Edge")))


def misnamed_shapes(doc) -> list:
    """The combined bodies whose elements have the names of others."""
    from .handlers import objects_of_types  # noqa: PLC0415

    return [o for o in objects_of_types(doc, ("Part::MultiFuse",)) if not o.Shape.isNull() and misnamed(o.Shape)]


def _middle(element):
    """(kind of curve or surface, a point in the middle); the end of a cone, say, is an edge without a curve."""
    try:
        ends = element.ParameterRange
        if len(ends) == 2:
            return type(element.Curve).__name__, element.valueAt(sum(ends) / 2)
        kind = f"{type(element.Surface).__name__} {len(element.Edges)}"
        return kind, element.valueAt((ends[0] + ends[1]) / 2, (ends[2] + ends[3]) / 2)
    except Exception:  # noqa: BLE001
        return "point", element.BoundBox.Center


def _marks(shape) -> list:
    """Points that tell where each corner, edge and face of `shape` is, in the order of their numbers."""
    return [("corner", v.Point) for v in shape.Vertexes] + [_middle(e) for e in [*shape.Edges, *shape.Faces]]


def same_geometry(before, after) -> bool:
    """Has every corner, edge and face the number and the place it had?"""
    old, new = _marks(before), _marks(after)
    return len(old) == len(new) and all(a == b and p.distanceToPoint(q) <= TOLERANCE
                                        for (a, p), (b, q) in zip(old, new))


def _links(objects) -> dict:
    """Which elements the links of `objects` name."""
    out = {}
    for obj in objects:
        for name in obj.PropertiesList:
            if "LinkSub" in obj.getTypeIdOfProperty(name):
                value = getattr(obj, name)
                rows = value if isinstance(value, list) else [value] if value else []
                out[obj.Name, name] = [(getattr(row[0], "Name", None), row[1]) for row in rows]
    return out


def _never_was_a_wall(obj) -> bool:
    """A shell that an earlier version saved as made, though it is not hollow (BUG-5116). It says so when it is computed
    again and keeps the shape it had; that is no reason to leave the names of the bodies wrong."""
    from .features import _check_thickness  # noqa: PLC0415
    from .handlers import GeometryError  # noqa: PLC0415

    if obj.TypeId != "Part::Thickness":
        return False
    try:
        _check_thickness(obj.Faces[0], obj, obj.Value.Value)
    except GeometryError:
        return True
    return False


def _not_repaired(label, count, why) -> str:
    return (f"{label}: {count} shape(s) were saved by an earlier version without reliable edge names, and could not be "
            f"repaired ({why}). Nothing was changed; fillets on them may be lost at the next edit.")


def repair(doc) -> str:
    """Compute the shapes with unreadable or wrong names of a file just opened again; returns what to tell the user ("" if
    there is none). Nothing changes unless every shape comes out as it was."""
    wrong = misnamed_shapes(doc)
    if not wrong and not unreadable_shapes(doc, thorough=False):
        return ""
    bad = list(dict.fromkeys([*unreadable_shapes(doc), *wrong]))
    failed = {o.Name for obj in doc.Objects if "Invalid" in obj.State for o in [obj, *obj.InListRecursive]
              if o.Document is doc}
    affected = {o for obj in bad for o in [obj, *obj.InListRecursive]}  # also objects of documents that refer to this
    calm = [o for o in {*doc.Objects, *affected} if "Touched" not in o.State]
    todo = {o.Name: o for o in affected if o.Document is doc and o.Name not in failed}
    label = doc.Label
    count = len([obj for obj in bad if obj.Name in todo])
    if not count:
        return ""
    before = {name: obj.Shape for name, obj in todo.items() if hasattr(obj, "Shape")}
    if sum(shape.MemSize for shape in before.values() if not shape.isNull()) > BYTES_AT_ONCE:
        return (f"{label}: {count} shape(s) were saved by an earlier version without reliable edge names, so fillets on "
                f"them may be lost at the next edit. Computing them again takes too long while the file opens. To do it "
                f"now, right-click the document in the tree, choose Mark to Recompute, then Recompute.")
    links = _links(doc.Objects)
    undo = doc.UndoMode
    doc.UndoMode = 1
    doc.openTransaction("Repair element names")
    why = ""
    try:
        waiting = {o.Name for obj in todo.values() for o in [obj, *obj.OutListRecursive] if "Touched" in o.State}
        if waiting:
            why = "%s waits for a recompute" % ", ".join(sorted(waiting))
        else:
            for obj in bad:
                if obj.Name in todo:
                    obj.touch()
            doc.recompute(list(todo.values()))
            broken = [n for n, obj in todo.items() if "Invalid" in obj.State]
            as_saved = {o.Name for n in broken if _never_was_a_wall(todo[n]) for o in [todo[n], *todo[n].InListRecursive]}
            broken = [n for n in broken if n not in as_saved]
            moved = [n for n, shape in before.items() if n not in broken and not same_geometry(shape, todo[n].Shape)]
            if broken or moved:
                why = "%s came out different" % ", ".join(broken or moved)
            elif _links(doc.Objects) != links:
                why = "a reference came to another edge or face"
            elif any(obj.Name in todo and obj.Name not in as_saved for obj in unreadable_shapes(doc)):
                why = "the names still cannot be read"
            elif any(obj.Name in todo and obj.Name not in as_saved for obj in misnamed_shapes(doc)):
                why = "the names are still wrong"
    except Exception as exc:  # noqa: BLE001 - whatever it is, the file stays as it was saved
        why = str(exc)
    if why:
        doc.abortTransaction()
    else:
        doc.commitTransaction()
    doc.clearUndos()  # the way back would bring the unreadable names again
    doc.UndoMode = undo
    for obj in calm:
        if "Touched" in obj.State:
            obj.purgeTouched()
    if why:
        return _not_repaired(label, count, why)
    return (f"{label}: {count} shape(s) were saved by an earlier version without reliable edge names. They were "
            f"computed again with the same geometry, so that fillets keep their edges. Save the file to keep this.")


def _opened(doc) -> str:
    try:
        return repair(doc)
    except Exception as exc:  # noqa: BLE001 - must not stop a file from opening
        return f"{doc.Label}: the edge names could not be checked: {exc}"


def _shells(doc) -> str:
    from .closed_shell import left_behind  # noqa: PLC0415

    try:
        return left_behind(doc)
    except Exception as exc:  # noqa: BLE001 - as above
        return f"{doc.Label}: the inner walls of its shells could not be checked: {exc}"


def _left_behind(doc) -> str:
    """F-2-2: a file saved while a feature had failed may hold bodies built on it that pass for up to date with their
    shape from before. They are marked to be rebuilt, which changes no shape, and the first one shown is named."""
    from .history import load, waiting_text  # noqa: PLC0415

    found = []
    for failed in doc.Objects:
        if "Invalid" not in failed.State or load(failed) is not None:
            continue
        for obj in failed.InListRecursive:
            if obj.Document is doc and "Up-to-date" in obj.State and hasattr(obj, "Shape") and load(obj) is None:
                obj.touch()
                found.append((obj, failed))
    shown = next((pair for pair in found if pair[0].Visibility), found[0] if found else None)
    return waiting_text(*shown) if shown else ""


class _Observer:
    """Repairs a document once it has been read (the events as in ``material_names._Observer``)."""

    def __init__(self):
        self._created: set = set()

    def slotCreatedDocument(self, doc):  # noqa: N802 - observer API
        self._created.add(doc.Name)

    def slotDeletedDocument(self, doc):  # noqa: N802 - observer API
        self._created.discard(doc.Name)

    def slotActivateDocument(self, doc):  # noqa: N802 - observer API
        if doc.Name not in self._created or doc.Restoring or doc.Recomputing or not doc.Objects:
            return
        from .material_names import _warn  # noqa: PLC0415

        for each in doc.getDependentDocuments():  # the documents it refers to come first: its names are built on theirs
            if each.Name not in self._created or each.Restoring:
                continue
            self._created.discard(each.Name)
            if each.ApplyingChangeSet or each.Partial or not each.FileName or each.UndoCount:
                continue
            for text in filter(None, (_opened(each), _shells(each), _left_behind(each))):
                _warn(f"[FoamCAD] {text}\n", text)


_OBSERVER: list = []


def install():
    if not _OBSERVER and _COPY not in os.environ:
        import FoamApp  # noqa: PLC0415

        _OBSERVER.append(_Observer())
        FoamApp.addDocumentObserver(_OBSERVER[0])
