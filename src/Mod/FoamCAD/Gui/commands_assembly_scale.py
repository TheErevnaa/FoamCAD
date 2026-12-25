# SPDX-License-Identifier: LGPL-2.1-or-later
"""Large assemblies from the ribbon (AS-8 / UX-0.9): Lightweight, Suppress component, Large mode.

Every change goes through CAD.ASSEMBLY.LIGHTWEIGHT / SUPPRESS.COMPONENT / LARGE_MODE (one undo step
each). The large-mode notice is shown in the status-bar prompt zone through ``statusbar.user_warning``
(the existing notification path, not changed here) and, while the mode is on, as a small
mouse-transparent label over the 3D view so it stays visible and never blocks picking.
"""

from __future__ import annotations

import time

import FoamApp
import FoamGui

from foamcad.cad import assembly_scale

try:
    from .commands_assembly import (_AssemblyCommand, _execute, _picked_path_objects, _run_async, resolve_assembly,
                                    when_done)
    from .options_host import OptionField, name_target, show_options
    from . import assembly_ui
except ImportError:  # pragma: no cover - standalone adapter audits
    from commands_assembly import (_AssemblyCommand, _execute, _picked_path_objects, _run_async, resolve_assembly,
                                   when_done)
    from options_host import OptionField, name_target, show_options
    import assembly_ui
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

LIGHT = "Lightweight (bounding box)"
EXACT = "Exact shape"
SELECTED = "Selected components"
ALL = "All components"
BANNER_NAME = "FoamCADLargeModeBanner"


def _occurrences_in(assembly, selection):
    """Selected occurrences of *assembly*, nested ones included (what the facade accepts)."""
    members = {obj.Name for obj in assembly_scale.occurrences(assembly)}
    return [obj for obj in selection if getattr(obj, "Name", None) in members]


# ------------------------------------------------------------------ the notice

def _active_view_widget():
    # BUG-2533: the active 3D view's own widget, not QMdiArea.activeSubWindow(): PySide keeps every wrapper
    # that call returns as a child of the area's wrapper, so each closed view left a dead window behind.
    try:
        view = FoamGui.ActiveDocument.ActiveView
        return view.graphicsView() if hasattr(view, "graphicsView") else None
    except (AttributeError, RuntimeError):
        return None


def show_banner(text):
    """Pin *text* over the active 3D view (mouse-transparent); an empty text removes it."""
    from PySide import QtCore, QtWidgets  # noqa: PLC0415

    host = _active_view_widget()
    if host is None:
        return None
    label = host.findChild(QtWidgets.QLabel, BANNER_NAME)
    if not text:
        if label is not None:
            label.hide()
            label.deleteLater()
        return None
    if label is None:
        label = QtWidgets.QLabel(host)
        label.setObjectName(BANNER_NAME)
        label.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        label.setWordWrap(True)
        label.setStyleSheet("QLabel { background: rgba(255, 236, 179, 235); color: #3b2f00; "
                            "border: 1px solid #b38600; padding: 4px 8px; }")
    label.setText(text)
    label.setFixedWidth(max(240, min(host.width() - 24, 420)))
    label.adjustSize()
    label.move(12, 12)
    label.show()
    label.raise_()
    return label


def announce(assembly):
    """The notice of *assembly*'s large mode, in the status bar prompt and over the view."""
    notice = assembly_scale.large_mode_notice(assembly)
    if notice:
        try:
            from .statusbar import user_warning  # noqa: PLC0415
        except ImportError:  # pragma: no cover - standalone adapter audits
            from statusbar import user_warning  # noqa: PLC0415
        user_warning("[FoamCAD] " + notice + "\n")
    show_banner(notice)
    return notice


class _LargeModeNotice:
    """Gui document observer: re-shows the banner when a document with large mode on is activated."""

    def slotActivateDocument(self, view_document):  # noqa: N802 - FoamCAD API
        try:
            document = view_document.Document
            text = ""
            for obj in document.Objects:
                if obj.TypeId == "Assembly::AssemblyObject":
                    text = assembly_scale.large_mode_notice(obj)
                    if text:
                        break
        except (AttributeError, RuntimeError):
            return
        from PySide import QtCore  # noqa: PLC0415

        QtCore.QTimer.singleShot(0, lambda: show_banner(text))


_OBSERVER = []


def install_large_mode_notice():  # pragma: no cover - GUI
    if not _OBSERVER:
        _OBSERVER.append(_LargeModeNotice())
        FoamGui.addDocumentObserver(_OBSERVER[0])
    return _OBSERVER[0]


