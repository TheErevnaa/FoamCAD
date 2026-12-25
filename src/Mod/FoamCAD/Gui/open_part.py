# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 D17: Open Part, for an assembly component whose part is stored in another file.

``open_component`` shows that file in its own tab (opening it, or bringing it forward). When the file is saved and the
user returns to the assembly, ``refresh`` runs CAD.ASSEMBLY.SOLVE there: the components follow the edited part and the
joints are solved, outside the undo history (BUG-4246: a rebuild is not an undo step).
"""

from __future__ import annotations

import os

import FoamApp
import FoamGui

try:
    from .assembly_context import is_assembly, is_occurrence, owning_assembly
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from assembly_context import is_assembly, is_occurrence, owning_assembly  # type: ignore[no-redef]
    from i18n import tr  # type: ignore[no-redef]

from foamcad.cad import linked_edit  # noqa: E402
from foamcad.cad.assembly_scale import PART_PROPERTY, box_of, definition  # noqa: E402
from foamcad.facade.result_names import BODY_LABEL  # noqa: E402

#: Test hook: called with (message) instead of the message box; True opens the part.
ASK = [None]
#: Names of the documents saved in this session.
_SAVED: set = set()
_OBSERVER: list = [None]


def _warn(message):
    try:
        from .assembly_ui import warn
    except ImportError:  # pragma: no cover
        from assembly_ui import warn  # type: ignore[no-redef]
    warn(message)


def external(link) -> bool:
    """Whether a component's part is stored in another file (its file may be missing)."""
    if not is_occurrence(link):
        return False
    part = definition(link, load=False)
    return part.Document is not link.Document if part is not None else bool(_file_of(link))


def _file_of(link) -> str:
    """The file the part of `link` is stored in, also while the component is lightweight."""
    box = box_of(link)
    if box is None:
        return linked_edit.stored_file(link)
    return linked_edit.stored_file(box, PART_PROPERTY) if hasattr(box, PART_PROPERTY) else ""


def chain(obj, subname) -> list:
    """The objects a pick passes through, outermost first: the object, then each object the path names."""
    out = [obj]
    for name in str(subname or "").split(".")[:-1]:
        holder = getattr(out[-1], "LinkedObject", None) or out[-1]
        found = holder.Document.getObject(name) if name else None
        if found is None:
            break
        out.append(found)
    return out


def picked_component(entries):
    """The innermost picked component stored in another file; else the innermost component; else None."""
    for entry in entries:
        for sub in tuple(entry.SubElementNames or ()) or ("",):
            links = [obj for obj in chain(entry.Object, sub) if is_occurrence(obj)]
            away = [link for link in links if external(link)]
            if links:
                return (away or links)[-1]
    return None


def selected_component():
    return picked_component(FoamGui.Selection.getSelectionEx("", 0))


def _holds(owner, name) -> bool:
    """BUG-3686: whether part object `owner` (a Body, an App::Part) holds its file's object `name`. An edge or a
    face picked on a component resolves to the feature it was made by ('Chamfer' of M7, the Body's tip, or an
    earlier 'Hole001'), not to the Body the component shows."""
    found = owner.Document.getObject(name)
    if found is None:
        return False
    members = list(getattr(owner, "Group", None) or ())
    tip = getattr(owner, "Tip", None)
    if found is tip or found in members:
        return True
    try:
        return found in (owner.OutListRecursive or ())
    except Exception:  # noqa: BLE001 - a stub or half-loaded part: not held
        return False


def component_name(name, document, entries, document_name=None):
    """The component of `document` whose part (stored in another file) holds the picked object `name`, else ""."""
    for entry in entries:
        for sub in getattr(entry, "SubElementNames", None) or ():
            path = chain(entry.Object, sub)
            if (path[-1].Document is document and external(path[-1])
                    and getattr(path[-1], "LinkedObject", None) is not None):  # an element picked on the component
                path = path + [path[-1].LinkedObject]
            if path[-1].Document is document:
                continue
            if path[-1].Name != name and not _holds(path[-1], name):
                continue
            if document_name and path[-1].Document.Name != document_name:
                continue
            link = next((obj for obj in path if obj.Document is document and external(obj)), None)
            if link is not None:
                return link.Name
    return ""


def component_pick(document, document_name, name, sub, entries):
    """BUG-3687/3863: a view pick on a component whose part is in another file reaches a pick box resolved to
    that file's object ("Chamfer.Face3"), a name `document` does not have. The pick as `document` names it
    ("Hinge.Face3", or "Hinge" for a whole object), or None when the pick needs no translation."""
    if document is None or not document_name or document_name == document.Name:
        return None
    link = component_name(name, document, entries, document_name)
    if not link:
        return None
    return "%s.%s" % (link, sub) if sub else link


