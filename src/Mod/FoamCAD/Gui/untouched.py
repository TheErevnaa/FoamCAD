# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5113: whether a model FoamCAD has just made is still untouched.

FoamCAD names a new model, writes its project record and adds its scene. Each step sets the document's changed mark
(``Gui.Document.Modified``, the "*"), in no fixed order, and none is an edit. Only this module takes that mark back,
and only when the document was unmarked as the step began, so an edit made before or between the steps keeps it."""

from __future__ import annotations

from contextlib import contextmanager

_AWAITED: dict = {}  # document name -> the mark as its last transaction opened (None: none has opened yet)


def _gui_document(name):  # pragma: no cover - GUI
    import FoamApp
    import FoamGui

    return FoamGui.getDocument(name) if name in FoamApp.listDocuments() else None


def _marked(name):
    gui = _gui_document(name)
    return None if gui is None else bool(gui.Modified)


def _unmark(name):
    gui = _gui_document(name)
    if gui is not None:
        gui.Modified = False


@contextmanager
def own_step(name):
    """FoamCAD's own change to document *name*, made within this block."""
    before = _marked(name)
    try:
        yield
    finally:
        if before is False:
            _unmark(name)


def await_command(name):
    """FoamCAD's own command for document *name* is about to be sent. It may wait in the queue while the user works,
    so what counts is the mark when its transaction opens (`transaction_opened`), not now."""
    _AWAITED[name] = None


def transaction_opened(name):
    if name in _AWAITED:
        _AWAITED[name] = _marked(name)


def command_done(name, own=True):
    """The awaited command ended, in the same turn as its transaction; *own* False: leave the mark as it is."""
    if _AWAITED.pop(name, None) is False and own:
        _unmark(name)