# ------------------------------------------------------- progress while a large file opens (BUG-1661)
#
# FoamCAD restores a document in one native call on the GUI thread. While it runs nothing paints and no input
# is delivered, so a 10,000-component assembly looked hung for a minute. The restore reports each object it
# creates to the document observers (still on the GUI thread, between native steps), which is enough to:
#   * paint a determinate progress bar (``repaint``, not ``update``: no event loop runs) with the elapsed time
#     and the object count the file's own Document.xml announces;
#   * notice a cancel without the event loop: Esc (or the left button over the Cancel button) read from the
#     operating system's key state, acknowledged by repainting the bar at once.
# What cannot be done from here: stop the native restore itself (an observer's exception is reported, never
# propagated, and no stock API aborts it). Cancel is therefore acknowledged within one observer step and the
# document is closed once the native call has returned (KNOWN_ISSUES: native restore cannot be interrupted).
#
# Events ARE pumped while the restore runs (a 0 ms timer fires inside it, and Esc key events arrive), so the end
# of the call cannot be read off the event loop: closing the document from such a timer closed it under the
# open call and crashed the process (access violation, probe_open_esc.py, run C2). File > Open and
# ``FoamGui.open`` hold a wait cursor for the whole call (``Gui::WaitCursor``); the close waits for that
# cursor to go, for the restore flag to clear and for the observer to be silent for CLOSE_QUIET_S. An open without
# a wait cursor (``FoamApp.openDocument`` from a script) gets the progress bar only: no Cancel, no key polling.

#: Files announcing at least this many objects get the progress bar.
LARGE_OPEN_OBJECTS = 500
#: Repaint and key poll interval while restoring (seconds).
PROGRESS_STEP_S = 0.04
#: A cancelled open is closed only after this long without a new object and without a wait cursor.
CLOSE_QUIET_S = 0.5
#: Read-back of the last (or running) large open for the live checks.
OPEN_STATE = {}
_OPEN_SESSIONS = {}
# A PySide timer may weakly hold a bound non-QObject method. Keep its owner
# alive after native deletion removes the document-name session entry.
_OPEN_FINISHING = {}
_CHECKED = set()
_PROGRESS = []


def announced_objects(path):
    """Object count announced by the ``<Objects Count="N">`` element of a saved document's Document.xml (0: unknown)."""
    import re  # noqa: PLC0415
    import zipfile  # noqa: PLC0415

    from foamcad.publish.foammesh_container import FoamCadFileError, open_document_zip  # noqa: PLC0415 - F10

    try:
        with open_document_zip(path) as archive, archive.open("Document.xml") as stream:
            seen = b""
            while len(seen) < 8 * 1024 * 1024:
                chunk = stream.read(65536)
                if not chunk:
                    break
                seen += chunk
                match = re.search(rb'<Objects Count="(\d+)"', seen)
                if match:
                    return int(match.group(1))
                seen = seen[-64:]
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, FoamCadFileError):
        pass
    return 0


def _key_down(code):
    try:
        import ctypes  # noqa: PLC0415

        return bool(ctypes.windll.user32.GetAsyncKeyState(code) & 0x8000)
    except (AttributeError, OSError, ImportError):
        return False