def component_base(params, document, entries):
    """`params` with a `base` that is a body inside another file's part named by its component instead.

    Such a pick resolves to the body in the other file. In this document its name is another body, or none; the
    facade refuses the component by name. BUG-3863: the same for each name of a `targets` list (Clearance,
    Interference on parts picked in the view).
    """
    def component_of(name):
        return component_name(name, document, entries) or name

    if isinstance(params.get("base"), str):
        base = component_of(params["base"])
        if base != params["base"]:
            return dict(params, base=base)
    targets = params.get("targets")
    if isinstance(targets, (list, tuple)) and all(isinstance(name, str) for name in targets):
        mapped = list(dict.fromkeys(component_of(name) for name in targets))
        if mapped != list(targets):
            return dict(params, targets=mapped)
    return params


def open_component(link) -> bool:
    """Show the file the part of `link` is stored in; False (with the reason shown) when that cannot be done."""
    if link is None:
        _warn(tr("Select an assembly component to open its part."))
        return False
    if not external(link):
        _warn(tr("{name} is stored in this document: double-click it to edit it in context.").format(name=link.Label))
        return False
    part = definition(link, load=False)
    document = part.Document if part is not None else None
    path = document.FileName if document is not None else _file_of(link)
    if document is None or document.Partial:  # only what the assembly shows is loaded: load the whole file
        if not os.path.isfile(path):
            _warn(tr("{name}: the file of its part is missing: {path}. Put the file back, or choose another part with "
                     "Replace component.").format(name=link.Label, path=path))
            return False
        document = FoamApp.openDocument(path)
    FoamApp.setActiveDocument(document.Name)
    FoamGui.setActiveDocument(document.Name)
    FoamGui.activateView("Gui::View3DInventor", True)  # a file loaded with the assembly has no view yet
    return True


def offer(link, message) -> bool:
    """Refuse an edit in place of a part in another file, with a button that opens the part."""
    if ASK[0] is not None:
        go = bool(ASK[0](message))
    else:  # pragma: no cover - GUI
        from PySide import QtWidgets  # noqa: PLC0415

        box = QtWidgets.QMessageBox(FoamGui.getMainWindow())
        box.setIcon(QtWidgets.QMessageBox.Information)
        box.setWindowTitle(tr("Edit in Context"))
        box.setText(message)
        button = box.addButton(tr("Open Part"), QtWidgets.QMessageBox.AcceptRole)
        box.addButton(QtWidgets.QMessageBox.Cancel)
        from .options_host import document_left  # noqa: PLC0415

        before = FoamApp.ActiveDocument  # BUG-5047
        box.exec()
        go = box.clickedButton() is button and not document_left(before)
    return open_component(link) if go else False


# ------------------------------------------------------------------ after an edit of the part


def stale_assemblies(document, saved) -> list:
    """The assemblies of `document` with a component that does not show its part as the part's file has it now."""
    found = []
    for link in document.Objects:
        if not is_occurrence(link):
            continue
        part = getattr(link, "LinkedObject", None)
        if part is None:
            stale = bool(getattr(link, linked_edit.FOLLOWED, None))
        elif part.Document is document:
            stale = False
        else:
            stale = (linked_edit.current_body(part) is not part
                     or (part.Document.Name in saved and "Touched" in link.State))
        assembly = owning_assembly(link) if stale else None
        if assembly is not None and assembly not in found:
            found.append(assembly)
    return found


def _load_edited(document) -> None:
    """A part edited while the assembly was closed is loaded with the assembly's old body only: load the whole file."""
    for link in list(document.Objects):
        part = getattr(link, "LinkedObject", None) if is_occurrence(link) else None
        if part is None or part.Document is document or not part.Document.Partial:
            continue
        if getattr(part, BODY_LABEL, None):
            FoamApp.openDocument(part.Document.FileName, True)


def refresh(document) -> None:
    """Bring the components of `document` up to date with the parts edited in other files."""
    if document is None or document.Restoring or FoamApp.ActiveDocument is not document:
        return
    if not any(is_assembly(obj) for obj in document.Objects):
        return
    try:
        from .commands import invoke  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from commands import invoke  # type: ignore[no-redef]  # noqa: PLC0415
    _load_edited(document)
    for assembly in stale_assemblies(document, _SAVED):
        invoke("CAD.ASSEMBLY.SOLVE", follow=True, assembly=assembly.Name)  # BUG-4246: no undo step of its own


class _Observer:  # pragma: no cover - GUI
    def slotFinishSaveDocument(self, document, _filename=""):  # noqa: N802 - FoamCAD observer slot name
        _SAVED.add(document.Name)

    def slotActivateDocument(self, document):  # noqa: N802
        from PySide import QtCore  # noqa: PLC0415

        name = document.Name
        QtCore.QTimer.singleShot(0, lambda: refresh(FoamApp.listDocuments().get(name)))


def install():  # pragma: no cover - GUI
    if _OBSERVER[0] is None:
        _OBSERVER[0] = _Observer()
        FoamApp.addDocumentObserver(_OBSERVER[0])
