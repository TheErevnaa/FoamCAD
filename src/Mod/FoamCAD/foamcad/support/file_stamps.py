# SPDX-License-Identifier: LGPL-2.1-or-later
"""Whether the file of an open document is still the one this window read or wrote (F-1-4, F-26-3).

Two windows can have one file open, or a new model of the same name, and a file can arrive or change from outside. For
each document two stamps (size, time and a mark of the content) are kept: of the file as it was when the document got its name (`changed`:
a save would replace what somebody else wrote since), and of the file the model was read from or last saved to
(`base`: a worker that writes a save starts from it, so a changed file would become part of this window's model).
"""

from __future__ import annotations

import hashlib
import os
import re
import struct

from . import open_files

_NAMED: dict[str, tuple] = {}  # document name -> (path, stamp)
_BASE: dict[str, tuple] = {}
_LEFT: dict[str, tuple] = {}  # what _NAMED held before the last change of name, for a Save As that fails
_OBSERVER: list = []
#: The window's own test whether a document differs from its file (Gui/save_driver.py sets it); None without a window.
edited_in_window = None


def stamp(path):
    """(size, time, mark of the content) of the file at *path*, or None when there is none."""
    try:
        found = os.stat(path)
    except (OSError, ValueError):
        return None
    return found.st_size, found.st_mtime_ns, _mark(path, found.st_size)


def _mark(path, size) -> str:
    """A hash of the archive's table of contents, which has the CRC of every entry: cheap for a file of any size. Of
    the end of the file when it is no archive; "" when it cannot be read now."""
    try:
        with open(path, "rb") as file:
            file.seek(max(0, size - 65557))     # the end record with the longest comment
            data = file.read()
            at = data.rfind(b"PK\x05\x06")
            if 0 <= at <= len(data) - 22:
                length, start = struct.unpack_from("<LL", data, at + 12)
                if start + length <= size:      # not so in an archive over 4 GB: its end has to do
                    file.seek(start)
                    data = file.read(length) + data[at:]
    except (OSError, ValueError):
        return ""
    return hashlib.sha256(data).hexdigest()


def same(one, other) -> bool:
    """Whether two stamps are of one content. The time decides only when a file could not be read: a cloud or network
    folder changes it by itself, and a copy put back can have the old one."""
    if one is None or other is None:
        return one is other
    if one[2] and other[2]:
        return (one[0], one[2]) == (other[0], other[2])
    return one[:2] == other[:2]


def written(document) -> None:
    """The file of *document* holds its model now: this window has just read or written it."""
    path = str(getattr(document, "FileName", "") or "")
    _NAMED[document.Name] = _BASE[document.Name] = (path, stamp(path))
    _LEFT.pop(document.Name, None)


def accept(document) -> None:
    """The user (or the agent) wants the file replaced as it is now."""
    path = str(getattr(document, "FileName", "") or "")
    _NAMED[document.Name] = (path, stamp(path))


def changed(document) -> bool:
    """Whether somebody else wrote the document's file since it was named, opened or saved in this window."""
    path, known = _NAMED.get(document.Name, ("", None))
    if not path or path != str(getattr(document, "FileName", "") or ""):
        return False
    now = stamp(path)
    return now is not None and not same(now, known)


def never_had_file(document) -> bool:
    """Whether the document has a name but was neither read from a file nor saved (a new model of a project)."""
    return _NAMED.get(document.Name, ("", ()))[1] is None and document.Name not in _BASE


def _renamed(document) -> None:
    """The document has another file name; one that gets its old name back (a Save As failed) keeps the old stamp."""
    path = str(getattr(document, "FileName", "") or "")
    old, left = _NAMED.get(document.Name, ("", None)), _LEFT.get(document.Name)
    if path != old[0]:
        _LEFT[document.Name] = old
        if left is not None and left[0] == path:
            _NAMED[document.Name] = left
            return
    accept(document)


def base(document):
    """(path, stamp) of the file the model was read from or last saved to; ("", None) without one; None when the
    document is not followed (it was open before `install`)."""
    name = getattr(document, "Name", "")
    return _BASE.get(name, ("", None) if name in _NAMED else None)


def unsaved(document) -> bool:
    """Whether the open document has edits its file does not hold (without a window: objects to be recomputed)."""
    if edited_in_window is not None:
        return bool(edited_in_window(document))
    return any("Touched" in (getattr(o, "State", ()) or ()) for o in getattr(document, "Objects", ()))


def refusal(document) -> str:
    """Why the document's own file is not written over by a save nobody can be asked about, or ""."""
    if not changed(document):
        return ""
    return (f"{os.path.basename(document.FileName)} was changed on disk by another program or window since it was "
            "opened here, so it is not saved over; save under another file name, or open the file again")


def free_path(path, taken=os.path.exists) -> str:
    """*path*, or the next name that is free: Design_00 -> Design_01, Part -> Part_01."""
    stem, suffix = os.path.splitext(path)
    match = re.search(r"\d+$", stem)
    digits = match.group() if match else "00"
    head = stem[:match.start()] if match else stem + "_"
    number = int(digits)
    while taken(path):
        number += 1
        path = "%s%0*d%s" % (head, len(digits), number, suffix)
    return path


def take_free_name(document) -> str:
    """The file and label of a model that was never saved, after its name was taken by somebody else: the next free
    one, set here. "" when nothing changed."""
    path = str(document.FileName or "")
    free = free_path(path, lambda p: os.path.exists(p) or bool(open_files.refusal(p, document)))
    if free == path:
        return ""
    own_label = document.Label == _title(path)
    document.FileName = free
    if own_label:
        document.Label = _title(free)
    return free


def _title(path) -> str:
    return os.path.splitext(os.path.basename(path))[0]


class _Observer:
    def slotCreatedDocument(self, document):  # noqa: N802 - FoamCAD observer slot names
        _NAMED[document.Name] = ("", None)
        _BASE.pop(document.Name, None)
        _LEFT.pop(document.Name, None)

    def slotDeletedDocument(self, document):  # noqa: N802
        for table in (_NAMED, _BASE, _LEFT):
            table.pop(document.Name, None)

    def slotChangedDocument(self, document, prop):  # noqa: N802
        if prop == "FileName":
            _renamed(document)
        if document.Restoring and _NAMED.get(document.Name, ("",))[0]:
            # The model is read from the file it was named after just before; that name is not reported again, but
            # the file's own properties are, the Uid always.
            _BASE[document.Name] = _NAMED[document.Name]

    def slotFinishSaveDocument(self, document, filename=""):  # noqa: N802
        if filename and os.path.normcase(os.path.abspath(filename)) == os.path.normcase(
                os.path.abspath(document.FileName or ".")):
            written(document)


def install(app) -> None:
    """Follow every document of *app* (the FoamApp module); safe to call again."""
    if not _OBSERVER:
        _OBSERVER.append(_Observer())
        app.addDocumentObserver(_OBSERVER[0])


__all__ = ["accept", "base", "changed", "free_path", "install", "never_had_file", "refusal", "same", "stamp", "take_free_name", "unsaved",
           "written"]
