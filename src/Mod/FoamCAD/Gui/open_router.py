# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P7-NAT: route files dropped on the main window by extension (ledger NF-001, NF-007, NF-008).

* FoamCAD documents (``.foamcad``, ``.FCStd``) go to P6's stepped open (``open_session.open_from_gui``); when the
  stepped driver declines (stepping off, file already open) the stock ``FoamApp.openDocument`` runs, as before.
* Foreign model formats (STEP, IGES, BREP, STL, OBJ, glTF) become the facade op ``DOC.IMPORT.*`` with the import
  defaults, so the read runs in the pool instead of the stock importer blocking the GUI thread.
* Anything else (DXF, SVG, IFC, ...) goes to the stock ``FoamApp.openDocument``, as before. A drop with no foreign model
  file is not consumed at all, so the stock handler and P6's hook see it unchanged.

``route(paths)`` is pure and checkable in plain CPython. ``install_open_router()`` puts a Python event filter on the
main window that handles ``QEvent.Drop`` when the drop carries at least one routable file.
"""

from __future__ import annotations

import os
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: lower-case suffix -> facade op
IMPORT_OPS = {
    ".step": "DOC.IMPORT.STEP", ".stp": "DOC.IMPORT.STEP",
    ".iges": "DOC.IMPORT.IGES", ".igs": "DOC.IMPORT.IGES",
    ".brep": "DOC.IMPORT.BREP", ".brp": "DOC.IMPORT.BREP",
    ".stl": "DOC.IMPORT.STL", ".obj": "DOC.IMPORT.OBJ",
    ".glb": "DOC.IMPORT.GLTF", ".gltf": "DOC.IMPORT.GLTF",
    ".ply": "DOC.IMPORT.MESH", ".3mf": "DOC.IMPORT.MESH",
}
NATIVE_SUFFIXES = (".foamcad", ".fcstd")

FILTER_NAME = "FoamCADOpenRouter"


def classify(path: str) -> str:
    """'native' (a FoamCAD document), 'import' (a foreign model format) or 'other'."""
    suffix = os.path.splitext(path)[1].lower()
    if suffix in NATIVE_SUFFIXES:
        return "native"
    return "import" if suffix in IMPORT_OPS else "other"


def route(paths):
    """[(path, kind, op)] for every path; ``op`` is the DOC.IMPORT.* op for kind 'import', else ''."""
    return [(p, classify(p), IMPORT_OPS.get(os.path.splitext(p)[1].lower(), "")) for p in paths]


def consumes(paths) -> bool:
    """Whether the router takes the drop: at least one foreign file, so the stock importer must not see it."""
    return any(kind == "import" for _p, kind, _op in route(paths))


def open_paths(paths) -> int:
    """Open every routed path; returns how many were handled."""
    import FoamApp  # noqa: PLC0415

    handled = 0
    for path, kind, op in route(paths):
        if kind == "native":
            try:
                from .open_session import open_from_gui, request_state, take_request  # noqa: PLC0415
            except ImportError:  # pragma: no cover - FoamCAD's flat module path
                from open_session import open_from_gui, request_state, take_request  # type: ignore[no-redef]  # noqa: PLC0415
            if not open_from_gui(path):
                FoamApp.openDocument(path)
            elif request_state(path) == "failed":  # BUG-4907: refused at once, open in another tab
                _say_refused(take_request(path)[2])
            else:
                _report_failure(path)
            handled += 1
        elif kind == "import":
            import_file(path, op)
            handled += 1
        else:
            FoamApp.openDocument(path)
            handled += 1
    return handled


def _report_failure(path):  # pragma: no cover - GUI
    """F-1-9: the open is only queued; when it fails later, say so as src/Gui/SteppedOpen.cpp does for its own."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from PySide6 import QtCore, QtWidgets  # noqa: PLC0415

    try:
        from .open_session import request_state, take_request  # noqa: PLC0415
    except ImportError:  # FoamCAD's flat module path
        from open_session import request_state, take_request  # type: ignore[no-redef]  # noqa: PLC0415
    state = request_state(path)
    if state == "pending":
        QtCore.QTimer.singleShot(50, lambda: _report_failure(path))
    elif state == "failed":
        reason = take_request(path)[2]
        FoamApp.Console.PrintError("Cannot open '%s': %s\n" % (path, reason))
        words = QtCore.QCoreApplication.translate
        QtWidgets.QMessageBox.critical(
            FoamGui.getMainWindow(), words("QObject", "Cannot open file"),
            words("QObject", "Opening %1 failed: %2").replace("%1", path).replace("%2", reason))