class _OpenSession:
    def __init__(self, document, total):
        from PySide import QtCore, QtWidgets  # noqa: PLC0415

        self.name = document.Name
        self.document = document  # identity only: never dereference after native close
        self.path = document.FileName
        self.total = total
        self.count = 0
        self.cancelled = False
        self.started = time.perf_counter()
        self.last = 0.0
        self.esc_armed = not _key_down(0x1B)  # an Esc already held when the open began is not a cancel
        self.cancellable = QtWidgets.QApplication.overrideCursor() is not None  # Gui::WaitCursor: File > Open
        self.last_tick = time.perf_counter()
        self.quiet_since = None
        self.widget = self.bar = self.label = self.button = None
        self.button_rect = None
        window = FoamGui.getMainWindow()
        if window is not None:
            box = QtWidgets.QWidget(window.statusBar())
            box.setObjectName("FoamCADOpenProgress")
            layout = QtWidgets.QHBoxLayout(box)
            layout.setContentsMargins(4, 0, 4, 0)
            self.label = QtWidgets.QLabel(box)
            self.label.setObjectName("FoamCADOpenProgressLabel")
            self.bar = QtWidgets.QProgressBar(box)
            self.bar.setObjectName("FoamCADOpenProgressBar")
            self.bar.setRange(0, max(1, total))
            self.bar.setFixedWidth(220)
            self.button = QtWidgets.QPushButton(tr("Cancel"), box)
            self.button.setObjectName("FoamCADOpenProgressCancel")
            self.button.setVisible(self.cancellable)
            for widget in (self.label, self.bar, self.button):
                layout.addWidget(widget)
            window.statusBar().addPermanentWidget(box)
            self.widget = box
            self._paint()
            box.show()
            self._repaint()
            if self.cancellable:
                origin = self.button.mapToGlobal(QtCore.QPoint(0, 0))
                self.button_rect = (origin.x(), origin.y(), self.button.width(), self.button.height())
        OPEN_STATE.clear()
        OPEN_STATE.update(session_id=id(self), path=self.path, total=total, count=0, shown=self.widget is not None, cancelled=False,
                          cancellable=self.cancellable,
                          finished=False, started=self.started, shown_at=time.perf_counter(),
                          button_rect=self.button_rect)
        _OPEN_SESSIONS[self.name] = self
        _OPEN_FINISHING[id(self)] = self
        # Runs when the call returns to the event loop, i.e. when the restore has finished.
        QtCore.QTimer.singleShot(0, self.finish)

    def _paint(self):
        elapsed = time.perf_counter() - self.started
        if self.cancelled:
            text = tr("Cancelling document restore (%.0f s)") % elapsed
        else:
            text = tr("Opening %s: %d of %d objects, %.0f s.%s") % (
                self.name, self.count, self.total, elapsed, tr(" Esc cancels.") if self.cancellable else "")
        if self.label is not None:
            self.label.setText(text)
            self.bar.setValue(min(self.count, self.total))

    def _repaint(self):
        if self.widget is not None:
            self.widget.repaint()
            self.label.repaint()
            self.bar.repaint()

    def _cancel_pressed(self):
        from PySide import QtCore as _QtCore, QtGui as _QtGui  # noqa: PLC0415

        if not self.cancellable:
            return False

        # The key state is global: only the foreground application may cancel (Esc typed in another window must not).
        if _QtGui.QGuiApplication.applicationState() != _QtCore.Qt.ApplicationActive:
            return False
        # Qt's activation state can be stale while native restore blocks its
        # event loop. Never cancel for a key/click sent to another application.
        try:
            import ctypes
            user32 = ctypes.windll.user32
            user32.GetForegroundWindow.restype = ctypes.c_void_p
            if int(user32.GetForegroundWindow() or 0) != int(FoamGui.getMainWindow().winId()):
                return False
        except AttributeError:  # non-Windows: _key_down is unavailable too
            pass
        if not self.esc_armed:
            self.esc_armed = not _key_down(0x1B)
            return False
        if _key_down(0x1B):
            return True
        if self.button is not None and _key_down(0x01):
            from PySide import QtCore, QtGui  # noqa: PLC0415

            origin = self.button.mapToGlobal(QtCore.QPoint(0, 0))
            cursor = QtGui.QCursor.pos()
            hit = QtCore.QRect(origin, self.button.size()).contains(cursor)
            OPEN_STATE['last_button_hit'] = dict(
                rect=(origin.x(), origin.y(), self.button.width(), self.button.height()),
                cursor=(cursor.x(), cursor.y()), hit=hit)
            return hit
        return False

    def tick(self):
        self.count += 1
        now = time.perf_counter()
        self.last_tick = now
        self.quiet_since = None
        if now - self.last < PROGRESS_STEP_S and self.count < self.total:
            return
        self.last = now
        newly = False
        if not self.cancelled and self._cancel_pressed():
            self.cancelled = newly = True
            OPEN_STATE["cancel_seen"] = now
            # Native code polls between restored objects/files. Request a stop;
            # throwing from this Python observer would be swallowed by FoamCAD.
            FoamApp.Base.ProgressIndicator().cancel()
            OPEN_STATE["native_abort_requested"] = True
        self._paint()
        self._repaint()
        OPEN_STATE.update(count=self.count, cancelled=self.cancelled, last_paint=time.perf_counter())
        if newly:
            OPEN_STATE["cancel_painted"] = time.perf_counter()

    def finish(self):
        from PySide import QtCore, QtWidgets  # noqa: PLC0415

        # Events run inside the open call, so this timer can fire before the call has returned: wait it out.
        try:
            restoring = FoamApp.getDocument(self.name).Restoring
        except (KeyError, RuntimeError, ValueError, NameError):
            restoring = False
        now = time.perf_counter()
        busy = restoring or QtWidgets.QApplication.overrideCursor() is not None or now - self.last_tick < CLOSE_QUIET_S
        if busy:
            self.quiet_since = None
        elif self.quiet_since is None:
            self.quiet_since = now
        if busy or now - self.quiet_since < 0.2:
            QtCore.QTimer.singleShot(100, self.finish)
            return
        if _OPEN_SESSIONS.get(self.name) is self:
            _OPEN_SESSIONS.pop(self.name, None)
        if self.widget is not None:
            self.widget.hide()
            self.widget.deleteLater()
            self.widget = None
        _OPEN_FINISHING.pop(id(self), None)
        if OPEN_STATE.get("session_id") != id(self):
            return  # a replacement open owns the public progress record
        elapsed = time.perf_counter() - self.started
        OPEN_STATE.update(count=self.count, finished=True, elapsed_s=elapsed, cancelled=self.cancelled)
        if self.cancelled:
            try:
                # Native open cleanup owns removal. A later document may reuse
                # this name before this deferred timer completes. Never close it.
                OPEN_STATE["closed"] = FoamApp.listDocuments().get(self.name) is not self.document
                if not OPEN_STATE["closed"]:
                    OPEN_STATE["close_error"] = "native cancellation left the original document open"
            except Exception as exc:  # noqa: BLE001 - leave the document if it cannot be closed
                OPEN_STATE["closed"] = False
                OPEN_STATE["close_error"] = str(exc)
            try:
                from .statusbar import user_warning  # noqa: PLC0415
            except ImportError:  # pragma: no cover - standalone adapter audits
                from statusbar import user_warning  # noqa: PLC0415
            if OPEN_STATE.get("closed"):
                user_warning(tr("[FoamCAD] Open cancelled: %s was closed after %d of %d objects loaded in %.0f s.\n")
                             % (self.path or self.name, self.count, self.total, elapsed))
            else:
                user_warning(tr("[FoamCAD] Cancellation did not remove %s. Close it before retrying.\n")
                             % (self.path or self.name))


