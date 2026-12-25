# SPDX-License-Identifier: LGPL-2.1-or-later
"""Per-document view state that dies with its document (BUG-2576).

The view effects (zebra, curvature map, analysis overlays, deviation map...) kept their display in a module-level
dict keyed by document name. Nothing dropped it when the document closed, so a new document that reused the name
(``Unnamed`` makes that ordinary) found the old display, and clearing it called ``findChild`` on face branches of
the closed document's view providers: freed memory, an access violation in _coin.pyd.

Two rules fix the class:

* `KeyedStore` drops an entry when its document closes (an App document observer), and again on any read whose
  document is no longer the live one of that name (identity, as `commands.session` does: a reopened file is a new
  Document object, and the dead one is never asked anything). Dropping calls the owner's `on_drop`, which takes
  the effect out of the scene.
* `hold` / `release`: a node found through an SoPath (a face set, its parent) is wrapped without a Coin reference
  of its own, unlike ``ViewObject.RootNode`` or ``getSceneGraph()``. A display that keeps such a node holds a
  reference until it lets go, so taking the effect out can never walk freed memory, even after the view provider
  is gone.
"""

from __future__ import annotations

_STORES: list = []  # every KeyedStore, for the close observer
_OBSERVER: list = []


def hold(node):
    """Take a Coin reference on *node* (returned); pair with `release`."""
    if node is not None:
        node.ref()
    return node


def release(*nodes) -> None:
    for node in nodes:
        if node is not None:
            node.unref()


def _live(name):
    """The open App document called *name*, or None."""
    try:
        import FoamApp  # noqa: PLC0415
    except ImportError:  # plain CPython (unit tests): no documents to check against
        return None
    return FoamApp.listDocuments().get(name)


class _Observer:
    def slotDeletedDocument(self, doc):  # noqa: N802 - FoamCAD observer slot name
        try:
            name = doc.Name
        except Exception:  # noqa: BLE001
            return
        for store in list(_STORES):
            store.closed(name)


def _install() -> None:
    if _OBSERVER:
        return
    try:
        import FoamApp  # noqa: PLC0415
    except ImportError:  # plain CPython
        return
    _OBSERVER.append(_Observer())
    FoamApp.addDocumentObserver(_OBSERVER[0])


def _name_of(key):
    return key[0] if isinstance(key, tuple) else key


class KeyedStore:
    """{document name, or (document name, ...) -> entry}; an entry never outlives its document.

    *on_drop(key, entry)* undoes an entry dropped because its document closed or was replaced; it is not called
    by `pop`, whose caller undoes the entry itself.
    """

    def __init__(self, on_drop=None):
        self._entries = {}  # key -> (App document or None, entry)
        self._on_drop = on_drop
        _STORES.append(self)

    def __setitem__(self, key, entry):
        _install()
        self._entries[key] = (_live(_name_of(key)), entry)

    def _fresh(self, key) -> bool:
        """False (and the entry dropped) when the key's document is not the one the entry was made in."""
        document, _entry = self._entries[key]
        if document is None or _live(_name_of(key)) is document:
            return True
        self._drop(key)
        return False

    def _drop(self, key):
        _document, entry = self._entries.pop(key)
        if self._on_drop is not None:
            try:
                self._on_drop(key, entry)
            except Exception:  # noqa: BLE001 - a close must not fail on one effect
                pass

    def get(self, key, default=None):
        if key in self._entries and self._fresh(key):
            return self._entries[key][1]
        return default

    def __contains__(self, key) -> bool:
        return key in self._entries and self._fresh(key)

    def pop(self, key, default=None):
        if key in self._entries and self._fresh(key):
            return self._entries.pop(key)[1]
        return default

    def keys(self) -> list:
        return [k for k in list(self._entries) if k in self._entries and self._fresh(k)]

    def closed(self, name) -> None:
        """The App document *name* closed: drop its entries."""
        for key in [k for k in self._entries if _name_of(k) == name]:
            self._drop(key)


def belong(form, close, title=None):  # pragma: no cover - requires a GUI session
    """F-12-16: *form* belongs to the document in front now. When another one comes to the front, or its own closes,
    ``close()`` runs, as Cancel does, and the status bar says so. Returns ``left()``, which a commit asks first: True
    (and the form closed) when that document is not in front.

    Looked at once the change is over, and not during an agent's view call (BUG-4927), as in ``sketch_text_dialog``.
    """
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from PySide import QtCore  # noqa: PLC0415

    from .i18n import tr  # noqa: PLC0415
    from .native_tasks import in_command  # noqa: PLC0415
    from .statusbar import say  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    if document is None:
        return lambda: False
    label, title, ended = document.Label, title or form.windowTitle().replace("[*]", ""), []

    def left():
        if ended or FoamApp.ActiveDocument is document:
            return bool(ended)
        end()
        close()
        say(tr("{form} was closed: it belongs to {document}. Nothing was applied.").format(form=title, document=label), 8000)
        return True

    def look():
        try:
            if not ended and form.isVisible() and not in_command():
                left()
        except RuntimeError:  # deleted with its window
            end()

    class Watch:
        def slotActivateDocument(self, _document):  # noqa: N802 - FoamCAD API
            QtCore.QTimer.singleShot(0, look)

        slotDeletedDocument = slotActivateDocument  # noqa: N815 - FoamCAD API

    watch = Watch()

    def end(*_args):
        if not ended:
            ended.append(True)
            FoamGui.removeDocumentObserver(watch)

    FoamGui.addDocumentObserver(watch)
    form.destroyed.connect(end)
    if hasattr(form, "finished"):
        form.finished.connect(end)
    return left