def _say_refused(reason):  # pragma: no cover - GUI
    try:
        from .statusbar import user_error  # noqa: PLC0415
    except ImportError:  # FoamCAD's flat module path
        from statusbar import user_error  # type: ignore[no-redef]  # noqa: PLC0415
    user_error("[FoamCAD] %s\n" % reason)


def dialog_filter() -> str:
    exts = " ".join("*" + e for e in sorted(IMPORT_OPS))
    return ("All supported (*.foamcad *.FCStd %s);;FoamCAD documents (*.foamcad *.FCStd);;"
            "Model files (%s);;All files (*)" % (exts, exts))


def open_dialog():  # pragma: no cover - GUI
    """Std_Open / Std_Import from FoamCAD's own call sites: one file dialog, then ``open_paths``."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    try:
        from .options_host import document_left, file_dialog
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import document_left, file_dialog  # type: ignore[no-redef]
    before = FoamApp.ActiveDocument
    paths = [str(p) for p in file_dialog("open_many", FoamGui.getMainWindow(), tr("Open"), dialog_filter(), key="cad",
                                         any_document=True)]
    if consumes(paths) and document_left(before):  # BUG-5047: a model file goes into the active document
        return 0
    return open_paths(paths)


def import_file(path: str, op: str):
    """Import `path` with the op's default options into the active document (a new project when there is none)."""
    import FoamApp  # noqa: PLC0415

    try:
        from .commands import invoke_then  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands import invoke_then  # type: ignore[no-redef]  # noqa: PLC0415
    if FoamApp.ActiveDocument is None:
        FoamApp.newDocument(os.path.splitext(os.path.basename(path))[0] or "Unnamed")
    return invoke_then(op, _imported(path, FoamApp.ActiveDocument.Name), path=path)


def _imported(path, doc_name="", frame=None):
    def done(result):
        try:
            import FoamApp  # noqa: PLC0415

            if result is not None and not (result.succeeded or result.needs_review):
                FoamApp.Console.PrintWarning("[FoamCAD] import of %s did not succeed\n" % path)
                return
        except Exception:  # noqa: BLE001 - a courtesy message
            pass
        if doc_name:
            # BUG-2760: an import is framed together with what the document already shows, once it is drawn
            fit = frame
            if fit is None:
                try:
                    from .native_calls import frame as fit  # noqa: PLC0415
                except ImportError:  # pragma: no cover - FoamCAD's flat module path
                    from native_calls import frame as fit  # type: ignore[no-redef]  # noqa: PLC0415
            fit(doc_name, always=True)

    return done


def _urls(mime):
    return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]


def install_open_router():  # pragma: no cover - GUI
    """Install the main-window drop filter once; returns it (None without a main window)."""
    import FoamGui  # noqa: PLC0415

    try:
        from PySide import QtCore  # noqa: PLC0415
    except ImportError:
        from PySide6 import QtCore  # type: ignore[no-redef]  # noqa: PLC0415
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    existing = window.findChild(QtCore.QObject, FILTER_NAME)
    if existing is not None:
        return existing

    class _DropFilter(QtCore.QObject):
        def eventFilter(self, obj, event):  # noqa: N802 - Qt API
            if event.type() != QtCore.QEvent.Drop or not event.mimeData().hasUrls():
                return False
            paths = _urls(event.mimeData())
            try:  # BUG-1042: into an assembly, a part file becomes a component (Shift: loose bodies as before)
                from . import assembly_drop  # noqa: PLC0415
            except ImportError:  # pragma: no cover - FoamCAD's flat module path
                import assembly_drop  # type: ignore[no-redef]  # noqa: PLC0415
            shift = bool(event.keyboardModifiers() & QtCore.Qt.ShiftModifier)
            if assembly_drop.wants(paths, shift):
                event.acceptProposedAction()
                point = assembly_drop.drop_point(obj, event)
                QtCore.QTimer.singleShot(0, lambda: assembly_drop.drop_into_assembly(paths, point, shift))
                return True
            if not consumes(paths):
                return False  # native documents and unknown files: the stock handler (and P6's hook) run
            event.acceptProposedAction()
            # After the drop returns: the import must not run inside the drag-and-drop loop.
            QtCore.QTimer.singleShot(0, lambda: open_paths(paths))
            return True

    flt = _DropFilter(window)
    flt.setObjectName(FILTER_NAME)
    window.installEventFilter(flt)
    return flt
