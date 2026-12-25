# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P7-NAT: the native-command broker.

``run_command(name, *args)`` replaces ``FoamGui.runCommand`` at FoamCAD call sites. For the default families (``edit``,
``sketch``, ``part``; design Plan/artifacts/multicore-20261106/P7/DES/DESIGN.md section 2) the stock command still runs on
the GUI thread, but with the document's recomputes frozen, so its closing whole-document recompute is skipped. When the
command has finished (and any task dialog it opened has closed) the broker unfreezes and submits ONE facade op,
``DOC.RECOMPUTE``, which the scheduler runs on a worker; the GUI thread only applies the result.

Every other command, and every call while the user holds Hold Rebuild, in ``FOAMCAD_EXECUTION=inline`` or with
``FOAMCAD_NATIVE_TASKS=0``, goes to ``FoamGui.runCommand`` unchanged. ``NATIVE_INLINE`` is the per-command deny list for
a command whose GUI parity run shows a regression (design Q2).

``recompute_scheduled`` is the same hand-off without a command, for the call sites that today call ``doc.recompute()``
(history observer, Hold Rebuild release, Refresh).

Nothing here runs at import: ``FoamApp``/``FoamGui``/Qt are bound lazily so the module is checkable in plain CPython.
"""

from __future__ import annotations

import os
import sys

#: command -> family. Prefix families are in ``_PREFIX_FAMILY``.
FAMILY_OF = {
    "Std_Paste": "edit",
    "Std_Delete": "edit",
    "Std_Cut": "edit",
    "Std_DuplicateSelection": "edit",
    "Sketcher_LeaveSketch": "sketch",
    "Sketcher_MapSketch": "sketch",
    "Sketcher_ReorientSketch": "sketch",
    "Sketcher_MergeSketches": "sketch",
    "Sketcher_MirrorSketch": "sketch",
}
_PREFIX_FAMILY = (("Part_", "part"), ("PartDesign_", "part"), ("Surface_", "part"))

#: Commands that opt out of the broker (run inline) after a parity run found a regression. Empty on purpose.
NATIVE_INLINE: frozenset = frozenset()

#: Families that run inline (stock). Empty since BUG-2260: the flush's DOC.RECOMPUTE is a `facade.dispatch.NO_UNDO_OPERATIONS`
#: member, applied outside any transaction, so a brokered `part` command is one undo step like the stock command
#: (native_tasks_gui_check, "one undo step either way"). Put a family here to run it stock again.
INLINE_FAMILIES: frozenset = frozenset()

#: Families whose own sketch must be solved at once: the sketch is cheap and the tree must show it solved even
#: while the downstream chain is still being rebuilt by the worker (as Hold Rebuild's close observer does).
_INLINE_TYPES = {"sketch": ("Sketcher::SketchObject",)}

#: Std_Open / Std_Import from FoamCAD's own buttons go through open_router (NF-001, NF-008): native documents to P6's
#: stepped open, foreign model files to DOC.IMPORT.*.
OPEN_COMMANDS = frozenset({"Std_Open", "Std_Import"})

#: BUG-3403: the Parameters tab's Import / Export CSV run FoamCAD's file dialog and facade op (`commands_param`), not
#: the stock commands' platform dialog, which the GUI input tools cannot reach.
SPREADSHEET_CSV = {"Spreadsheet_Import": "spreadsheet_import", "Spreadsheet_Export": "spreadsheet_export",
                   # D-B061-4: New Sheet and Set Alias through their facade operations too
                   "Spreadsheet_CreateSheet": "spreadsheet_create", "Spreadsheet_SetAlias": "spreadsheet_alias"}

#: PLAN-038 F-4-4, F-4-7: the Sketch tab's Mirror Sketch and Join Curves (`commands_sketch`): the stock mirror drops
#: dimensions, names and formulas without a word, the stock join takes ends that do not meet.
SKETCH_COMMANDS = {"Sketcher_MirrorSketch": "mirror_selected_sketches", "Sketcher_JoinCurves": "join_picked_curves"}

#: BUG-3413: What's This shows only a changed cursor; the status line says what the mode is for and how it ends.
WHATS_THIS_TEXT = "[FoamCAD] What's This: click any control to see what it does; Esc leaves this mode\n"

FLUSH_DELAY_MS = 150

FoamApp = None  # bound by _bind(); unit tests assign stubs
FoamGui = None
_schedule = None  # (ms, fn) -> None; bound to a Qt single shot by _bind()
_pending: dict = {}  # document name -> {"names": [commands], "family": set}
_IN_COMMAND = [0]  # BUG-3282: brokered native commands running now


def in_command() -> bool:
    """BUG-3282: a brokered native command is running. Std_Paste of a large body processes events while it restores
    it, so the periodic refreshes (the ribbon's sync, an open form's context check) ran inside its turn and made it
    ~150-400 ms longer; they skip that tick and run on the next one. BUG-4927: also an agent's view call, which has
    its own document in front for the moment (``agent_session._keeping_active_document``)."""
    return bool(_IN_COMMAND[0])


def family_of(name: str):
    """The broker family of a command, or None (the command is not brokered)."""
    if name in NATIVE_INLINE:
        return None
    family = FAMILY_OF.get(name)
    if family is not None:
        return family
    for prefix, fam in _PREFIX_FAMILY:
        if name.startswith(prefix):
            return fam
    return None


def enabled() -> bool:
    """False in inline execution (the debug flag) and with FOAMCAD_NATIVE_TASKS=0."""
    return os.environ.get("FOAMCAD_EXECUTION", "") != "inline" and os.environ.get("FOAMCAD_NATIVE_TASKS", "") != "0"


def _bind() -> None:
    global FoamApp, FoamGui, _schedule
    if FoamApp is None:
        import FoamApp as _app  # noqa: PLC0415

        FoamApp = _app
    if FoamGui is None:
        import FoamGui as _gui  # noqa: PLC0415

        FoamGui = _gui
    if _schedule is None:
        try:
            from PySide import QtCore  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat import path
            from PySide6 import QtCore  # type: ignore[no-redef]  # noqa: PLC0415

        def _schedule(ms, fn):  # noqa: F811 - the lazily bound default
            QtCore.QTimer.singleShot(ms, fn)


def _install_draft():
    try:
        from .commands_drafting import install_draft_helpers  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands_drafting import install_draft_helpers  # type: ignore[no-redef]  # noqa: PLC0415
    return install_draft_helpers()


_DRAFT_HELPERS = [False]


def draft_helpers() -> None:
    """BUG-2746: FoamCAD's additions to the stock Draft tools (their lifecycle, facade routes, typed points) are in
    place before the first command once Draft's tools are loaded, whoever loaded them: the BIM tab's start-up load
    (BUG-2876) imports DraftTools before the ribbon's own grid check, which then skipped the install."""
    if _DRAFT_HELPERS[0] or "DraftTools" not in sys.modules:
        return
    _DRAFT_HELPERS[0] = True  # once: a failure is reported, not retried on every command
    try:
        _install_draft()
    except Exception as exc:  # noqa: BLE001 - the stock command still runs
        FoamApp.Console.PrintWarning("[FoamCAD] Draft helpers not installed: %s\n" % exc)


