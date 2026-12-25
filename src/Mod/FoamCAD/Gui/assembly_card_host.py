# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W3 N9-17: the C2-host lifecycle surface for the assembly cards (PLAN-015 section 8.1).

The assembly cards (Mate, Joint, Pattern, Replace, Insert, Move, ...) are dialogs, not Options docks, so they
cannot use ``options_host``. ``adopt`` gives a card the same surface the dock has (see
``Plan/artifacts/plan015-W2-20261022/N9-10/C2-host.md`` section 5) and the same behaviour:

* ``_foamcad_set_invalid(text)``  explain the problem beside the controls (the card's status label) and in the
  window prompt, keep the card open, and block the commit button until a value changes;
* ``_foamcad_clear_invalid()``     lift the block (any edited control does it too);
* ``_foamcad_can_commit()``        False while invalid or while a commit is running;
* ``_foamcad_commit(fn)``          run a commit once per event-loop turn (Enter + OK is one commit);
* D9: one Esc closes the card with 0 undo steps; a value typed in a field goes with it;
* D9 C03: a click on empty canvas commits the card at its values (``card_canvas_click``); C11: a key a number box
  refuses is explained in the status line;
* D9 (BUG-3021): the commit button reads "Done" (the card's own verb, "Mate", "Place", becomes its tooltip), and
  Enter with the 3D view focused commits the open card as it commits an open Options form;
* the keyboard goes back to the 3D view before the card closes (BUG-1495), so Ctrl+Z still reaches the
  document after Mate / Pattern / Replace.
"""

from __future__ import annotations

_INPUT_SIGNALS = ("textEdited", "valueChanged", "activated", "toggled")


def _qt():
    from PySide6 import QtCore, QtWidgets
    return QtCore, QtWidgets


def _prompt(text):
    try:
        from .statusbar import notify
        notify(text, "error")
    except Exception:  # noqa: BLE001 - the prompt is a courtesy, the card text is the contract
        pass


def _hand_back_focus(dialog):
    try:
        from . import options_host
        options_host._hand_back_focus(dialog)
    except Exception:  # noqa: BLE001
        pass


def _tr(text):
    try:
        from .i18n import tr
        return tr(text)
    except Exception:  # noqa: BLE001 - untranslated text is still the right word
        return text


def _ensure_active_window():
    try:
        from . import options_host
        options_host._ensure_active_window()
    except Exception:  # noqa: BLE001
        pass


COMMIT_WORD = "Done"  # i18n-ok: shown through _tr() in adopt
_REPORTS = []  # the open report cards (interference, parts list): Enter does not reach them
_OPEN = []  # the open adopted cards, newest last (Enter from the 3D view commits the newest visible one)


def commit_wording(text) -> tuple:
    """D9: (button text, tooltip) for a card's commit button: "Done", with the card's own verb as the tooltip."""
    verb = str(text or "").replace("&", "").strip()
    if not verb or verb.lower() in ("ok", "done"):
        return COMMIT_WORD, ""
    return COMMIT_WORD, verb


def card_scope(card_doc, active_doc, open_docs) -> str:
    """Whether a card belongs to the document in front: "current", "other" (its document is open behind), or
    "stale" (its document was closed and the card outlived it; Enter, a canvas click or Esc must never reach it)."""
    if not card_doc or card_doc == active_doc:
        return "current"
    return "other" if card_doc in open_docs else "stale"


def _documents():  # pragma: no cover - GUI
    try:
        import FoamApp
        active = FoamApp.ActiveDocument
        return (active.Name if active is not None else ""), set(FoamApp.listDocuments())
    except Exception:  # noqa: BLE001 - no document list: every card is the current one's
        return "", set()


def cards_of(document_name, cards) -> list:
    """BUG-3136: the cards in *cards* that belong to the document called *document_name*."""
    return [card for card in cards if document_name and getattr(card, "_foamcad_doc", "") == document_name]


class _CloseWithDocument:
    """BUG-3136: a card closes when its document does (it stayed on screen until Enter found it stale)."""

    def slotDeletedDocument(self, document):  # noqa: N802 - FoamCAD observer slot name
        try:
            name = document.Name
        except Exception:  # noqa: BLE001 - a document already gone
            return
        for dialog in cards_of(name, [*_OPEN, *_REPORTS]):
            try:
                dialog.reject()
            except RuntimeError:  # deleted with its window
                if dialog in _OPEN:
                    _OPEN.remove(dialog)


_CLOSER = []


def close_with_document(dialog, document):  # pragma: no cover - GUI
    """F-7-13: a report card closes when *document* does."""
    dialog._foamcad_doc = document.Name
    _REPORTS.append(dialog)
    dialog.finished.connect(lambda _code: _REPORTS.remove(dialog) if dialog in _REPORTS else None)
    _watch_documents()


def _watch_documents():  # pragma: no cover - GUI
    if _CLOSER:
        return
    try:
        import FoamApp
        _CLOSER.append(_CloseWithDocument())
        FoamApp.addDocumentObserver(_CLOSER[0])
    except Exception:  # noqa: BLE001 - no document service (adapter audits): open_card still drops stale cards
        pass


class CardPreview:
    """The Preview button of a card (BUG-4778): one preview at a time, computed in a worker. The button is off while it
    runs; closing the card or starting the real command cancels it, and its late answer is then ignored."""

    def __init__(self, dialog, button, say):
        self.button, self.say, self.receipt = button, say, None
        dialog.finished.connect(lambda _code: self.cancel())

    def start(self, value, show) -> None:
        """`show(result)` with what `invoke(..., mode=PREVIEW_ONLY)` returned, now or when its worker ends."""
        if not hasattr(value, "add_done_callback"):
            show(value)
            return
        self.receipt = value
        self.button.setEnabled(False)
        self.say(_tr("Working out the preview…"))
        value.add_done_callback(lambda done: self._ended(done, show))

    def _ended(self, receipt, show) -> None:
        if self.receipt is not receipt:
            return
        self.receipt = None
        self.button.setEnabled(True)
        if receipt.result is None and receipt.outcome == "cancelled":
            self.say(_tr("Preview cancelled."))
        else:
            from .commands import receipt_result  # noqa: PLC0415
            show(receipt_result(receipt))

    def cancel(self) -> None:
        receipt, self.receipt = self.receipt, None
        if receipt is not None:
            self.button.setEnabled(True)
            receipt.cancel()


def open_card():
    """The newest open adopted card of the document in front that is visible, or None (BUG-3021: Enter from the
    3D view). A card whose document was closed is closed here (it never commits into nothing)."""
    active, docs = _documents()
    for dialog in reversed(list(_OPEN)):
        try:
            if not dialog.isVisible():
                continue
            scope = card_scope(getattr(dialog, "_foamcad_doc", ""), active, docs)
            if scope == "current":
                return dialog
            if scope == "stale":
                dialog.reject()
        except RuntimeError:  # deleted with its window
            if dialog in _OPEN:
                _OPEN.remove(dialog)
    return None


def commit_open_card():
    """Press the open card's commit button; False when there is no card or it cannot commit now."""
    dialog = open_card()
    button = getattr(dialog, "_foamcad_commit_button", None) if dialog is not None else None
    if button is None or not button.isEnabled() or not dialog._foamcad_can_commit():
        return False
    button.click()
    return True


def canvas_commit_allowed(stayed, edited) -> bool:
    """BUG-3384: after a canvas-click commit that kept the card open, the next click commits only once a value
    changed (as Pull: an empty click with nothing new applied commits nothing), never the same values again."""
    return not stayed or edited


def canvas_commit_card(dialog):  # pragma: no cover - GUI
    """D9 C03 (BUG-3384): commit *dialog* at its values from a click on empty canvas; a card opened by a double
    click stays open (OD-1), else it closes as after Done. Returns what ``commit_open_card`` returned, or a reason."""
    if not canvas_commit_allowed(getattr(dialog, "_foamcad_stayed", False), getattr(dialog, "_foamcad_edited", True)):
        return "nothing changed since the last commit"
    from .options_host import stays_open  # noqa: PLC0415

    dialog._foamcad_stay = stays_open()
    committed = commit_open_card()
    if not committed:
        dialog._foamcad_stay = False
    return committed


def close_open_card():
    """BUG-3209: close the open card (one Esc with the main window holding the keyboard, as Enter commits it,
    BUG-3021); False when there is none."""
    dialog = open_card()
    if dialog is None:
        return False
    dialog.reject()
    return True


class _EscapeRevert:
    """Esc in an edited line edit or spin box restores the value it had when it took focus, and the same Esc
    goes on to the card, which closes (D9: one press)."""

    def __init__(self, dialog):
        QtCore, _ = _qt()
        self.QtCore = QtCore
        self.start = {}
        self.dialog = dialog

    @staticmethod
    def _value(widget):
        return widget.text() if hasattr(widget, "text") and not hasattr(widget, "value") else widget.value()

    @staticmethod
    def _set(widget, value):
        if hasattr(widget, "value"):
            widget.setValue(value)
        else:
            widget.setText(value)

    def make_filter(self):
        QtCore, QtWidgets = _qt()
        outer = self

        class Filter(QtCore.QObject):
            def eventFilter(self, widget, event):  # noqa: N802
                kind = event.type()
                if kind == QtCore.QEvent.FocusIn:
                    outer.start[widget] = outer._value(widget)
                elif kind == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape:
                    if widget in outer.start and outer._value(widget) != outer.start[widget]:
                        outer._set(widget, outer.start[widget])
                    return False  # the dialog's own Esc closes it
                elif (kind == QtCore.QEvent.KeyPress and isinstance(widget, QtWidgets.QAbstractSpinBox)
                      and event.text().strip() and event.text().isprintable()
                      and not event.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier)):
                    before, text = widget.text(), event.text()
                    QtCore.QTimer.singleShot(0, lambda: outer.refused_key(widget, before, text))
                return False

        return Filter(self.dialog)

    def refused_key(self, widget, before, text):
        """D9 C11 (BUG-3019): a key the number box refused is explained in the card's status line."""
        _, QtWidgets = _qt()
        try:
            if widget.text() != before:
                return
            from .options_host import typed_problem
            reason = typed_problem(text, "int" if isinstance(widget, QtWidgets.QSpinBox) else "")
            status = getattr(self.dialog, "_foamcad_status", None)
            if reason and status is not None:
                status.setText(reason)
                status.setProperty("foamcadState", "invalid")
        except (RuntimeError, ImportError):  # the card closed under the key
            pass


def card_canvas_click(dialog):  # pragma: no cover - GUI
    """D9 C03 (BUG-2967/3029): a click on empty canvas commits the open card at its values, one undo step, and
    the card stays open as after Done. Returns the viewport filter (installed), or None without a 3D view."""
    flt = empty_click_filter(dialog, lambda: open_card() is dialog, lambda: canvas_commit_card(dialog), "card")
    if flt is not None:
        dialog._foamcad_canvas_filter = flt._foamcad_viewports, flt
    return flt


def empty_click_filter(owner, is_current, commit, tag):  # pragma: no cover - GUI
    """Install on the 3D viewports a filter that calls ``commit()`` on a left click on empty canvas while
    ``is_current()`` holds and no options form is open. Returns the filter, or None without a 3D view.

    Judged on the release, before the view's own selection handling runs: an empty click clears the selection,
    and a tool that reads its references from the selection would lose them first."""
    QtCore, QtWidgets = _qt()
    try:
        import FoamGui
        from .options_host import _canvas_viewports, _find, is_canvas_click, trace_canvas
        viewports = _canvas_viewports(FoamGui.getMainWindow())
    except Exception:  # noqa: BLE001 - no 3D view: Enter and Done still commit
        return None
    press = [None]

    class Filter(QtCore.QObject):
        def eventFilter(self, watched, event):  # noqa: N802
            kind = event.type()
            if kind not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease)                     or event.button() != QtCore.Qt.LeftButton:
                return False
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            if kind == QtCore.QEvent.MouseButtonPress:
                press[0] = None if event.modifiers() else (pos.x(), pos.y())
                return False
            start, press[0] = press[0], None
            if start is None or not is_canvas_click(start, (pos.x(), pos.y())) or not is_current()                     or _find() is not None:  # an open options form owns the canvas click
                trace_canvas("%s: not a click on it (press %s, current %s, options form %s)" % (
                    tag, start, is_current(), _find() is not None))
                return False
            ratio = watched.devicePixelRatioF()
            point = (round(pos.x() * ratio), round((watched.height() - pos.y()) * ratio - 1))
            try:
                hit = FoamGui.activeDocument().ActiveView.getObjectsInfo(point)
            except Exception as exc:  # noqa: BLE001
                return trace_canvas("%s: no view answer (%s)" % (tag, exc)) or False
            if hit:
                return trace_canvas("%s: a pick at %s: %s" % (tag, point, str(hit)[:120])) or False
            trace_canvas("%s: empty click at %s commits: %s" % (tag, point, commit()))
            return False

    flt = Filter(owner)
    for viewport in viewports:
        viewport.installEventFilter(flt)
    flt._foamcad_viewports = viewports
    return flt


