# SPDX-License-Identifier: LGPL-2.1-or-later
"""Face focus commands (PLAN-016 §4.6, F2/F4/F7/F8): ghost every other face.

Display only: no facade operation, no undo step, nothing saved (Q14a).  The
state machine is `face_focus`; this module reads the face selection, wires
the session observers (recompute -> topology check, save -> real look, Esc ->
exit, Show all -> exit), and owns the "Focus: N faces on M parts" indicator.
"""

from __future__ import annotations

import FoamApp
import FoamGui
from foamcad.replica.sliced_snapshot import is_replica_copy

try:
    from . import face_focus
    from .statusbar import user_error, user_message
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import face_focus  # type: ignore[no-redef]
    from statusbar import user_error, user_message  # type: ignore[no-redef]
try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

INDICATOR = "FoamCADFocusIndicator"
EXIT_BUTTON = "FoamCADFocusExit"


def selected_face_picks(selection=None):
    """``[(object name, face number)]`` for every face in the selection (links resolved)."""
    picks = []
    entries = FoamGui.Selection.getSelectionEx("", 0) if selection is None else selection
    for entry in entries:
        for sub in entry.SubElementNames or ():
            number = face_focus.face_number(sub.rpartition(".")[2])
            if not number:
                continue
            owner = entry.Object
            path = sub.rpartition(".")[0]
            if path:
                try:
                    found = entry.Object.getSubObject(path + ".", 1)
                    owner = found if found is not None else owner
                except Exception:  # noqa: BLE001 - keep the top-level object
                    pass
            picks.append((owner.Name, number))
    return list(dict.fromkeys(picks))


def start_focus(mode=face_focus.DEFAULT_MODE, scope=face_focus.SCOPE_ALL, picks=None):
    """Enter focus on the selected faces; returns ``(ok, message)``."""
    doc = FoamApp.ActiveDocument
    if doc is None:
        return False, "Open a document first"
    picks = selected_face_picks() if picks is None else picks
    ok, message = face_focus.state().start(doc.Name, picks, mode=mode, scope=scope)
    # D-B068-6: the summary already starts with "Focus:"; a refusal does not
    (user_message if ok else user_error)("[FoamCAD] %s\n" % (message if ok else "Focus: " + message))
    return ok, message


def exit_focus() -> bool:
    return face_focus.state().exit_focus()


class _FocusCommand(_FoamCADCommand):
    icon_key = "boxsel"
    mode = face_focus.DEFAULT_MODE
    scope = face_focus.SCOPE_ALL

    def GetResources(self):  # noqa: N802 - FoamCAD API
        resources = super().GetResources()
        from .icon_map import icon_path
        resources["Pixmap"] = icon_path(self.icon_key)
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None and FoamGui.Selection.hasSelection("", 1)

    def Activated(self):  # noqa: N802 - FoamCAD API
        start_focus(self.mode, self.scope)


class FocusFaces(_FocusCommand):
    menu_text = "Focus on faces"
    tool_tip = ("Show only the selected faces (on any number of parts) and hide every other face; clicks "
                "pass through to what lies behind. Shift+click adds a face still shown (Focus (Ghost Others) "
                "keeps the others clickable), Ctrl+click removes one. Esc first clears the selection, a second "
                "Esc (or Exit focus on the status bar) exits. Display only: nothing is saved and nothing is "
                "undoable")


class FocusFacesWireframe(_FocusCommand):
    menu_text = "Focus on faces (keep outlines)"
    tool_tip = ("Focus on the selected faces; every other face loses its surface but keeps its edges, so "
                "the part stays recognisable")
    icon_key = "wireframe"
    mode = "wireframe"


class FocusFacesTransparent(_FocusCommand):
    menu_text = "Focus on faces (ghost others)"
    tool_tip = ("Focus on the selected faces; every other face turns see-through but stays on screen, so a "
                "hidden face can be added with Shift+click. Display only: nothing is saved and nothing is undoable")
    icon_key = "selcoplanar"
    mode = "transparent"


class FocusOtherFaces(_FocusCommand):
    menu_text = "Hide other faces of this part"
    tool_tip = ("Hide every other face of the part(s) holding the selected faces; other parts are left "
                "alone. Display only: nothing is saved and nothing is undoable")
    icon_key = "selcoplanar"
    scope = face_focus.SCOPE_PART


class ExitFocus(_FoamCADCommand):
    menu_text = "Exit focus"
    tool_tip = "Restore every face to its normal look"
    icon_key = "lasso"

    def GetResources(self):  # noqa: N802 - FoamCAD API
        resources = super().GetResources()
        from .icon_map import icon_path
        resources["Pixmap"] = icon_path(self.icon_key)
        return resources

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return face_focus.active()

    def Activated(self):  # noqa: N802 - FoamCAD API
        exit_focus()


COMMANDS = {
    "FoamCAD_FocusFaces": FocusFaces,
    "FoamCAD_FocusFacesWireframe": FocusFacesWireframe,
    "FoamCAD_FocusFacesTransparent": FocusFacesTransparent,
    "FoamCAD_FocusOtherFaces": FocusOtherFaces,
    "FoamCAD_ExitFocus": ExitFocus,
}