def _invoke():
    try:
        from .commands import invoke  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands import invoke  # type: ignore[no-redef]  # noqa: PLC0415
    return invoke


def _user_message(text: str) -> None:
    try:
        from .i18n import tr  # noqa: PLC0415
        from .statusbar import user_message  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from i18n import tr  # type: ignore[no-redef]  # noqa: PLC0415
        from statusbar import user_message  # type: ignore[no-redef]  # noqa: PLC0415
    user_message(tr(text))


_WHATS_THIS_WATCH = [None]


def _watch_whats_this() -> None:  # pragma: no cover - GUI
    """D-B090-2: a control with a tooltip and no What's This text (every ribbon button) answered the mode's click
    with nothing, and the status line kept the mode's text after the mode ended. While the mode lasts the tooltip
    is shown as the What's This text; when it ends the status line gets its normal text back at once."""
    from PySide import QtCore, QtWidgets

    try:
        from . import event_dispatch  # noqa: PLC0415
        from .statusbar import end_notice  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import event_dispatch  # type: ignore[no-redef]  # noqa: PLC0415
        from statusbar import end_notice  # type: ignore[no-redef]  # noqa: PLC0415

    if _WHATS_THIS_WATCH[0] is not None or not QtWidgets.QWhatsThis.inWhatsThisMode():
        return

    class Watch(QtCore.QObject):
        def eventFilter(self, obj, event):
            kind = event.type()
            if kind == QtCore.QEvent.WhatsThis and isinstance(obj, QtWidgets.QWidget) \
                    and not obj.whatsThis() and obj.toolTip():
                QtWidgets.QWhatsThis.showText(obj.mapToGlobal(obj.rect().bottomLeft()), obj.toolTip(), obj)
                return True
            if kind == QtCore.QEvent.LeaveWhatsThisMode:
                QtCore.QTimer.singleShot(0, self.done)
            return False

        def done(self):
            if QtWidgets.QWhatsThis.inWhatsThisMode() or _WHATS_THIS_WATCH[0] is not self:
                return
            event_dispatch.remove(QtWidgets.QApplication.instance(), self)
            _WHATS_THIS_WATCH[0] = None
            end_notice()
            self.deleteLater()

    watch = Watch(QtWidgets.QApplication.instance())
    _WHATS_THIS_WATCH[0] = watch
    # BUG-2662: through the one application filter, for the two event types it reads
    event_dispatch.install(QtWidgets.QApplication.instance(), watch,
                           (QtCore.QEvent.WhatsThis, QtCore.QEvent.LeaveWhatsThisMode))