def adopt(dialog, status, commit_button=None):
    from .doc_scoped import belong  # noqa: PLC0415
    """Give *dialog* the C2-host surface. ``status`` is its status label; ``commit_button`` the OK/Place button."""
    QtCore, QtWidgets = _qt()
    state = {"invalid": "", "committing": False}
    dialog._foamcad_status = status

    def refresh():
        if commit_button is not None:
            commit_button.setEnabled(not state["invalid"])

    def set_invalid(text):
        dialog._foamcad_stay = False  # a refused canvas commit: the next Done closes as usual
        state["invalid"] = str(text) or "invalid"
        status.setText(str(text))
        status.setProperty("foamcadState", "invalid")
        refresh()
        _prompt(str(text))

    def clear_invalid():
        if state["invalid"]:
            state["invalid"] = ""
            status.setProperty("foamcadState", "")
            refresh()

    def commit(fn):
        """Run fn() unless a commit already ran in this event-loop turn."""
        if state["committing"] or state["invalid"] or left():
            return None
        state["committing"] = True
        QtCore.QTimer.singleShot(0, lambda: state.update(committing=False))
        return fn()

    def edited(*_args):
        dialog._foamcad_edited = True  # BUG-3384: a changed control is a new value a canvas click may commit
        clear_invalid()

    dialog._foamcad_set_invalid = set_invalid
    dialog._foamcad_clear_invalid = clear_invalid
    dialog._foamcad_can_commit = lambda: not state["invalid"] and not state["committing"]
    dialog._foamcad_commit = commit
    dialog._foamcad_invalid_text = lambda: state["invalid"]

    esc = _EscapeRevert(dialog)
    flt = esc.make_filter()
    for widget in dialog.findChildren(QtWidgets.QWidget):
        if isinstance(widget, (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox)):
            widget.installEventFilter(flt)
        for name in _INPUT_SIGNALS:
            signal = getattr(widget, name, None)
            if signal is not None and isinstance(widget, (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox,
                                                          QtWidgets.QComboBox, QtWidgets.QAbstractButton)):
                try:
                    signal.connect(lambda *_a: edited())
                except Exception:  # noqa: BLE001
                    pass
        selection = getattr(widget, "itemSelectionChanged", None)
        if selection is not None:
            selection.connect(edited)
    dialog._foamcad_escape_filter = flt
    plain_accept = dialog.accept
    from .options_host import OPENER, stays_open  # noqa: PLC0415
    opener = OPENER[0]

    def accept():
        """BUG-3384: the card's own accept after a canvas-click commit keeps it open, ready for the next value.
        OD-1: so does Done on a tool started by a double click; a card that cannot start afresh opens again."""
        again = bool(opener) and stays_open()
        reset = getattr(dialog, "_foamcad_after_stay", None)
        if not getattr(dialog, "_foamcad_stay", False) and not (again and reset is not None):
            closed = plain_accept()
            if again:
                import FoamGui  # noqa: PLC0415

                QtCore.QTimer.singleShot(0, lambda: FoamGui.runCommand(opener) if stays_open() else None)
            return closed
        dialog._foamcad_stay = False
        dialog._foamcad_stayed, dialog._foamcad_edited = True, False
        if reset is not None:
            reset()
        status.setText(status.text() + " " + _tr("Committed; the card stays open for the next change."))
        return None

    dialog.accept = accept
    # D-B059-6: a card whose commit removes something keeps its own verb ("Remove"), not the harmless "Done"
    if commit_button is not None and not getattr(dialog, "_foamcad_keeps_verb", False):
        text, tip = commit_wording(commit_button.text())
        commit_button.setText(_tr(text))
        if tip:
            commit_button.setToolTip(tip)
    dialog._foamcad_commit_button = commit_button
    dialog._foamcad_doc = _documents()[0]
    left = belong(dialog, dialog.reject)  # F-12-16
    _OPEN.append(dialog)
    _watch_documents()
    card_canvas_click(dialog)

    def finished(_result):
        if dialog in _OPEN:
            _OPEN.remove(dialog)
        viewports, flt = getattr(dialog, "_foamcad_canvas_filter", ((), None))
        for viewport in viewports:
            try:
                viewport.removeEventFilter(flt)
            except RuntimeError:  # the view closed first
                pass
        _hand_back_focus(dialog)
        _ensure_active_window()

    dialog.finished.connect(finished)
    return dialog