# --------------------------------------------------------------- session wiring
class _Observer:  # pragma: no cover - needs a live document
    """Recompute -> topology check; save -> the file gets the real look."""

    @staticmethod
    def _later(call, obj):
        """Outside the signal: the look of the other bodies, put back there, would go into the user's undo step."""
        from PySide import QtCore  # noqa: PLC0415

        document, name = obj.Document.Name, obj.Name
        QtCore.QTimer.singleShot(0, lambda: document in FoamApp.listDocuments() and call(document, name))

    def slotRecomputedObject(self, obj):  # noqa: N802 - FoamCAD API
        if face_focus.active():
            self._later(face_focus.state().revalidate, obj)

    def slotChangedObject(self, obj, prop):  # noqa: N802 - FoamCAD API
        # A Shape written directly (no recompute) must also end focus on that part.
        if prop == "Shape" and face_focus.active():
            self._later(face_focus.state().revalidate, obj)

    def slotDeletedObject(self, obj):  # noqa: N802 - FoamCAD API
        if face_focus.active():
            self._later(face_focus.state().forget, obj)

    def slotStartSaveDocument(self, doc, _filename):  # noqa: N802 - FoamCAD API
        if is_replica_copy(_filename):  # BUG-2663: a worker's replica copy leaves the focus alone
            return
        if face_focus.active() and face_focus.state().doc == doc.Name:
            face_focus.state().prepare_save()

    def slotFinishSaveDocument(self, doc, _filename):  # noqa: N802 - FoamCAD API
        if is_replica_copy(_filename):
            return
        if face_focus.active() and face_focus.state().doc == doc.Name:
            face_focus.state().finish_save()

    def slotDeletedDocument(self, doc):  # noqa: N802 - FoamCAD API
        if face_focus.active() and face_focus.state().doc == doc.Name:
            face_focus.state().reset_keep_listeners()
            _refresh_indicator(face_focus.state())


class _EscapeFilter:  # pragma: no cover - needs Qt
    """Esc leaves focus when no tool dialog or sketch edit is using it."""

    _instance = None

    @classmethod
    def install(cls):
        from PySide6 import QtCore, QtWidgets  # noqa: PLC0415

        if cls._instance is not None:
            return

        class Filter(QtCore.QObject):
            def eventFilter(self, _obj, event, kind=None):  # noqa: N802
                if kind is None:
                    kind = event.type()
                if (kind == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape
                        and face_focus.active() and _escape_is_ours()):
                    exit_focus()
                return False

        cls._instance = Filter(QtWidgets.QApplication.instance())
        from . import event_dispatch  # noqa: PLC0415 - BUG-2662: one shared application filter

        event_dispatch.install(QtWidgets.QApplication.instance(), cls._instance, (QtCore.QEvent.KeyPress,))


def _escape_is_ours() -> bool:  # pragma: no cover - GUI
    try:
        if FoamGui.Control.activeDialog() or FoamGui.ActiveDocument.getInEdit() is not None:
            return False
    except Exception:  # noqa: BLE001
        pass
    return True


def _refresh_indicator(state):  # pragma: no cover - GUI
    from PySide6 import QtWidgets  # noqa: PLC0415

    window = FoamGui.getMainWindow()
    if window is None:
        return
    bar = window.statusBar()
    holder = bar.findChild(QtWidgets.QWidget, INDICATOR)
    if holder is None:
        holder = QtWidgets.QWidget(bar)
        holder.setObjectName(INDICATOR)
        layout = QtWidgets.QHBoxLayout(holder)
        layout.setContentsMargins(6, 0, 6, 0)
        label = QtWidgets.QLabel(holder)
        label.setObjectName(INDICATOR + "Label")
        button = QtWidgets.QPushButton(tr("Exit focus"), holder)
        button.setObjectName(EXIT_BUTTON)
        button.setFlat(True)
        button.clicked.connect(exit_focus)
        layout.addWidget(label)
        layout.addWidget(button)
        bar.addPermanentWidget(holder)
    text = ("%s — %s" % (state.summary(), state.mode)) if state.active() else ""
    holder.findChild(QtWidgets.QLabel, INDICATOR + "Label").setText(text)
    holder.setVisible(state.active())


_WIRED = [False]


def install_session():  # pragma: no cover - GUI
    """Idempotent: observer, Esc filter, status indicator, Show all hook."""
    if _WIRED[0]:
        return
    _WIRED[0] = True
    FoamApp.addDocumentObserver(_Observer())
    face_focus.state().on_change(_refresh_indicator)
    _EscapeFilter.install()
    _hook_show_all()


def _hook_show_all():  # pragma: no cover - GUI
    """F8: "Show all" also leaves focus (wraps ShowAll.Activated at run time)."""
    try:
        from . import commands_display
    except ImportError:
        try:
            import commands_display  # type: ignore[no-redef]
        except ImportError:
            return
    cls = getattr(commands_display, "ShowAll", None)
    if cls is None or getattr(cls.Activated, "_focus_hooked", False):
        return
    original = cls.Activated

    def Activated(self):  # noqa: N802 - FoamCAD API
        exit_focus()
        return original(self)

    Activated._focus_hooked = True
    cls.Activated = Activated


try:  # pragma: no cover - GUI
    install_session()
except Exception as _exc:  # noqa: BLE001 - focus is optional chrome
    FoamApp.Console.PrintWarning("[FoamCAD] Face focus session hooks failed: %s\n" % _exc)