def _dialog_open() -> bool:
    """A task dialog (PartDesign pads, Part booleans) or a Draft tool is still collecting input."""
    try:
        if FoamGui.Control.activeDialog():
            return True
    except Exception:  # noqa: BLE001 - an API that is missing means no dialog we can see
        pass
    return bool(getattr(FoamApp, "activeDraftCommand", None))  # BUG-3059: Draft keeps it on FoamApp, not FoamGui


def recompute_scheduled(doc=None, then=None, label: str = "Recompute"):
    """Rebuild `doc` (default: the active document) as the facade op DOC.RECOMPUTE.

    With a scheduler the whole-document recompute runs on a worker and `then(result)` runs on the GUI thread when it is
    applied; in inline mode (or with no scheduler) it runs inside the call. Returns what ``commands.invoke`` returns
    (the pending Receipt, or the result).
    """
    _bind()
    doc = doc if doc is not None else FoamApp.ActiveDocument
    if doc is None:
        return None
    if FoamApp.ActiveDocument is not doc:
        try:
            FoamApp.setActiveDocument(doc.Name)
        except Exception:  # noqa: BLE001 - invoke would then rebuild the wrong document: fall back to the direct call
            doc.recompute()
            return None
    return _invoke()("DOC.RECOMPUTE", then=then if then is not None else _report(label, doc))


def heal_lost_dressups(doc, label: str = "Re-attach fillets"):
    """BUG-3817/3613: a native recompute (the Sketcher's Close, undo, redo) never runs DOC.RECOMPUTE, which is where a
    fillet or chamfer whose edges the edit renamed is re-attached, so it stayed "Invalid edge link" and the next
    Fillet or Undo failed on it; a sketch whose support face merged likewise (BUG-4088). Hand the document to
    DOC.RECOMPUTE when one is in error; None when none is, or when recomputes are held (Hold Rebuild, or the
    broker's own freeze, whose flush runs DOC.RECOMPUTE itself)."""
    _bind()
    if doc is None or getattr(doc, "RecomputesFrozen", False) or getattr(doc, "Transacting", False):
        return None
    from foamcad.cad.feature_repair import lost_references  # noqa: PLC0415

    if not lost_references(doc):  # BUG-4088: a sketch whose support face was lost too
        return None
    return recompute_scheduled(doc, label=label)


def _report(label, doc):
    def done(result):
        if result is not None and not getattr(result, "succeeded", True) and not getattr(result, "needs_review", False):
            FoamApp.Console.PrintWarning("[FoamCAD] %s of %s did not finish cleanly\n" % (label, doc.Label))

    return done