class _OpenProgress:
    """App document observer: starts a session for the first object of a large file being restored."""

    def slotCreatedObject(self, obj):  # noqa: N802 - FoamCAD API
        try:
            document = obj.Document
            session = _OPEN_SESSIONS.get(document.Name)
            if session is None:
                if not document.Restoring or not document.FileName or document.Name in _CHECKED:
                    return
                _CHECKED.add(document.Name)
                # BUG-4488: a stepped open shows its own progress; skip the Document.xml scan
                stepped = getattr(document, "isRestoringStepped", None)
                if stepped is not None and stepped():
                    return
                total = announced_objects(document.FileName)
                if total < LARGE_OPEN_OBJECTS:
                    return
                session = _OpenSession(document, total)
            session.tick()
        except (AttributeError, RuntimeError, ReferenceError):
            return

    def slotDeletedDocument(self, document):  # noqa: N802 - FoamCAD API
        try:
            _CHECKED.discard(document.Name)
            session = _OPEN_SESSIONS.get(document.Name)
            if session is not None and session.document is document:
                _OPEN_SESSIONS.pop(document.Name, None)
        except (AttributeError, RuntimeError):
            pass


def install_open_progress():  # pragma: no cover - GUI
    if not _PROGRESS:
        _PROGRESS.append(_OpenProgress())
        FoamApp.addDocumentObserver(_PROGRESS[0])
    return _PROGRESS[0]


# -------------------------------------------------------------------- commands

def lightweight_fields(default_representation, has_selection):
    return (
        OptionField("representation", "Show as", "choice", default_representation,
                    choices=(LIGHT, EXACT),
                    help="Lightweight draws each component as its bounding box; the exact shape "
                         "is kept and comes back with Exact shape"),
        OptionField("scope", "Apply to", "choice", SELECTED if has_selection else ALL,
                    choices=(SELECTED, ALL),
                    help="Selected components only, or every component of the assembly", remember=False),
    )


def toggle_params(assembly, selected, is_on, key):
    """One-click toggle on a selection (PLAN-021 A5-19): all on -> off, otherwise on. Pure."""
    return {"assembly": assembly, "targets": [o.Name for o in selected],
            key: not all(is_on(o) for o in selected)}