def run_command(name: str, *args):
    """``FoamGui.runCommand(name, *args)``; for a brokered family the closing recompute becomes a pool task."""
    _bind()
    draft_helpers()
    if name in OPEN_COMMANDS and enabled():
        try:
            from .open_router import open_dialog  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from open_router import open_dialog  # type: ignore[no-redef]  # noqa: PLC0415
        return open_dialog()
    if name == "Std_Print":  # BUG-3212: the ribbon's Print opens FoamCAD's print form (Ctrl+P stays the system dialog)
        try:
            from .commands_views import print_dialog  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from commands_views import print_dialog  # type: ignore[no-redef]  # noqa: PLC0415
        return print_dialog()
    if name == "Std_PrintPdf":  # BUG-3284: the ribbon's Print to PDF opens FoamCAD's form, not the OS save dialog
        try:
            from .commands_views import pdf_dialog  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from commands_views import pdf_dialog  # type: ignore[no-redef]  # noqa: PLC0415
        return pdf_dialog()
    if name in SPREADSHEET_CSV:  # BUG-3403: FoamCAD's file dialog and the facade op, not the platform dialog
        try:
            from . import commands_param  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            import commands_param  # type: ignore[no-redef]  # noqa: PLC0415
        return getattr(commands_param, SPREADSHEET_CSV[name])()
    if name in SKETCH_COMMANDS:
        try:
            from . import commands_sketch  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            import commands_sketch  # type: ignore[no-redef]  # noqa: PLC0415
        if getattr(commands_sketch, SKETCH_COMMANDS[name])():
            return None  # done or refused there; else the stock command
    if name == "Std_WhatsThis":  # BUG-3413: the mode shows only as a cursor; the status line says what to do
        # Entered once the triggering event is handled: Enter in Find Command runs this inside the line edit's key
        # press, and that press, passed on to the dialog, reached the mode's own filter and left the mode at once.
        _schedule(0, lambda: FoamGui.runCommand(name, *args))
        _user_message(WHATS_THIS_TEXT)
        _schedule(0, _watch_whats_this)
        return None
    if name == "Std_Refresh" and enabled() and FoamApp.ActiveDocument is not None:  # NF-015: the Recompute button / F5 text
        return recompute_scheduled()
    family = family_of(name)
    doc = FoamApp.ActiveDocument
    if family is None or family in INLINE_FAMILIES or doc is None or not enabled():
        return FoamGui.runCommand(name, *args)
    state = _pending.get(doc.Name)
    if state is not None:  # our freeze is already on (a dialog is open): the one flush covers this command too
        state["names"].append(name)
        state["families"].add(family)
        return FoamGui.runCommand(name, *args)
    if getattr(doc, "RecomputesFrozen", False):  # the user's Hold Rebuild wins
        return FoamGui.runCommand(name, *args)
    _pending[doc.Name] = {"names": [name], "families": {family}}
    doc.RecomputesFrozen = True
    _IN_COMMAND[0] += 1
    try:
        result = FoamGui.runCommand(name, *args)
    except BaseException:
        _release(doc.Name, doc)
        raise
    finally:
        _IN_COMMAND[0] -= 1
    _schedule(FLUSH_DELAY_MS, lambda n=doc.Name: _flush(n))
    return result


def _release(doc_name, doc) -> None:
    """Give the freeze back (always paired with the freeze in run_command)."""
    _pending.pop(doc_name, None)
    try:
        doc.RecomputesFrozen = False
    except (ReferenceError, RuntimeError):  # the document closed under us
        pass


def _flush(doc_name: str) -> None:
    """GUI thread, queued: unfreeze and hand the one recompute to the scheduler once nothing is collecting input."""
    state = _pending.get(doc_name)
    if state is None:
        return
    doc = FoamApp.listDocuments().get(doc_name)
    if doc is None:  # closed meanwhile
        _pending.pop(doc_name, None)
        return
    if _dialog_open():
        _schedule(FLUSH_DELAY_MS, lambda: _flush(doc_name))
        return
    if not getattr(doc, "RecomputesFrozen", False):  # the user released it (Hold Rebuild toggled): nothing to give back
        _pending.pop(doc_name, None)
        return
    try:
        for family in state["families"]:
            types = _INLINE_TYPES.get(family, ())
            for obj in list(doc.Objects):
                if getattr(obj, "TypeId", "") in types and "Touched" in (getattr(obj, "State", None) or ()):
                    try:
                        obj.recompute()
                    except Exception as exc:  # noqa: BLE001 - the worker recompute still runs
                        FoamApp.Console.PrintWarning("[FoamCAD] %s did not recompute: %s\n" % (obj.Label, exc))
    finally:
        _release(doc_name, doc)
    if any("Touched" in (getattr(obj, "State", None) or ()) for obj in doc.Objects):
        recompute_scheduled(doc, label=", ".join(state["names"]))