class AssemblyLightweight(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.LIGHTWEIGHT"
    menu_text = "Lightweight…"
    tool_tip = ("Draw components as their bounding box to keep a large assembly responsive; "
                "the exact shape is kept and can be restored")
    icon_key = "asmlightweight"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Lightweight display of"))
        if assembly is None:
            return
        selected = _occurrences_in(assembly, _picked_path_objects())
        everything = assembly_scale.occurrences(assembly)
        if not everything:
            assembly_ui.warn(tr("%s has no components to switch.") % assembly.Label)
            return
        operation_id = self.operation_id
        if selected:  # A5-19: selection + button toggles at once, one undo step; the form is for no selection
            _run_async(operation_id, **toggle_params(assembly.Name, selected, assembly_scale.is_lightweight,
                                                     "enabled"))
            return
        default = LIGHT

        def apply(values):
            chosen = selected if values.get("scope") == SELECTED else everything
            if not chosen:
                raise ValueError(tr("Select components first, or choose All components."))
            # BUG-4388: a refusal is raised, so the form shows it ("Not applied: ...") instead of reading the
            # None that _run returns as "no active document"
            return _execute(operation_id, assembly=assembly.Name, targets=[o.Name for o in chosen],
                            enabled=values.get("representation") != EXACT)

        show_options("Lightweight", tr("Lightweight: {Label}").format(Label=assembly.Label),
                     lightweight_fields(default, bool(selected)), apply,
                     instructions=(tr("Done switches the chosen components in one undo step; "
                                   "Exact shape restores them.")),
                     prompt=tr("Choose the components and the display, then Done."))


class AssemblySuppressComponent(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.SUPPRESS.COMPONENT"
    menu_text = "Suppress component…"
    tool_tip = "Hide components and take their joints out of the solve; Unsuppress brings them back"
    icon_key = "asmsuppress"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Suppress components of"))
        if assembly is None:
            return
        selected = _occurrences_in(assembly, _picked_path_objects())
        if not selected:
            assembly_ui.warn(tr("Select the components of %s to suppress or unsuppress.") % assembly.Label)
            return
        # A5-19: one click toggles (all suppressed -> unsuppress, otherwise suppress), one undo step
        _run_async(self.operation_id, **toggle_params(assembly.Name, selected, assembly_scale.is_suppressed,
                                                      "suppressed"))


def large_mode_fields(state):
    return (
        OptionField("threshold", "Components above", "int", state["threshold"], minimum=1,
                    maximum=1000000,
                    help="Large mode turns on when the assembly has more components than this"),
        OptionField("enabled", "Large-assembly mode", "bool", True,
                    help="Off: components that large mode made lightweight go back to exact"),
    )


class AssemblyLargeMode(_AssemblyCommand):
    operation_id = "CAD.ASSEMBLY.LARGE_MODE"
    menu_text = "Large-assembly mode…"
    tool_tip = ("Show every component as a lightweight bounding box once the assembly has more "
                "than N components, with a notice; exact shapes are kept")
    icon_key = "asmlargemode"

    def Activated(self):
        assembly = resolve_assembly(prompt=tr("Large-assembly mode of"))
        if assembly is None:
            return
        operation_id = self.operation_id
        state = assembly_scale.large_mode_state(assembly)

        def apply(values):
            params = {"enabled": bool(values.get("enabled", True))}
            if params["enabled"]:
                params["threshold"] = int(values.get("threshold") or state["threshold"])
            result = _execute(operation_id, assembly=assembly.Name, **params)  # BUG-4388: a refusal is raised
            if result is not None:  # BUG-2421 A5: announce once the (routed) op ended and succeeded
                when_done(result, lambda ended: ended is not None and announce(assembly))
            return result

        count = len(assembly_scale.occurrences(assembly))
        dock = show_options("LargeMode", tr("Large-assembly mode: %s (%d components)") % (assembly.Label, count),
                            large_mode_fields(state), apply,
                            instructions=(tr("Above the threshold every component is drawn as a bounding box and a "
                                          "notice is shown. Components added later need this run again.")),
                            prompt=tr("Set the threshold, then Done."))
        if dock is not None:  # M7 D-B054-7: the tool acts on the whole assembly, named on the Target line
            name_target(dock, tr("the whole assembly %s") % assembly.Label)


COMMANDS = {
    "FoamCAD_AssemblyLightweight": AssemblyLightweight,
    "FoamCAD_AssemblySuppressComponent": AssemblySuppressComponent,
    "FoamCAD_AssemblyLargeMode": AssemblyLargeMode,
}

try:  # BUG-1661: progress while a large file opens
    install_open_progress()
except Exception:  # noqa: BLE001 - a missing observer only loses the progress bar
    pass

try:  # the banner follows document activation; harmless where there is no Gui
    install_large_mode_notice()
except Exception:  # noqa: BLE001 - a missing observer only loses the re-show on activation
    pass
