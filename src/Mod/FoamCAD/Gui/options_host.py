# SPDX-License-Identifier: LGPL-2.1-or-later
"""Contextual exact-entry host for FoamCAD tools (GUI plan GP2/GP5).

The host owns widgets and interaction only.  Callers capture the current GUI
selection and provide callbacks that dispatch through ``commands.invoke`` or
``commands.preview``; this module never mutates a document itself.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Callable

import FoamApp
import FoamGui
try:  # status-bar feedback for refusals (TI-B-011)
    from .statusbar import user_error, user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_warning  # type: ignore[no-redef]
try:  # the C2-host lifecycle rules are pure functions in toolmode
    from . import toolmode as lifecycle
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import toolmode as lifecycle  # type: ignore[no-redef]

from .native_tasks import in_command as in_native_command
from .ribbon_spec import TOOL_SCHEMAS
try:  # PLAN-034 E0: panel prompt line and hover text
    from . import pick_follow, tool_guidance
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import pick_follow  # type: ignore[no-redef]
    import tool_guidance  # type: ignore[no-redef]
try:  # BUG-1011: option labels and help follow the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


DOCK_NAME = "FoamCADOptions"
LENGTH_UNITS = ("mm", "cm", "m", "in", "ft")  # i18n-ok: unit symbols
ANGLE_UNITS = ("deg", "rad")  # i18n-ok: unit symbols
# Keep the exact-entry surface dense enough that the footer remains reachable
# in a short dock, while retaining a small visual separation between rows.
_OPTIONS_MARGIN = 4
_OPTIONS_SPACING = 2
#: BUG-4639: widest a value box beside its unit box grows (px); the rest of the row stays empty
_VALUE_WIDTH = 150
_ACTIVE_TOOL = [""]
#: The FoamCAD command whose Activated() is opening a form right now. Set by
#: ``commands.register`` for commands that are safe to re-run on a new pick.
_OPENING = [""]
#: M4P-A: GUI-thread seconds below which a preview is "light", and the burst window used after one.
_CHEAP_PREVIEW_S = 0.25
_CHEAP_BURST_MS = 10
_ESCAPE_FILTER = [None]
#: While a re-target re-runs its command: (command, {name: (kind, raw)},
#: keep-open, {name: default raw}) of the values the user edited on the
#: outgoing form and that form's defaults (ISSUE-26).
_CARRY = [None]
#: True while a form re-runs its own command (re-target, stay on the result): the outgoing form is being
#: replaced by the same tool, which is not a tool switch (PLAN-021 2B).
_REOPENING = [False]


def done_closes_empty(dock) -> bool:
    """BUG-4255: whether Done closes the form instead of applying: a pick-list tool (Boundary, Loft...) with no
    pick on any list (``_foamcad_nothing_picked``) has nothing to commit, so Done ends it as Cancel does."""
    empty = getattr(dock, "_foamcad_nothing_picked", None)
    try:
        return bool(callable(empty) and empty())
    except Exception:  # noqa: BLE001 - a list that cannot say keeps the ordinary Done
        return False


def done_closes_unedited(committed_stamp, current_stamp, touched) -> bool:
    """BUG-4197 (ruling Q5): whether Done closes a form kept open after a commit instead of committing again.

    ``committed_stamp``: the selection when the form was kept (or re-opened on the result) after its last commit,
    None before any commit. With no edit since (``touched`` false) and the same picks, Done has nothing new to
    apply: it closes the tool (Create Cylinder made a second, identical cylinder). Enter, an edit or a new pick
    still commits."""
    return committed_stamp is not None and not touched and current_stamp == committed_stamp


def carry_key(tool_id):
    """BUG-4705: what a form that recorded no opening command (a drawing panel) carries its typed values under
    when it opens again on the changed model; a recorded command carries under its own name."""
    return ("form", str(tool_id or ""))


def stale_text(rereads: bool) -> str:
    """What an open form says once the model changed under it (an Undo with the panel open). BUG-4705: a form
    that can open again on the model as it is now (``rereads``) says that Done does so; another one closes on
    Done (``stale_closed_text``)."""
    if rereads:
        return tr("The model changed. Done applies these values to the model as it is now.")
    return tr('The model changed. Reopen this tool to select its current geometry.')


def lost_pick_text() -> str:
    """F-14-2: the face, edge or body the tool holds is not on the changed model, or not with certainty."""
    return tr("The model changed. Pick the target again.")


def stale_closed_text(title) -> str:
    """BUG-4705: Done on a form the model changed under, when the tool cannot open again on it."""
    return tr("{title} closed: the model changed under it and nothing was applied. Open the tool "
              "again.").format(title=title)


#: The stock notification bubble (a top-level label the core names so).
BUBBLE_NAME = "NotificationBox_label"


def rects_overlap(a, b) -> bool:
    """Whether two ``(x, y, width, height)`` rectangles share any area (pure)."""
    return bool(a[2] > 0 and a[3] > 0 and b[2] > 0 and b[3] > 0
                and a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3])


#: BUG-4713: clear space between the Options panel and a notification bubble moved off it (px).
BUBBLE_GAP = 4


def bubble_place(box, panel, areas):
    """BUG-4713 (pure): where a notification bubble ``box`` lying over the Options panel ``panel`` goes instead:
    left or right of the panel, else above or below it, wholly inside the first of ``areas`` (the main window,
    then the screen) with room. All are ``(x, y, width, height)``. None: no room (the bubble is put away)."""
    _x, _y, width, height = box
    for left, top, area_width, area_height in areas:
        x = max(left, min(box[0], left + area_width - width))
        y = max(top, min(box[1], top + area_height - height))
        for spot in ((panel[0] - width - BUBBLE_GAP, y), (panel[0] + panel[2] + BUBBLE_GAP, y),
                     (x, panel[1] - height - BUBBLE_GAP), (x, panel[1] + panel[3] + BUBBLE_GAP)):
            if (left <= spot[0] and spot[0] + width <= left + area_width and top <= spot[1]
                    and spot[1] + height <= top + area_height
                    and not rects_overlap(spot + (width, height), panel)):
                return spot
    return None


def _clear_bubble(widget, dock, hide=True):  # pragma: no cover - requires a GUI session
    """BUG-4713: a notification bubble lying over the Options panel is moved beside it, or put away where there
    is no room. A press on the bubble only closes it, so in a narrow window the first Done under it did nothing.
    The notice stays in the notification list and the Report view; a tool's own warning is also in the status
    bar prompt. False: it still lies over the panel (no room, and ``hide`` is off)."""
    QtCore, QtGui, _ = _qt()
    origin = dock.mapToGlobal(QtCore.QPoint(0, 0))
    panel = (origin.x(), origin.y(), dock.width(), dock.height())
    rect = widget.geometry()
    box = (rect.x(), rect.y(), rect.width(), rect.height())
    if not rects_overlap(box, panel):
        return True
    areas = []
    window = FoamGui.getMainWindow()
    if window is not None:
        frame = window.frameGeometry()
        areas.append((frame.x(), frame.y(), frame.width(), frame.height()))
    screen = QtGui.QGuiApplication.screenAt(origin)
    if screen is not None:
        desk = screen.availableGeometry()
        areas.append((desk.x(), desk.y(), desk.width(), desk.height()))
    spot = bubble_place(box, panel, areas)
    if spot is not None:
        widget.move(*spot)
        return True
    if hide:
        widget.hide()
    return hide


def _keep_bubble_off(dock):  # pragma: no cover - requires a GUI session
    """BUG-4713: every notification bubble on screen is kept off the Options panel (``_clear_bubble``)."""
    try:
        _, _, QtWidgets = _qt()
        for widget in QtWidgets.QApplication.topLevelWidgets():
            if widget.objectName() == BUBBLE_NAME and widget.isVisible():
                _clear_bubble(widget, dock)
    except Exception:  # noqa: BLE001 - the dock or the bubble is being deleted
        pass


_BUBBLE_GUARD = [None]


def _watch_bubble():  # pragma: no cover - requires a GUI session
    """BUG-4713: the bubble is moved off the Options panel as it is shown, moved or resized, before it is on
    screen: the panel's 200 ms poll left a moment in which a press on Done only closed the bubble. Any console
    warning raises one (not only ``statusbar.user_warning``), so it is caught where it appears."""
    QtCore, _, QtWidgets = _qt()
    app = QtWidgets.QApplication.instance()
    if app is None or _BUBBLE_GUARD[0] is not None:
        return

    class _BubbleGuard(QtCore.QObject):
        bubble = None  # the label seen at its Show: its moves are told by identity, without a name lookup

        def eventFilter(self, watched, event, kind=None):  # noqa: N802 - Qt API
            shown = (event.type() if kind is None else kind) == QtCore.QEvent.Show
            if shown and isinstance(watched, QtWidgets.QWidget) and watched.objectName() == BUBBLE_NAME:
                self.bubble = watched
            elif shown or watched is not self.bubble:
                return False
            dock = _find()
            try:
                # hiding a window inside its own show event leaves it on screen: that is done on the next turn
                if dock is not None and dock.isVisible() and not _clear_bubble(watched, dock, hide=not shown):
                    QtCore.QTimer.singleShot(0, lambda: _keep_bubble_off(dock))
            except Exception:  # noqa: BLE001 - the dock or the bubble is being deleted
                pass
            return False

    from . import event_dispatch  # noqa: PLC0415

    _BUBBLE_GUARD[0] = _BubbleGuard(app)
    event_dispatch.install(app, _BUBBLE_GUARD[0],
                           (QtCore.QEvent.Show, QtCore.QEvent.Move, QtCore.QEvent.Resize))


def _run_opening(command):
    """Run a tool's own opening command again (FoamCAD_* only; ledger NF-052)."""
    FoamGui.runCommand(command)


def refused_pick_text() -> str:
    """PLAN-027 B: the refusal a pick-set check noted since the last call (`pick_set.take_refusal`), once."""
    try:
        from .pick_set import take_refusal  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from pick_set import take_refusal  # type: ignore[no-redef]  # noqa: PLC0415
    return take_refusal()


#: BUG-4115: picks named on the Target line before "+N more"; the line no longer grows with the selection.
TARGET_NAMES = 4


def target_line(targets) -> str:
    """The Target line's text for the picked `targets` (pure). BUG-4115: with 158 objects picked every name was
    listed, so the line grew by hundreds of pixels as the selection changed and moved every field below it."""
    if not targets:
        return tr('Pick a target')
    shown = ' → '.join(targets[:TARGET_NAMES])
    more = len(targets) - TARGET_NAMES
    return shown + (tr(' → … (+{count} more)').format(count=more) if more > 0 else '')


def name_target(dock, text):  # pragma: no cover - GUI
    """M7 D-B039-2/D-B054-7: a tool that needs no pick names what it acts on on the Target line, not "Pick a
    target" (as `primitive_frame` does for a new solid, BUG-4632)."""
    dock._foamcad_target = text
    label = dock.findChild(_qt()[2].QLabel, "FoamCADOptionsTarget")
    if label is not None:
        label.setText(tr("Target: {shown}{note}").format(shown=text, note=""))
def _close_opened_report(window, QtWidgets) -> None:  # pragma: no cover - GUI
    """D-B025-5: an Import Report that an import opened by itself closes when the next tool opens, so it does
    not stay beside the view for the next import; one opened from Repair > Import Report stays."""
    report = window.findChild(QtWidgets.QDockWidget, "FoamCADImportReport")
    if report is not None and report.isVisible() and closes_with_next_tool(report):
        report.hide()


def closes_with_next_tool(report) -> bool:
    """D-B025-5 (pure): whether the Import Report *report* was opened by an import, not by the user."""
    return bool(getattr(report, "_foamcad_opened_by_import", False))


#: D-B025-3: tools that take no target (they read or write a file); their panel has no Target line.
NO_TARGET_TOOLS = frozenset({"Import", "Print", "Print to PDF"})


def target_subs(names) -> str:
    """The picked sub-elements of one target on the Target line (pure), capped like the targets (BUG-4115)."""
    names = list(names)
    more = len(names) - TARGET_NAMES
    return ', '.join(names[:TARGET_NAMES]) + (tr(', … (+{count} more)').format(count=more) if more > 0 else '')


def retarget_note(refusal, title) -> str:
    """The Target-line note of a form whose command refused the new pick: the command's own words when it named
    the picks it will not use (BUG-3951), else the generic note; the form stays on its own target."""
    if refusal:
        return tr("{refusal} Still on this target.").format(refusal=refusal)
    return tr('the new pick is not a valid target for {title}.').format(title=title)


def selection_response(captured, current, last_seen, *, follows_selection=False,
                       can_retarget=False, places_clicks=False, own_target=False, commanded=None) -> str:
    """How an open tool reacts to a selection change (P1 #10).

    ``same``: nothing new to react to. ``keep``: an empty click; the tool stays
    on its captured target. ``retarget``: re-open the tool on the new pick.
    ``hold``: a new pick this tool cannot follow; it stays on its target and
    says so. ``extend``: the new selection keeps every captured pick and adds
    more (Ctrl+click); the tool re-opens on the larger target without applying
    the form first (owner decision 2026-11-22). Only an explicit close, Esc,
    another tool or a document change retires a tool.
    ``places_clicks``: the tool's own clicks place points (Spline, Polyline), so one that cleared the selection
    is a point, not an empty click that applies the form (BUG-4658).
    ``own_target``: the form's fields name what it acts on (a drawing panel's Sheet and View), so a pick in the
    view is never another target: a view clicked or dragged on the sheet is not answered "not a valid target".
    ``commanded``: the selection a selection command made (BUG-2596 mark). A tool that cannot follow it holds its
    target without calling it a new pick (M7 D-B031-8: Select Touching Faces' own result drew that hint).
    """
    if follows_selection or current == captured or current == last_seen or (places_clicks and not current):
        return "same"
    if own_target and current:
        return "same"
    if not current:
        return "keep"
    if not can_retarget:
        return "same" if commanded is not None and current == commanded else "hold"
    old, new = set(stamp_refs(captured)), set(stamp_refs(current))
    return "extend" if old and old < new else "retarget"


def still_targeting(captured, current, follows_selection=False) -> bool:
    """Whether a run is refused as "Still targeting <captured>": the selection now names something other than the
    target the form opened on (P1 #10; BUG-3822: a face of a body held whole is still that body). BUG-4260: a form
    opened on nothing (a drawing Dimension armed before any pick) has no target to hold; its picks are its fields,
    so a later selection never refuses it."""
    return bool(not follows_selection and captured and current and current != captured
                and not within_whole_target(captured, current))


def held_by_picks(current, held) -> bool:
    """BUG-3573 (R12-A): every pick of *current* lies on an object the form's pick boxes hold (*held*: object
    names). Combine's Base body / Tool body re-picked in the view leave the last picked face selected; that is
    the operands the boxes hold, not a new target, so Enter and Done apply instead of "Still targeting"."""
    return bool(current) and bool(held) and all(name in held for _document, name, _subs in current)


def within_whole_target(captured, current) -> bool:
    """PLAN-027 B2 (BUG-3822): every pick of *current* lies on an object *captured* holds whole. A face of the
    body a tool acts on whole (Scale on K01_box, then a click that landed on K01_box.Face6) is still that body,
    so Enter and Done apply to it instead of answering "Still targeting K01_box"."""
    whole = {(document, name) for document, name, subs in captured or () if not subs}
    return bool(current) and bool(whole) and all((document, name) in whole for document, name, _ in current)


def kept_click_restores(action) -> bool:
    """PLAN-027 B2 (BUG-3720): whether an empty click the tool did not commit puts the tool's target back in the
    view. The form keeps its target (D5: untouched defaults are not applied by a click outside), so the view and
    the armed tool's Enter go on showing and using it instead of "pick the surviving body"."""
    return action in ("none", "keep", "refuse")


#: PLAN-027 B2 (BUG-3788): a key that starts a value (as the in-canvas box takes it, manipulator.pill_takes_key).
_VALUE_START_KEYS = "0123456789.-+"


def view_key_to_field(text, *, held, pill, field, picking) -> bool:
    """PLAN-027 B2 (BUG-3788): whether a key typed in the 3D view while a form is open goes to the form's first
    value field. A digit was the stock view accelerator (0-6) when no in-canvas box was up (a missed field, a
    missed pick), so typing a value turned the view. Not with Ctrl/Alt, not while an in-canvas box owns typing
    (*pill*), not while a pick field is armed, and only when the form shows a value field (*field*)."""
    return (bool(text) and len(text) == 1 and text in _VALUE_START_KEYS and not held and not pill
            and bool(field) and not picking)


#: PLAN-021 D2: tools whose pending value is applied when the user leaves it (click away, pick another target,
#: release a dragged handle, start another tool), as SpaceClaim's Pull and Move do. Keyed by the tool id given
#: to ``show_options``; a title in ``_DONE_ONLY_TITLES`` keeps Done under a shared id. Every other tool
#: (Booleans, Prepare, Repair, patterns, import/export) keeps the explicit Done.
AUTO_APPLY_TOOLS = frozenset({
    "Pull", "Move", "Fillet", "Chamfer", "Measure",
    "Name", "Name Surface", "Name Volume",
    "SketchDimension", "SketchOffset", "SketchConvert",
})
_DONE_ONLY_TITLES = frozenset({"Shell Faces"})  # BUG-3192: Replace Face applies on leaving, as Pull does (D9)

#: BUG-3719 (PLAN-027 C): tools whose result is a new object made from the target. Re-opened on that result (2B.4),
#: the next Enter patterned the pattern or mirrored the mirror while panel edits went nowhere; after a commit these
#: tools go back to targeting for the next pick instead.
#: BUG-3955 (PLAN-027 NS4): Thicken (tool id "SurfaceThicken") makes a new solid from its surface the same way.
#: BUG-4069: Fillet and Chamfer consume their picked edges. Their re-find on the result took the nearest edge left,
#: a tangent edge of the new round, so the reopened tool previewed on it and its refusal ("radius probably too
#: large") was added to the commit's success report; they go back to targeting for the next edge instead.
#: BUG-4290: Ruled Surface makes a new surface from its two curves, which stay; re-opened on them, the next Enter
#: made a duplicate "Surface Ruled" step.
#: BUG-4605: Combine consumes its base and tool bodies into one result; re-run on that one body it refused ("select
#: the base body, then the tool body"), and that refusal replaced the commit's warning (the BUG-219 Refine fallback).
REARM_AFTER_COMMIT_TOOLS = frozenset({"Pattern", "Mirror", "SurfaceThicken", "Fillet", "Chamfer", "SurfaceRuled",
                                      "Combine"})


def stays_on_result(tool_id) -> bool:
    """Whether a tool kept open re-opens on its committed result (2B.4); False re-arms it for a new pick."""
    return str(tool_id or "") not in REARM_AFTER_COMMIT_TOOLS


def rearms_after_commit(dock) -> bool:
    """BUG-4091: a form its command marked ``_foamcad_rearm_after_commit`` (edge Pull: the edge it rounded or
    chamfered is gone) goes back to targeting after a kept-open commit, so the next pick opens it at its defaults."""
    return bool(getattr(dock, "_foamcad_rearm_after_commit", False))

#: Why an open tool is being left; ``enter`` and ``done`` are the explicit commits.
LEAVE_REASONS = ("enter", "done", "empty_click", "next_pick", "drag_release", "tool_switch", "document_switch")
_VALUE_KINDS = ("length", "angle", "number", "int")
_SETTING_KINDS = ("text", "path", "choice", "bool", "direction")
_CHOICE_KINDS = ("choice", "bool", "direction")


def auto_apply_for(tool_id, title="", explicit=None) -> bool:
    """Whether a tool applies its pending value on leaving (PLAN-021 D2); ``explicit`` overrides the table."""
    if explicit is not None:
        return bool(explicit)
    return str(tool_id or "") in AUTO_APPLY_TOOLS and str(title or "") not in _DONE_ONLY_TITLES


def shows_value_field(fields, shown=None) -> bool:
    """Whether the form shows a value field (*shown*: the names on screen; None: every field)."""
    return any(f.kind in _VALUE_KINDS and (shown is None or f.name in shown) for f in fields)


def counts_as_edit(fields, changed, shown=None) -> bool:
    """BUG-4187 (lead ruling Q-A2 (b), D5): whether the changed fields are an edit of the form. In a form that
    shows a value field, a changed choice, check box or direction alone is not: Enter still asks once and a click
    on empty canvas commits nothing (Pull edge with Action = Chamfer, as Edge round). A changed value, text or path
    (Stitch's name, BUG-3148) and a pick are. A form with no value field shown takes any change as the edit."""
    kinds = {field.name: field.kind for field in fields}
    if not shows_value_field(fields, shown):
        return bool(changed)
    return any(kinds.get(name) not in _CHOICE_KINDS for name in changed)


def has_pending_value(fields, changed, any_setting=False, shown=None) -> bool:
    """Whether the user changed a value the tool would apply (PLAN-021 2B.2).

    ``changed``: names of fields the user edited whose value now differs from the form's opening value. A
    numeric field is the value; a choice or check box alone is a setting for the next value and never
    commits by itself. A form with no numeric field (naming tools) takes its text fields as the value.
    ``any_setting``: a click on empty canvas (D9, BUG-3148) applies the form as it stands, so a changed text
    or path counts as the edit too, and a changed choice, check box or direction when the form shows no value
    field (BUG-4187, *shown* as in ``counts_as_edit``); picks never do.
    """
    kinds = {field.name: field.kind for field in fields}
    if any(kinds.get(name) in _VALUE_KINDS for name in changed):
        return True
    settings = _SETTING_KINDS if not shows_value_field(fields, shown) else ("text", "path")
    if any_setting and any(kinds.get(name) in settings for name in changed):
        return True
    if not any(field.kind in _VALUE_KINDS for field in fields):
        return any(kinds.get(name) in ("text", "path") for name in changed)
    return False


def typed_value(fields, edited) -> bool:
    """BUG-3484: the user typed a numeric value, even one equal to the opening value. A click on empty canvas
    accepts it as Enter does: Sized Rectangle opens at width 20, and 20 typed + a click committed nothing."""
    kinds = {field.name: field.kind for field in fields}
    return any(kinds.get(name) in _VALUE_KINDS for name in edited)


def prompt_field(fields, shown):
    """D5: the field the first untouched Enter focuses: the first value field shown, else the first other editable
    field shown (a choice, tick, text, path or direction: Make Drawing, Mirror); None for a form of picks only."""
    for kinds in (_VALUE_KINDS, _SETTING_KINDS):
        for field in fields:
            if field.kind in kinds and field.name in shown:
                return field.name
    return None


def enter_prompts(fields, shown, *, touched, primed) -> bool:
    """D5 (owner 2026-11-24; BUG-3589/3674/3765): whether Enter only asks for a value instead of committing.

    True while nothing was typed, dragged, chosen or picked in the form and it shows an editable field (*shown*:
    the names on screen): the first Enter focuses that field (``prompt_field``), the second one applies the values
    shown. BUG-4221 (lead ruling Q-A4): every form with an editable field asks, a value field or not (Make
    Drawing, Mirror, the exports); a form of picks only applies at once; Done always applies.
    """
    return not touched and not primed and prompt_field(fields, shown) is not None


def listed_picks(dock) -> bool:
    """BUG-3029: whether a pick-list tool (Fill, Boundary, ...: ``dock._foamcad_picks`` holds its lists) has
    picks listed. They are that tool's input, so a click on empty canvas commits them (D9), as a typed value
    does elsewhere; after a commit the lists start empty and the next click commits nothing."""
    model = (getattr(dock, "_foamcad_picks", None) or (None,))[0]
    rows = getattr(model, "rows", None) or {}
    return any(bool(listed) for listed in rows.values())


def keeps_commit_on_close(reason, running) -> bool:
    """Whether a commit still running after leaving by *reason* is left to finish when the form closes.

    PLAN-021 2B: a tool switch. BUG-3617 (lane D): Enter and Done are the user's explicit commit too; closing
    the form while the scheduled job ran (Esc, Cancel, the job's own close) cancelled the committed work.
    """
    return bool(running) and reason in ("tool_switch", "enter", "done")


def escape_cancels_commit(pending) -> bool:
    """BUG-3769 (owner D2): Esc stops a commit still running in the background, Done or Enter included: its worker
    is cancelled, the document stays as it was and the status line says so. Only the Close button, the job's own
    close and a tool switch leave an explicit commit to finish (BUG-3617, ``keeps_commit_on_close``)."""
    return bool(pending)


def leave_action(reason, *, auto_apply, pending, in_flight=False, gate=(True, ""), routed=True) -> str:
    """What leaving an open tool does with its pending value (PLAN-021 2B.2, the single ``leave`` step).

    ``commit``: apply it now. ``none``: nothing pending, carry on as before. ``keep``: a Done-only tool keeps
    the value pending. ``refuse``: the value cannot be applied (``gate`` from ``commit_gate``); the tool stays
    open and says why. ``notice``: the tool is going away without applying it; say so. ``busy``: a commit is
    already running. ``detach``: the tool goes away while its commit runs; the commit is left to finish.
    ``routed``: ``implicit_commit_routed()``; an implicit commit that would run on the GUI thread is not made.
    """
    if reason not in LEAVE_REASONS:
        raise ValueError(tr("unknown leave reason %r") % (reason,))
    explicit = reason in ("enter", "done")
    going = reason in ("tool_switch", "document_switch")
    if in_flight:
        return "detach" if going else "busy"
    if not pending and not explicit:
        return "none"
    if reason == "drag_release":
        return "keep"  # D9 (BUG-3017): a drag only fills the value box; a canvas click, Enter or Done commits
    if reason == "document_switch":
        return "notice"  # the other document is already active; applying here would act on the wrong one
    if reason == "empty_click":
        # D9 (BUG-2967/3029/3089/3096): a click on empty canvas commits at the box value in every tool, as in
        # Pull. It is the user's own commit, like Enter, so it is made inline when no worker runs it.
        return "commit" if gate[0] else "refuse"
    if not (explicit or (auto_apply and routed)):
        return "notice" if going else "keep"
    if not gate[0]:
        return "notice" if going else "refuse"
    return "commit"


CLICK_SLOP_PX = 4


#: The last empty-canvas click decisions (D9 C03), newest last: what the contract check reads when a click on
#: empty canvas did not commit.
CANVAS_TRACE = []


def trace_canvas(what):
    CANVAS_TRACE.append(str(what))
    del CANVAS_TRACE[:-20]


def refusal_text(names, reasons) -> str:
    """BUG-3398: Done/Enter refused by a field error says which field and why, not a generic line."""
    shown = [f"{str(name).removesuffix(' error').rstrip(':')}: {reason}" for name, reason in zip(names, reasons)]
    if not shown:
        return tr("Correct the value marked in the panel first.")
    return tr("Not applied. {reasons}").format(reasons="; ".join(shown))


def is_canvas_click(press, release, slop=CLICK_SLOP_PX) -> bool:
    """A press and release this close together are a click, not a drag (orbit, pan, handle), D9."""
    return abs(release[0] - press[0]) <= slop and abs(release[1] - press[1]) <= slop


def implicit_commit_routed(operation="") -> bool:
    """Whether an implicit commit (click away, next pick, drag release, tool switch) may be made now.

    Only one a worker runs: an implicit commit must never be what freezes the window. Inline execution and the
    scheduler's pinned commands run on the GUI thread, so their value waits for Enter or Done. Lane 2D owns the
    routing and may change this answer (PLAN-021 2B, lead rule 3).
    """
    try:
        from . import job_host
    except ImportError:  # no Qt (unit tests) or no scheduler: nothing is routed
        return False
    if job_host.mode() != "scheduled":
        return False
    from foamcad.facade.history import FACADE_LEVEL
    from foamcad.sched.scheduler import CHANGESET_GAPS, GUI_PROCESS
    return str(operation or "") not in (FACADE_LEVEL | CHANGESET_GAPS | GUI_PROCESS)


def switch_order(action, receipt=None) -> str:
    """When the next tool may read the selection after the old one was left for it (PLAN-021 2B).

    ``open``: nothing was applied, build it now. ``reopen``: the old value was applied, so face names may
    have changed under the selection the next tool read; it opens again on the next turn. ``after_receipt``:
    the old commit runs in a worker; the next tool opens when that receipt is done, on the selection then.
    """
    if action not in ("commit", "detach"):
        return "open"
    if receipt is not None and not getattr(receipt, "done", True):
        return "after_receipt"
    return "reopen" if action == "commit" else "open"


_OPERATIONS = {}


def operation_for(command) -> str:
    """The facade operation a ribbon command runs (``ribbon_spec``), or ``""``."""
    if not _OPERATIONS:
        from .ribbon_spec import iter_buttons
        for _tab, _group, button in iter_buttons():
            if button.action and button.facade:
                _OPERATIONS.setdefault(button.action, button.facade)
    return _OPERATIONS.get(str(command or ""), "")


#: OD-1 (owner 2026-12-19, replaces D9 "every tool starts ticked"): how the tool on screen was started. A single
#: click on its button closes it after Done / Enter; a double click keeps it open after each Done, until Esc or
#: another tool. The "Keep tool open" box shows this and can still be changed by hand. Same for every tool.
_STAYS_OPEN = [False]
#: The command a ribbon click is running now: a card opened meanwhile is that tool's (assembly_card_host.adopt).
OPENER = [""]


def keep_open_default(tool_id, auto_apply) -> bool:
    """"Keep tool open" for a form that opens now: ticked only for a tool started by a double click (OD-1)."""
    return _STAYS_OPEN[0]


def stays_open() -> bool:
    """OD-1: whether the tool on screen was started by a double click (or its box ticked): it works again and again."""
    return _STAYS_OPEN[0]


def run_once(command, run=None):  # pragma: no cover - GUI
    """OD-1: start *command* from a single click, a key, a menu or a panel button: one use, whatever the last ribbon
    click was. A command that leaves the double-clicked tool open (Fit View, Hide) does not end its staying open."""
    held, mode = _STAYS_OPEN[0], lifecycle.armed()
    dock = _find() if held else None
    launched(False)
    result = (run or FoamGui.runCommand)(command)
    if (held and (dock is not None or mode is not None) and getattr(mode, "command", "") != command
            and _find() is dock and lifecycle.armed() is mode):
        launched(True)
    return result


def launched(stays_open):  # pragma: no cover - GUI
    """OD-1: a ribbon click (False) or double click (True) starts a tool. The double click's second click lands
    after the first one opened the tool, so a form already on screen is ticked here."""
    _STAYS_OPEN[0] = bool(stays_open)
    try:
        dock = _find()
    except ImportError:  # plain CPython (ribbon tests): no Qt, so no form on screen
        dock = None
    box = getattr(dock, '_foamcad_keep_box', None) if dock is not None else None
    if box is not None:
        try:
            box.setChecked(_STAYS_OPEN[0])
        except RuntimeError:  # BUG-4741: the box of a form being put away is gone before the form
            pass


def remember_keep_open(value):
    """The box changed by hand: the form the tool reopens after Done keeps that choice (OD-1)."""
    _STAYS_OPEN[0] = bool(value)


# ---- 2C.5: typed expressions, remembered options, remembered folders -------

#: BUG-2459: a field kind in words (a refusal names it); the kinds stay codes.
_KIND_WORDS = {"length": "length", "angle": "angle"}


def entry_value(text, kind, unit, rows=()) -> float:
    """A number field's typed text as a value in the unit the field shows (PLAN-021 2C.5).

    Accepts arithmetic (``"20/3 + 2"``), a unit on any number (``"1 in + 5 mm"``) and parameter names
    (``"wall * 2"``), through the safe formula evaluator (`foamcad.param.formula`, no ``eval``). A bare
    number is read in the field's unit; ``rows`` are `Facade.parameters()` rows. Raises ValueError with
    the reason when the text is not a value of this kind.
    """
    from foamcad.param import dimensions as D
    from foamcad.param.formula import FormulaError, evaluate_typed
    from . import unit_override
    from .result_text import facade_text

    scope = {}
    for row in rows or ():
        name = row.get("export_name") if isinstance(row, dict) else None
        if name:
            try:
                scope[name] = (float(row.get("value", 0.0)), D.vector_of(row.get("dimension", "")))
            except (TypeError, ValueError):
                continue
    try:
        value, dims = evaluate_typed(str(text).strip(), scope)
    except FormulaError as exc:
        raise ValueError(facade_text(exc)) from None  # BUG-5007
    value = float(value)
    if dims == D.SCALAR:
        return value
    want = {"length": D.LENGTH, "angle": D.ANGLE}.get(kind)
    if want is None or dims != want:
        raise ValueError(tr("%s is %s, not %s") % (str(text).strip(), tr(D.name_of(dims)),
                                               tr(_KIND_WORDS.get(kind, kind)) if want is not None
                                               else tr("a plain number")))
    return unit_override.convert(value, kind, unit_override.BASE[kind], unit or unit_override.BASE[kind])


#: A6-17: the tint of faces a form marks (Protect Faces); a view overlay, never the selection or the document.
MARK_TINT = (0.2, 0.6, 1.0)
_MARK_CHANNEL = "form_marks"
_MARKED = [""]  # the document whose faces a form has tinted
_MARKED_BY = [None]  # the form (dock) that tinted them


def marks_belong_to(owner, retiring) -> bool:
    """A6-17 (round B): whether retiring *retiring* clears the tint *owner* made. An outgoing form retired
    after its replacement tinted faces must leave the replacement's tint (seen live on build 2)."""
    return owner is None or owner is retiring


def tint_groups(refs) -> dict:
    """A6-17: face refs grouped for the overlay: ``{"Box": [1, 3], "Part": [2]}`` (1-based face numbers).

    The object is the last object segment of the ref (``"Asm.Part.Face2"`` -> ``"Part"``); a ref that is not a
    face is left out.
    """
    groups = {}
    for ref in refs or ():
        head, _, element = str(ref).rpartition(".")
        if not head or not element.startswith("Face") or not element[4:].isdigit():
            continue
        name = head.rstrip(".").rpartition(".")[2]
        if name and int(element[4:]) not in groups.setdefault(name, []):
            groups[name].append(int(element[4:]))
    return groups


def mark_faces(refs, rgb=MARK_TINT, owner=None):  # pragma: no cover - GUI
    """A6-17: tint *refs* (faces of the active document) while the form is open; ``[]`` clears.

    Uses the analysis overlay (`analysis_overlay`, a copy of the body's own triangles drawn on top, every node
    unpickable): view state and the document are not touched, so nothing is saved, undone or selected. The form
    retires it on Done, Cancel, Esc and a tool switch (`_retire`).
    """
    from . import analysis_overlay

    clear_marked_faces()
    document = FoamApp.ActiveDocument
    groups = tint_groups(refs)
    if document is None or not groups:
        return False
    overlay = analysis_overlay.start(document.Name, _MARK_CHANNEL)
    _MARKED[0], _MARKED_BY[0] = document.Name, owner
    shown = False
    for name, faces in groups.items():
        obj = document.getObject(name)
        if obj is not None:
            shown = overlay.paint_faces(obj, {face: tuple(rgb) for face in faces}) or shown
    return shown


def clear_marked_faces():  # pragma: no cover - GUI
    name, _MARKED[0], _MARKED_BY[0] = _MARKED[0], "", None
    if not name:
        return False
    from . import analysis_overlay

    return analysis_overlay.clear(name, _MARK_CHANNEL)


def path_problem(field, text) -> str:
    """A6-24: why a path field's text cannot be applied ("" when it can)."""
    import os

    text = str(text or "").strip()
    if not text:
        if not getattr(field, "required", False):
            return ""
        return tr("choose a folder") if field.path_mode == "folder" else tr("choose a file")
    if field.path_mode == "open" and not os.path.isfile(text):
        return tr("no such file: %s") % text
    if field.path_mode == "folder" and getattr(field, "required", False) and not os.path.isdir(text):
        return tr("no such folder: %s") % text
    return ""


def typed_picks(field, text, exists=None):
    """BUG-2763: the references typed into a pick box, as the box keeps them, and why they cannot be taken.

    Returns ``(refs, problem)``; *problem* is "" when every reference is taken. Each reference must pass *exists*
    (``exists(ref)`` -> "" or why: no such object or element) and the field's filter and limit, as a view pick
    would. An empty box is no problem here (a required pick is the command's to refuse)."""
    try:
        from .pick_list import PickList, kind_of, kind_with_article  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from pick_list import PickList, kind_of, kind_with_article  # type: ignore[no-redef]  # noqa: PLC0415
    slot = pick_slot(field)
    model = PickList([slot])
    for ref in pick_refs(text):
        why = exists(ref) if exists is not None else ""
        if why:
            return tuple(model.refs(field.name)), why
        if model.add_to(field.name, ref) is None:
            if model.full(field.name):
                return tuple(model.refs(field.name)), tr("%s takes %d reference(s); remove one") % (
                    tr(slot.label), slot.limit)
            if model.find(model.listed(field.name, ref)) is not None:
                continue  # typed twice: kept once
            wants = tr(" or ").join(kind_with_article(k) for k in slot.kinds)
            return tuple(model.refs(field.name)), tr("%s takes %s; %s is %s") % (
                tr(slot.label), wants, ref, kind_with_article(kind_of(ref)))
    return tuple(model.refs(field.name)), ""


def ref_problem(ref, document=None) -> str:  # pragma: no cover - needs a document
    """BUG-2763: why a typed reference names nothing in *document* (the active one): "" when it does."""
    import FoamApp  # noqa: PLC0415

    doc = document if document is not None else FoamApp.ActiveDocument
    if doc is None:
        return tr("no document is open")
    head, _, sub = str(ref).partition(".")
    obj = doc.getObject(head)
    if obj is None:
        found = doc.getObjectsByLabel(head)
        obj = found[0] if len(found) == 1 else None
    if obj is None:
        return tr("%s: no object named %s") % (ref, head)
    last = sub.rpartition(".")[2]
    if any(last.startswith(k) and last[len(k):].isdigit() for k in ("Face", "Edge", "Vertex")):
        try:
            element = obj.getSubObject(sub)
        except Exception:  # noqa: BLE001 - a bad sub-path reads as missing
            element = None
        if element is None or getattr(element, "isNull", lambda: False)():
            return tr("%s: %s has no %s") % (ref, head, last)
    return ""


def entry_problem(text, kind, unit, rows=()) -> str:
    """Why *text* is not a value of this field ("" when it is), PLAN-021 A1-09: the field-anchored error an
    invalid typed expression raises on commit or Enter instead of silently keeping the old number."""
    if not str(text).strip():
        return tr("enter a value")
    try:
        entry_value(text, kind, unit, rows)
    except (ValueError, ImportError) as exc:
        return kernel_words(exc) or tr("not a value")
    return ""


def range_problem(value, minimum, maximum) -> str:
    """BUG-3089: why *value* is outside the field's range [minimum, maximum] ("" when it is inside); a typed
    value is refused with this reason instead of being clamped to the nearest limit."""
    if value < minimum:
        return tr("{value:g} is below the smallest allowed value, {limit:g}").format(value=value, limit=minimum)
    if value > maximum:
        return tr("{value:g} is above the largest allowed value, {limit:g}").format(value=value, limit=maximum)
    return ""


def typed_problem(key_text, kind) -> str:
    """D9 C11 (BUG-3019): why a key a number box refused was refused ("" for a character that can be part of a
    number: a refused digit is a range or a selection matter, said by the field's own range)."""
    key_text = str(key_text or "")
    if not key_text or all(ch in "0123456789.,-+eE" for ch in key_text):
        return ""
    word = tr("a whole number") if kind == "int" else tr("a number")
    return tr("'{text}' is not part of a value: type {word}").format(text=key_text, word=word)


def enter_problem(watched, widgets):
    """``(field name, reason)`` when Enter on *watched* (a field's box, or its line edit) would commit text that
    is not a value, else ``(None, "")`` (A1-09, round B: Enter used to revert it and apply the old number)."""
    owner = watched if hasattr(watched, "_foamcad_problem") else getattr(watched, "parentWidget", lambda: None)()
    name = next((key for key, (box, _) in widgets.items() if box is owner), None)
    problem = getattr(owner, "_foamcad_problem", None)
    reason = problem() if name is not None and problem is not None else ""
    return (name, reason) if reason else (None, "")


class FieldError(ValueError):
    """A1-13 / A2-30: a refusal from a tool's ``params(values)`` that names the field it is about.

    ``raise FieldError("distance", "must be more than 0")``: the options form marks that field and shows the
    text beside it until the field is next edited. A plain ValueError still lands on the status line only.
    """

    def __init__(self, name, text):
        super().__init__(str(text))
        self.field = str(name)
        self.text = str(text)


#: A facade refusal that names a parameter: params.py "missing required parameter 'x'",
#: dispatch.py "parameter 'x' is a bare number".
_NAMED_PARAMETER = re.compile(r"parameter\s+['\"]?([A-Za-z_]\w*)")


def field_error(problem, names):
    """(field, text) when *problem* names one of *names*, else None (A1-13 / A2-30).

    *problem* is an exception (a `FieldError` names its field) or a facade result/receipt whose
    ``error_code`` is INVALID_INPUT and whose message names a parameter that is a field of the form.
    """
    names = set(names)
    if isinstance(problem, FieldError):
        return (problem.field, problem.text) if problem.field in names else None
    if problem is None or isinstance(problem, BaseException):
        return None
    code = getattr(problem, "error_code", "")
    code = getattr(code, "value", code)
    if str(code or "") != "INVALID_INPUT":
        return None
    message = str(getattr(problem, "message", "") or "")
    for match in _NAMED_PARAMETER.finditer(message):
        if match.group(1) in names:
            return match.group(1), message
    return None


#: Kinds a tool remembers between uses (2C.5); text and picks name things of one model, so they are not.
_REMEMBERED_KINDS = ("length", "angle", "number", "int", "choice", "bool")


#: BUG-2408: end conditions that need no picked reference; any other end condition is never remembered.
NO_REFERENCE_ENDS = frozenset({"Dimension", "Blind", "Through All", "Up To First", "Up To Last", "Up To Next",
                               "Symmetric", "Two Sides"})


def rememberable(field, raw) -> bool:
    """BUG-2408/BUG-2446: whether a tool may remember *raw* for *field*.

    The field says so where it is defined (`OptionField.remember`): False for a value that describes one
    model (a flow direction or axis, a direction/normal/side reference, a plane, a target, Thin and its
    wall), or the set of choice values that need no pick (an end condition). A choice naming a picked or
    reference input ("Reference", "Picked edge", "Up to ...") and every pick, direction, text or path are
    never remembered either.
    """
    if field.kind not in _REMEMBERED_KINDS or field.remember is False:
        return False
    if field.remember is not True:
        return str(raw) in field.remember  # the field lists the values it may remember
    if field.kind == "choice":
        lowered = str(raw).lower()
        return "pick" not in lowered and "reference" not in lowered and not lowered.startswith("up to ")
    return True


#: D1 (owner 2026-11-24, BUG-3678): options of one run only. They go back to their default when the tool opens again
#: on the result of its commit, so a plain Move after a copying one moves.
PER_RUN_FIELDS = {"Move": ("copy", "count")}


def per_run_fields(tool_id, dock=None) -> set:
    """The fields of *tool_id* a commit does not carry over, with those a gesture set (``_foamcad_per_run``)."""
    return set(PER_RUN_FIELDS.get(tool_id, ())) | set(getattr(dock, "_foamcad_per_run", None) or ())


def changed_against(fields, raws, applied, edited) -> set:
    """The fields whose value on screen differs from what the model has (*applied*: the form's opening
    defaults), among those the user edited or the form prefilled (BUG-2416: a recalled value is not applied
    yet, so Enter, OK and click-away commit it)."""
    return {field.name for field in fields
            if field.name in edited and raws.get(field.name) != applied.get(field.name)}


def _tuples(value):
    return tuple(value) if isinstance(value, list) else value


def options_memory(fields, raws, defaults, edited, previous=None, shown=None) -> dict:
    """What a tool keeps of a successful apply: the edited values and the defaults they replaced.

    ``raws``/``defaults`` map a field name to ``_raw`` values; the result is JSON-ready and, read back
    with `recalled_options`, gives `carried_values` its ``before`` so a field whose default follows the
    target (Move's absolute position) is never overwritten by a remembered value.
    BUG-2739 (D5): with ``shown`` (the names of the fields on screen at the commit: row shown, group open), a
    field not on screen is never remembered, and what it remembered before is forgotten.
    """
    memory = {"carry": dict((previous or {}).get("carry", {})), "before": dict((previous or {}).get("before", {}))}
    for field in fields:
        if shown is not None and field.name not in shown:
            memory["carry"].pop(field.name, None)
            memory["before"].pop(field.name, None)
            continue
        if field.name not in edited or field.name not in raws or not rememberable(field, raws[field.name]):
            continue
        raw, default = raws[field.name], defaults.get(field.name)
        memory["carry"][field.name] = [field.kind, list(raw) if isinstance(raw, tuple) else raw]
        memory["before"][field.name] = list(default) if isinstance(default, tuple) else default
    return memory


def recalled_options(memory, fields, now) -> dict:
    """The remembered values the form opening with defaults ``now`` takes (`carried_values` rules)."""
    if not memory:
        return {}
    carry = {name: (kind, _tuples(raw)) for name, (kind, raw) in memory.get("carry", {}).items()}
    before = {name: _tuples(value) for name, value in memory.get("before", {}).items()}
    before = {name: before.get(name, now.get(name)) for name in now}
    carry = {name: entry for name, entry in carry.items()
             if any(f.name == name and rememberable(f, entry[1]) for f in fields)}  # BUG-2408: old memories too
    return carried_values(carry, [f for f in fields if f.kind in _REMEMBERED_KINDS], before, now)


def groups_to_reveal(fields, recalled, defaults) -> set:
    """BUG-2739 (D5): the collapsed groups a form opens expanded and marked: those holding a recalled value that
    differs from what the field opened with, so a remembered option is never applied hidden."""
    return {field.group for field in fields
            if field.group and field.name in recalled and recalled[field.name] != defaults.get(field.name)}


_OPTIONS_GROUP = "User parameter:BaseApp/Preferences/Mod/FoamCAD/ToolOptions"
_FOLDERS_GROUP = "User parameter:BaseApp/Preferences/Mod/FoamCAD/DialogFolders"


def _stored(group, key, value=None):  # pragma: no cover - preference store
    """Read (``value`` None) or write one string preference; "" without a store."""
    import json
    try:
        params = FoamApp.ParamGet(group)
        if value is None:
            return params.GetString(str(key), "")
        params.SetString(str(key), value if isinstance(value, str) else json.dumps(value))
    except Exception:  # noqa: BLE001 - no preference store (tests)
        return ""
    return ""


#: PLAN-027 B (systemic item 6: BUG-3556/3602/3633/3670/3678/3698/3700/3717/3800/3879): every tool opens at
#: its declared default and two windows never share tool state. The 2C.5 recall of the last applied options
#: came back through the user preferences, which every running window reads, so Pull opened at a stale
#: distance and Result, Combine at Subtract, Move with "a copy" ticked. Off until the owner decides whether
#: tool values persist (parked question); a re-target inside one open form still keeps what was typed.
RECALL_LAST_USED = False
#: BUG-4761 (owner decision, PLAN-037): Export keeps what Export with Options was last applied with, as its panel says;
#: the plain Export writes with it (`commands_export.quick_values`). The form itself still opens at its defaults.
KEEPS_LAST_USED = ("Export",)


def last_used(fields, raws, defaults, shown, previous) -> dict:
    """What a KEEPS_LAST_USED tool stores: this apply's values; a field of this form left at its default is forgotten,
    one of another form (another file format) stays as it was."""
    names = {field.name for field in fields}
    kept = {part: {name: value for name, value in (previous or {}).get(part, {}).items() if name not in names}
            for part in ("carry", "before")}
    return options_memory(fields, raws, defaults, {n for n in raws if raws[n] != defaults.get(n)}, kept, shown)


def opening_recall(tool_id, fields, initial) -> dict:
    """The remembered values a form opening with defaults *initial* takes: none while `RECALL_LAST_USED` is off."""
    if not RECALL_LAST_USED:
        return {}
    return recalled_options(load_options(tool_id), fields, initial)


def load_options(tool_id) -> dict:  # pragma: no cover - preference store
    import json
    try:
        return json.loads(_stored(_OPTIONS_GROUP, tool_id) or "{}")
    except ValueError:
        return {}


def save_options(tool_id, memory):  # pragma: no cover - preference store
    _stored(_OPTIONS_GROUP, tool_id, memory)


#: PLAN-032 E: where each file dialog was left inside the project, for this session only
_PROJECT_FOLDERS: dict = {}


def dialog_folder(key, fallback="") -> str:  # pragma: no cover - preference store
    """The folder the *key* file dialog was last left in (2C.5), else *fallback*. PLAN-032 E: in a project, its
    ``design`` folder, or the folder inside it the dialog was left in since."""
    import os
    from foamcad.support import project_files
    project = project_files.models_folder()
    if project:
        left = _PROJECT_FOLDERS.get(key, "")
        return left if project_files.inside_project(left) and os.path.isdir(left) else project
    folder = _stored(_FOLDERS_GROUP, key)
    return folder if folder and os.path.isdir(folder) else str(fallback or "")


def first_folder(candidates, isdir) -> str:
    """BUG-4440: the first of *candidates* that *isdir* accepts, else ""."""
    return next((str(folder) for folder in candidates if folder and isdir(str(folder))), "")


def default_dialog_folder() -> str:  # pragma: no cover - preference store
    """BUG-4440: where a file dialog with no remembered folder opens: the stock dialogs' last-used folder
    (General/FileOpenSavePath), else the user's Documents, else the profile's home. Never the process's working
    directory: FoamCAD.exe runs in its bin folder, and listing its hundreds of DLLs hung the GUI thread."""
    import os
    QtCore = _qt()[0]
    general = FoamApp.ParamGet("User parameter:BaseApp/Preferences/General")
    documents = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.StandardLocation.DocumentsLocation)
    return first_folder((general.GetString("FileOpenSavePath", ""), documents, FoamApp.ConfigGet("UserHomePath"),
                         os.path.expanduser("~")), os.path.isdir)


def remember_folder(key, path):  # pragma: no cover - preference store
    import os
    from foamcad.support import project_files
    if path:
        path = str(path)
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        if project_files.models_folder():
            _PROJECT_FOLDERS[key] = folder
        else:
            _stored(_FOLDERS_GROUP, key, folder)


def filter_patterns(filters) -> tuple:
    """Every ``.ext`` a Qt filter string names, in order: ``"STEP (*.step *.stp);;IGES (*.igs)"`` ->
    ``(".step", ".stp", ".igs")``. ``*`` alone names none."""
    import re
    return tuple("." + ext.lower() for ext in re.findall(r"\*\.([A-Za-z0-9_]+)", str(filters or "")))


def with_filter_suffix(path, selected_filter, filters="") -> str:
    """A6-23: a save name typed without a known extension gets the first extension of the chosen filter.

    ``"C:/out/part"`` with ``"STEP (*.step *.stp)"`` -> ``"C:/out/part.step"``; a name that already ends in an
    extension any of *filters* (or the chosen filter) names is left alone; a filter with no extension
    (``All files (*)``) adds none.
    """
    import os
    path = str(path or "")
    chosen = filter_patterns(selected_filter)
    if not path or not chosen:
        return path
    import re
    # D-B089-3: a two-part ending (*.foamcadmacro.json) is added whole, once; PullTen got .foamcadmacro only
    whole = tuple("." + e.lower().rstrip(".") for e in re.findall(r"\*\.([A-Za-z0-9_.]+)", str(selected_filter)))
    if whole and whole[0].count(".") > 1:
        return path if path.lower().endswith(whole[0]) else path + whole[0]
    ext = os.path.splitext(os.path.basename(path))[1].lower()
    if ext and ext in (filter_patterns(filters) + chosen):
        return path
    return path + chosen[0]


def filter_for_name(name, filters) -> str:
    """PLAN-027 B2 (BUG-3751): the entry of *filters* (``"STEP (*.step);;IGES (*.igs)"``) whose extension the typed
    file *name* ends in, or "" (no extension, or one no entry names). The format follows the typed extension, so
    the type box follows it too instead of staying on STEP."""
    import os
    ext = os.path.splitext(os.path.basename(str(name or "")))[1].lower()
    if not ext:
        return ""
    return next((entry for entry in str(filters or "").split(";;") if ext in filter_patterns(entry)), "")


def _dont_use_native_dialog() -> bool:
    """Preferences > General > Dialog "DontUseNativeDialog" (BUG-3002), read as the core file dialog reads it."""
    try:
        return bool(FoamApp.ParamGet("User parameter:BaseApp/Preferences/Dialog").GetBool("DontUseNativeDialog",
                                                                                           False))
    except Exception:  # noqa: BLE001 - no preference store (tests): the platform dialog
        return False


#: BUG-3348/3370/3385/3403: the objectName of FoamCAD's own (Qt) file dialog; its fields keep Qt's names
#: (``fileNameEdit``, ``fileTypeCombo``, ``lookInCombo``, ``buttonBox``).
FILE_DIALOG_NAME = "FoamCADFileDialog"


def unknown_extension(name, filters) -> bool:
    """D28 (BUG-3751): whether the typed file *name* ends in an extension none of *filters* names (a name with
    no extension, or filters with an ``All files (*)`` entry, are never refused)."""
    import os
    ext = os.path.splitext(os.path.basename(str(name or "")))[1].lower()
    patterns = filter_patterns(filters)
    return bool(ext and patterns and "(*)" not in str(filters) and ext not in patterns)


def qt_file_dialog_wanted(preference: bool, input_enabled: bool) -> bool:
    """Whether FoamCAD's file dialogs are Qt's own dialog rather than the operating system's.

    The preference (Dialog/DontUseNativeDialog, BUG-3002) asks for it; so does a window that serves the GUI input
    tools (FOAMCAD_MCP_INPUT=1): their simulated Qt events cannot reach a native dialog, which also holds every
    other call until a person closes it (BUG-3348/3370/3385/3403)."""
    return bool(preference or input_enabled)


def _input_enabled() -> bool:
    try:
        from foamcad.agent.input_tools import enabled  # noqa: PLC0415
        return enabled()
    except Exception:  # noqa: BLE001 - no agent package: the preference alone decides
        return False


def focus_file_name(name_edit, later) -> None:
    """BUG-4335 (R12-B4): Qt's own file dialog opened with the keyboard on its file list, so a path typed at once
    went to the list's type-ahead and Save wrote the suggested name into the last folder. The file name box takes
    the keys once the dialog shows (*later* is ``QTimer.singleShot``), its text selected so typing replaces it,
    as the operating system's dialog does."""
    if name_edit is None:
        return

    def take():
        name_edit.setFocus()
        name_edit.selectAll()
    later(0, take)


def _qt_file_dialog(QtWidgets, mode, parent, caption, start, filters):  # pragma: no cover - GUI
    """(chosen, selected filter) from a modal Qt QFileDialog named `FILE_DIALOG_NAME`; chosen is "" or [] when
    cancelled, a list for ``open_many``."""
    dialog = QtWidgets.QFileDialog(parent, caption, start, "" if mode == "folder" else filters)
    dialog.setObjectName(FILE_DIALOG_NAME)
    dialog.setOption(QtWidgets.QFileDialog.Option.DontUseNativeDialog, True)
    Mode = QtWidgets.QFileDialog.FileMode
    if mode == "folder":
        dialog.setFileMode(Mode.Directory)
        dialog.setOption(QtWidgets.QFileDialog.Option.ShowDirsOnly, True)
    elif mode == "open_many":
        dialog.setFileMode(Mode.ExistingFiles)
    elif mode == "save":
        dialog.setFileMode(Mode.AnyFile)
        dialog.setAcceptMode(QtWidgets.QFileDialog.AcceptMode.AcceptSave)
        try:
            name_edit = dialog.findChild(QtWidgets.QLineEdit, "fileNameEdit")
        except Exception:  # noqa: BLE001 - no name box to follow: the dialog works as before
            name_edit = None

        def follow_extension(text):  # BUG-3751: the type box shows the format the typed extension picks
            entry = filter_for_name(text, filters)
            if entry and entry != dialog.selectedNameFilter():
                typed, cursor = name_edit.text(), name_edit.cursorPosition()
                dialog.selectNameFilter(entry)
                if name_edit.text() != typed:  # Qt may rewrite the suffix when the filter changes
                    name_edit.setText(typed)
                    name_edit.setCursorPosition(cursor)

        if name_edit is not None:
            name_edit.textChanged.connect(follow_extension)
    else:
        dialog.setFileMode(Mode.ExistingFile)
    if mode != "folder":
        try:
            focus_file_name(dialog.findChild(QtWidgets.QLineEdit, "fileNameEdit"), _qt()[0].QTimer.singleShot)
        except Exception:  # noqa: BLE001 - no name box to focus: the dialog works as before
            pass
    try:
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return ([] if mode == "open_many" else ""), ""
        files = [str(f) for f in dialog.selectedFiles()]
        selected = dialog.selectedNameFilter() if mode != "folder" else ""
        return (files if mode == "open_many" else (files[0] if files else "")), str(selected or "")
    finally:
        dialog.deleteLater()


def document_left(before) -> bool:
    """BUG-5047: whether *before*, ``FoamApp.ActiveDocument`` as a modal dialog opened, was closed or is no longer the
    active document (a script or an MCP client can do that in the dialog's loop); the status bar says so. What the
    dialog was asked for would go into another document, or into none."""
    if getattr(FoamApp, "ActiveDocument", None) is before:
        return False
    from .statusbar import say  # noqa: PLC0415

    say(tr("Cancelled: the document was closed or another one became active while the dialog was open"), 5000)
    return True


def file_dialog(mode, parent, caption, filters="", key="default", name="", *,
                with_filter=False, known_only=False, any_document=False):  # pragma: no cover - GUI
    """`_file_dialog`, cancelled when `document_left`; ``any_document=True``: the file is not for the active document."""
    before = getattr(FoamApp, "ActiveDocument", None)
    chosen = _file_dialog(mode, parent, caption, filters, key, name, with_filter=with_filter, known_only=known_only)
    if any_document or not (chosen[0] if with_filter else chosen) or not document_left(before):
        return chosen
    nothing = [] if mode == "open_many" else ""
    return (nothing, "") if with_filter else nothing


def _file_dialog(mode, parent, caption, filters="", key="default", name="", *,
                 with_filter=False, known_only=False):  # pragma: no cover - GUI
    """``QFileDialog`` that opens where the *key* dialog was last left and remembers where it closed.

    ``mode``: ``"open"``, ``"open_many"``, ``"save"`` or ``"folder"``. Returns the path (a list for
    ``open_many``; "" or [] when cancelled). ``name`` is a file name to suggest in the remembered folder.
    A6-23: a ``save`` name typed without an extension gets the chosen filter's (`with_filter_suffix`).
    ``with_filter=True`` returns ``(path, selected filter)`` instead of the path alone.
    D28 (BUG-3751): ``known_only=True`` refuses a typed extension no filter names and asks again.
    """
    import os
    _, _, QtWidgets = _qt()
    start = dialog_folder(key) or default_dialog_folder()  # BUG-4440: never the working directory
    if name and os.path.isabs(name) and os.path.isdir(os.path.dirname(name)):
        start = name  # M7 D-B076-3: a full path (the panel's File box) opens in its own folder
    elif name:
        start = os.path.join(start, name) if start else name
    dialog = QtWidgets.QFileDialog
    selected = typed = ""
    # BUG-3002: the static calls ignore the preference the core file dialog honours (Dialog/DontUseNativeDialog);
    # BUG-3348/3370/3385/3403: a window driven by the input tools gets the Qt dialog too
    if qt_file_dialog_wanted(_dont_use_native_dialog(), _input_enabled()):
        chosen, selected = _qt_file_dialog(QtWidgets, mode, parent, caption, start, filters)
        typed = chosen
        if mode == "save":
            chosen = with_filter_suffix(chosen, selected, filters)
    elif mode == "folder":
        chosen = dialog.getExistingDirectory(parent, caption, start)
    elif mode == "open_many":
        chosen, selected = dialog.getOpenFileNames(parent, caption, start, filters)[:2]
        chosen = list(chosen)
    elif mode == "save":
        chosen, selected = dialog.getSaveFileName(parent, caption, start, filters)[:2]
        typed = chosen
        chosen = with_filter_suffix(chosen, selected, filters)
    else:
        chosen, selected = dialog.getOpenFileName(parent, caption, start, filters)[:2]
    if known_only and mode == "save" and unknown_extension(typed, filters):  # D28 (BUG-3751): refused, ask again
        QtWidgets.QMessageBox.warning(parent, caption, tr("%s: no file type of this dialog has that extension; type "
                                                          "one of %s") % (os.path.basename(typed),
                                                                          ", ".join(filter_patterns(filters))))
        return _file_dialog(mode, parent, caption, filters, key, typed, with_filter=with_filter, known_only=True)
    if mode == "save" and chosen and chosen != typed and os.path.isfile(chosen):
        # M7 D-B024-2: the dialog asked about the typed name ("plate"); the extension added after it names a file
        # that exists, so the replace question the dialog would have asked is asked here.
        Box = QtWidgets.QMessageBox
        if Box.question(parent, caption, tr("%s already exists.\nDo you want to replace it?")
                        % os.path.basename(chosen), Box.Yes | Box.No, Box.No) != Box.Yes:
            return _file_dialog(mode, parent, caption, filters, key, chosen,
                                with_filter=with_filter, known_only=known_only)
    first = chosen[0] if isinstance(chosen, list) and chosen else chosen
    if first:
        remember_folder(key, first)
    return (chosen, str(selected or "")) if with_filter else chosen


def element_signature(shape, subelement):  # pragma: no cover - needs OCC shapes
    """What identifies a picked face, edge or vertex across a commit that renumbers them (2B.4).

    ``(kind, geometry type, normal or None, centre, size)``; None for an element the shape no longer has.
    BUG-2349: in the shape's own frame, so a moved body keeps every signature (the re-find is then one
    element, `same_element`); a curved face's centre and size are its bounding box's (centre of mass and
    area integrate the surface: 64 ms per B-spline face, 3.9 s to re-find a pavilion face after a commit).
    """
    try:
        kind = "Face" if subelement.startswith("Face") else "Edge" if subelement.startswith("Edge") else "Vertex"
        element = shape.getElement(subelement)
        local = shape.Placement.inverse()
        if kind == "Vertex":
            point = local.multVec(element.Point)
            return (kind, "", None, (point.x, point.y, point.z), 0.0)
        if kind == "Face":
            geometry = type(element.Surface).__name__
            normal = None
            if geometry == "Plane":
                u0, u1, v0, v1 = element.ParameterRange
                vector = local.Rotation.multVec(element.normalAt((u0 + u1) / 2, (v0 + v1) / 2))
                normal = (vector.x, vector.y, vector.z)
                centre, size = element.CenterOfMass, element.Area
            else:
                box = element.BoundBox
                centre, size = box.Center, box.DiagonalLength
        else:
            geometry = type(element.Curve).__name__
            normal = None
            centre, size = element.CenterOfMass, element.Length
        centre = local.multVec(centre)
        return (kind, geometry, normal, (centre.x, centre.y, centre.z), float(size))
    except Exception:  # noqa: BLE001 - a removed or degenerate element has no signature
        return None


def match_element(signature, candidates):
    """The candidate a picked element became after a commit, or None (2B.4).

    ``candidates``: ``(name, signature)`` pairs of the new shape. Same kind and geometry type; a planar face
    keeps its normal direction (a pull moves it along the normal); one of the same size (a pull or move keeps
    the area) before one that changed; then the nearest centre wins.
    """
    if signature is None:
        return None
    kind, geometry, normal, centre, size = signature
    best, best_rank = None, None
    for name, other in candidates:
        if other is None or other[0] != kind or other[1] != geometry:
            continue
        if normal is not None:
            if other[2] is None or sum(a * b for a, b in zip(normal, other[2])) < 0.999:
                continue
        resized = abs(other[4] - size) > 1e-6 * max(abs(size), 1.0)
        rank = (resized, sum((a - b) ** 2 for a, b in zip(centre, other[3])))
        if best_rank is None or rank < best_rank:
            best, best_rank = name, rank
    return best


def same_element(signature, other):
    """Whether ``other`` is ``signature``'s element unchanged: the rank `match_element` cannot beat, so the
    element under the picked name needs no scan of the shape (BUG-2349)."""
    if signature is None or other is None or tuple(other[:2]) != tuple(signature[:2]):
        return False
    if (signature[2] is None) != (other[2] is None):
        return False
    if signature[2] is not None and sum(a * b for a, b in zip(signature[2], other[2])) < 1.0 - 1e-9:
        return False
    scale = max(abs(signature[4]), 1.0)
    return (abs(other[4] - signature[4]) <= 1e-6 * scale
            and sum((a - b) ** 2 for a, b in zip(signature[3], other[3])) <= (1e-6 * scale) ** 2)


def should_cancel_on_escape(*, dock_visible, armed, modal, popup, editing,
                            focus_is_text, focus_in_dock) -> bool:
    """Whether an Esc typed anywhere in the main window cancels the open tool.

    Dialogs, popups, an armed tool (``toolmode`` owns its Esc), native edit
    mode and text fields outside the Options dock keep their own Esc (P2 #22).
    """
    if not dock_visible or armed or modal or popup or editing:
        return False
    return focus_in_dock or not focus_is_text


def carried_values(carry, fields, before=None, now=None) -> dict:
    """The user-edited values of a re-targeted form the new form can take.

    ``carry`` maps a field name to ``(kind, raw)`` as ``_raw`` reads it. A
    value moves only onto a field of the same name and kind that accepts it;
    every other field keeps the default the command computed for the new
    target (ISSUE-26). ``before``/``now`` are both forms' defaults: a field
    whose default changed with the target (Move's absolute position) keeps
    the new one.
    """
    taken = {}
    for field in fields:
        if field.name not in carry or not field.enabled:
            continue
        if before is not None and now is not None and before.get(field.name) != now.get(field.name):
            continue
        kind, raw = carry[field.name]
        if kind != field.kind:
            continue
        if kind == "choice":
            ok = raw in field.choices
        elif kind in ("bool", "text", "path"):
            ok = True
        elif kind == "pick" and is_point_field(field):
            ok = True  # (x, y, z) and the ref it came from
        elif kind == "pick":
            ok = field.limit == 0 or len(raw) <= field.limit
        elif kind == "direction":
            ok = raw[0] in AXES or raw[0] == PICKED
        elif kind == "int":
            ok = field.minimum <= raw <= field.maximum
        else:
            number, unit = raw
            units = {"length": LENGTH_UNITS, "angle": ANGLE_UNITS}.get(kind, (None,))
            ok = field.minimum <= number <= field.maximum and unit in units
        if ok:
            taken[field.name] = raw
    return taken


class _PendingEdits:
    """Esc in a typed field reverts its uncommitted edit first (ISSUE-26).

    A field's value is noted when it takes focus; Esc puts that value back and
    reports True. With nothing to revert, Esc cancels the tool as before.
    """

    def __init__(self):
        self._start = {}

    @staticmethod
    def _state(widget):
        _, _, QtWidgets = _qt()
        if isinstance(widget, QtWidgets.QAbstractSpinBox):
            return (widget.value(), widget.text())
        if isinstance(widget, QtWidgets.QLineEdit):
            return widget.text()
        if isinstance(widget, QtWidgets.QComboBox):
            return widget.currentIndex()
        if isinstance(widget, QtWidgets.QAbstractButton):
            return widget.isChecked()
        return None

    def begin(self, widget):
        state = self._state(widget)
        if state is not None:
            self._start[widget] = state

    def commit(self):
        for widget in list(self._start):
            self.begin(widget)

    def revert(self, widget) -> bool:
        start = self._start.get(widget)
        if start is None or self._state(widget) == start:
            return False
        _, _, QtWidgets = _qt()
        if isinstance(widget, QtWidgets.QAbstractSpinBox):
            widget.setValue(start[0])  # also redraws half-typed text
        elif isinstance(widget, QtWidgets.QComboBox):
            widget.setCurrentIndex(start)
        elif isinstance(widget, QtWidgets.QAbstractButton):
            widget.setChecked(start)
        else:
            widget.setText(start)
        return True


def scaled_default(nominal: float, size, ceiling: float) -> float:
    """A familiar default, shrunk only when it does not fit the part (P2 #18).

    ``nominal`` stays when it is at most ``size * ceiling``; otherwise the
    limit is rounded down to a 1/2/5 x 10^k value.
    """
    import math  # noqa: PLC0415

    try:
        limit = float(size) * ceiling
    except (TypeError, ValueError):
        return nominal
    if not math.isfinite(limit) or limit <= 0 or nominal <= limit:
        return nominal
    exponent = math.floor(math.log10(limit))
    for mantissa in (5, 2, 1):
        value = float(f"{mantissa}e{exponent}")
        if value <= limit * (1 + 1e-9):
            return value
    return float(f"1e{exponent - 1}")


def decimals_for(value: float, base: int = 4, cap: int = 10) -> int:
    """Spin-box decimals that show at least three significant digits (#20f)."""
    import math  # noqa: PLC0415

    value = abs(float(value or 0.0))
    if value == 0.0 or not math.isfinite(value):
        return base
    return min(cap, max(base, 2 - math.floor(math.log10(value))))


def set_exact(box, value):  # pragma: no cover - GUI
    """Show a stored *value* in the spin box *box* with the decimals it needs (at most 10), so that applying the
    unchanged box does not round it."""
    digits = len(("%.10f" % float(value)).rstrip("0").split(".")[1])
    box.setDecimals(max(box.decimals(), digits))
    box.setValue(float(value))


_SURFACE_WORDS = {
    "Plane": "planar", "Cylinder": "cylindrical", "Cone": "conical",
    "Sphere": "spherical", "Toroid": "toroidal",
}


def face_type_problem(kinds, allowed, tool: str):
    """A plain refusal when picked faces are of a type the tool cannot edit (#19).

    ``kinds`` are surface class names (``Plane``, ``Cylinder`` ...).
    """
    wrong = sorted({kind for kind in kinds if kind not in allowed})
    if not wrong:
        return None
    def word(kind, other):
        return tr(_SURFACE_WORDS[kind]) if kind in _SURFACE_WORDS else other

    wanted = tr(" or ").join(word(kind, kind.lower()) for kind in allowed)
    found = ", ".join(word(kind, tr("freeform")) for kind in wrong)
    return tr("{tool} works on {wanted} faces only; the selection includes a {found} face. "
              "Pick {wanted} faces.").format(tool=tr(tool), wanted=wanted, found=found)


def _placement_stamp(obj):
    """Return placement values without depending on wrapper string identity."""
    try:
        placement = obj.getGlobalPlacement()
        base = placement.Base
        rotation = placement.Rotation
        quaternion = rotation.Q
        return (
            float(base.x), float(base.y), float(base.z),
            *(float(value) for value in quaternion),
        )
    except Exception:
        try:
            return str(obj.getGlobalPlacement())
        except Exception:
            return None


def _shape_stamp(obj):
    """Return a deterministic digest of an object's evaluated geometry.

    ``TopoShape.hashCode()`` normally looks suitable here, but generated
    Assembly origin features return fresh native shape wrappers on access and
    therefore a different hash for unchanged geometry.  BREP serialization is
    semantic and stable across those wrappers.  Lightweight test doubles and
    older runtimes retain the previous hash as a fallback.
    """
    if not hasattr(obj, 'Shape'):
        return None
    shape = obj.Shape
    try:
        brep = shape.exportBrepToString()
        payload = brep.encode('utf-8') if isinstance(brep, str) else bytes(brep)
        return sha256(payload).hexdigest()
    except Exception:
        try:
            return shape.hashCode()
        except Exception:
            return None


def model_stamp(document):
    """Snapshot model state used to reject stale Options forms.

    It differs whenever the model changed since it was taken. For a live document it is the document's
    change count (`model_state.generation`), constant time: nothing proportional to the model runs on the
    GUI thread when a tool opens. Test doubles and unobservable runtimes keep the exact digest.
    """
    from .model_state import exact_stamp, generation
    stamp = generation(document)
    return stamp if stamp is not None else exact_stamp(document, _build_model_stamp)


def _build_model_stamp(document):
    return tuple(
        (
            str(getattr(obj, 'Name', '')),
            str(getattr(obj, 'TypeId', '')),
            _shape_stamp(obj),
            _placement_stamp(obj),
        )
        for obj in getattr(document, 'Objects', ())
    )


@dataclass(frozen=True)
class OptionField:
    name: str
    label: str
    kind: str = "length"  # length, angle, number, int, text, choice, bool, pick, direction, path
    default: Any = 0.0
    choices: tuple[str, ...] = ()
    minimum: float = -1.0e6
    maximum: float = 1.0e6
    help: str = ""
    enabled: bool = True
    group: str = ""  # Optional disclosure; empty means always-visible essentials.
    # In-canvas drag axis of a length field: "X", "-Y", ...; empty infers it
    # from the name or label (manipulator.field_axis), else the selection normal.
    axis: str = ""
    # A "number" field with a drag handle (SM-45: tension): the change one
    # handle length of drag makes. 0 gives a number field no handle.
    handle_scale: float = 0.0
    # A "pick" field (PLAN-021 2C.1): the element kinds it takes from the view
    # (empty: PICK_KINDS) and how many (0: any number). Its value is the picked
    # reference ("Box.Face3"), or "" , when limit is 1; else a tuple of them.
    # kinds=("Point",) makes a point field (A4-08): its value is (x, y, z) in mm.
    # kinds=("Body",) makes a whole-body field: a face/edge/vertex pick lists its object.
    kinds: tuple[str, ...] = ()
    limit: int = 0
    # A loop tool (pick, type a name, Enter, pick again): after each successful commit the form stays open and
    # every field with reset=True goes back to the value it opened with (a pick field empties and takes the
    # next pick). Each Enter is still one commit and one undo step.
    reset: bool = False
    # A "path" field (A6-24): a line edit and Browse, which opens `file_dialog(path_mode, ..., filters,
    # folder_key)`; path_mode "open", "save" or "folder". The value is the path string. A required path
    # left empty (or an "open" path that does not exist) is a field-anchored error on Done.
    path_mode: str = "open"
    filters: str = ""
    folder_key: str = ""
    required: bool = False
    # BUG-2446: whether the tool remembers this field's value for its next use. True for how the user works
    # (mode, add/cut, symmetric, units, counts, tolerances); False for a value that describes one model
    # (flow direction or axis, direction/normal/side reference, plane, target); or the choice values that
    # may be remembered (an end condition: only those that need no pick).
    remember: Any = True
    # BUG-2448: whether a view pick fills this pick field, while it is empty, with no field armed. False for an
    # optional reference beside the tool's own target (Pull's Up to): a click on another face re-targets the
    # tool rather than fill it; the field still takes picks once armed. A grouped (optional disclosure) field
    # never takes an unarmed pick.
    takes_unarmed_pick: bool = True
    # BUG-2485: a point or direction field whose typed numbers are in another frame than the world (Revolve's
    # Axis point and direction are in the Body's coordinates): ``pick_frame(point, direction, values)`` maps a view
    # pick (world) into that frame before it fills the field; ``values`` are the form's values then (a target
    # picked in the same form). BUG-2487 item 3: the frame the facade op reads the numbers in -- its target's,
    # never the picked reference's (`target_frame`). None: the field's numbers are world coordinates.
    pick_frame: Any = None
    # D-B087-4: a "pick" box that draws each picked object by its label, as Structure shows it (the element,
    # Face6, as it is); the value read from it stays the object names.
    show_labels: bool = False


def target_frame(targets):
    """BUG-2487 item 3: a ``pick_frame`` for a field the facade op reads in its targets' Shape frame
    (`partdesign.shared_frame`): ``targets`` names the target objects, or is ``values -> names`` for targets picked
    in the same form. No target (a new top-level result): the world. Targets in different frames: the op has no
    single frame, the pick stays in the world."""

    def frame(point, direction, values=None):  # pragma: no cover - GUI (shared_frame is checked natively)
        from foamcad.cad.partdesign import into_frame  # noqa: PLC0415

        shared = shared_frame_of(targets(values or {}) if callable(targets) else targets)
        return into_frame(shared, point, direction) if shared is not None else (point, direction)

    return frame


def shared_frame_of(names):  # pragma: no cover - GUI (shared_frame is checked natively)
    """`partdesign.shared_frame` of the named objects of the active document: their one container frame, or
    None when they sit in different frames (BUG-2491: the op then gets world numbers and ``frame="world"``)."""
    from foamcad.cad.partdesign import shared_frame  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    objects = [document.getObject(str(name)) for name in names or ()] if document is not None else []
    return shared_frame([obj for obj in objects if obj is not None])


# ---- pick-from-view fields (PLAN-021 2C.1) ---------------------------------
#: What a pick field takes when it names no kinds.
PICK_KINDS = ("Face", "Edge", "Vertex", "Body")


def pick_slot(field):
    """The `pick_list.Slot` of a pick field: one named list, filtered by kind, limited."""
    try:
        from .pick_list import Slot  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from pick_list import Slot  # type: ignore[no-redef]  # noqa: PLC0415
    if is_point_field(field):  # a vertex, or the picked point on an edge or a face; one pick
        return Slot(field.name, field.label, POINT_PICK_KINDS, 1)
    if field.kind == "direction":  # an edge's tangent or a face's normal at the pick
        return Slot(field.name, field.label, DIRECTION_PICK_KINDS, 1)
    kinds = tuple(field.kinds or PICK_KINDS)
    limit = max(0, int(field.limit or 0))
    whole = kinds == ("Body",)
    # BUG-3573: a one-body box (Combine's Base body / Tool body) takes a re-pick in place of its body
    return Slot(field.name, field.label, kinds, limit, whole=whole, replace=whole and limit == 1)


def is_dimension_field(field) -> bool:
    """A6-11: ``OptionField(kind="pick", kinds=("Dimension",))`` takes a sketch constraint or a feature dimension."""
    return field.kind == "pick" and "Dimension" in tuple(field.kinds or ())


def dimension_ref(ref, properties) -> str:
    """A6-11: a whole-object pick on a dimension field names the object's dimension: ``"Pull001"`` with
    properties ``("Label", "Distance")`` -> ``"Pull001.Distance"``. Any other ref is returned as it is."""
    if "." in str(ref):
        return str(ref)
    try:
        from .pick_list import DIMENSION_PROPERTIES  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from pick_list import DIMENSION_PROPERTIES  # type: ignore[no-redef]  # noqa: PLC0415
    names = set(properties or ())
    found = next((name for name in DIMENSION_PROPERTIES if name in names), "")
    return "%s.%s" % (ref, found) if found else str(ref)


def loop_reset(fields, opened) -> dict:
    """The raw each ``reset`` field returns to after a commit: an empty pick list, else what it opened with."""
    return {field.name: (() if field.kind == "pick" and not is_point_field(field) else opened.get(field.name))
            for field in fields if field.reset and field.enabled}


def focus_selects_all(reason, qt) -> bool:
    """Typing replaces a typed field's value when focus arrives by Tab, Backtab, a click or a shortcut; not
    when the window is re-activated or a popup closes (the user's caret stays where it was)."""
    return reason in (qt.TabFocusReason, qt.BacktabFocusReason, qt.MouseFocusReason, qt.ShortcutFocusReason)


def pick_refs(text) -> tuple:
    """The references a pick field shows, in order (``"Box.Face3, Box.Face5"``)."""
    return tuple(part.strip() for part in str(text or "").split(",") if part.strip())


def pick_text(refs) -> str:
    return ", ".join(str(ref) for ref in refs)


def _is_element(part) -> bool:
    return any(part.startswith(k) and part[len(k):].isdigit() for k in ("Face", "Edge", "Vertex"))


def pick_shown(refs, document) -> str:
    """D-B087-4: the text a ``show_labels`` pick box draws for *refs*: each object name as its label."""
    def shown(ref):
        parts = str(ref).split(".")
        return ".".join(part if _is_element(part) or document is None or document.getObject(part) is None
                        else str(document.getObject(part).Label or part) for part in parts)
    return pick_text(shown(ref) for ref in refs)


def pick_named(ref, document) -> str:
    """D-B087-4: a reference typed by labels into a ``show_labels`` box, by object names (a part that names no
    object and no single label stays as typed, for `ref_problem` to refuse)."""
    def named(part):
        if _is_element(part) or document is None or document.getObject(part) is not None:
            return part
        found = document.getObjectsByLabel(part)
        return found[0].Name if len(found) == 1 else part
    return ".".join(named(part) for part in str(ref).split("."))


def pick_box_refs(field, box) -> tuple:
    """The references a pick box holds: the names behind the labels it draws, else what it shows."""
    held = getattr(box, "_foamcad_names", None)
    if getattr(field, "show_labels", False) and held is not None and box.text() == held[1]:
        return held[0]
    return pick_refs(box.text())


def set_pick_box(field, box, refs, document=None) -> None:
    """Show *refs* in a pick box: by label for a ``show_labels`` field (D-B087-4), else as they are."""
    refs = tuple(refs)
    if getattr(field, "show_labels", False):
        document = document if document is not None else FoamApp.ActiveDocument
        text = pick_shown(refs, document)
        box._foamcad_names = (refs, text)
    else:
        text = pick_text(refs)
    box.setText(text)


def pick_value(field, refs):
    """What a command reads from a pick field: one reference (or ``""``) for ``limit`` 1, else a tuple."""
    refs = tuple(refs)
    if int(field.limit or 0) == 1:
        return refs[0] if refs else ""
    return refs


def pick_model(fields, raws=None):
    """A `pick_list.PickList` over the form's pick fields, seeded with what they show; None without any."""
    try:
        from .pick_list import PickList  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from pick_list import PickList  # type: ignore[no-redef]  # noqa: PLC0415
    picks = [field for field in fields if takes_picks(field)]
    if not picks:
        return None
    model = PickList([pick_slot(field) for field in picks])
    for field in picks:
        if field.kind != "pick" or is_point_field(field):
            continue  # a point or direction field is picked afresh: the new pick replaces the value
        for ref in (raws or {}).get(field.name, ()):
            model.add_to(field.name, ref)
    return model


def first_pick_field(fields, raws, *, empty_selection) -> str:
    """The pick field to activate when the form opens: the first empty one, only when nothing was selected."""
    if not empty_selection:
        return ""
    return next((field.name for field in fields if field.kind == "pick" and not is_point_field(field)
                 and field.enabled
                 and not (raws or {}).get(field.name)), "")


def stamp_refs(stamp) -> list:
    """The picks a `_selection_stamp` holds, as references: "Box.Face3", or "Box" for a whole object."""
    return [object_name + ("." + sub if sub else "")
            for _document, object_name, subs in (stamp or ()) for sub in (subs or ("",))]


def view_refs(stamp, document, entries=None) -> list:
    """`stamp_refs` as `document` names them. BUG-3687/3863: a view pick inside a component whose part is stored in
    another file is resolved into that file ("Chamfer.Face3"); it is the component's pick here ("Hinge.Face3").
    ``entries``: the unresolved selection (`getSelectionEx("", 0)`), read when a pick needs it."""
    try:
        from .open_part import component_pick  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from open_part import component_pick  # type: ignore[no-redef]  # noqa: PLC0415
    out = []
    for document_name, object_name, subs in stamp or ():
        for sub in subs or ("",):
            mapped = None
            if document is not None and document_name and document_name != document.Name:
                if entries is None:
                    entries = FoamGui.Selection.getSelectionEx("", 0)
                mapped = component_pick(document, document_name, object_name, sub, entries)
            out.append(mapped or object_name + ("." + sub if sub else ""))
    return out


#: BUG-2596: the selection the last explicit selection command made (Select All, Select Similar, Select Edge
#: Loop...), as ``_selection_stamp`` reads it; None once the view shows another selection.
_COMMAND_SELECTION = [None]


class command_selection:  # noqa: N801 - used as a context manager, like a function
    """BUG-2596: ``with command_selection(): <select>`` marks what the block selects as the user's intent, so an
    open tool's unarmed-pick rule (BUG-2448) leaves it selected instead of putting its own target back."""

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        mark_command_selection()
        return False


def mark_command_selection(*_args):
    """BUG-2596: mark the current selection as made by a selection command (also a Qt slot: ``triggered``)."""
    try:
        _COMMAND_SELECTION[0] = _selection_stamp()
    except Exception:  # noqa: BLE001 - no GUI document: nothing to mark
        _COMMAND_SELECTION[0] = None


#: BUG-2596: the native select-all commands whose QActions mark what they select (Edit > Select All, its
#: toolbar button and its Ctrl+A shortcut all trigger the same QAction; FoamCAD_SelectAll marks on its own).
MARKED_SELECTION_COMMANDS = ("Std_SelectAll",)
_MARKED_PROPERTY = "foamcad_marks_selection"


def _native_select_all_done(*_args):
    """What follows Edit > Select All: BUG-5039, the scene and the record of the names are not selected; BUG-2596."""
    try:
        from .selection_tools import drop_unmodelled_from_selection  # noqa: PLC0415
        drop_unmodelled_from_selection()
    except Exception:  # noqa: BLE001 - no GUI document: nothing was selected
        pass
    mark_command_selection()


def hook_selection_commands(get_command):
    """Connect ``_native_select_all_done`` once to every QAction of ``MARKED_SELECTION_COMMANDS``.

    ``get_command(name)`` is ``FoamGui.Command.get``. A QAction's slots run in the order they were connected,
    so the command's own slot (connected when the action was made) selects first and this one marks after.
    Returns how many actions were newly connected."""
    added = 0
    for name in MARKED_SELECTION_COMMANDS:
        try:
            actions = get_command(name).getAction() or ()
        except Exception:  # noqa: BLE001 - the command is not there in this build
            continue
        for action in actions:
            if action.property(_MARKED_PROPERTY):  # on the QAction itself: a new Python wrapper still sees it
                continue
            action.triggered.connect(_native_select_all_done)
            action.setProperty(_MARKED_PROPERTY, True)
            added += 1
    return added


def unarmed_pick_applies(current, last_seen, commanded) -> bool:
    """BUG-2448/2596: whether a selection change is a view pick the unarmed-pick rule handles: a new, non-empty
    selection that an explicit selection command did not make."""
    return bool(current) and current != last_seen and current != commanded


def unarmed_pick(fields, raws, refs, *, shown=None):
    """BUG-2448 (SpaceClaim): where a view pick goes while no pick field is armed.

    ``("fill", name, taken)``: the first empty reference pick field (enabled, ungrouped, not marked
    ``takes_unarmed_pick=False``, and in *shown* when given) whose filter takes one of *refs* gets the picks it
    takes, in order. ``("refuse", "", message)``: the form
    has an empty pick field but none takes the pick; nothing changes and *message* says what it expects.
    ``("none", "", "")``: no empty pick field, so the form's target rules (retarget, hold, keep) apply. A
    filled field is never replaced: only an armed field takes picks over what it holds.
    """
    try:
        from .pick_list import PickList  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from pick_list import PickList  # type: ignore[no-redef]  # noqa: PLC0415
    empty = [field for field in fields if field.kind == "pick" and not is_point_field(field) and field.enabled
             and field.takes_unarmed_pick and not field.group
             and (shown is None or field.name in shown) and not (raws or {}).get(field.name)]
    if not empty or not refs:
        return "none", "", ""  # i18n-ok: pick outcome code
    for field in empty:
        model = PickList([pick_slot(field)])
        taken = tuple(model.listed(field.name, ref) for ref in refs if model.add_to(field.name, ref))
        if taken:
            return "fill", field.name, taken  # i18n-ok: pick outcome code
    try:
        from .pick_list import kind_with_article  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from pick_list import kind_with_article  # type: ignore[no-redef]  # noqa: PLC0415
    wants = []
    for field in empty:
        what = tr(" or ").join(kind_with_article(k) for k in pick_slot(field).kinds)
        wants.append(tr("{what} for {field}").format(what=what, field=tr(field.label)))
    message = tr("This tool expects %s; the pick was not taken") % tr("; or ").join(wants)
    return "refuse", "", message  # i18n-ok: pick outcome code


def pick_prompt(model) -> str:
    """The status line while a pick field is active: what the next view pick goes to."""
    slot = model.slot(model.active)
    try:
        from .pick_list import kind_with_article  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from pick_list import kind_with_article  # type: ignore[no-redef]  # noqa: PLC0415
    kinds = [kind_with_article(kind) for kind in slot.kinds]
    what = kinds[0] if len(kinds) == 1 else tr("{items} or {last}").format(
        items=", ".join(kinds[:-1]), last=kinds[-1])
    room = "" if not slot.limit else tr(" (%d of %d)") % (len(model.rows[slot.key]), slot.limit)
    return tr("Pick %s in the view for %s%s. Click a picked item again to remove it; Esc stops picking.") % (
        what, tr(slot.label), room)


def loop_status(report, prompt) -> str:
    """M7 D-B033-6: a loop tool's status once its fields reset: the commit's report, then the next pick's prompt
    (Name Surface showed only "Pick a face in the view for Faces" after Done, the report gone)."""
    report, prompt = str(report or "").strip(), str(prompt or "").strip()
    if not report or report == prompt or report in prompt:
        return prompt
    return "%s\n%s" % (report, prompt) if prompt else report


# ---- point and direction fields (PLAN-021 A4-08, A4-09) ---------------------
POINT_PICK_KINDS = ("Vertex", "Edge", "Face")
DIRECTION_PICK_KINDS = ("Edge", "Face")
#: The fixed directions a direction field offers, then "Picked" (an edge or face pick's).
AXES = {"+X": (1.0, 0.0, 0.0), "-X": (-1.0, 0.0, 0.0), "+Y": (0.0, 1.0, 0.0),
        "-Y": (0.0, -1.0, 0.0), "+Z": (0.0, 0.0, 1.0), "-Z": (0.0, 0.0, -1.0)}
PICKED = "Picked"  # i18n-ok: choice text compared in code


def is_point_field(field) -> bool:
    return field.kind == "pick" and "Point" in tuple(field.kinds or ())


def has_side_widget(field) -> bool:
    """BUG-2645: whether `_widget_for` gives *field* a second widget (unit box, Pick/Clear, Browse) beside it."""
    return field.kind in ("pick", "direction", "path", "length", "angle")


def takes_picks(field) -> bool:
    """A field the view's picks can fill: pick (references or a point) and direction."""
    return field.kind in ("pick", "direction")


def initial_focus_field(fields, enabled, visible=None) -> str:
    """The field that takes the keyboard when the form opens: the first enabled one, except that a form opening on
    a pick box or a check box gives it to its first value box instead (BUG-3336: Hole's typed diameter replaced the Face text)."""
    usable = [field for field in fields if enabled.get(field.name)]
    if not usable:
        return ""
    if takes_picks(usable[0]) or usable[0].kind == "bool":  # D1: Move opens on its copy box, not in it
        shown = visible if visible is not None else enabled
        value = next((field for field in usable if field.kind in _VALUE_KINDS and shown.get(field.name)), None)
        if value is not None:
            return value.name
    return usable[0].name


def unit_vector(vector):
    x, y, z = (float(c) for c in vector)
    length = (x * x + y * y + z * z) ** 0.5
    if length < 1e-12:
        raise ValueError(tr("a direction needs a non-zero vector"))
    return (x / length, y / length, z / length)


def direction_value(source, picked=None, flip=False):
    """A direction field's value: the unit vector of ``source`` (an axis name, or PICKED with ``picked``)."""
    vector = AXES[source] if source in AXES else picked
    if vector is None:
        raise ValueError(tr("pick an edge or a face for the direction"))
    x, y, z = unit_vector(vector)
    return (-x, -y, -z) if flip else (x, y, z)


def direction_default(field):
    """(source, vector) a direction field opens with: an axis name, or a vector default as PICKED."""
    if isinstance(field.default, str) and field.default in AXES:
        return field.default, None
    if isinstance(field.default, (tuple, list)) and len(field.default) == 3:
        return PICKED, unit_vector(field.default)
    return "+Z", None


def point_default(field):
    value = field.default
    if isinstance(value, (tuple, list)) and len(value) == 3:
        return tuple(float(c) for c in value)
    return (0.0, 0.0, 0.0)


def picked_point(point):
    """The view point of a pick, or None: a pick from the model tree arrives as exactly (0, 0, 0)."""
    if point is None or tuple(point) == (0.0, 0.0, 0.0):
        return None
    return tuple(float(c) for c in point)


def _xyz(vector):
    return (float(vector.x), float(vector.y), float(vector.z))


def pick_geometry(element, kind, picked=None, vector=None):
    """``(point, direction)`` of a pick on ``element`` (a "Vertex", "Edge" or "Face" in model coordinates):
    a vertex's point; on an edge the picked point and the tangent there; on a face the picked point and the
    normal there. Without a picked point the element's middle is used. ``vector`` builds a point the geometry
    calls take (FoamApp.Vector in the application)."""
    if kind == "Vertex":
        return _xyz(element.Point), None
    at = vector(*picked) if (picked is not None and vector is not None) else None
    if kind == "Edge":
        if at is not None:
            u = element.Curve.parameter(at)
        else:
            first, last = element.ParameterRange
            u = (first + last) / 2
        point = tuple(float(c) for c in picked) if picked is not None else _xyz(element.valueAt(u))
        return point, unit_vector(_xyz(element.tangentAt(u)))
    if at is not None:
        u, v = element.Surface.parameter(at)
    else:
        u0, u1, v0, v1 = element.ParameterRange
        u, v = (u0 + u1) / 2, (v0 + v1) / 2
    point = tuple(float(c) for c in picked) if picked is not None else _xyz(element.valueAt(u, v))
    return point, unit_vector(_xyz(element.normalAt(u, v)))


def _qt():
    try:
        from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover - older FoamCAD shim
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtGui, QtWidgets


_WRAPPED_CLASS = [None]


def _wrapped_label(parent):  # pragma: no cover - requires a GUI session
    """A word-wrapped QLabel whose minimum height follows its text at its width (D-B050-1, D-B029-6).

    The options body lays out at its minimum size (SetMinimumSize), and a wrapped label's minimum ignores its
    height for the width it gets, so a report of four or five lines was cut at the bottom of the panel and the
    scroll area had nothing to scroll to.
    """
    if _WRAPPED_CLASS[0] is None:
        _, _, QtWidgets = _qt()

        class _Wrapped(QtWidgets.QLabel):
            def setText(self, text):
                super().setText(text)
                self._fit()

            def resizeEvent(self, event):
                super().resizeEvent(event)
                self._fit()

            def _fit(self):
                need = self.heightForWidth(max(self.width(), 1)) if self.text() else 0
                if need >= 0 and need != self.minimumHeight():
                    self.setMinimumHeight(need)

        _WRAPPED_CLASS[0] = _Wrapped
    label = _WRAPPED_CLASS[0]("", parent)
    label.setWordWrap(True)
    return label


_FILTER_CLASS = [None]


def _event_filter(handler, parent):  # pragma: no cover - GUI
    """A QObject whose eventFilter is *handler*(watched, event), parented to *parent*.

    One class for every panel: PySide 6.8 never drops a deleted Python
    subclass of a Qt class from QObject's subclass registry, so a class
    defined per panel left one dead entry per tool exit (BUG-204).
    """
    if _FILTER_CLASS[0] is None:
        QtCore, _, _ = _qt()

        class CallbackFilter(QtCore.QObject):
            def __init__(self, handler, parent):
                super().__init__(parent)
                self.handler = handler

            def eventFilter(self, watched, event):  # noqa: N802 - Qt API
                # BUG-2417: an exception escaping a Python eventFilter stays pending in PySide and resurfaces
                # in every later filter ("Error calling Python override ..." chains); log it here instead.
                try:
                    return bool(self.handler(watched, event))
                except Exception as exc:  # noqa: BLE001 - logged with its type, the event goes on
                    user_error(
                        "[FoamCAD] options form event filter: {name__}: {exc}\n".format(  # i18n-ok: diagnostic
                            name__=type(exc).__name__, exc=exc))
                    return False

        _FILTER_CLASS[0] = CallbackFilter
    return _FILTER_CLASS[0](handler, parent)


_CHOICE_CLASS = [None]
#: D-B085-1: value -> the text a choice combo draws for it, where a value is an object name (a BIM level or
#: building) the user knows by its label; the value sent stays the name. Set by the tool that fills the choices.
CHOICE_SHOWN = {}


def choice_shown(value) -> str:
    """The text a choice combo draws for *value*: its registered label, else its words (``choice_label``)."""
    return CHOICE_SHOWN.get(value) or choice_label(value)


#: M7 D-B075-5: the words a choice field draws for a value that is an id ("v_groove"), lower case like the plain
#: values beside them; the value stays the data.
CHOICE_LABELS = {
    "surface_finish": "surface finish", "centre_mark": "centre mark", "centre_line": "centre line",
    "cosmetic_thread": "cosmetic thread", "gdt_frame": "GD&T frame", "no_removal": "no material removal",
    "v_groove": "V groove",
    # PLAN-037: made while the tool runs: Pull's Action (pull_default_mode), an edge's directions (edge_pull_directions)
    "Sketch region": "Sketch region", "Along the face": "Along the face", "Between the faces": "Between the faces",
    "Curve normal": "Curve normal",
    "(support)": "(support)",  # Import DXF's Cut target, a list with the solids of the document
    # D-B048-14: the Repair policy values (prep.policy.RepairPolicy) in words, in every repair panel
    "structural_only": "Structural only (moves nothing)", "kernel_tolerance": "Kernel tolerance only",
    "declared_tolerance": "Up to Maximum deviation", "unbounded": "Unbounded (always reviewed)",
}


def choice_label(value):
    """M7 D-B075-5: the translated words drawn for a choice value."""
    face = re.fullmatch(r"Face(\d+) normal", str(value))
    if face:  # PLAN-037: named with the picked edge's face
        return tr("Face{number} normal").format(number=face[1])
    return tr(CHOICE_LABELS.get(value, value))


def choice_combo(parent=None):  # pragma: no cover - GUI
    """BUG-2459: the combo of a "choice" field. Each item is drawn as ``tr(value)`` and carries the value as
    its data; the text API Python code uses (currentText, itemText, findText, setCurrentText, addItem(s)) speaks
    the untranslated value, so every reader compares, stores, remembers and sends the value whatever the
    interface language. ``currentTextChanged`` still carries the drawn text: connect ``currentIndexChanged`` and
    read ``currentText()``. One class for every form (BUG-204)."""
    if _CHOICE_CLASS[0] is None:
        _, _, QtWidgets = _qt()

        class ChoiceCombo(QtWidgets.QComboBox):
            def addItem(self, *args):  # noqa: N802 - Qt API
                if len(args) == 1 and isinstance(args[0], str):
                    return super().addItem(choice_shown(args[0]), args[0])
                return super().addItem(*args)

            def addItems(self, texts):  # noqa: N802 - Qt API
                for text in texts:
                    self.addItem(str(text))

            def insertItem(self, index, *args):  # noqa: N802 - Qt API
                if len(args) == 1 and isinstance(args[0], str):
                    return super().insertItem(index, choice_shown(args[0]), args[0])
                return super().insertItem(index, *args)

            def currentText(self):  # noqa: N802 - Qt API
                data = self.currentData()
                return "" if data is None else str(data)

            def itemText(self, index):  # noqa: N802 - Qt API
                data = self.itemData(index)
                return "" if data is None else str(data)

            def findText(self, text, *_flags):  # noqa: N802 - Qt API
                return self.findData(text)

            def setCurrentText(self, text):  # noqa: N802 - Qt API
                index = self.findData(text)
                if index >= 0:
                    self.setCurrentIndex(index)

        _CHOICE_CLASS[0] = ChoiceCombo
    return _CHOICE_CLASS[0](parent)


#: BUG-2417: the object name a dock takes as it is retired, so `_find` (and a check finding the form by
#: ``DOCK_NAME``) never returns a dying or half-retired form to the next tool.
RETIRED_DOCK_NAME = "FoamCADOptionsRetired"


def live_form(docks):
    """BUG-2417: the open form among *docks* (found by ``DOCK_NAME``): the first one not already retired."""
    for dock in docks or ():
        if not getattr(dock, '_foamcad_retired', False):
            return dock
    return None


def card_accepts_input(closed, document) -> bool:
    """BUG-2456: whether a tool card may still act on queued input (an Enter's deferred apply, Ctrl+Enter, OK).

    Not once the card was closed or retired (``closed``), and not once the document it was opened on is closed:
    the zero-delay apply an Enter queues could otherwise run after both, on a document FoamApp no longer knows.
    """
    if closed:
        return False
    if document is None:  # a card opened with no document (application-level options) has none to lose
        return True
    try:
        name = document.Name
        return FoamApp.listDocuments().get(name) is document
    except (AttributeError, ReferenceError, RuntimeError):  # a deleted document wrapper
        return False


def _find():  # pragma: no cover - requires a GUI session
    _, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    return live_form(window.findChildren(QtWidgets.QDockWidget, DOCK_NAME)) if window else None


def _view_widget(window):  # pragma: no cover - requires a GUI session
    """The widget of the current 3D view sub-window, else the main window."""
    from .input_context import current_tab  # noqa: PLC0415

    _, _, QtWidgets = _qt()
    area = window.findChild(QtWidgets.QMdiArea)
    sub = current_tab(area) if area is not None else None
    return sub.widget() if sub is not None and sub.widget() is not None else window


def _canvas_viewports(window):  # pragma: no cover - requires a GUI session
    """The viewports of every 3D view of the main window. D9 C03: the current sub-window can still be the Start
    page while the new document's view opens (Sized Rectangle), so the current one alone can miss the canvas."""
    _, _, QtWidgets = _qt()
    root = window.findChild(QtWidgets.QMdiArea) or window
    return [view.viewport() for view in root.findChildren(QtWidgets.QGraphicsView)]


def restore_selection(stamp):  # pragma: no cover - requires a GUI session
    """Put the selection *stamp* (``_selection_stamp``) back without the open tools reacting to it."""
    with lifecycle.selection_quiet():
        FoamGui.Selection.clearSelection()
        for document_name, object_name, subs in stamp:
            for sub in subs or ('',):
                FoamGui.Selection.addSelection(document_name, object_name, sub)


def watch_empty_clicks(dock, on_click, picks):  # pragma: no cover - requires a GUI session
    """BUG-3343 (W7-X3): call *on_click*(stamp) after a plain left click on empty canvas (no model element under
    it) while *dock* lives; *stamp* is the selection before the press, so a tool whose target the click cleared
    can put it back (``restore_selection``) and commit, as an options form does (D9). For tools with their own
    dock (Sketch Fillet, Sketch Chamfer). ``picks[0]`` is the tool's count of picks: a click that
    picked calls *on_click* too, so it applies at once, but with nothing to put back. The hit test does not see an
    open sketch's lines, and the line picked before came back to be joined with the next pick (BUG-4684)."""
    QtCore, _, _ = _qt()
    press = [None]

    def empty(point):
        view = getattr(FoamGui.activeDocument(), 'ActiveView', None) if FoamGui.activeDocument() else None
        try:
            return view is not None and not view.getObjectsInfo(point)
        except Exception:  # noqa: BLE001 - no view to ask: not a canvas click
            return False

    def mouse(watched, event):
        kind = event.type()
        if kind not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease):
            return False
        if event.button() != QtCore.Qt.LeftButton:
            return False
        pos = event.position().toPoint() if hasattr(event, 'position') else event.pos()
        if kind == QtCore.QEvent.MouseButtonPress:
            press[0] = None if event.modifiers() else ((pos.x(), pos.y()), _selection_stamp(), picks[0])
            return False
        start, press[0] = press[0], None
        if start is None or not is_canvas_click(start[0], (pos.x(), pos.y())):
            return False
        ratio = watched.devicePixelRatioF()
        point = (round(pos.x() * ratio), round((watched.height() - pos.y()) * ratio - 1))

        def later():
            if picks[0] != start[2]:
                on_click(())
            elif empty(point):
                trace_canvas("own dock %s: empty click at %s" % (dock.objectName(), point))
                on_click(start[1])
        QtCore.QTimer.singleShot(80, later)
        return False

    dock._foamcad_empty_click_filter = _event_filter(mouse, dock)
    for viewport in _canvas_viewports(FoamGui.getMainWindow()):
        viewport.installEventFilter(dock._foamcad_empty_click_filter)  # removed with the dock (its parent)


def _is_sheet_viewport(viewport) -> bool:  # pragma: no cover - requires a GUI session
    """BUG-3391: is *viewport* a drawing page's (which has no 3D hit test) rather than a 3D view's?"""
    from .drawing_sheet_pick import PAGE_VIEW_CLASS
    view = viewport.parentWidget()
    return view is not None and view.metaObject().className() == PAGE_VIEW_CLASS


def _sheet_places() -> bool:  # pragma: no cover - requires a GUI session
    from .drawing_sheet_pick import sheet_clicks_active
    return sheet_clicks_active()


def _hand_back_focus(dock):  # pragma: no cover - requires a GUI session
    """BUG-1495: a dock that dies holding the keyboard must hand it to the view first.

    Done, Enter or Cancel retire the form while its field has focus. The widget is destroyed under the focus
    and, on Windows, the application can be left with no active window and no focus owner until the next
    activation, so Ctrl+Z (Std_Undo, a window shortcut) finds nothing to run in. Moving focus to the view
    before the form closes keeps the owner alive across the retire.
    """
    window = FoamGui.getMainWindow()
    if window is None:  # no main window, nothing to hand to (and no Qt needed in unit tests)
        return
    QtCore, _, QtWidgets = _qt()
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    focus = app.focusWidget()
    # BUG-1593: every Done path, not only a field that still holds focus: no owner at all, the form, or a widget
    # outside the main window (a floating pill popup, a closing combo list) all leave the retire with nothing to
    # type into, so the view takes the keyboard in each of those cases.
    if focus is None or focus is dock or dock.isAncestorOf(focus) or focus.window() is not window:
        _view_widget(window).setFocus(QtCore.Qt.OtherFocusReason)


def activation_target(window, card):
    """BUG-3209: the window the guard activates when the application has none: the open adopted card, else the
    main window (input then reaches the card the user was working in)."""
    return card if card is not None else window


def _open_card():  # pragma: no cover - requires a GUI session
    try:
        from .assembly_card_host import open_card
    except ImportError:  # FoamCAD's flat module path
        from assembly_card_host import open_card  # type: ignore[no-redef]
    return open_card()


def view_takes_keyboard(active, focus, modal) -> bool:
    """BUG-1495/1593: the guard gives the view the keyboard only when the active application has no focus owner.

    W7-X32 (BUG-3509): while another application is in front Qt reports no focus owner at all, and a setFocus
    then overwrote the field the window remembers (the publish directory, a typed value), so the user came back
    to the view instead of their field. An inactive application is left alone; its window restores its own
    focus on activation, and the guard repairs a missing owner once it is active again.
    """
    return active and focus is None and not modal


def qt_missed_activation(in_front, qt_active_window, modal) -> bool:
    """W7-X38 (BUG-3517): whether Windows has the main window in front while Qt never took the activation.

    Seen beside other FoamCAD sessions taking the foreground in turn: ``QWidget.isActiveWindow()`` (the native
    foreground) True, ``QApplication.activeWindow()`` None and the application state inactive. Shortcuts (Ctrl+Z,
    Ctrl+Shift+P) are matched against Qt's active window, so every one went nowhere, and ``activateWindow()`` on a
    window already in front changes nothing, so the state lasted. Qt is then told the window is active.
    """
    return bool(in_front) and qt_active_window is None and not modal


def _settle_active_window():  # pragma: no cover - requires a GUI session
    """Give the main window the activation and the view the keyboard when the app has neither (BUG-1495/1593)."""
    QtCore, _, QtWidgets = _qt()
    main = getattr(FoamGui, 'getMainWindow', None)  # a deferred call can outlive a test's GUI stub
    window = main() if main is not None else None
    app = QtWidgets.QApplication.instance()
    if window is None or app is None or not window.isVisible():
        return
    modal = app.activeModalWidget() is not None or app.activePopupWidget() is not None
    if qt_missed_activation(window.isActiveWindow(), app.activeWindow(), modal):
        QtWidgets.QApplication.setActiveWindow(window)
    active = app.applicationState() == QtCore.Qt.ApplicationActive or app.activeWindow() is window
    if app.activeWindow() is None and not modal and active:
        activation_target(window, _open_card()).activateWindow()  # never when the user switched to another app
    if view_takes_keyboard(active, app.focusWidget(), modal):
        _view_widget(window).setFocus(QtCore.Qt.OtherFocusReason)


_ACTIVATION_GUARD = [None]


def _install_activation_guard(window):  # pragma: no cover - requires a GUI session
    """BUG-1593: a slow watch for the "application active, no active window" state, whatever caused it.

    The retire-time settles cover a dock dying under the focus. The same state also followed a window that
    appeared later (the non-modal recovery dialog shown when a tool ends) and ended with Ctrl+Z going nowhere
    (critical campaign, W3 N=1000, action 1171: active window None, focus None, app active, recovery dialog
    visible). One cheap check every 300 ms repairs it for every cause; it does nothing in the healthy state.
    """
    QtCore, _, _ = _qt()
    if _ACTIVATION_GUARD[0] is not None or window is None:
        return
    timer = QtCore.QTimer(window)
    timer.setObjectName("FoamCADActivationGuard")
    timer.setInterval(300)
    timer.timeout.connect(_settle_active_window)
    timer.start()
    _ACTIVATION_GUARD[0] = timer


def _ensure_active_window():  # pragma: no cover - requires a GUI session
    """BUG-1495: after a retire, make sure the main window is the active window with a focus owner."""
    QtCore, _, _ = _qt()
    _settle_active_window()
    # BUG-1593: the deactivation that follows the dock's native window dying can arrive after a zero-delay
    # callback, so the check repeats while the OS settles; each pass is a no-op once a window is active.
    for delay in (0, 60, 250, 700):
        QtCore.QTimer.singleShot(delay, _settle_active_window)
    _install_activation_guard(FoamGui.getMainWindow())


class HostedItem:
    """A3-13: one caller-owned widget shown in the options dock. ``release()`` hands the widget back (hidden,
    unparented, not deleted) and calls ``on_close`` once, whatever ended it."""

    def __init__(self, tool_id, widget, on_close=None):
        self.tool_id, self.widget, self.on_close = str(tool_id), widget, on_close
        self.released = False

    def release(self):
        if self.released:
            return None
        self.released = True
        widget = self.widget
        try:
            widget.hide()
            widget.setParent(None)  # the caller owns it: the dock's deleteLater must not take it
        except RuntimeError:  # the caller deleted it first
            pass
        if self.on_close is not None:
            self.on_close()
        return widget


#: LIVE-003: the Options dock's wished-for minimum height (its fields visible without scrolling at 1080p).
OPTIONS_MIN_HEIGHT = 350


def options_min_height(slot, structure_min, separator, wanted=OPTIONS_MIN_HEIGHT) -> int:
    """BUG-4416: the minimum height the Options dock may ask for when it is split under the Structure dock (pure).

    The dock shares Structure's slot in the left column. Asking for more than the slot leaves (its height less
    Structure's own minimum and the splitter) made the column taller than the window's middle band, so Qt took the
    height from the bottom dock area (or grew the window) and the 3D view changed size the moment a tool armed: the
    model moved under the pointer between the hover and the click. ``slot`` 0 means no Structure dock on screen."""
    if slot <= 0:
        return wanted
    return max(0, min(wanted, slot - structure_min - separator))


def _dock_under_structure(window, structure, dock):  # pragma: no cover - GUI
    """The Options dock goes under the Structure dock, in its own slot; True when Structure is there.

    M7 D-R02-1/D-R09-3: Tasks is a tab of the Structure dock (BUG-4636), and Qt's splitDockWidget adds a dock
    beside a tabbed one as another tab (also when the other tab is hidden), so Options covered the tree in most
    runs and sat under it in others. Added to the left area top to bottom, it goes under the Structure dock or
    its tab group."""
    QtCore = _qt()[0]
    window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock, QtCore.Qt.Vertical)
    return structure is not None


def _structure_slot(window, structure):  # pragma: no cover - GUI
    """(slot height, Structure's minimum height, splitter extent) for `options_min_height`; slot 0 when the
    Structure dock is missing, hidden or floating."""
    _, _, QtWidgets = _qt()
    try:
        if structure is None or not structure.isVisible() or structure.isFloating():
            return 0, 0, 0
        least = max(structure.minimumHeight(), structure.minimumSizeHint().height())
        return structure.height(), least, window.style().pixelMetric(QtWidgets.QStyle.PM_DockWidgetSeparatorExtent)
    except RuntimeError:  # the dock is being deleted
        return 0, 0, 0


def host_widget(tool_id, title, widget, *, on_close=None):  # pragma: no cover - GUI
    """A3-13: show a caller-owned QWidget in the options dock, under a tool form's lifecycle.

    One item at a time: an open tool form or hosted item is retired first (as a tool switch). Opening another
    tool, Esc, the dock's close button or `release_widget` releases it: the widget is hidden and unparented,
    never deleted, and ``on_close()`` runs once. Returns the dock (objectName ``FoamCADOptions``).
    """
    QtCore, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None
    _dispose_existing()
    try:
        from .toolmode import armed, disarm  # noqa: PLC0415
        if armed() is not None:
            disarm("hosted panel opened", close_options=False)
    except Exception:  # noqa: BLE001 - the panel opens with or without an armed tool
        pass
    _ACTIVE_TOOL[0] = str(tool_id)
    dock = QtWidgets.QDockWidget(tr("Options — {title}").format(title=title), window)
    dock.setObjectName(DOCK_NAME)
    hosted = HostedItem(tool_id, widget, on_close)
    # M7 D-B081-1: a wide dialog (Layer Manager, ~880 px) scrolls inside the dock instead of widening the dock and
    # the window to its minimum width
    area = QtWidgets.QScrollArea(dock)
    area.setFrameShape(QtWidgets.QFrame.NoFrame)
    area.setWidgetResizable(True)
    area.setWidget(widget)
    dock.setWidget(area)
    widget.show()
    dock._foamcad_tool_id = str(tool_id)
    dock._foamcad_hosted = hosted

    def close():
        if _find() is dock:
            _ACTIVE_TOOL[0] = ""
        _retire(dock)

    dock._foamcad_close = close  # Esc (the application filter) and the right-click Cancel row

    def lifetime(_watched, event):
        if event.type() == QtCore.QEvent.Close and not getattr(dock, '_foamcad_replacing', False):
            QtCore.QTimer.singleShot(0, close)
        return False

    dock._foamcad_lifetime = _event_filter(lifetime, dock)
    dock.installEventFilter(dock._foamcad_lifetime)
    dock.setMinimumWidth(260)
    try:
        _dock_under_structure(window, window.findChild(QtWidgets.QDockWidget, "FoamCADStructure"), dock)
    except Exception:  # noqa: BLE001 - docking can be restored by the user
        pass
    dock.show()
    dock.raise_()
    _install_escape_filter()
    return dock


def release_widget(tool_id) -> bool:  # pragma: no cover - GUI
    """A3-13: release the hosted item of *tool_id* (its ``on_close`` runs); False when it is not the one shown."""
    dock = _find()
    hosted = getattr(dock, '_foamcad_hosted', None) if dock is not None else None
    if hosted is None or hosted.tool_id != str(tool_id):
        return False
    dock._foamcad_close()
    return True


_RETIRING = set()  # ids of docks inside _retire: a Close filter that retires again returns at once (BUG-2417)


def _qt_alive(widget) -> bool:
    """BUG-3972/3716: whether *widget*'s C++ object still exists; True without shiboken or for a plain object."""
    for name in ("shiboken6", "shiboken2"):
        try:
            module = __import__(name)
        except ImportError:
            continue
        try:
            return bool(module.isValid(widget))
        except Exception:  # noqa: BLE001 - not a wrapped Qt object (a test stand-in)
            return True
    return True


def _child_widgets(dock) -> list:
    """The dock's child QWidgets, or none when Qt is not there (unit tests) or the dock is gone."""
    try:
        return list(dock.findChildren(_qt()[2].QWidget))
    except Exception:  # noqa: BLE001 - no Qt, no findChildren, or a deleted dock
        return []


def reparent_safe(dock, children=()) -> bool:
    """BUG-3972/3716 (lane D's crash stack): ``setParent(None)`` propagates the style through every child, and a
    child whose C++ object is already deleted faults in ``QWidget::setAttribute``. Only a dock that, with all its
    children, still exists is re-parented."""
    return _qt_alive(dock) and all(_qt_alive(child) for child in children)


def _retire(dock):  # pragma: no cover - requires a GUI session
    """Close and delete an Options dock and drop the Python graph it carries.

    ISSUE-25: the C++ widgets were deleted on every tool exit but each dock's
    Python wrapper survived with its closures, OptionFields and child wrappers
    (about 12 OptionField and 17 QLabel per Pull cycle). Drop the attributes
    that hold that graph so a lingering wrapper pins nothing else.

    BUG-2417: re-entrant (a Close/Hide filter of the panel may retire again) and tolerant: a step that raises
    (a panel's cleanup touching a deleted view) is logged and the remaining steps still run, so the dock is
    always retired. It loses ``DOCK_NAME`` right after its close, so no tool opening later adopts it.
    """
    key = id(dock)
    if key in _RETIRING or getattr(dock, '_foamcad_retired', False):
        return
    _RETIRING.add(key)
    try:
        def step(label, action):
            try:
                action()
            except Exception as exc:  # noqa: BLE001 - logged; the dock still retires
                user_error(f"[FoamCAD] retiring the options form: {label}: "  # i18n-ok: developer diagnostic
                           f"{type(exc).__name__}: {exc}\n")

        if marks_belong_to(_MARKED_BY[0], dock):  # A6-17: a form's tinted faces go with it
            step("marked faces", clear_marked_faces)
        hosted = getattr(dock, '_foamcad_hosted', None)
        if hosted is not None:  # A3-13: the caller's widget leaves before the dock is deleted
            step("hosted panel", lambda: hosted.release())
        step("focus", lambda: _hand_back_focus(dock))
        step("close", dock.close)  # its Close filters still find it as the open form (disarm, status)
        rename = getattr(dock, 'setObjectName', None)
        if rename is not None:  # from here on no tool adopts it, even if a later step fails
            step("name", lambda: rename(RETIRED_DOCK_NAME))
        window = FoamGui.getMainWindow()
        if window is not None:
            step("dock area", lambda: window.removeDockWidget(dock))
        if reparent_safe(dock, _child_widgets(dock)):
            step("parent", lambda: dock.setParent(None))
        else:  # BUG-3972/3716: setParent on a dock with a deleted child faulted in Qt's style propagation
            sys.stderr.write("[FoamCAD] retire: dock or child already deleted, setParent skipped\n")
        if _qt_alive(dock):
            step("delete", lambda: dock.deleteLater())
        if window is not None:  # no main window (unit tests): nothing to activate, no Qt needed
            step("activate", _ensure_active_window)
        for name in [key for key in vars(dock) if key.startswith(('_foamcad_', 'request_'))]:
            if name != '_foamcad_replacing':
                delattr(dock, name)
        dock._foamcad_retired = True
    finally:
        _RETIRING.discard(key)


def report_status(dock, text, invalid=False):  # pragma: no cover - requires a GUI session
    """C2-host: a tool's own validation or progress text, routed through the shared host.

    ``invalid=True`` explains the problem beside the form and blocks Done until a value changes
    (``_foamcad_set_invalid``); otherwise it clears an earlier refusal and shows the text on the status line.
    A dock without the host surface (a test double, a retired dock) gets the plain status text.
    """
    try:
        if invalid:
            setter = getattr(dock, '_foamcad_set_invalid', None)
            if setter is not None:
                setter(text)
                return
        else:
            clear = getattr(dock, '_foamcad_clear_invalid', None)
            if clear is not None:
                clear()
        dock._foamcad_status.setText(text)
    except (AttributeError, RuntimeError):  # the dock has retired
        pass


def _dispose_existing(reason="tool_switch"):  # pragma: no cover - requires a GUI session
    """Retire the open form for a replacement. ``reason`` ``tool_switch`` lets an ``auto_apply`` tool apply
    its pending value first (PLAN-021 2B); ``cancel`` (Esc, disarm) drops it.

    Returns ``(switch_order(...), receipt)`` when the old form was left for another tool, else None."""
    dock = _find()
    if dock is None:
        return None
    leave = getattr(dock, '_foamcad_leave', None)
    order = None
    if leave is not None and reason == "tool_switch" and not _REOPENING[0]:
        try:
            action = leave("tool_switch")
            receipt = getattr(dock, '_foamcad_receipt', lambda: None)()
            order = (switch_order(action, receipt), receipt)
        except Exception:  # noqa: BLE001 - a failed apply never keeps the old form; its widgets may be gone
            pass
    # A replacement owns the interaction now. The outgoing dock must release
    # its preview and handles, but its Close/Hide events must not disarm the
    # replacement or clear its status and guides.
    dock._foamcad_replacing = True
    _ACTIVE_TOOL[0] = ""
    _retire(dock)
    return order


def _selection_stamp():  # pragma: no cover - requires a GUI session
    """Identify the selection captured by a form without retaining CAD wrappers."""
    def object_name(entry):
        name = getattr(entry, 'ObjectName', '')
        if name:
            return str(name)
        try:
            return str(getattr(entry.Object, 'Name', ''))
        except (AttributeError, ReferenceError):
            return ''

    return tuple(
        (
            str(getattr(entry, 'DocumentName', '')),
            object_name(entry),
            tuple(str(name) for name in (getattr(entry, 'SubElementNames', ()) or ())),
        )
        for entry in FoamGui.Selection.getSelectionEx()
    )


def is_receipt(value) -> bool:
    """Whether *value* is a worker Receipt (done or pending), not a ``CommandResult``: read it with
    ``receipt_result`` once done, never field by field."""
    return hasattr(value, "add_done_callback") and hasattr(value, "done")


def _result_text(result) -> str:
    if result is None:
        return tr("no active document")
    status = getattr(result, "status", None)
    label = str(getattr(status, "value", status) or "unknown")  # i18n-ok: status code
    message = str(getattr(result, "message", "") or "").strip()
    if label == "COMMITTED":
        # BUG-2473: what the commit did besides the edit (a repair's before/after numbers, a refine kept off)
        # shows under it, as Inspect's header does (result_text.header_lines)
        from .result_text import no_change_line, note_lines, plain_message  # noqa: PLC0415
        warnings = [plain_message(w) for w in getattr(result, "warnings", None) or ()]
        warnings += note_lines(result)  # M7 D-B040-8, D-B041-4
        # D20: a Move or Pull that changed nothing is a plain note, not the facade's coded text
        return "\n".join([no_change_line(result) or kernel_words(message) or tr("committed"), *warnings])
    if label == "PLANNED" and any(
        artifact.kind == 'geometry-preview' for artifact in getattr(result, 'artifacts', ())
    ):
        from .result_text import facade_text, plain_message
        # BUG-5194, 5201: what Done will warn of that the preview cannot show by itself
        said = [plain_message(w) for w in getattr(result, "warnings", None) or ()
                if str(w).startswith(("CAD.PATTERN.CIRCULAR:", "DIRECT.COMBINE.MERGE:"))]
        return "\n".join([facade_text(message), *said])
    if label == "PLANNED":
        from .result_text import is_analysis, report_line
        if is_analysis(result):
            return report_line(result)
    if label == "REQUIRES_REVIEW":
        # D-B033-1: a step kept for review shows its warnings too ("the periodic match check failed: ..."); only
        # the status bar showed them, cut short, so a pair of unmatched sides read as made without a word.
        from .result_text import plain_message  # noqa: PLC0415
        warnings = [plain_message(w) for w in getattr(result, "warnings", None) or ()]
        return "\n".join([tr("{value} — review required before publication").format(
            value=kernel_words(message) or tr("completed")), *warnings])
    from .result_text import facade_text, status_word, user_words  # noqa: PLC0415 - BUG-2459: fixed refusals translated
    # PLAN-027 RW (BUG-3928/3782): the reason in the user's words, under one prefix, never the status code
    from foamcad.facade.messages import result_user_text  # noqa: PLC0415
    from foamcad.facade.messages import blend_text, tool_text  # noqa: PLC0415 - PLAN-027 A2 (BUG-3794)
    text = (blend_text(getattr(result, "command_id", ""), message)
            or (user_words(facade_text(message)) if message else "") or result_user_text(result))
    text = tool_text(text, getattr(result, "command_id", "") or "")  # BUG-4171: the user's tool, not a shared step
    text = kernel_words(text)  # BUG-5018: the words the two calls above put in English
    if label in ("ROLLED_BACK", "FAILED"):
        return tr("Not applied: {message}").format(message=text or tr("operation did not commit"))
    if label == "PLANNED" and text:
        return text
    return tr("{label}: {message}").format(label=status_word(result).capitalize(),
                                           message=text or tr("operation did not commit"))


def preview_words(text: str) -> str:
    """D-B048-13: a preview whose result would equal the model says that the preview shows no change; "Not applied"
    is the word for Done, and nothing was applied or refused by opening the tool."""
    lead = tr("Not applied: {message}").split("{message}")[0]
    if text.startswith(lead) and any(word in text.lower() for word in ("nothing to change", tr("nothing to change"))):
        return tr("The preview shows no change: {message}").format(message=text[len(lead):])
    return text


def _document_state(document):
    """PLAN-027 FS: ``(model stamp, undo count)`` of *document*, what a commit's status is checked against."""
    try:
        return (model_stamp(document), int(getattr(document, "UndoCount")))
    except Exception:  # noqa: BLE001 - a closed document or a double: the status then stays as reported
        return None


def _truthful(result, before, document) -> str:
    """``_result_text`` checked against the document after the step (PLAN-027 FS, systemic item 4)."""
    from .result_text import truthful_text, written_line, written_lines  # noqa: PLC0415
    text = truthful_text(_result_text(result), getattr(result, "status", None), before, _document_state(document),
                         written_lines(result))
    if text == tr("No change: the model is as it was and no undo step was added."):
        # D-B036-6: a step that wrote files outside the model says where, not only that the model is unchanged
        return written_line(getattr(result, "artifacts", ()) or ()) or text
    return text


#: PLAN-027 FS: ``(tool id, commit report, time)`` of the last commit whose tool reopened on its result.
_COMMIT_CARRY = [None]


def _carried(tool_id, text, refused, keep=False, stamp=None) -> str:
    """The first preview status of a tool reopened on its result keeps the commit's report (BUG-3571).
    ``keep``: a preview still running in the background; its completion reads the report again. ``stamp``: the
    model now (BUG-4190: after an undo the report is no longer current)."""
    from .result_text import after_commit  # noqa: PLC0415
    carry = _COMMIT_CARRY[0]
    if not keep:
        _COMMIT_CARRY[0] = None
    return after_commit(carry, tool_id, text, refused, time.monotonic(), stamp)


def cancelled_apply_text(title) -> str:
    """BUG-3769: Esc or Close while the apply runs in the background cancels it; said, not silent."""
    return tr("[FoamCAD] {title}: cancelled while it was being applied in the background; nothing was "
              "applied\n").format(title=title)


def still_applying_text(title) -> str:
    """BUG-5121: the Cancel button after Done or Enter leaves the running apply to finish (BUG-3617); said, not silent."""
    return tr("[FoamCAD] {title}: Done was pressed, so it is still being applied in the background. The x button in the "
              "status bar stops it.\n").format(title=title)


def _receipt_text(receipt) -> str:
    """Why a finished Receipt has no result (cancelled, superseded, crashed); "" for no receipt."""
    if receipt is None:
        return ""
    try:
        from .result_text import facade_text, outcome_word, user_words  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from result_text import facade_text, outcome_word, user_words  # type: ignore[no-redef]  # noqa: PLC0415
    code = getattr(receipt, 'outcome', '')
    outcome = outcome_word(code) if code else tr('not applied')
    detail = user_words(facade_text(str(getattr(receipt, 'detail', '') or '').strip()))  # PLAN-027 RW
    return outcome + (': ' + detail if detail else '')


def _final_result(receipt):
    """`commands.receipt_result`: a finished Receipt's result, or a FAILED/CANCELLED one naming why (lane 2D)."""
    try:
        from .commands import receipt_result
    except ImportError:  # no Qt or no commands module (unit tests): the receipt's own result
        return getattr(receipt, 'result', None)
    try:
        return receipt_result(receipt)
    except AttributeError:  # a receipt double without detail/outcome
        return getattr(receipt, 'result', None)


def _report_detached(title, receipt):  # pragma: no cover - GUI
    """A commit that finished after its tool was left reports to the status line (PLAN-021 2B)."""
    result = _final_result(receipt)
    if result is not None and (result.succeeded or result.needs_review):
        try:
            from .statusbar import user_message
            user_message(f"[FoamCAD] {title}: {_result_text(result)}\n")
        except Exception:  # noqa: BLE001 - status furniture is supplementary
            pass
        return
    text = _result_text(result) if result is not None else _receipt_text(receipt)
    user_warning(tr("[FoamCAD] {title}: not applied: {text}\n").format(title=title, text=text))


#: BUG-2349: a re-find that has to scan the shape (the commit renumbered the picked element) runs in slices of
#: this many seconds on later event-loop turns, so no GUI-thread turn grows with the body's face count.
RESELECT_SLICE_S = 0.02


def _document_current(document) -> bool:
    """Is *document* still the active document? BUG-3193: a sliced re-find that ends after its document was closed
    or left must not take the selection or re-arm its tool in the document the user moved to."""
    try:
        active = FoamApp.ActiveDocument
        return active is not None and document is not None and active.Name == document.Name
    except Exception:  # noqa: BLE001 - a closed document's proxy raises on any attribute
        return False


def _reselect(document, picks, result, then=None):  # pragma: no cover - GUI
    """Select *picks* found again on *result*'s shapes, quietly; the resolved picks, or None (2B.4).

    With ``then``, a re-find that needs a scan is sliced over event-loop turns (`RESELECT_SLICE_S`) and
    ``then(resolved)`` is called when it ends (at once when every pick is still under its name)."""
    names = [getattr(ref, 'identifier', '') for ref in
             list(getattr(result, 'modified', ()) or ()) + list(getattr(result, 'created', ()) or ())]
    steps = _resolve_steps(document, picks, [n for n in names if n]) if picks else iter(())

    def select(resolved):
        if resolved:
            with lifecycle.selection_quiet():
                FoamGui.Selection.clearSelection()
                for document_name, object_name, subs in resolved:
                    for sub in subs or ('',):
                        FoamGui.Selection.addSelection(document_name, object_name, sub)
        return resolved

    if then is None:
        return select(_drain(steps))

    def turn():
        end = time.perf_counter() + RESELECT_SLICE_S
        try:
            while time.perf_counter() < end:
                next(steps)
        except StopIteration as stop:
            then(select(stop.value) if _document_current(document) else None)  # BUG-3193
            return
        except Exception:  # noqa: BLE001 - a shape gone mid-scan: no target, as a failed re-find
            then(None)
            return
        _qt()[0].QTimer.singleShot(0, turn)

    turn()
    return None


def _reselected(resolved):  # pragma: no cover - GUI
    """The switch path's end of a sliced re-find: the selection is already set; nothing waits on it."""
    return resolved


def _pick_record(stamp=None):  # pragma: no cover - GUI
    """The selection with each picked element's signature, to find it again after a commit (2B.4).

    ``stamp`` (a ``_selection_stamp()``) names the picks instead of the live selection: a form records the
    cheap stamp when it opens and reads the geometry only when it commits (the shape copy and the element
    lookup grow with the model).
    """
    if stamp is None:
        entries = [(entry.DocumentName, entry.Object, entry.SubElementNames)
                   for entry in FoamGui.Selection.getSelectionEx()]
    else:
        entries = []
        for document_name, object_name, subs in stamp:
            document = FoamApp.getDocument(document_name) if document_name else None
            obj = document.getObject(object_name) if document is not None else None
            if obj is not None:
                entries.append((document_name, obj, subs))
    picks = []
    for document_name, obj, sub_names in entries:
        try:
            shape = getattr(obj, 'Shape', None)
            subs = tuple(str(sub) for sub in (sub_names or ()))
            picks.append((str(document_name), str(obj.Name),
                          tuple((sub, element_signature(shape, sub) if shape is not None else None)
                                for sub in subs)))
        except (AttributeError, ReferenceError, RuntimeError):
            continue
    return tuple(picks)


def _pointer_point():  # pragma: no cover - GUI
    """Where the mouse last pressed or released in the 3D view, kept past the handle's lifetime."""
    try:
        from .manipulator import _POINTER
    except ImportError:  # pragma: no cover - flat module path
        from manipulator import _POINTER
    widget, pos = _POINTER['widget'], _POINTER['pos']
    if widget is None or pos is None:
        return None
    ratio = widget.devicePixelRatioF()
    return (round(pos.x() * ratio), round((widget.height() - pos.y()) * ratio - 1))


def _pointer_pick(point):  # pragma: no cover - GUI
    """A pick record for what is under *point* now (A1-06: the click that fell on a preview)."""
    view = getattr(FoamGui.activeDocument(), 'ActiveView', None) if FoamGui.activeDocument() else None
    if point is None or view is None or not hasattr(view, 'getObjectsInfo'):
        return None
    try:
        hit = next((i for i in (view.getObjectsInfo(point) or []) if i.get('Object')), None)
    except Exception:  # noqa: BLE001 - no pick is no target
        return None
    if hit is None:
        return None
    obj = FoamApp.getDocument(hit['Document']).getObject(hit['Object'])
    sub = str(hit.get('Component', '') or '')
    shape = getattr(obj, 'Shape', None)
    subs = ((sub, element_signature(shape, sub) if shape is not None else None),) if sub else ()
    return ((str(hit['Document']), str(hit['Object']), subs),)


def _drain(steps):
    """Run a step generator to its end; its return value."""
    while True:
        try:
            next(steps)
        except StopIteration as stop:
            return stop.value


def _candidates(shape, signature):  # pragma: no cover - needs OCC shapes
    """``(name, signature)`` of the elements of *shape* that can be *signature*'s element, cheapest test first."""
    return _drain(_candidate_steps(shape, signature))


def _candidate_steps(shape, signature):  # pragma: no cover - needs OCC shapes
    """`_candidates` as a generator that yields after each element; returns the list (BUG-2349)."""
    kind, geometry, normal = signature[0], signature[1], signature[2]
    if kind == "Vertex":
        found = []
        for i in range(1, len(shape.Vertexes) + 1):
            found.append(("Vertex%d" % i, element_signature(shape, "Vertex%d" % i)))
            yield
        return found
    found = []
    elements = shape.Faces if kind == "Face" else shape.Edges
    yield
    for index, element in enumerate(elements, 1):
        yield
        try:
            carrier = element.Surface if kind == "Face" else element.Curve
            if type(carrier).__name__ != geometry:
                continue
            if normal is not None:  # a cheap axis test before the centre of mass
                axis = carrier.Axis
                sign = -1.0 if element.Orientation == "Reversed" else 1.0
                if sign * (axis.x * normal[0] + axis.y * normal[1] + axis.z * normal[2]) < 0.999:
                    continue
            found.append(("%s%d" % (kind, index), element_signature(shape, "%s%d" % (kind, index))))
        except Exception:  # noqa: BLE001 - an element without a carrier is no candidate
            continue
    return found


def _resolve_picks(document, picks, names=()):  # pragma: no cover - GUI
    """*picks* found again on the shapes after a commit: ``[(doc, object, subs)]``, or None (2B.4).

    The picked object first, then the objects the commit created or modified (a result body may replace
    it); a hidden object is never a target. A whole-object pick stays itself while its object is visible.
    """
    return _drain(_resolve_steps(document, picks, names))


def _resolve_steps(document, picks, names=()):  # pragma: no cover - GUI
    """`_resolve_picks` as a generator that yields while it scans a shape; returns the resolved picks."""
    resolved = []
    for document_name, object_name, subs in picks:
        hit = None
        picked = document.getObject(object_name) if document is not None else None
        # BUG-3886: the solid built from a whole sketch is not that sketch's new self (Pad reopened on its own Pad)
        consumed = not subs and str(getattr(picked, 'TypeId', '')).startswith('Sketcher::')
        for name in [object_name] + [n for n in names if n != object_name and not consumed]:
            obj = document.getObject(name) if document is not None else None
            if obj is None or not getattr(obj, 'Visibility', True) or not hasattr(obj, 'Shape'):
                continue
            if not subs:
                hit = (document_name, name, ())
                break
            shape = obj.Shape
            matched = []
            for sub, signature in subs:
                if not signature:
                    matched.append(None)
                elif same_element(signature, element_signature(shape, sub)):  # BUG-2349: no scan
                    matched.append(sub)
                else:
                    matched.append(match_element(signature, (yield from _candidate_steps(shape, signature))))
            matched = tuple(matched)
            if all(matched):
                hit = (document_name, name, matched)
                break
        if hit is None:
            return None
        resolved.append(hit)
    return resolved


def _select_all(widget):  # pragma: no cover - GUI
    try:
        widget.selectAll()
    except RuntimeError:  # the form closed first
        pass


def _select_untyped(field):  # pragma: no cover - GUI
    """BUG-3568: the opening value is selected, so typing replaces it; a value already being typed keeps its caret."""
    line = field.lineEdit() if hasattr(field, "lineEdit") else field
    if hasattr(line, "isModified") and not line.isModified():
        _select_all(field)


def _pick_geometry_of(ref, picked):  # pragma: no cover - GUI
    """``pick_geometry`` of a view pick ``"Object.Sub"``, in world coordinates (BUG-2485: the element taken
    through the placements of the containers above the picked object, like the view's picked point)."""
    from foamcad.cad.partdesign import container_frame  # noqa: PLC0415

    document = FoamApp.ActiveDocument
    name, _, sub = str(ref).partition(".")
    obj = document.getObject(name) if document is not None else None
    if obj is None or not sub:
        return None, None
    kind = next((k for k in POINT_PICK_KINDS if sub.rpartition(".")[2].startswith(k)), "")
    if not kind:
        return None, None
    element = obj.getSubObject(sub)
    # BUG-2485: the element in the world, like the view's picked point: getSubObject on the picked object leaves
    # out the placements of the containers above it (a Body's, a Part's)
    above = container_frame(obj)
    if not above.isIdentity():
        element = element.transformed(above.toMatrix())  # a moved copy (rigid: only its Location changes)
    return pick_geometry(element, kind, picked, FoamApp.Vector)


_COMPOSITE = [None]
_CHECK = [None]


def _fit_width(body):  # pragma: no cover - GUI
    """BUG-4639: nothing in an options body is wider than the panel, so it never scrolls sideways.

    A label that does not wrap and a list whose longest item sets its width (the Dynamic Grid's hint line, the
    Drag list) made the body wider than the dock; text wraps and lists keep a short minimum (their popups still
    show the whole item). A unit list (fixed, short items) keeps its width.
    """
    _, _, QtWidgets = _qt()
    for label in body.findChildren(QtWidgets.QLabel):
        if label.text() and not label.wordWrap():
            label.setWordWrap(True)
    for combo in body.findChildren(QtWidgets.QComboBox):
        if combo.sizeAdjustPolicy() == QtWidgets.QComboBox.AdjustToContents:
            continue
        combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(min(combo.minimumContentsLength() or 8, 8))


def _check_class():  # pragma: no cover - GUI
    """BUG-3779: a check box that takes a click anywhere on its row, not only on the indicator at the left edge."""
    if _CHECK[0] is None:
        _, _, QtWidgets = _qt()

        class RowCheckBox(QtWidgets.QCheckBox):
            def hitButton(self, pos):  # noqa: N802 - Qt API
                return self.rect().contains(pos)

        _CHECK[0] = RowCheckBox
    return _CHECK[0]


def _composite_class():  # pragma: no cover - GUI
    """One QWidget subclass for every point and direction field (BUG-204: never one class per form)."""
    if _COMPOSITE[0] is None:
        QtCore, _, QtWidgets = _qt()

        class CompositeField(QtWidgets.QWidget):
            valueChanged = QtCore.Signal()

        _COMPOSITE[0] = CompositeField
    return _COMPOSITE[0]


def _pick_tools(field, parent):  # pragma: no cover - GUI
    """Pick (checkable: the view's picks go to this field) and Clear, beside a pick-like field. Beside the three
    boxes of a point they stand one above the other when their translated words are longer than the English ones:
    the row was wider than the panel in German."""
    _, _, QtWidgets = _qt()
    tools = QtWidgets.QWidget(parent)
    wide = tools.fontMetrics().horizontalAdvance
    longer = is_point_field(field) and wide(tr("Pick") + tr("Clear")) > wide("Pick" + "Clear")
    row = (QtWidgets.QVBoxLayout if longer else QtWidgets.QHBoxLayout)(tools)
    row.setContentsMargins(0, 0, 0, 0)
    pick = QtWidgets.QToolButton(tools)
    pick.setObjectName("FoamCADPickButton_" + field.name)
    pick.setText(tr("Pick"))
    pick.setCheckable(True)
    clear = QtWidgets.QToolButton(tools)
    clear.setObjectName("FoamCADPickClear_" + field.name)
    clear.setText(tr("Clear"))
    row.addWidget(pick)
    row.addWidget(clear)
    tools._foamcad_pick, tools._foamcad_clear = pick, clear
    return tools


def _point_widget(field, parent):  # pragma: no cover - GUI
    """A4-08: X, Y, Z in mm as typed-entry boxes; a pick fills them, the user may edit them after."""
    _, _, QtWidgets = _qt()
    box = _composite_class()(parent)
    box.setObjectName("FoamCADPoint_" + field.name)
    row = QtWidgets.QVBoxLayout(box)  # BUG-3793: three boxes side by side were wider than the panel, which scrolled
    row.setContentsMargins(0, 0, 0, 0)
    parts = []
    for axis, value in zip("XYZ", point_default(field)):
        spin = _expression_spin_box("length")(box)
        spin.setObjectName("FoamCADPoint_%s_%s" % (field.name, axis))
        spin.setRange(float(field.minimum), float(field.maximum))
        spin.setDecimals(4)
        spin.setValue(value)
        spin.setToolTip(tr("{axis} (mm)").format(axis=axis))
        spin.setAccessibleName("%s %s" % (field.label, axis))
        spin.valueChanged.connect(lambda *_: box.valueChanged.emit())
        row.addWidget(spin)
        parts.append(spin)
    box._foamcad_parts = tuple(parts)
    box._foamcad_refs = ()
    return box, _pick_tools(field, parent)


def _direction_widget(field, parent):  # pragma: no cover - GUI
    """A4-09: +X ... -Z, or the tangent/normal of a picked edge or face ("Picked"), and Flip."""
    _, _, QtWidgets = _qt()
    box = _composite_class()(parent)
    box.setObjectName("FoamCADDirection_" + field.name)
    row = QtWidgets.QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    combo = choice_combo(box)  # BUG-2459: "Picked" is drawn translated, read as the value
    combo.setObjectName("FoamCADDirectionAxis_" + field.name)
    combo.addItems(list(AXES))
    flip = QtWidgets.QToolButton(box)
    flip.setObjectName("FoamCADDirectionFlip_" + field.name)
    flip.setText(tr("Flip"))
    flip.setToolTip(tr("Reverse the direction"))
    row.addWidget(combo, 1)
    row.addWidget(flip)
    box._foamcad_combo, box._foamcad_flip = combo, flip
    box._foamcad_parts = (combo, flip)
    box._foamcad_refs = ()
    box._foamcad_vector = None
    source, vector = direction_default(field)
    if source == PICKED:
        _set_direction_pick(box, "", vector)
    else:
        combo.setCurrentText(source)
    combo.currentIndexChanged.connect(lambda *_: box.valueChanged.emit())

    def reverse():
        """OD-2 (D-B039-5): Flip reverses the direction on show (-Z becomes +Z, a picked one turns round); a
        checked state beside an unchanged -Z read as nothing done."""
        text = combo.currentText()
        if text in AXES:
            combo.setCurrentText(("-" if text.startswith("+") else "+") + text[1:])
        elif box._foamcad_vector is not None:
            box._foamcad_vector = tuple(-c for c in box._foamcad_vector)
            box.valueChanged.emit()

    flip.clicked.connect(lambda *_: reverse())
    return box, _pick_tools(field, parent)


def _set_direction_pick(box, ref, vector):  # pragma: no cover - GUI
    combo = box._foamcad_combo
    box._foamcad_vector = unit_vector(vector)
    box._foamcad_refs = (ref,) if ref else ()
    if combo.findText(PICKED) < 0:
        combo.addItem(PICKED)
    combo.setItemData(combo.findText(PICKED), ref or "picked direction", 3)  # Qt.ToolTipRole
    combo.setCurrentText(PICKED)
    box.valueChanged.emit()  # a re-pick keeps "Picked" selected: the combo itself does not signal


def _clear_direction_pick(box, field):  # pragma: no cover - GUI
    combo = box._foamcad_combo
    box._foamcad_vector = None
    box._foamcad_refs = ()
    at = combo.findText(PICKED)
    if at >= 0:
        source = direction_default(field)[0]
        combo.setCurrentText(source if source in AXES else "+Z")
        combo.removeItem(at)


def _fill_from_pick(field, box, ref, picked, values=None):  # pragma: no cover - GUI
    """Put a view pick into a point or direction field; "" or why it cannot."""
    try:
        point, direction = _pick_geometry_of(ref, picked)
    except Exception as exc:  # noqa: BLE001 - a degenerate element: say so, keep the value
        return "%s: %s" % (ref, exc)
    if field.pick_frame is not None:  # BUG-2485 / BUG-2487 item 3: the world pick in its target's frame
        point, direction = field.pick_frame(point, direction, values)
    if is_point_field(field):
        if point is None:
            return tr("%s has no point to take") % ref
        for spin, value in zip(box._foamcad_parts, point):
            spin.setValue(value)
        box._foamcad_refs = (ref,)
        box.setToolTip(tr("Picked: {ref}").format(ref=ref))
        return ""
    if direction is None:
        return tr("%s has no direction: pick an edge or a face") % ref
    _set_direction_pick(box, ref, direction)
    return ""


def _widget_for(field: OptionField, parent):  # pragma: no cover - GUI
    _, _, QtWidgets = _qt()
    if is_point_field(field):
        return _point_widget(field, parent)
    if field.kind == "direction":
        return _direction_widget(field, parent)
    if field.kind == "pick":
        # The picked references; Pick (checkable) arms the view for this field,
        # Clear empties it. The text is the value. BUG-2763: references may also
        # be typed (as in the stock attachment editor's reference boxes); Enter or
        # leaving the box checks them (`typed_picks`).
        widget = QtWidgets.QLineEdit(parent)
        widget.setObjectName("FoamCADPickBox_" + field.name)
        widget.setPlaceholderText(tr("Nothing picked"))
        widget.setText(pick_text(field.default) if isinstance(field.default, (tuple, list))
                       else str(field.default or ""))
        if field.show_labels:
            set_pick_box(field, widget, pick_refs(widget.text()))
        return widget, _pick_tools(field, parent)
    if field.kind == "bool":
        widget = _check_class()(parent)
        widget.setChecked(bool(field.default))
        return widget, None
    if field.kind == "choice":
        widget = choice_combo(parent)  # BUG-2459: drawn translated, read as the value
        # BUG-3793: a long name in the list does not make the form wider than its panel
        widget.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        widget.setMinimumContentsLength(8)
        widget.addItems(list(field.choices))
        if str(field.default) in field.choices:
            widget.setCurrentIndex(field.choices.index(str(field.default)))
        return widget, None
    if field.kind == "text":
        widget = QtWidgets.QLineEdit(parent)
        widget.setText(str(field.default or ""))
        return widget, None
    if field.kind == "path":  # A6-24: typed or browsed; the text is the value
        import os

        widget = QtWidgets.QLineEdit(parent)
        widget.setObjectName("FoamCADPath_" + field.name)
        widget.setText(str(field.default or ""))
        widget.setPlaceholderText(tr("Choose a folder") if field.path_mode == "folder" else tr("Choose a file"))
        browse = QtWidgets.QToolButton(parent)
        browse.setObjectName("FoamCADPathBrowse_" + field.name)
        browse.setText(tr("Browse…"))

        def choose(_checked=False, box=widget):
            mode = field.path_mode if field.path_mode in ("open", "save", "folder") else "open"
            current = box.text().strip()
            chosen = file_dialog(mode, box.window(), field.label, field.filters,
                                 field.folder_key or field.name,
                                 os.path.basename(current) if mode == "save" and current else "")
            if chosen:
                box.setText(str(chosen))
                box.textEdited.emit(box.text())  # an edit like a typed one: preview, carry, error line

        browse.clicked.connect(choose)
        return widget, browse
    if field.kind == "int":
        widget = QtWidgets.QSpinBox(parent)
        widget.setRange(int(field.minimum), int(field.maximum))
        widget.setValue(int(field.default))
        return widget, None

    widget = _expression_spin_box(field.kind)(parent)  # 2C.5: arithmetic, units and parameter names
    widget.setDecimals(max(decimals_for(field.default), decimals_for(max(field.minimum, 0.0))))
    widget.setRange(float(field.minimum), float(field.maximum))
    widget.setValue(float(field.default))
    units = None
    if field.kind in ("length", "angle"):
        units = QtWidgets.QComboBox(parent)
        units.addItems(list(LENGTH_UNITS if field.kind == "length" else ANGLE_UNITS))
        _convert_on_unit_change(field, widget, units)
    widget._foamcad_units = units
    return widget, units


_SPIN_CLASSES = {}


def _parameter_rows():  # pragma: no cover - GUI
    try:
        from .commands_param import parameter_rows
        return parameter_rows()
    except Exception:  # noqa: BLE001 - no document or no parameters: names are simply unknown
        return []


def _expression_spin_box(kind):  # pragma: no cover - GUI
    """A QDoubleSpinBox class whose typed text may be an expression (`entry_value`, 2C.5)."""
    if kind in _SPIN_CLASSES:
        return _SPIN_CLASSES[kind]
    _, QtGui, QtWidgets = _qt()
    Validator = getattr(QtGui, "QValidator", None) or QtWidgets.QValidator
    base = QtWidgets.QDoubleSpinBox
    from . import number_box

    class ExpressionSpinBox(base):
        _foamcad_units = None
        _foamcad_rows = None

        def _native(self, text):
            """A typed plain number as Qt reads it (F-14-1: Qt itself deletes a group sign wherever it stands)."""
            return (self.prefix() + number_box.plain(self, text).replace(".", self.locale().decimalPoint())
                    + self.suffix())

        def _plain(self, text):
            if text and text == self.specialValueText():  # D-B066-4: 'Auto' at the minimum is the minimum
                return True
            try:
                text = self._native(text)
            except ValueError:  # unclear: said by _foamcad_problem
                return False
            state = base.validate(self, text, len(text))
            return (state[0] if isinstance(state, (tuple, list)) else state) == Validator.Acceptable

        def _evaluate(self, text):
            if self._foamcad_rows is None and any(ch.isalpha() for ch in text):
                self._foamcad_rows = _parameter_rows()  # read once per field, only when a name may be typed
            unit = self._foamcad_units.currentText() if self._foamcad_units is not None else ""
            return entry_value(number_box.plain(self, text), kind, unit, self._foamcad_rows or ())

        def validate(self, text, pos):  # noqa: N802 - Qt API
            if text and text == self.specialValueText():
                return (Validator.Acceptable, text, pos)
            if self._plain(text):
                return (Validator.Acceptable, text, pos)
            try:
                value = self._evaluate(text)
                # BUG-3089: a value outside the field's range is not clamped in silence; the field says why
                state = Validator.Acceptable if not range_problem(value, self.minimum(), self.maximum())                     else Validator.Intermediate
            except (ValueError, ImportError):
                state = Validator.Intermediate
            return (state, text, pos)

        def valueFromText(self, text):  # noqa: N802 - Qt API
            if text and text == self.specialValueText():
                return self.minimum()
            if self._plain(text):
                return base.valueFromText(self, self._native(text))
            try:
                return self._evaluate(text)
            except (ValueError, ImportError):
                return self.value()

        def _foamcad_problem(self):
            """A1-09: why the typed text is not a value ("" when it is); flush_input marks the field."""
            if self._plain(self.lineEdit().text()):
                return ""
            try:
                text = number_box.plain(self, self.cleanText())
            except ValueError as exc:
                return str(exc)
            if self._foamcad_rows is None and any(ch.isalpha() for ch in text):
                self._foamcad_rows = _parameter_rows()
            unit = self._foamcad_units.currentText() if self._foamcad_units is not None else ""
            problem = entry_problem(text, kind, unit, self._foamcad_rows or ())
            if problem:
                return problem
            return range_problem(entry_value(text, kind, unit, self._foamcad_rows or ()), self.minimum(),
                                 self.maximum())

    _SPIN_CLASSES[kind] = ExpressionSpinBox
    return ExpressionSpinBox


def _convert_on_unit_change(field, widget, units):  # pragma: no cover - GUI
    """D8 (UX-9): picking another unit converts the shown number, so the field keeps its quantity.

    Defaults and limits are stated in mm / deg; a length field opens in the unit the
    document's schema uses (Imperial schemas: in, ft) and converts the same way.
    """
    from . import unit_override

    kind = field.kind
    shown = [unit_override.BASE[kind]]

    def show_in(target):
        old, shown[0] = shown[0], target
        if old == target:
            return
        value = unit_override.convert(widget.value(), kind, old, target)
        low, high = unit_override.rescale_range((field.minimum, field.maximum), kind, target)
        widget.blockSignals(True)
        try:
            widget.setRange(low, high)
            widget.setDecimals(max(widget.decimals(), decimals_for(value)))
            widget.setValue(value)
        finally:
            widget.blockSignals(False)

    units.currentTextChanged.connect(show_in)
    if kind == "length":
        schema = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Units").GetInt("UserSchema", 0)
        start = unit_override.default_length_unit(schema)
        if start != shown[0] and start in LENGTH_UNITS:
            units.setCurrentText(start)


def _value(field: OptionField, pair):  # pragma: no cover - GUI
    widget, units = pair
    if is_point_field(field):
        return tuple(float(spin.value()) for spin in widget._foamcad_parts)
    if field.kind == "direction":
        return direction_value(widget._foamcad_combo.currentText(), widget._foamcad_vector,
                               widget._foamcad_flip.isChecked())
    if field.kind == "pick":
        return pick_value(field, pick_box_refs(field, widget))
    if field.kind == "bool":
        return bool(widget.isChecked())
    if field.kind == "choice":
        return str(widget.currentText())
    if field.kind in ("text", "path"):
        return str(widget.text()).strip()
    if field.kind == "int":
        return int(widget.value())
    value = float(widget.value())
    if units is not None:
        from foamcad.facade import Quantity  # noqa: PLC0415

        return Quantity(value, str(units.currentText()))
    return value


def _raw(field: OptionField, pair):  # pragma: no cover - GUI
    """A field's value as its widgets hold it, for carrying to a new form."""
    widget, units = pair
    if is_point_field(field):
        return (tuple(float(spin.value()) for spin in widget._foamcad_parts), tuple(widget._foamcad_refs))
    if field.kind == "direction":
        return (widget._foamcad_combo.currentText(), widget._foamcad_vector,
                bool(widget._foamcad_flip.isChecked()), tuple(widget._foamcad_refs))
    if field.kind == "pick":
        return pick_box_refs(field, widget)
    if field.kind == "bool":
        return bool(widget.isChecked())
    if field.kind == "choice":
        return str(widget.currentText())
    if field.kind in ("text", "path"):
        return str(widget.text())
    if field.kind == "int":
        return int(widget.value())
    return (float(widget.value()), str(units.currentText()) if units is not None else None)


def _set_raw(field: OptionField, pair, raw):  # pragma: no cover - GUI
    widget, units = pair
    if is_point_field(field):
        for spin, value in zip(widget._foamcad_parts, raw[0]):
            spin.setValue(value)
        widget._foamcad_refs = tuple(raw[1])
    elif field.kind == "direction":
        source, vector, flip, refs = raw
        if source == PICKED and vector is not None:
            _set_direction_pick(widget, refs[0] if refs else "", vector)
        else:
            _clear_direction_pick(widget, field)
            widget._foamcad_combo.setCurrentText(source)
        widget._foamcad_flip.setChecked(bool(flip))
    elif field.kind == "pick":
        set_pick_box(field, widget, raw)
    elif field.kind == "bool":
        widget.setChecked(raw)
    elif field.kind == "choice":
        widget.setCurrentIndex(widget.findText(raw))
    elif field.kind in ("text", "path"):
        widget.setText(raw)  # i18n-ok: the field's value
    elif field.kind == "int":
        widget.setValue(raw)
    else:
        if units is not None:
            units.setCurrentIndex(units.findText(raw[1]))
        widget.setDecimals(max(widget.decimals(), decimals_for(raw[0])))
        widget.setValue(raw[0])


def _handle_is_driving(dock) -> bool:
    """Whether the dock's in-canvas handle is writing a field now (ISSUE-26).

    True during a drag and while a value typed into the handle's pill is taken. The keyboard alone is not enough
    (BUG-5081): a click on the handle leaves it in the pill, and a value the program set then counted as the user's.
    """
    handle = getattr(dock, '_foamcad_handle', None)
    try:
        if getattr(handle, 'moving', False):
            return True
        edit = getattr(getattr(handle, 'pill', None), 'line_edit', None)
        return bool(edit is not None and edit.hasFocus() and edit.isModified())
    except RuntimeError:  # the pill's widget was deleted with the handle
        return False


def _cancel_drag(dock) -> bool:  # pragma: no cover - GUI
    """Esc's drag layer: ask a running handle drag to restore its value (C2-host).

    The handle owns the restore (``cancel_drag``); a handle without it leaves Esc
    to the tool layer, which closes the handle with the tool.
    """
    handle = getattr(dock, '_foamcad_handle', None)
    cancel = getattr(handle, 'cancel_drag', None)
    try:
        if cancel is not None and getattr(handle, 'moving', False):
            cancel()
            return True
    except RuntimeError:  # the handle was deleted with its widgets
        pass
    return False


def _has_keyboard(control) -> bool:  # pragma: no cover - GUI
    """Whether keys go to *control*. BUG-4927: while FoamCAD's window is not the active one Qt names no focus widget;
    the keyboard is then with the widget its window keeps, and a value typed there was not taken for an edit: a click
    on empty canvas dropped it. BUG-4975: ask here, not ``hasFocus()``, wherever typed text is kept or read."""
    return control.hasFocus() or (_qt()[2].QApplication.focusWidget() is None
                                  and control.window().focusWidget() is control)


def _track_user_edits(control, name, edited, driving=lambda: False):  # pragma: no cover - GUI
    """Note *name* in *edited* when the user, not a command, changes *control*.

    ``driving`` says whether an in-canvas handle is writing fields now; what
    a handle writes is the user's edit too.
    """
    _, _, QtWidgets = _qt()
    if isinstance(control, QtWidgets.QComboBox):
        control.activated.connect(lambda *_: edited.add(name))
        control.currentIndexChanged.connect(lambda *_: driving() and edited.add(name))
    elif isinstance(control, QtWidgets.QCheckBox):
        control.clicked.connect(lambda *_: edited.add(name))
        control.toggled.connect(lambda *_: driving() and edited.add(name))
    elif isinstance(control, QtWidgets.QLineEdit):
        control.textEdited.connect(lambda *_: edited.add(name))
    elif isinstance(control, QtWidgets.QAbstractSpinBox):
        # Typed text, then arrows and the (focus-guarded) wheel; a command's
        # own sync happens without focus. Typed text is read from the spin
        # box's own textChanged, never from its internal QLineEdit: PySide
        # keeps the wrapper of a Qt-created child whose signal was connected
        # alive after the C++ widget is deleted, which retained one QLineEdit
        # wrapper per spin box per tool exit (8 per Edit Surface, BUG-200).
        control.textChanged.connect(lambda *_: _has_keyboard(control) and edited.add(name))
        control.valueChanged.connect(
            lambda *_: (_has_keyboard(control) or driving()) and edited.add(name))


def _heading_tip(tool_id, title, instructions):
    """PLAN-034 D16 b: the hover tip of the tool's name in the Options panel: its purpose line (the ribbon
    command's, ``tool_guidance.PURPOSE``), the instructions the panel no longer shows, and "F1: more" when F1
    has a help entry for the tool. "" when there is nothing to add to the name."""
    from .command_help import action_for_tool  # noqa: PLC0415

    action = action_for_tool(tool_id) or action_for_tool(title)
    purpose = tool_guidance.purpose(action or "")
    return tool_guidance.header_tip(tr(purpose) if purpose else "", instructions, tr("F1: more") if action else "")


def show_options(
    tool_id: str,
    title: str,
    fields: tuple[OptionField, ...],
    apply: Callable[[dict[str, Any]], Any],
    *,
    preview: Callable[[dict[str, Any]], Any] | None = None,
    instructions: str = "",
    follows_selection: bool = False,
    header: Callable[[Any], Any] | None = None,
    allow_edit: bool = False,
    auto_apply: bool | None = None,
    prompt: str = "",
):  # pragma: no cover - requires a GUI session
    """Show a contextual form and route Apply/Preview to caller callbacks.

    ``follows_selection`` marks a form whose callback reads the live selection
    at Apply (Measure): selection changes only refresh its Target line.
    ``header(body)`` returns a widget placed above the fields (SM-41 pick lists).
    ``allow_edit`` marks a sketch tool: the card lives while a sketch is in edit
    (and closes when the sketch is left) instead of closing because one is.
    ``auto_apply`` (PLAN-021 D2): the pending value is applied when the user
    leaves it (click away, next pick, handle release, another tool); None takes
    ``AUTO_APPLY_TOOLS``. Without it only Enter and Done apply.
    ``prompt`` (PLAN-034 E0): the one line shown in the panel and status bar; ``instructions`` then moves to the
    hover tip, unless Preferences > FoamCAD > "Show tool guidance in panels" is on (``tool_guidance``).
    """
    QtCore, QtGui, QtWidgets = _qt()
    full_text = str(instructions or "").strip()
    instructions, tip_text = tool_guidance.panel_text(instructions, prompt)
    shown_title = tr(title)  # BUG-2459: shown translated; ``title`` stays the tool's identity
    window = FoamGui.getMainWindow()
    if window is None:
        user_error(tr("[FoamCAD] {shown_title}: no main window for exact entry\n").format(shown_title=shown_title))
        return None

    _close_opened_report(window, QtWidgets)
    switched = _dispose_existing()
    if switched is not None and switched[0] != "open" and _OPENING[0]:
        # The old tool applied its value after this command read the selection: its face names may be gone.
        # Open again once the commit is in the model, on the selection found again on its result.
        command = _OPENING[0]

        def reopen(*_args):
            QtCore.QTimer.singleShot(0, lambda: _run_opening(command))

        if switched[0] == "after_receipt":
            switched[1].add_done_callback(reopen)
        else:
            reopen()
        return None
    armed_mode = lifecycle.armed()
    if armed_mode is not None and _OPENING[0] and _OPENING[0] != armed_mode.command:
        # Another tool opened on a selection while one was armed (Move picked from the ribbon with Pull
        # armed): the armed tool ends, or its Enter would re-fire it under the new form (PLAN-021 2B.1 record).
        lifecycle.disarm("another tool opened", close_options=False)
    _ACTIVE_TOOL[0] = tool_id
    auto = auto_apply_for(tool_id, title, auto_apply)
    operation = operation_for(_OPENING[0])
    try:
        from .toolguides import DOCK_NAME as GUIDES_NAME, GUIDES, show_tool_guides

        # R5 P7: every modal tool has a guide column now, so the tool id
        # decides which column is on screen. This used to name "Pull"
        # literally, which is why every other tool's sub-modes were reachable
        # only from the ribbon.
        if (tool_id in GUIDES and FoamApp.ParamGet(
                "User parameter:BaseApp/Preferences/Mod/FoamCAD").GetBool("ShowToolGuides", False)):
            show_tool_guides(tool_id)
        else:
            _, _, QtWidgets = _qt()
            guides = window.findChild(QtWidgets.QDockWidget, GUIDES_NAME)
            if guides is not None:
                guides.hide()
    except Exception:  # noqa: BLE001 - the exact-entry surface remains usable
        pass
    try:
        from .statusbar import set_tool_context

        # M7 D-B040-7: no instructions names the tool by its title (not its class id), short enough for the bar
        set_tool_context(tool_id, instructions or tr("{title}: set the options").format(title=shown_title))
    except Exception:  # noqa: BLE001 - status furniture is supplementary
        pass

    dock = QtWidgets.QDockWidget(tr("Options — {title}").format(title=shown_title), window)
    dock.setObjectName(DOCK_NAME)
    # BUG-2566: every widget is made in the parent it ends in. Moving the filled body into the scroll
    # area (and that into the container) polished the whole panel again against the window's style sheet.
    container = QtWidgets.QWidget(dock)
    scroll = QtWidgets.QScrollArea(container)
    body = QtWidgets.QWidget(scroll.viewport())
    layout = QtWidgets.QVBoxLayout(body)
    layout.setContentsMargins(_OPTIONS_MARGIN, _OPTIONS_MARGIN,
                              _OPTIONS_MARGIN, _OPTIONS_MARGIN)
    layout.setSpacing(_OPTIONS_SPACING)
    layout.setAlignment(QtCore.Qt.AlignTop)
    # A resizable QScrollArea otherwise gives a long Move form the viewport's
    # short height and QFormLayout compresses its controls until rows overlap.
    # Keep the body's style-derived minimum; the scroll area handles overflow.
    layout.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)

    heading = QtWidgets.QLabel(f"<b>{shown_title}</b>", body)
    heading.setObjectName("FoamCADOptionsHeading")
    # PLAN-034 D16 b: the tool's name carries what the tool does and, when the panel shows only the prompt,
    # the full instructions. A tip only: it takes no click and opens over the panel, not the view.
    heading.setToolTip(_heading_tip(tool_id, title, full_text if tip_text else ""))
    layout.addWidget(heading)

    def target_text():
        try:
            targets = [str(getattr(item.Object, 'Label', item.Object.Name))
                       + ('.' + target_subs(item.SubElementNames) if item.SubElementNames else '')
                       for item in FoamGui.Selection.getSelectionEx()]
        except Exception:  # noqa: BLE001 - selection may close with the document
            targets = []
        return target_line(targets)

    captured_target = target_text()
    target_label = QtWidgets.QLabel(tr("Target: {captured_target}").format(captured_target=captured_target), body)
    target_label.setObjectName('FoamCADOptionsTarget')
    target_label.setWordWrap(True)
    layout.addWidget(target_label)
    untargeted = tool_id in NO_TARGET_TOOLS
    target_label.setVisible(not untargeted)

    def show_target(note="", follow=None):
        """Target line plus an optional hint. Hints live here, never in the status
        line that carries the preview or commit result (BUG-1212)."""
        # BUG-4632: a tool that makes a new solid names that, not an unrelated selection (primitive_frame)
        named = getattr(dock, '_foamcad_target', None)
        named = None if callable(named) else named  # D-B029-4 (found): the form's own getter printed as "<function ...>"
        shown = named or (captured_target if follow is None else follow)
        if untargeted:  # D-B025-3: only a hint, when there is one
            target_label.setText(note)
            target_label.setVisible(bool(note))
            return
        target_label.setText(tr("Target: {shown}{note}").format(shown=shown, note='  —  ' + note if note else ''))
    if instructions:
        note = QtWidgets.QLabel(instructions, body)
        note.setObjectName("FoamCADOptionsPrompt")
        note.setWordWrap(True)
        if tip_text:
            note.setToolTip(tool_guidance.tip_html(tip_text))  # rich, so a long text wraps
        layout.addWidget(note)
    header_widget = header(body) if header is not None else None
    if header_widget is not None:
        layout.addWidget(header_widget)

    form = QtWidgets.QFormLayout()
    form.setContentsMargins(0, 0, 0, 0)
    form.setVerticalSpacing(_OPTIONS_SPACING)
    form.setHorizontalSpacing(6)
    # Narrow docks give QFormLayout too little height for mixed inline choice
    # rows (Frame/Reference) beside stacked numeric rows. Put every label above
    # its control; the scroll body then owns the extra height.
    form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapAllRows)
    groups = {}
    marked_groups = set()  # BUG-2739 (D5): groups opened because they hold a remembered value
    widgets = {}
    rows = {}
    row_forms = {}  # A1-13: the form layout each field's row sits in, for its error line
    field_notes = {}  # A1-13: field name -> the error QLabel shown under it
    reverted_notes = set()  # BUG-5185: refused text the box has since put back to its number
    typed_notes = set()  # BUG-3149: the notes the typed-value check set, the only ones it may lift

    committing = [False]
    #: C2-host: the preview sub-state (toolmode.PREVIEW_*) and the last preview
    #: message, which Done quotes when it refuses to commit a failed preview.
    preview_state = [lifecycle.PREVIEW_NONE]
    refusal_shown = [""]  # M7 D-B076-4: the failed commit's text, lifted when a value changes
    refused_target = [False]  # BUG-5135: the Target line carries "not applied"
    preview_detail = [""]
    #: BUG-1630: a preview-less tool's own refusal; a tool with a preview keeps it in ``preview_state``.
    invalid_flag = [False]
    deferred_receipt = [None]  # PLAN-019 P3: the Receipt of a scheduled apply that has not finished
    commit_before = [None]  # PLAN-027 FS: (model stamp, undo count) when the commit started
    detached = [False]  # PLAN-021 2B: the tool was left while its commit runs; the commit is left to finish
    cancel_noted = [False]  # BUG-3769: Esc/Close cancelled a pending apply and said so
    pointer_at = [None]  # A1-06: the view point of the empty click that applied the value
    switch_picks = [None]  # the selection when another tool took over, found again on the commit's result
    picking = [None]  # 2C.1: (pick-field name, PickSession, selection to restore) while the view feeds a field

    def apply_values(after=None):
        """Commit the values on screen. ``after`` (PLAN-021 2B): None follows "Keep tool open";
        ``"switch"``: another tool is taking over; a pick record: open on that pick once committed."""
        nonlocal baseline_stamp
        if not card_accepts_input(closed[0], document):
            return None  # BUG-2456: input queued before the card or its document closed is dropped
        if getattr(dock, '_foamcad_context_summary', False):
            return _complete_armed_tool()
        if committing[0]:
            # Enter queues an apply and OK runs one: with Keep tool open the
            # dock survives the first, so the second committed again (BUG-1442).
            status.setText(tr("A commit is already running."))
            return None
        if running[0] == "preview":
            if after == "switch":  # this form is retired now: nothing is left to apply it later
                user_warning(tr("[FoamCAD] {title}: the pending value was not applied.\n").format(title=shown_title))
            else:
                once_previewed(lambda: apply_values(after))
            return None
        stop_picking()  # 2C.1: the tool's own target is selected again before it reads it
        if not flush_input():  # A1-03: text still in the in-canvas box or a spin box is the value
            return None
        if still_lost():  # F-14-2: Done waits for the new pick
            status.setText(lost_pick_text())
            user_warning(f"[FoamCAD] {shown_title}: {lost_pick_text()}\n")
            return None
        refuse_floor()  # BUG-5153: flushing the boxes is an edit, which takes the floor's note off
        if field_notes:  # D9 C11 (BUG-3019/3089/3099): a value refused beside its field blocks the commit
            text = refusal_text([note.accessibleName() for note in field_notes.values()],
                                [note.text() for note in field_notes.values()])
            status.setText(text)
            user_warning(f"[FoamCAD] {shown_title}: {text}\n")
            return None
        if after is None and model_moved():
            status.setText(stale_text(rereads()))
            committing[0] = True  # deferred: the re-open retires this form, whose own handler is running
            QtCore.QTimer.singleShot(0, apply_on_current_model)
            return None
        allowed, reason = lifecycle.commit_gate(preview_state[0], has_preview=preview is not None,
                                                invalid=invalid_flag[0], detail=preview_detail[0])
        if not allowed:
            # A failed or stale preview cannot be committed (section 8.1); BUG-3375: the reason is in `reason`
            text = reason
            status.setText(text)
            user_warning(f"[FoamCAD] {shown_title}: {text}\n")
            return None
        from .preview import hold_picture, settle_picture
        hold_picture(document)  # BUG-5132: the view keeps its picture until the result is drawn
        clear_preview()
        # BUG-3562: a preview still running in the background belongs to the values before this commit; its
        # result came in after the commit (same model stamp once rebased) and replaced the commit's report with
        # "Preview - model unchanged" / "Calculating exact preview ...". It is dropped (preview_completed).
        generation[0] += 1
        if captured_picks[0] is None:  # before the commit renumbers the target's faces
            captured_picks[0] = _pick_record(selection_stamp)
        commit_before[0] = _document_state(document)
        result = run(apply)
        if is_receipt(result):
            # PLAN-019 P3 deferred apply: `apply` handed the command to the scheduler (invoke(then=...) or
            # Facade.submit) and returned its Receipt. The tool stays open and refuses a second apply until the
            # command has finished; the success branch then runs with the final result.
            receipt = result
            deferred_receipt[0] = receipt
            if not receipt.done:
                committing[0] = True
                status.setText(tr("Working in the background…"))
                from .job_host import when_waiting
                when_waiting(document.Name, receipt, lambda text: not closed[0] and status.setText(text))

            def deferred(done_receipt):
                committing[0] = False
                final = _final_result(done_receipt)  # a refusal or crash is a FAILED result with its text
                if closed[0]:
                    settle_picture(document, final is not None and (final.succeeded or final.needs_review))
                    if after == "switch":  # the next tool opens on this selection once the commit is in
                        _reselect(document, switch_picks[0], final, then=_reselected)  # BUG-2349: sliced scan
                    if not cancel_noted[0] or (final is not None and (final.succeeded or final.needs_review)):
                        _report_detached(shown_title, done_receipt)  # the tool was left; the result still reaches
                    return
                finish_apply(final, after, done_receipt)

            receipt.add_done_callback(deferred)  # runs at once when the receipt is already done
            return receipt
        finish_apply(result, after)
        return result

    def once_previewed(action):
        """BUG-4942: Done or Enter that arrives inside a running preview's own event handling is done once the
        preview has returned; `run` refused it without a word. A second one meanwhile is the same request."""
        if done_waits[0]:
            return

        def again():
            if closed[0] or running[0] != "preview":
                done_waits[0] = False
                if not closed[0]:
                    action()
            else:
                QtCore.QTimer.singleShot(50, again)
        done_waits[0] = True
        QtCore.QTimer.singleShot(50, again)

    def show_status_end():
        """D-B026-5: a commit's report below the fold is scrolled to, once laid out, never sideways."""
        def scroll_down():
            if not closed[0]:
                scroll.ensureVisible(0, status.mapTo(scroll.widget(), status.rect().bottomLeft()).y(), 0, 8)
        QtCore.QTimer.singleShot(0, scroll_down)

    def finish_apply(result, after=None, receipt=None):
        nonlocal baseline_stamp
        from .preview import settle_picture
        settle_picture(document, result is not None and (result.succeeded or result.needs_review))
        if result is not None and (result.succeeded or result.needs_review):
            baseline_stamp = model_stamp(document)
            held.clear()
            held_fields.clear()
            fields_stamp[0] = baseline_stamp
            if not closed[0]:  # BUG-3213: a form that stays open says what the commit did, not "Working…"
                from .result_text import commit_status, stays_open_after_commit  # noqa: PLC0415 - BUG-4324
                status.setText(commit_status(
                    shown_title, _truthful(result, commit_before[0], document),
                    getattr(result, "command_id", "") or "",
                    stays_open_after_commit(after, repeat.isChecked())))
                show_status_end()
            try:  # 2C.5: the next use of this tool starts from these options (only while recall is on)
                raws = {field.name: _raw(field, widgets[field.name]) for field in fields}
                changed = {name for name in raws if raws[name] != opened_defaults.get(name)}
                if RECALL_LAST_USED:
                    save_options(tool_id, options_memory(fields, raws, opened_defaults, changed,
                                                         load_options(tool_id), shown=fields_on_screen()))
                elif tool_id in KEEPS_LAST_USED:
                    save_options(tool_id, last_used(fields, raws, opened_defaults, fields_on_screen(),
                                                    load_options(tool_id)))
            except Exception:  # noqa: BLE001 - remembering is a convenience; the commit stands
                pass
            pending.commit()
            if after == "switch":
                # the next tool reopens on the result; BUG-2349: a scan is sliced, as on the deferred path
                _reselect(document, switch_picks[0], result, then=_reselected)
                return  # the next tool takes over; this form is being retired
            if after is None and loop[0] and repeat.isChecked():
                QtCore.QTimer.singleShot(0, loop_again)  # a loop tool: same form, reset fields, next pick
                return
            if repeat.isChecked():  # OD-1 (owner 2026-12-21): a single click works once, a pick that commits included
                # PLAN-027 FS (BUG-3571/3562): the reopened tool's first preview keeps this commit's report
                from .result_text import kept_open_text  # noqa: PLC0415 - PLAN-027 A2 (BUG-3618)
                payloads = [getattr(a, "payload", None) for a in getattr(result, "artifacts", None) or ()]
                removed = any(isinstance(p, dict) and p.get("action") == "remove" for p in payloads)  # M7 D-B074-3
                _COMMIT_CARRY[0] = (tool_id, kept_open_text(shown_title, _truthful(result, commit_before[0], document),
                                                             getattr(result, "command_id", "") or "", removed=removed),
                                    time.monotonic(), baseline_stamp,  # BUG-4190: the model the report is about
                                    shown_title)  # M7 D-B040-4: the re-armed targeting form is named by the title
                # 2B.4: stay in the tool on the result. Deferred: the commit may have run inside this
                # form's own key or mouse handler, and the re-open retires this form.
                committing[0] = True
                QtCore.QTimer.singleShot(0, lambda: stay_on_result(result, after))
            else:
                said = _truthful(result, commit_before[0], document)
                close_options()
                if said.startswith(tr("No change")):  # OD-1: the form that would say so is gone; nothing else shows it
                    from .statusbar import notify  # noqa: PLC0415
                    notify(said)
            return
        text = _truthful(result, commit_before[0], document) if result is not None else _receipt_text(receipt)
        if text:
            status.setText(text)  # a failed commit keeps the tool open with its values (2B table)
            refusal_shown[0] = text
            show_status_end()
        anchored = field_error(result, widgets)  # A2-30: a refusal naming a parameter marks its field
        if anchored is not None and not closed[0]:
            mark_field_error(*anchored)
            if after == "switch":
                user_warning(tr("[FoamCAD] {title}: not applied: {text}\n").format(title=shown_title, text=text))

    pending = _PendingEdits()
    edited = set()  # fields the user changed, the only ones a re-target carries
    typed_dirty = set()  # BUG-2763: pick boxes holding typed text not yet checked

    def flush_input():
        """A1-03: text still in the in-canvas box or a focused spin box becomes the field's value.
        False when the box holds text that is not a valid value (the box says why and keeps focus)."""
        pill = getattr(handle[0], 'pill', None) if handle[0] is not None else None
        try:
            if pill is not None and not pill.take_typed_text():  # BUG-4187: a value typed equal to it too
                return False
        except RuntimeError:  # the box was deleted with its handle
            pass
        app = QtWidgets.QApplication.instance()
        focus = app.focusWidget() if app is not None else None
        while focus is not None and not isinstance(focus, QtWidgets.QAbstractSpinBox) and body.isAncestorOf(focus):
            focus = focus.parentWidget()  # the spin box's own line edit holds the focus
        for field in fields:  # A1-09: an expression that is not a value is refused on its field
            problem = getattr(widgets[field.name][0], '_foamcad_problem', None)
            if field.name in rows and rows[field.name][1].isHidden():
                problem = None  # BUG-3598: a field the form has put away takes no part in Done
            text = problem() if problem is not None else ""
            if field.kind == "path":  # A6-24: a required path left empty, or a file that is not there
                text = path_problem(field, widgets[field.name][0].text())
            if field.name in typed_dirty and field.enabled:  # BUG-2763: references typed into a pick box
                text = typed_picks(field, widgets[field.name][0].text(), ref_problem)[1]
            if text:
                mark_field_error(field.name, text)
                return False
        if isinstance(focus, QtWidgets.QAbstractSpinBox) and body.isAncestorOf(focus):
            focus.interpretText()
        return True

    enter_primed = [False]  # D5: Enter asked for a value once; the next one applies
    opened_raws = [None]  # D5: what the form showed once it was open; a difference is the user's input
    kept_after_commit = set()  # D5: option choices carried over a commit, not an edit of this form
    after_commit = [None]  # BUG-4197: the selection when the form was kept after its last commit; None before one

    def commit_picks():
        """BUG-4197: the picks Done compares with the last commit's: the live selection for a form that reads it at
        Apply (Measure); () for the rest, which apply to their captured target whatever is selected later."""
        return _selection_stamp() if follows_selection else ()

    def note_opened(keep_primed=False):
        if not keep_primed:
            enter_primed[0] = False
        if not closed[0]:
            opened_raws[0] = {field.name: _raw(field, widgets[field.name]) for field in fields}

    def touched_since_open():
        """D5: the user changed something on this form since it opened (or was kept after a commit)."""
        return bool(edited - kept_after_commit) or bool(listed_picks(dock)) or (
            opened_raws[0] is not None
            and any(_raw(field, widgets[field.name]) != opened_raws[0][field.name] for field in fields))

    def enter_values():
        """Enter (a field, the view, the in-canvas box): D5 asks once before it applies untouched defaults."""
        if closed[0] or committing[0] or getattr(dock, '_foamcad_context_summary', False):
            return apply_values()
        if not flush_input():  # A1-03: text still in the in-canvas box is typed
            return None
        shown = shown_fields()
        differ = set() if opened_raws[0] is None else {
            field.name for field in fields if _raw(field, widgets[field.name]) != opened_raws[0][field.name]}
        # BUG-4187: a changed choice alone is not an edit in a form showing a value field
        touched = counts_as_edit(fields, (edited - kept_after_commit) | differ, shown) or listed_picks(dock)
        gate = lifecycle.commit_gate(preview_state[0], has_preview=preview is not None, invalid=invalid_flag[0])
        if not field_notes and gate[0] and enter_prompts(fields, shown, touched=touched, primed=enter_primed[0]):
            enter_primed[0] = True
            name = prompt_field(fields, shown)
            widgets[name][0].setFocus(QtCore.Qt.ShortcutFocusReason)  # its text is selected: typing replaces it
            scroll.ensureWidgetVisible(widgets[name][0], 0)  # D-B029-1: never scrolls sideways
            show_target(tr("nothing typed yet. Type a value, or press Enter again to apply the values shown.")
                        if shows_value_field(fields, shown) else
                        tr("nothing changed yet. Set the options, or press Enter again to apply the values shown."))
            return None
        return apply_values()

    def clear_field_error(name):
        """A1-13: the field's error line goes on its next edit."""
        note = field_notes.pop(name, None)
        typed_notes.discard(name)
        reverted_notes.discard(name)
        if note is None:
            return
        try:
            row_forms[name].removeRow(note)  # deletes the label
        except (KeyError, RuntimeError):
            pass
        if not field_notes:
            clear_invalid()

    def mark_field_error(name, text, focus=True, typed=False):
        """A1-13 / A2-30: *text* under field *name* (stock tool-tip palette roles), Done blocked until an edit."""
        if name not in rows or name not in row_forms:
            set_invalid(text)
            return
        clear_field_error(name)
        label, holder = rows[name]
        place = row_forms[name].getWidgetPosition(holder)
        index = place[0] if isinstance(place, (tuple, list)) else place
        note = QtWidgets.QLabel(text, body)
        note.setObjectName(f"FoamCADFieldError_{name}")
        note.setWordWrap(True)
        note.setAutoFillBackground(True)
        note.setBackgroundRole(QtGui.QPalette.ToolTipBase)
        note.setForegroundRole(QtGui.QPalette.ToolTipText)
        note.setAccessibleName(f"{label.text() if label is not None else name} error")
        row_forms[name].insertRow(index + 1, note)
        field_notes[name] = note
        typed_notes.add(name) if typed else typed_notes.discard(name)
        set_invalid(f"{label.text() if label is not None else name}: {text}")
        if focus:
            box = widgets[name][0]
            box.setFocus(QtCore.Qt.OtherFocusReason)
            if hasattr(box, 'selectAll'):
                box.selectAll()

    def changed_fields():
        return changed_against(fields, {f.name: _raw(f, widgets[f.name]) for f in fields}, initial, edited)

    def shown_fields():
        return {f.name for f in fields if widgets[f.name][0].isEnabled() and widgets[f.name][0].isVisibleTo(body)}

    def pending_value(any_setting=False):
        return has_pending_value(fields, changed_fields(), any_setting=any_setting,
                                 shown=shown_fields() if any_setting else None)

    def leave(reason):
        """PLAN-021 2B.2: the one step every way of leaving a pending value goes through.

        Returns the ``leave_action`` taken. ``enter``/``done`` commit as before; the implicit reasons
        commit only for an ``auto_apply`` tool; a Done-only tool keeps its value or says it was dropped.
        """
        if closed[0]:
            return "none"
        if still_lost() and reason in ("empty_click", "next_pick"):  # F-14-2: the next pick is the new target
            status.setText(lost_pick_text())
            return "keep"
        gate = lifecycle.commit_gate(preview_state[0], has_preview=preview is not None, invalid=invalid_flag[0],
                                     detail=preview_detail[0])
        bad_text = reason != "document_switch" and not flush_input()
        if bad_text:
            gate = (False, tr("The value in the box is not valid."))
        routed = reason in ("enter", "done") or implicit_commit_routed(operation)
        # BUG-3148: an empty click commits a form whose only edit is a name or a choice, when it can be applied
        pending = pending_value(any_setting=reason == "empty_click" and gate[0]) or bad_text
        pending = pending or (reason == "empty_click" and listed_picks(dock))  # BUG-3029: Fill, Boundary...
        pending = pending or (reason == "empty_click" and gate[0] and typed_value(fields, edited))  # BUG-3484
        action = leave_action(reason, auto_apply=auto, pending=pending,
                              in_flight=committing[0], gate=gate, routed=routed)
        if reason == "empty_click":  # W7-X18: what the click did, for the contract check
            trace_canvas("options: leave empty_click -> %s (pending %s, busy %s, gate %s)" % (
                action, bool(pending), committing[0], gate[0]))
        if action == "commit":
            after = None
            if reason == "tool_switch":
                after = "switch"
                switch_picks[0] = _pick_record()  # found again on the result for the next tool
            elif reason == "next_pick":
                after = _pick_record()  # the new pick, read before the commit renumbers it
                with lifecycle.selection_quiet():  # the commit acts on the captured target
                    FoamGui.Selection.clearSelection()
                    for document_name, object_name, subs in selection_stamp:
                        for sub in subs or ('',):
                            FoamGui.Selection.addSelection(document_name, object_name, sub)
                last_seen[0] = selection_stamp
            elif reason == "empty_click" and preview_state[0] != lifecycle.PREVIEW_NONE:
                after = "pointer"  # A1-06: the click fell on the preview; pick there once it is real
                pointer_at[0] = _pointer_point()
            apply_values(after)
            if keeps_commit_on_close(reason, committing[0]):
                detached[0] = True  # running in the background: the next tool, Esc or Cancel must not cancel it
        elif action == "refuse":
            text = gate[1] + (' ' + preview_detail[0] if preview_detail[0] else '')
            if preview_detail[0] and lifecycle.refusal_reason(preview_detail[0]) in gate[1]:
                text = gate[1]  # BUG-3375: the gate already leads with the refusal
            status.setText(text)
            show_target(tr('the value on screen was not applied: correct it, or press Esc to cancel it.'))
            refused_target[0] = True  # BUG-5135: the line goes with the next edit
        elif action == "keep" and auto and reason != "drag_release":  # not routed: applying could freeze
            status.setText(tr("Press Enter or Done to apply."))
        elif action == "notice":
            user_warning(tr("[FoamCAD] {title}: the pending value was not applied.\n").format(title=shown_title))
        elif action == "detach":
            detached[0] = True
        elif action == "busy":
            status.setText(tr("A commit is already running."))
        return action

    def escape():
        """D9 (BUG-2960/3020): one Esc closes the tool, 0 undo steps. A picking field, typed text in a field or
        the in-canvas box and a pending value are all dropped with it; nothing is applied. BUG-4419 (lead
        decision): an Esc during a handle drag only cancels the drag (the value goes back, the tool stays open);
        the next Esc closes the tool. Returns the layer that closed ("drag" or "tool")."""
        if closed[0]:
            return ""
        dragged = getattr(dock, '_foamcad_handle', None)
        if (getattr(dragged, 'moving', False) and not getattr(dragged, 'drag_cancelled', False)
                and _cancel_drag(dock)):
            return "drag"
        _cancel_drag(dock)
        restore_view()  # BUG-5152
        if picking[0] is not None:
            stop_picking()  # picking modes are part of the tool
        pill = getattr(handle[0], 'pill', None) if handle[0] is not None else None
        try:
            if pill is not None:
                pill.revert_pending()
        except RuntimeError:
            pass
        clear_preview()
        waiting = deferred_receipt[0]
        if escape_cancels_commit(waiting is not None and not waiting.done):
            detached[0] = False  # BUG-3769: Esc after Done stops the running commit; close_options cancels it
        closed_by_user()  # disarms an armed tool too
        lifecycle.disarm("Esc")
        return "tool"

    def rerun(changed, keep, committed=False, on_result=False, command="", same_target=False):
        """Re-run the opening command on the current selection, carrying ``changed`` values (ISSUE-26).
        ``on_result`` (BUG-4197): the new form opens on the result just committed, with nothing new to apply.
        ``command`` (BUG-4705): the command of a form that recorded none (``_foamcad_reread``).
        ``same_target`` (F-14-2): a typed value stays although its default follows the changed model."""
        _CARRY[0] = (opening or carry_key(tool_id), changed, keep, initial, committed, on_result)
        if same_target:
            _CARRY[0] = (*_CARRY[0][:3], None, committed, on_result)
        _REOPENING[0] = True
        try:
            _run_opening(opening or command)
        except Exception as exc:  # noqa: BLE001 - the open tool stays usable
            user_error(f"[FoamCAD] {shown_title}: {kernel_words(exc)}\n")
        finally:
            _CARRY[0] = None
            _REOPENING[0] = False
        fresh = _find()
        for name in lost_fields if fresh is not None and fresh is not dock else ():  # F-14-2
            fresh._foamcad_mark_field_error(name, lost_pick_text(), focus=False)

    loop = [loop_reset(fields, {})]  # filled with the opened values once they are read

    def loop_again():
        """A loop tool after a commit: the reset fields go back, the first reset pick field takes the next pick."""
        if closed[0]:
            return
        report = status.text()  # M7 D-B033-6: the commit's report stays above the next pick's prompt
        stop_picking(restore=False)
        for name, raw in loop[0].items():
            field = next(f for f in fields if f.name == name)
            _set_raw(field, widgets[name], raw)
        initial.update({field.name: _raw(field, widgets[field.name]) for field in fields})
        edited.clear()
        note_opened()
        after_commit[0] = commit_picks()  # BUG-4197
        first = next((f.name for f in pick_fields if f.name in loop[0]), "")
        if first:
            start_picking(first)
        status.setText(loop_status(report, status.text()))
        typed = next((f.name for f in fields if f.name in loop[0] and f.kind == "text"), "")
        if typed:
            widgets[typed][0].setFocus(QtCore.Qt.ShortcutFocusReason)

    def rearm(mode):
        """D14 (BUG-3934): "Keep tool open" with no target left. Draft, Shell... have no options schema, so arming
        alone showed no panel and the tool looked closed; they keep the targeting panel as the others do."""
        lifecycle.arm(mode)
        if _find() is None and lifecycle.armed() is not None:
            show_context_summary(mode.tool_id, toolmode_title(mode))

    def stay_on_result(result, after):
        """2B.4: after a commit the tool is open again on the result, not on the stale face numbers.

        The target (or, for ``after`` = a pick record, the new pick) is found again on the committed shapes
        and the opening command re-runs on it with the option choices kept and the value back at its default.
        A tool that cannot re-run keeps this form (pre-2B "Keep tool open"); a target that cannot be found
        returns an armed tool to targeting and closes any other.
        """
        committing[0] = False
        if closed[0]:
            return
        if after in (None, "pointer") and (not stays_on_result(tool_id) or rearms_after_commit(dock)):
            # BUG-3719: the next target is a new pick, never the result just made. BUG-4108: a tool opened on a
            # ready selection with no TOOL_MODES row (Thicken) arms its button's mode; None closed it outright.
            mode = lifecycle.armed() or lifecycle.mode_for_command(rerun_command)
            close_options()
            try:
                FoamGui.Selection.clearSelection()  # the consumed target must not fire the tool again
            except Exception:  # noqa: BLE001 - nothing to clear
                pass
            if mode is not None and _document_current(document):
                rearm(mode)
            return
        if not opening:
            initial.update({field.name: _raw(field, widgets[field.name]) for field in fields})
            edited.clear()
            note_opened()
            after_commit[0] = commit_picks()  # BUG-4197: Done with nothing edited since closes
            return
        picks = None
        if after == "pointer":
            picks = _pointer_pick(pointer_at[0])
        elif after is not None:
            picks = after
        # BUG-3325/3411: a tool opened on a ready selection has no armed mode; when its consumed target cannot be
        # found again it goes back to targeting (D9 C03/C14), as an armed one does.
        mode = lifecycle.armed() or lifecycle.mode_for_command(rerun_command)  # BUG-4108: Thicken has no TOOL_MODES row
        committing[0] = True  # BUG-2349: a re-find that scans the shape runs over later turns

        def found(resolved):
            committing[0] = False
            if closed[0]:
                return
            if not resolved:
                close_options()
                if mode is not None and _document_current(document):  # BUG-3193: not in the document moved to
                    rearm(mode)
                return
            reopen(mode, on_result=after is None)

        _reselect(document, picks if picks else (captured_picks[0] or ()), result, then=found)

    def rereads():
        """BUG-4705: the command that opens this form again on the model as it is now, or ""."""
        return opening or str(getattr(dock, '_foamcad_reread', "") or "")

    def own_target():
        """The form's fields name what it acts on (drawing panels set ``_foamcad_own_target``): Done applies
        there whatever the sheet has selected, never "Still targeting Drawing"."""
        return bool(getattr(dock, '_foamcad_own_target', False))

    def model_moved():
        """BUG-4705: the model changed under this form (an Undo with the panel open) and the form still holds its
        own target, so Done is not answered "Still targeting ..." but "The model changed"."""
        if closed[0] or FoamApp.ActiveDocument is not document or model_stamp(document) == baseline_stamp:
            return False
        current = _selection_stamp()
        return not (still_targeting(selection_stamp, current, follows_selection) and not own_target()
                    and not held_by_picks(current, held_objects()))

    def held_picks():
        """F-14-2: the picks of the target and of the pick lists, as `pick_follow` keys."""
        target = selection_stamp if not follows_selection else () if picking[0] is not None else _selection_stamp()
        return tuple((name, obj, sub) for name, obj, subs in target for sub in subs or ("",)), listed_keys()

    def listed_keys():
        model = (getattr(dock, "_foamcad_picks", None) or (None,))[0]
        return tuple(pick_follow.key_of(document, row[name]) for rows_ in (model.rows.values() if model else ())
                     for row in rows_ for name in pick_follow.refs_in(row))

    def field_refs(field):
        """The references of a pick field; those of a point or a direction only say where its numbers came from."""
        plain = field.kind == "pick" and not is_point_field(field)
        return tuple(_raw(field, widgets[field.name]) if plain else widgets[field.name][0]._foamcad_refs), plain

    def hold_picks(stamp):
        """F-14-2: called while nothing has changed since *stamp*: the shapes of new picks are kept with them."""
        if stamp == baseline_stamp:
            target, listed = held_picks()
            held.note(target + listed)
        if stamp == fields_stamp[0]:
            held_fields.note(tuple(pick_follow.key_of(document, ref) for field in pick_fields
                                   for ref in field_refs(field)[0]))

    def still_lost():
        """F-14-2: whether the tool waits for a new pick: until it opens on one, or its lists take one."""
        if lost[0] is not None and lost[0] != listed_keys():
            lost[0] = None
        return lost[0] is not None

    def follow_fields():
        """F-14-2: the pick fields take the present names of their references; one that lost a reference says so."""
        stamp = model_stamp(document)
        if stamp == fields_stamp[0]:
            return  # what they hold was picked on the model as it is
        for field in pick_fields:
            refs, plain = field_refs(field)
            now = [held_fields.now(pick_follow.key_of(document, ref)) for ref in refs]
            found = tuple(pick_follow.ref_of(key) for key in now if key is not None)
            if found == refs:
                continue
            if not plain:
                widgets[field.name][0]._foamcad_refs = found
                continue
            set_pick_box(field, widgets[field.name][0], found, document)
            if None in now:
                edited.add(field.name)
                lost_fields.add(field.name)
                mark_field_error(field.name, lost_pick_text(), focus=False)
        fields_stamp[0] = stamp
        held_fields.clear()
        hold_picks(stamp)

    def follow_lists():
        """F-14-2: a pick-list tool (Fill, Boundary, Loft...) keeps its form: its lists take the present names."""
        nonlocal baseline_stamp
        model, complete = dock._foamcad_picks[0], True
        for slot in model.slots:
            kept = []
            for row in model.rows[slot.key]:
                new = dict(row)
                for name in pick_follow.refs_in(row):
                    key = held.now(pick_follow.key_of(document, row[name]))
                    complete = complete and key is not None
                    new[name] = pick_follow.ref_of(key) if key is not None else dict(slot.attrs).get(name)
                if new["ref"] is not None:
                    kept.append(new)
            model.rows[slot.key][:] = kept
        follow_fields()
        baseline_stamp = model_stamp(document)
        held.clear()
        hold_picks(baseline_stamp)
        lost[0] = None if complete else listed_keys()
        dock._foamcad_picks_followed("" if complete else lost_pick_text())

    def ask_again(found):
        """F-14-2: a target that is not on the changed model, or not with certainty: the tool keeps its values and
        waits for a new pick. The view shows the picks that were found; the handle stood at the old place."""
        nonlocal selection_stamp
        lost[0] = listed_keys()
        selection_stamp = found
        restore_selection(found)
        last_seen[0] = _selection_stamp()
        clear_preview()
        if handle[0] is not None:
            handle[0].close()
            handle[0] = dock._foamcad_handle = None
        set_state(lifecycle.PREVIEW_STALE)
        show_target(follow=target_text())
        status.setText(lost_pick_text())
        user_warning(f"[FoamCAD] {shown_title}: {lost_pick_text()}\n")

    def follow_model(done=False):
        """F-14-2: the model changed under the tool, and a face or edge number may be another one's now. The picks are
        found again on the present shapes and the tool opens again on them with its values, so the highlight, the
        handle and the preview show what Done will change. ``done``: Done or Enter asked for it. Returns whether the
        tool may go on."""
        committing[0] = False
        if closed[0] or _find() is not dock:
            return False
        now = [] if own_target() else [held.now(key) for key in held.keys]
        found = pick_follow.as_stamp(key for key in now if key is not None)
        if opening and not changed_fields() and not done:
            # BUG-3237: a form holding no edit opens again as after its own commit (2B.4), or waits for a pick
            captured_picks[0] = _pick_record(found) if None not in now else ()
            if None in now:
                user_warning(f"[FoamCAD] {shown_title}: {lost_pick_text()}\n")
            committing[0] = True
            stay_on_result(None, None)
            return False
        follow_fields()
        if None in now:
            ask_again(found)
            return False
        if now and found != _selection_stamp():
            restore_selection(found)
        elif not now and not done:
            return True  # no target in the view: Done reads the model again
        changed = {field.name: (field.kind, _raw(field, widgets[field.name])) for field in fields
                   if (field.name in edited or not takes_picks(field))
                   and _raw(field, widgets[field.name]) != initial[field.name]}
        _COMMIT_CARRY[0] = None
        rerun(changed, repeat.isChecked(), command=rereads(), same_target=True)
        fresh = _find()
        if fresh is not None and fresh is not dock:
            fresh._foamcad_status.setText(lost_pick_text() if getattr(fresh, '_foamcad_context_summary', False)
                                          else stale_text(True))
        return True

    def apply_on_current_model():
        """BUG-4705 (uniform response): Done or Enter after the model changed under the form. Its command runs
        again on the model as it is now, with the values typed here, and that form applies them; a tool that
        cannot open again closes and says so. A Done that does nothing is never the answer."""
        committing[0] = False
        if closed[0]:
            return
        if _find() is not dock:  # BUG-4942: another form took over in the meantime
            user_warning(tr("[FoamCAD] {title}: the pending value was not applied.\n").format(title=shown_title))
            return
        command = rereads()
        if listed_picks(dock):
            follow_lists()
            apply_values()
            return
        # the values on screen go with it, those a control of the tool wrote too (BUG-4942: a Thicken preset fills the
        # offsets), and the picks by their present names (F-14-2)
        if command and not follow_model(done=True):
            return
        fresh = _find() if command else None
        if fresh is None or fresh is dock:
            text = stale_closed_text(shown_title)
            if not closed[0] and _find() is dock:
                status.setText(text)
                close_options()
            user_warning("[FoamCAD] %s\n" % text)  # BUG-4942: in the Report view too, as every refused Done
            return
        if getattr(fresh, '_foamcad_context_summary', False):  # the target is gone: the tool waits for a pick
            text = lost_pick_text()
            fresh._foamcad_status.setText(text)
            user_warning(f"[FoamCAD] {shown_title}: {text}\n")
            return
        fresh._foamcad_apply()

    def reopen(mode, on_result=False):
        keep = {field.name: (field.kind, _raw(field, widgets[field.name])) for field in fields
                if field.name in edited - per_run_fields(tool_id, dock) and field.kind in ("choice", "bool", "text")
                and _raw(field, widgets[field.name]) != initial[field.name]}
        rerun(keep, repeat.isChecked(), committed=True, on_result=on_result)
        if not closed[0] and _find() is dock:  # the command refused the result: no stale target stays open
            close_options()
            if mode is not None:
                rearm(mode)

    handled = []  # BUG-5167: the fields the user has typed in, clicked or tabbed to
    half_typed = {}  # BUG-5233: field -> (text, caret, value) of a number being typed when another window came in front

    def keep_half_typed(watched, kind, event):
        """BUG-5233: Qt rewrites a half-typed "1" as 1.000000 when another window comes in front, and it no longer
        counted as typed: the next digits replaced it or were refused. The text and caret are back with the keyboard."""
        if not isinstance(watched, QtWidgets.QAbstractSpinBox) or not hasattr(watched, "value"):
            return
        line = watched.lineEdit()
        if kind == QtCore.QEvent.FocusOut:
            if event.reason() == QtCore.Qt.ActiveWindowFocusReason and line.isModified():
                half_typed[watched] = line.text(), line.cursorPosition(), watched.value()
            return
        if watched not in half_typed or kind == QtCore.QEvent.Wheel:
            return
        text, caret, value = half_typed.pop(watched)
        if line.isModified() or abs(watched.value() - value) > 1e-9:
            return  # typed on or set meanwhile
        if kind == QtCore.QEvent.FocusIn and focus_selects_all(event.reason(), QtCore.Qt):
            return  # clicked or tabbed to: typing replaces the value
        line.setText(text)
        line.setModified(True)
        line.setCursorPosition(caret)

    def field_interaction(watched, event):
        kind = event.type()  # BUG-2566: read once; every event of every field passes here
        if kind not in interaction_kinds:
            return False
        keep_half_typed(watched, kind, event)
        if watched not in handled and (kind == QtCore.QEvent.KeyPress or kind == QtCore.QEvent.FocusIn
                                       and focus_selects_all(event.reason(), QtCore.Qt)):
            handled.append(watched)
            if kind == QtCore.QEvent.KeyPress and event.text() and event.text() in _VALUE_START_KEYS:
                # BUG-5167: a value set while the form was opening took the selection away, so the first digit
                # landed in front of the old value (12 before 5 gave 125). The first key replaces the shown value.
                line = watched.lineEdit() if hasattr(watched, "lineEdit") else None
                if line is not None and not line.hasSelectedText() and line.cursorPosition() == 0:
                    _select_all(watched)
        if (kind == QtCore.QEvent.FocusIn
                and event.reason() != QtCore.Qt.PopupFocusReason):
            pending.begin(watched)
        if kind == QtCore.QEvent.FocusIn and focus_selects_all(event.reason(), QtCore.Qt):
            # Typing replaces the value. Deferred past the click's own press, which would place the caret; a
            # second click on a focused field has no FocusIn and places the caret as usual.
            select = getattr(watched, "selectAll", None)
            if callable(select):
                QtCore.QTimer.singleShot(0, lambda w=watched: _select_all(w))
        if kind == QtCore.QEvent.Wheel and not watched.hasFocus():
            # The field keeps its value; BUG-2997: the wheel scrolls the panel instead (a clipped panel at
            # 1280x720 left its lower fields unreachable while every field swallowed the wheel).
            QtWidgets.QApplication.sendEvent(scroll.verticalScrollBar(), event)
            return True
        if kind == QtCore.QEvent.FocusOut:
            # D9 C11 (BUG-3089): text that is not a value is refused beside its field when focus leaves it;
            # the spin box reverts its text after this, and Done would have applied the old number.
            # BUG-3263: it reverts on every focus-out, the window losing activation or a popup opening too,
            # so the refusal is said whatever took the focus (a skipped reason lost it in silence).
            if closed[0]:
                return False
            name, reason = enter_problem(watched, widgets)
            if reason:
                mark_field_error(name, reason, focus=False)
                reverted_notes.add(name)
            return False
        if kind == QtCore.QEvent.KeyPress:
            key = event.key()
            text = event.text()
            if (text and text.isprintable() and not text.isspace() and isinstance(watched, QtWidgets.QAbstractSpinBox)
                    and not event.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier)):
                # D9 C11 (BUG-3019): a key the spin box drops, or text that is not a value, says why beside the
                # field instead of vanishing silently.
                QtCore.QTimer.singleShot(0, lambda w=watched, before=watched.text(), t=text:
                                         check_typed(w, before, t))
            if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                # Enter commits, as in SpaceClaim and SolidWorks (TI-F-007).
                # Take the typed text first: a spin box only interprets it
                # on its own Enter, which this filter consumes.
                # A1-09 (round B): an entry that is not a value is refused on its field now, before
                # interpretText reverts the text to the last good number and the commit applies that.
                name, reason = enter_problem(watched, widgets)
                if reason:
                    mark_field_error(name, reason)
                    return True
                interpret = getattr(watched, "interpretText", None)
                if interpret is not None:
                    interpret()
                QtCore.QTimer.singleShot(0, enter_values)
                return True
            elif key in (QtCore.Qt.Key_Tab, QtCore.Qt.Key_Backtab):
                # P24-W1A2 (BUG-3104): Tab out of text that is not a value used to revert it silently to the
                # last good number (a Sized Rectangle width of 'abc' made a 20 mm rectangle). Refuse it on
                # its field as Enter does; the focus stays in the field.
                name, reason = enter_problem(watched, widgets)
                if reason:
                    mark_field_error(name, reason)
                    return True
            elif key == QtCore.Qt.Key_Escape:
                # D9: one Esc closes the tool; the typed edit goes with it. Nothing was committed: no undo step.
                escape()
                return True
        return False

    typed_check = QtCore.QTimer(dock)
    typed_check.setSingleShot(True)
    typed_check.setInterval(350)  # an expression is checked once typing pauses, not at every key
    typed_last = [None]

    def check_typed(widget, before, key_text):
        """D9 C11: why the key just typed into *widget* gave no value, beside its field."""
        try:
            name = next((key for key, (box, _) in widgets.items() if box is widget), None)
            if name is None or closed[0]:
                return
            if widget.text() == before:  # the spin box refused the key outright
                reason = typed_problem(key_text, field_kinds.get(name, ""))
                if reason:
                    mark_field_error(name, reason, focus=False, typed=True)
                return
        except RuntimeError:  # the form closed under the key
            return
        typed_last[0] = (widget, name)
        typed_check.start()

    def check_expression():
        widget, name = typed_last[0] or (None, None)
        if widget is None or closed[0]:
            return
        try:
            problem = getattr(widget, '_foamcad_problem', None)
            put_away = name in rows and rows[name][1].isHidden()  # BUG-3598
            reason = problem() if problem is not None and not put_away else ""
        except RuntimeError:
            return
        if reason:
            mark_field_error(name, reason, focus=False, typed=True)
        elif name in typed_notes:  # BUG-3149: a note set at apply or preview time stays until the next edit
            clear_field_error(name)

    typed_check.timeout.connect(check_expression)
    field_kinds = {field.name: field.kind for field in fields}

    interaction_kinds = (QtCore.QEvent.FocusIn, QtCore.QEvent.FocusOut, QtCore.QEvent.Wheel,
                         QtCore.QEvent.KeyPress)
    interaction_filter = _event_filter(field_interaction, dock)
    dock._foamcad_wheel_guard = interaction_filter

    for field in fields:
        target_form = form
        if field.group:
            if field.group not in groups:
                content = QtWidgets.QWidget(body)
                group_form = QtWidgets.QFormLayout(content)
                group_form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapAllRows)
                group_form.setContentsMargins(_OPTIONS_MARGIN, 0, 0, 0)
                group_form.setVerticalSpacing(_OPTIONS_SPACING)
                group_form.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)
                content.setVisible(False)
                toggle = QtWidgets.QToolButton(body)
                toggle.setText(tr(field.group))
                toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
                toggle.setArrowType(QtCore.Qt.RightArrow)
                toggle.setCheckable(True)
                toggle.setAutoRaise(True)
                toggle.setAccessibleName(tr("{group} options").format(group=tr(field.group)))

                def reveal(checked, panel=content, button=toggle):
                    panel.setVisible(checked)
                    button.setArrowType(QtCore.Qt.DownArrow if checked else QtCore.Qt.RightArrow)
                    refresh = getattr(getattr(dock, '_foamcad_handle', None), 'refresh_available', None)
                    if refresh is not None:
                        refresh()  # BUG-4327: the handle drags only a dimension the form shows

                toggle.toggled.connect(reveal)
                groups[field.group] = (toggle, content, group_form)
            target_form = groups[field.group][2]

        # BUG-2566: made in the widget its row lives in; a widget moved after sizeHint() polished it is
        # polished again against the window's style sheet, with every child (the 450 ms Move Face panel)
        # BUG-2645: a field with a second widget (unit box, Pick/Clear, Browse) is made in its row. Made in the form
        # and moved into the row, each unit combo's already-polished popup list was polished again (12 per card).
        holder = target_form.parentWidget() or body
        row = QtWidgets.QWidget(holder) if has_side_widget(field) else None
        pair = _widget_for(field, holder if row is None else row)
        widgets[field.name] = pair
        widget, units = pair

        label = tr(field.label)
        widget.setEnabled(field.enabled)
        # A field in a value+unit row has no buddy label; name it for screen readers (Q22 / UX-10).
        widget.setAccessibleName(label)
        if units is not None:
            units.setEnabled(field.enabled)
            # The unit box has no buddy label of its own; name it for screen readers (Q22 / UX-10).
            units.setAccessibleName(f"{label} unit")
        if field.help:
            helptext = tr(field.help)
            widget.setToolTip(helptext)
            if units is not None:
                units.setToolTip(helptext)
        if row is None and field.kind == "bool":
            # BUG-4639: the check box carries its label on its own line; a label line over a bare box doubled
            # the panel's height. The box is its own label (text(), setText() and visibility as a label's).
            widget.setText(label)
            target_form.addRow(widget)
            rows[field.name] = (widget, widget)
            row_forms[field.name] = target_form
        elif row is None:
            target_form.addRow(label, widget)
            rows[field.name] = (target_form.labelForField(widget), widget)
            row_forms[field.name] = target_form
        else:
            row_layout = QtWidgets.QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addWidget(widget)
            if units is not None:
                row_layout.addWidget(units)
            if field.kind in ("length", "angle") and isinstance(units, QtWidgets.QComboBox):
                # BUG-4639: a value and its unit read as one short entry, not two boxes across the whole panel
                widget.setMaximumWidth(_VALUE_WIDTH)
                units.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
                units.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
                row_layout.addStretch(1)
            row.setMinimumHeight(max(widget.sizeHint().height(),
                                     units.sizeHint().height() if units is not None else 0))
            target_form.addRow(label, row)
            rows[field.name] = (target_form.labelForField(row), row)
            row_forms[field.name] = target_form
        for control in (widget, units) + tuple(getattr(widget, '_foamcad_parts', ())):  # A4-08/09 parts
            if control is not None:  # BUG-2566: sized (and so polished) once it is in its row
                control.setMinimumHeight(control.sizeHint().height())
                # D-B086-8: Tab goes from value to value; a unit list is chosen with the mouse (typed digits in it
                # reached the handle's value box)
                control.setFocusPolicy(QtCore.Qt.ClickFocus if control is units else QtCore.Qt.StrongFocus)
                control.installEventFilter(interaction_filter)
                _track_user_edits(control, field.name, edited,
                                  lambda: _handle_is_driving(dock))

    layout.addLayout(form)
    for toggle, content, _ in groups.values():
        layout.addWidget(toggle)
        layout.addWidget(content)

    status = _wrapped_label(body)
    status.setObjectName("FoamCADOptionsStatus")
    status_icon = QtWidgets.QLabel(body)  # the preview state as a stock icon, never colour alone (N9-11a)
    status_icon.setObjectName("FoamCADOptionsStatusIcon")
    status_icon.setFixedSize(16, 16)
    status_icon.setVisible(False)
    status_row = QtWidgets.QHBoxLayout()
    status_row.setContentsMargins(0, 0, 0, 0)
    status_row.addWidget(status_icon, 0, QtCore.Qt.AlignTop)
    status_row.addWidget(status, 1)
    layout.addLayout(status_row)

    buttons = QtWidgets.QHBoxLayout()
    if preview is not None:
        preview_button = QtWidgets.QPushButton(tr("Preview"), container)
        preview_button.setVisible(False)  # Automatic preview is the normal flow.
        buttons.addWidget(preview_button)
    else:
        preview_button = None
    repeat = QtWidgets.QCheckBox(tr("Keep tool open"), container)
    repeat.setToolTip(tr("Apply this operation and keep its settings for another operation"))
    repeat.setChecked(keep_open_default(tool_id, auto))  # OD-1: a double-clicked tool starts ticked
    repeat.clicked.connect(remember_keep_open)

    def repeat_enter(_watched, event):
        # P24-W4CELLS-002 (D9): Tab out of the last field lands here; Enter commits the form as in a field
        if (event.type() == QtCore.QEvent.KeyPress and event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter)
                and not event.modifiers() & (QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier)):
            QtCore.QTimer.singleShot(0, enter_values)
            return True
        return False
    repeat.installEventFilter(_event_filter(repeat_enter, dock))
    apply_button = QtWidgets.QPushButton(tr("Done"), container)
    close_button = QtWidgets.QPushButton(tr("Cancel"), container)
    # BUG-2739 (D5): forget this tool's remembered options and show its defaults again
    reset_button = QtWidgets.QPushButton(tr("Reset"), container)
    reset_button.setToolTip(tr("Forget the options this tool remembers and restore its defaults"))
    reset_button.setVisible(any(f.kind in _REMEMBERED_KINDS for f in fields))
    buttons.addWidget(reset_button)
    buttons.addWidget(apply_button)
    buttons.addWidget(close_button)

    def values():
        return {field.name: _value(field, widgets[field.name]) for field in fields}

    pick_fields = [field for field in fields if takes_picks(field)]

    def held_objects():
        """BUG-3573: the objects the form's reference pick boxes hold (Combine's Base body and Tool body)."""
        return {str(ref).partition(".")[0] for field in pick_fields
                if field.kind == "pick" and not is_point_field(field) for ref in _raw(field, widgets[field.name])}

    def pick_changed(name):
        edited.add(name)
        lost_fields.discard(name)
        clear_field_error(name)  # BUG-3772: a pick is the field's edit (setText sends no textEdited)
        if preview is not None:
            request_preview()
        else:
            clear_invalid()

    def show_picks(model):
        for field in pick_fields:
            if field.name not in model.rows:  # put away when the pick began
                continue
            box = widgets[field.name][0]
            if field.kind == "pick" and not is_point_field(field):
                refs = tuple(model.refs(field.name))
                if pick_box_refs(field, box) != refs:
                    typed_dirty.discard(field.name)
                    set_pick_box(field, box, refs, document)
                    pick_changed(field.name)
            else:  # A4-08/09: the pick becomes a point or a direction
                refs = tuple(model.refs(field.name))
                if refs and refs != tuple(box._foamcad_refs):
                    session = picking[0][1] if picking[0] is not None else None
                    point = picked_point(session.points.get(refs[0])) if session is not None else None
                    problem = _fill_from_pick(field, box, refs[0], point, values())
                    if problem:
                        status.setText(problem + ".")
                    else:
                        pick_changed(field.name)
            widgets[field.name][1]._foamcad_pick.setChecked(
                picking[0] is not None and model.active == field.name)

    def start_picking(name):
        """2C.1: the view's picks go to field *name* until Esc, Pick again, Done, or the field fills."""
        if closed[0]:
            return
        restore = picking[0][2] if picking[0] is not None else _selection_stamp()
        stop_picking(restore=False)
        # BUG-3880, BUG-3803: a box the form has put away takes no pick (Up to handed on to a hidden Direction reference)
        shown_fields = [f for f in fields if f.name == name or f.name not in rows or not rows[f.name][1].isHidden()]
        model = pick_model(shown_fields, {f.name: _raw(f, widgets[f.name]) for f in pick_fields})
        model.active = name

        def picked(ref, key):
            if picking[0] is None or closed[0]:
                return
            if key is None:
                status.setText(model.rejected(ref) + ".")
            elif key is not False and model.full(key) and model.active == key:
                show_picks(model)
                stop_picking()  # the field is full and no other field has room
                return
            show_picks(model)
            if picking[0] is not None and key is not None:
                status.setText(" ".join(filter(None, (pick_prompt(model), getattr(session, "filter_note", "")))))  # BUG-4322
            with lifecycle.selection_quiet():
                session.sync()  # the view highlights exactly what the fields hold

        from .pick_list import PickSession
        translate = None
        if any(is_dimension_field(f) for f in pick_fields):
            def translate(ref):  # A6-11: a feature picked whole names its dimension
                obj = document.getObject(ref) if document is not None and "." not in ref else None
                return dimension_ref(ref, getattr(obj, "PropertiesList", ())) if obj is not None else ref
        session = PickSession(model, picked, lambda: enter_values(), translate,
                              notice=lambda text: status.setText(text) if not closed[0] else None)
        picking[0] = (name, session, restore)
        with lifecycle.selection_quiet():
            session.sync()
        show_picks(model)
        status.setText(" ".join(filter(None, (pick_prompt(model), getattr(session, "filter_note", "")))))  # BUG-4322

    def noted(text):
        """BUG-4322 (R13-C2): a preview refusal keeps the selection-filter note after it (pick_list)."""
        if not pick_fields:
            return text
        try:
            from .pick_list import form_filter_note, with_filter_note  # noqa: PLC0415
            from .statusbar import selection_filter  # noqa: PLC0415
            session = picking[0][1] if picking[0] is not None else None
            empty = pick_model([f for f in pick_fields if f.kind == "pick" and not is_point_field(f)
                                and not _raw(f, widgets[f.name])
                                and not (f.name in rows and rows[f.name][1].isHidden())])
            return with_filter_note(text, form_filter_note(session, selection_filter(),
                                                           empty.slots if empty is not None else ()))
        except Exception:  # noqa: BLE001 - the note is a hint; the status text stands without it
            return text

    def stop_picking(restore=True):
        if picking[0] is None:
            return
        _name, session, stamp = picking[0]
        picking[0] = None
        session.close()
        for field in pick_fields:
            try:
                widgets[field.name][1]._foamcad_pick.setChecked(False)
            except RuntimeError:  # the form is being deleted
                pass
        if restore:
            with lifecycle.selection_quiet():
                FoamGui.Selection.clearSelection()
                for document_name, object_name, subs in stamp:
                    for sub in subs or ('',):
                        FoamGui.Selection.addSelection(document_name, object_name, sub)
            last_seen[0] = _selection_stamp()
            status.setText("")

    def clear_pick(name):
        box = widgets[name][0]
        field = next(f for f in pick_fields if f.name == name)
        if field.kind == "direction":
            if box._foamcad_refs or box._foamcad_vector is not None:
                _clear_direction_pick(box, field)
                pick_changed(name)
        elif is_point_field(field):
            box._foamcad_refs = ()  # the numbers stay: they are the value
            box.setToolTip("")
        elif box.text():
            box.setText("")
            typed_dirty.discard(name)
            pick_changed(name)
        if picking[0] is not None:
            start_picking(picking[0][0])  # the session's lists follow the cleared field

    def typed_pick(name):
        """BUG-2763: Enter in, or leaving, a pick box takes the typed references (shown as a pick lists them), or
        marks the box with why not."""
        if closed[0] or name not in typed_dirty:
            return  # only typed text is checked: a pick or a default is the list's own
        field = next(f for f in pick_fields if f.name == name)
        box = widgets[name][0]
        refs, problem = typed_picks(field, box.text(), ref_problem)
        if problem:
            mark_field_error(name, problem, focus=False, typed=True)
            return
        typed_dirty.discard(name)
        if field.show_labels:  # D-B087-4: typed labels are held as the names they stand for
            refs = tuple(pick_named(ref, document) for ref in refs)
            if pick_box_refs(field, box) != refs or box.text() != pick_shown(refs, document):
                set_pick_box(field, box, refs, document)
                pick_changed(name)
        elif box.text() != pick_text(refs):
            box.setText(pick_text(refs))
            pick_changed(name)
        if picking[0] is not None and picking[0][0] == name:
            start_picking(name)  # the armed list follows the typed refs

    for field in pick_fields:
        tools = widgets[field.name][1]
        if field.kind == "pick" and not is_point_field(field):
            widgets[field.name][0].textEdited.connect(lambda _text, name=field.name: typed_dirty.add(name))
            widgets[field.name][0].editingFinished.connect(lambda name=field.name: typed_pick(name))
        tools._foamcad_pick.clicked.connect(
            lambda checked, name=field.name: start_picking(name) if checked else stop_picking())
        tools._foamcad_clear.clicked.connect(lambda _checked=False, name=field.name: clear_pick(name))

    document = FoamApp.ActiveDocument
    selection_stamp = _selection_stamp()
    captured_picks = [None]  # 2B.4: the target as geometry, read at the first commit from selection_stamp
    last_seen = [selection_stamp]
    opening = _OPENING[0]
    # BUG-4108: a form-only command outside RETARGET_COMMANDS (Thicken) opens with no recorded command; its
    # command is FoamCAD_<tool id>, as every _SurfaceTool's form is named after its class
    rerun_command = opening or "FoamCAD_" + str(tool_id or "")
    initial = {field.name: _raw(field, widgets[field.name]) for field in fields}
    carry = _CARRY[0]
    if carry is not None and carry[0] == (opening or carry_key(tool_id)):
        # A re-target keeps what the user typed on the outgoing form; the
        # defaults the command computed for the new pick stay otherwise.
        by_name = {field.name: field for field in fields}
        recalled = carried_values(carry[1], fields, carry[3], initial)
        for name, raw in recalled.items():
            _set_raw(by_name[name], widgets[name], raw)
            edited.add(name)
            if carry[4]:
                kept_after_commit.add(name)
        repeat.setChecked(carry[2])
        if carry[5]:
            after_commit[0] = commit_picks()  # BUG-4197: opened on the result just committed
    else:
        # 2C.5: a tool opens with the options it was last applied with, except where its default follows
        # the target. BUG-2416 (lead decision): a recalled value is not applied to the model yet, so it is a
        # pending value: Enter, OK and click-away commit it (one undo step).
        by_name = {field.name: field for field in fields}
        recalled = opening_recall(tool_id, fields, initial)
        for name, raw in recalled.items():
            _set_raw(by_name[name], widgets[name], raw)
            edited.add(name)
    for group in groups_to_reveal(fields, recalled, initial):  # BUG-2739 (D5): never applied hidden
        if group in groups:
            toggle = groups[group][0]
            toggle.setChecked(True)
            toggle.setText(tr("{group} (remembered)").format(group=tr(group)))
            toggle.setToolTip(tr("Holds options remembered from the last use; Reset restores the defaults"))
            marked_groups.add(group)
    opened_defaults = dict(initial)  # what the command computed for this target, for `options_memory`

    def reset_options():
        """BUG-2739 (D5): Reset forgets the tool's memory and puts its remembered kinds back to the defaults."""
        save_options(tool_id, {})
        for field in fields:
            if field.kind in _REMEMBERED_KINDS and _raw(field, widgets[field.name]) != opened_defaults.get(field.name):
                _set_raw(field, widgets[field.name], opened_defaults[field.name])
                edited.discard(field.name)
        for group in list(marked_groups):
            groups[group][0].setText(tr(group))
            groups[group][0].setToolTip("")
            marked_groups.discard(group)
        after = getattr(dock, '_foamcad_after_reset', None)
        if after is not None:  # BUG-4210: a command's derived fields (Move Body's pivot Position) follow the reset
            after()
        if preview is not None:
            request_preview()

    reset_button.clicked.connect(reset_options)
    dock._foamcad_reset = reset_options
    loop[0] = loop_reset(fields, opened_defaults)
    for widget, _ in widgets.values():
        pending.begin(widget)  # refreshed each time a field takes focus
    first_pick = first_pick_field(fields, {f.name: _raw(f, widgets[f.name]) for f in pick_fields},
                                  empty_selection=not selection_stamp)
    if first_pick:  # 2C.1: arm-then-pick inside the form; the first empty pick field takes the view
        QtCore.QTimer.singleShot(0, lambda: start_picking(first_pick))
    running = [False]  # "preview" or "apply" while `run` is inside that callback
    done_waits = [False]  # BUG-4942: a Done waits for the running preview
    refused_notice = [None]  # M7 D-B038-3: the status bar refusal a preview raised; a working preview withdraws it
    handle = [None]
    closed = [False]
    dirty = [False]
    #: BUG-3176: the number of the latest preview started; a background result of an earlier one is not shown.
    generation = [0]
    preview_timer = QtCore.QTimer(dock)
    preview_timer.setSingleShot(True)
    preview_timer.setInterval(450)
    last_request = [0.0]
    baseline_stamp = model_stamp(document)
    # F-14-2: the shapes the picks were made on, those of the target and the lists and those of the pick fields
    held, held_fields = pick_follow.Held(), pick_follow.Held()
    fields_stamp = [baseline_stamp]  # the model the names in the pick fields are of
    lost_fields = set()  # the pick fields that lost a reference
    lost = [None]  # what the lists held when a pick was lost; not None: the tool waits for a new pick
    hold_picks(baseline_stamp)
    if preview is not None:
        from .preview_jobs import prime
        prime(document, tool=True)  # D-02: a preview child starts while the user enters values

    dragged = [False]
    preview_cost = [0.0]  # GUI-thread seconds of the last preview run

    def dragging():
        return handle[0] is not None and getattr(handle[0], 'moving', False)

    def set_state(state, detail=""):
        preview_state[0] = state
        preview_detail[0] = detail
        show_state_icon(state)
        if state == lifecycle.PREVIEW_ERROR:
            restore_view()  # BUG-5152: a refused size does not leave the view moved

    def restore_view():
        put_back = getattr(handle[0], 'restore_view', None) if handle[0] is not None else None
        if put_back is not None and not getattr(handle[0], 'moving', False):
            put_back()

    def show_state_icon(state):
        key = {lifecycle.PREVIEW_PENDING: 'pending', lifecycle.PREVIEW_READY: 'ready',
               lifecycle.PREVIEW_ERROR: 'invalid', lifecycle.PREVIEW_STALE: 'stale'}.get(state)
        try:
            from . import panel, panel_contract
            if key is None:
                status_icon.setVisible(False)
                return
            status_icon.setPixmap(panel.state_pixmap(key, 16))  # BUG-2645: made once per (style, state)
            info = panel_contract.PREVIEW_STATES[key]
            status_icon.setToolTip(tr(info.word) + ': ' + tr(info.tip))
            status_icon.setVisible(True)
        except Exception:  # noqa: BLE001 - the icon is a redundant cue; the status words still carry the state
            status_icon.setVisible(False)

    def carried(text, refused, keep=False, stamp=None):
        """`_carried` for this form; a commit report it shows is scrolled into view (M7 D-B038-4: a tall form kept
        it under Keep tool open, below the fold)."""
        shown = _carried(tool_id, text, refused, keep=keep, stamp=stamp)
        if shown and shown != text:
            QtCore.QTimer.singleShot(0, show_status)
            show_applied_icon()
        return shown

    def show_applied_icon():
        """M7 D-R05-2: the commit's report stands in for the reopened tool's first preview; the icon beside it is
        the tick of a finished edit, not the warning of that preview (Split Body, Split Face, Pad...)."""
        try:
            from . import panel  # noqa: PLC0415
            status_icon.setPixmap(panel.state_pixmap('ready', 16))
            status_icon.setToolTip(tr("Applied"))
            status_icon.setVisible(True)
        except Exception:  # noqa: BLE001 - the icon is a redundant cue; the report's words carry it
            status_icon.setVisible(False)

    def show_status():
        if closed[0]:
            return
        status.parentWidget().layout().activate()  # the new text's height first, then the scroll
        scroll.ensureWidgetVisible(status)

    def withdraw_refusal():
        if refused_notice[0] is not None:
            from .statusbar import withdraw_notice  # noqa: PLC0415 - lazy, like the other bar calls here
            withdraw_notice(refused_notice[0])
            refused_notice[0] = None

    def request_preview():
        if closed[0] or preview is None:
            return
        if refused_target[0]:
            refused_target[0] = False
            show_target()
        if refuse_floor():
            return
        set_state(lifecycle.PREVIEW_PENDING)  # the values on screen have no preview yet
        from .preview_jobs import busy, cancel as cancel_background_preview, likely_heavy, PENDING_TEXT
        if likely_heavy(document):
            status.setText(PENDING_TEXT)  # BUG-1660: on the keystroke, painted by the event loop that follows
        if dragging():
            # ISSUE-25: preview while a handle is dragged, coalesced to the
            # latest value. A preview in flight is kept, not restarted; when
            # it lands the newest value previews. Between GUI-thread previews
            # the thread stays free at least as long as the last one took,
            # so the drag and picking keep up.
            dragged[0] = True
            if running[0] or busy():
                dirty[0] = True
            elif not preview_timer.isActive():
                # PLAN-019 P5: with the preview lane a request costs the GUI thread a note of the value (the lane
                # coalesces to one in flight, newest wins), so the 60 ms floor that protected a GUI-thread preview
                # only slows the preview down; keep one request per frame instead.
                from .preview import backend_for
                floor = 0.016 if backend_for(document, None) is not None else 0.06
                preview_timer.start(int(max(floor, preview_cost[0]) * 1000))
            return
        cancel_background_preview()
        if running[0]:
            dirty[0] = True
        elif dragged[0] or not preview_timer.isActive():
            # D-02: the first edit after a pause, or a released drag,
            # previews at once; a burst (typing, spin repeat) still waits 150 ms.
            quiet = dragged[0] or time.monotonic() - last_request[0] > 0.45
            # M4P-A: the 150 ms coalescing window sat on top of every light preview (p95 225 ms against the
            # 150 ms budget). A preview that cost the GUI thread under 250 ms is cheap enough to follow each
            # keystroke after a short window; a costly one keeps the long one.
            burst = 150 if preview_cost[0] >= _CHEAP_PREVIEW_S else _CHEAP_BURST_MS
            preview_timer.start(0 if quiet else burst)
            dragged[0] = False
        last_request[0] = time.monotonic()

    if preview is not None:
        from .preview import set_restore
        set_restore(request_preview)  # BUG-332: a save hides the preview; this brings it back

    def clear_preview():
        from .preview import clear
        preview_timer.stop()
        clear()

    floor_notes = set()

    def refuse_floor():
        """BUG-5153: a size dragged back past zero stops at its floor (0.0001 mm) and built a wall or a feature of
        that size; say so instead, with no preview and nothing for Done to apply."""
        from .manipulator import SCALES, at_floor, dimensions

        for field in dimensions(fields):
            widget, units = widgets[field.name]
            row = rows.get(field.name)
            if row is None or row[1].isHidden() or not at_floor(
                    field, widget.value() * (SCALES[units.currentText()] if units else 1.0)):
                if field.name in floor_notes:
                    floor_notes.discard(field.name)
                    clear_field_error(field.name)
                continue
            clear_preview()
            floor_notes.add(field.name)
            if field.name not in field_notes:
                mark_field_error(field.name, tr("Too small to make anything: drag or type a size above %g.")
                                 % field.minimum, focus=False)
            return True
        return False

    def end_interaction():
        if closed[0]:
            return
        closed[0] = True
        context_timer.stop()
        stop_picking(restore=False)
        clear_preview()
        from . import preview as preview_module
        if preview_module._RESTORE[0] is request_preview:
            preview_module.set_restore(None)
        if handle[0] is not None:
            handle[0].close()
            handle[0] = None

    def run(callback, prefix=""):
        if running[0] or closed[0]:
            return None  # A queued preview must not re-enter a kernel callback.

        def refuse(text):
            status.setText(text)
            if callback is not preview:  # BUG-4942: a Done that applies nothing says so outside the panel as well
                user_warning(f"[FoamCAD] {shown_title}: {text}\n")

        try:
            if FoamApp.ActiveDocument is not document:
                clear_preview()
                set_state(lifecycle.PREVIEW_STALE)
                refuse(tr("Return to the document where this tool was opened."))
                return None
            current = _selection_stamp()
            if (still_targeting(selection_stamp, current, follows_selection) and not own_target()
                    and not held_by_picks(current, held_objects())):
                # An empty selection still means the captured target (P1 #10).
                text = (tr("Still targeting {captured_target}. Clear the selection to apply there, or reopen the "
                           "tool on the new pick.").format(captured_target=captured_target))
                if callback is preview:
                    show_target(text)  # BUG-1212: a hint never replaces the preview status
                else:
                    refuse(text)
                return None
            if model_stamp(document) != baseline_stamp:
                set_state(lifecycle.PREVIEW_STALE)
                refuse(stale_text(rereads()))
                return None
            running[0] = "preview" if callback is preview else "apply"
            if callback is preview:
                from .preview_jobs import asynchronous

                generation[0] += 1
                mine = generation[0]

                def preview_completed(outcome):
                    if mine != generation[0]:
                        return  # BUG-3176: a later preview replaced this one; its result is the old values'
                    if not closed[0]:
                        if model_stamp(document) != baseline_stamp:
                            set_state(lifecycle.PREVIEW_STALE)
                            status.setText(stale_text(rereads()))
                        else:
                            text = _result_text(outcome)
                            new_state = lifecycle.preview_state_for(getattr(outcome, 'status', None))
                            # A value typed since this job started owns the state (pending).
                            set_state(lifecycle.PREVIEW_PENDING if dirty[0] else new_state,
                                      text if new_state == lifecycle.PREVIEW_ERROR else "")
                            shown = carried(preview_words(text), new_state == lifecycle.PREVIEW_ERROR,
                                             stamp=model_stamp(document))
                            status.setText(noted(shown) if new_state == lifecycle.PREVIEW_ERROR else shown)
                            if new_state != lifecycle.PREVIEW_ERROR:
                                withdraw_refusal()
                            done = getattr(dock, '_foamcad_preview_done', None)
                            if done is not None:  # a background preview's result reaches the tool here
                                done(outcome)
                        if dirty[0] and not running[0]:
                            dirty[0] = False  # ISSUE-25: the drag moved on meanwhile
                            request_preview()
                        elif (not running[0] and str(getattr(getattr(outcome, 'status', None), 'value',
                                                             getattr(outcome, 'status', ''))) == 'CANCELLED'):
                            # BUG-333: the finished preview was found stale (the selection changed under
                            # it) and removed; ask again. run() refuses when the target really changed.
                            request_preview()

                # BUG-316: dirty means "changed since this preview started". A flag
                # left by a drag that outran the previous job would otherwise make
                # this preview clear its own overlay and cancel itself.
                dirty[0] = False
                started = time.monotonic()
                def show_pending(text):
                    # BUG-1660: painted now (repaint, not update): the snapshot that follows blocks the GUI thread.
                    if closed[0]:
                        return
                    status.setText(text)
                    status.repaint()
                    status_icon.repaint()

                with asynchronous(preview_completed, show_pending):
                    result = callback(values())
                preview_cost[0] = time.monotonic() - started
            else:
                result = callback(values())
            if closed[0]:
                clear_preview()
                return None
            if is_receipt(result):
                # Receipt audit: a worker Receipt carries no result fields to read here (lane 2D's tripwire
                # raises ResultPending on a pending one); its caller reads it when done (apply_values'
                # deferred step, the preview's completion).
                return result
            if callback is preview and dirty[0]:
                if not dragging():  # during a drag the next preview replaces it
                    clear_preview()  # A reentrant value change superseded this result.
                return result
            if callback is preview and result is not None:
                preview_status = str(getattr(getattr(result, 'status', None), 'value',
                                             getattr(result, 'status', '')) or '')
                if preview_status not in ('PLANNED', 'RUNNING'):
                    # A refused preview must not leave the last valid cyan
                    # overlay on screen; restore the captured native visibility.
                    clear_preview()
                new_state = lifecycle.preview_state_for(preview_status)
                text = _result_text(result)
                set_state(new_state, text if new_state == lifecycle.PREVIEW_ERROR else "")
                text = carried(preview_words(text), new_state == lifecycle.PREVIEW_ERROR,
                                keep=new_state == lifecycle.PREVIEW_PENDING, stamp=model_stamp(document))
                if new_state == lifecycle.PREVIEW_ERROR:
                    text = noted(text)  # BUG-4322
                else:
                    withdraw_refusal()
            else:
                text = _result_text(result)
            status.setText((prefix + " " if prefix else "") + text)
            anchored = field_error(result, widgets) if callback is preview else None
            if anchored is not None:
                mark_field_error(*anchored, focus=False)
            return result
        except Exception as exc:  # noqa: BLE001 - keep the form open for correction
            from .result_text import user_words  # noqa: PLC0415 - PLAN-027 RW: no Python text on the panel
            from .surface_params import NotReady  # noqa: PLC0415
            if callback is preview and isinstance(exc, NotReady):  # BUG-4658: a tool just opened has no fault yet
                clear_preview()
                set_state(lifecycle.PREVIEW_NONE)
                status.setText(carried(kernel_words(exc)[:1].upper() + kernel_words(exc)[1:] + ".", True,
                                        stamp=model_stamp(document)))
                return None
            text = tr("Not applied: {exc}").format(exc=user_words(kernel_words(exc)))
            report = text
            if callback is preview:
                clear_preview()
                set_state(lifecycle.PREVIEW_ERROR, f"Not applied: {user_words(str(exc))}")  # BUG-4185: uniform wording
                # BUG-4330 (R12-B4): the tool reopened on a Part hole's result has no face picked (the drilled
                # object was consumed), so its first preview refused "pick the face to drill" over the commit's
                # report, as if the commit had failed. A refused first preview keeps the report (BUG-3571).
                report = carried(text, True, stamp=model_stamp(document))
            status.setText(report)
            if callback is preview:  # BUG-4322: the selection-filter note stays after a refused preview
                status.setText(noted(report))
            anchored = field_error(exc, widgets)  # A1-13: a FieldError marks its field
            if anchored is not None:
                mark_field_error(*anchored, focus=callback is not preview)
            if report == text:
                user_error(f"[FoamCAD] {shown_title}: {kernel_words(exc)}\n")
                if callback is preview:
                    refused_notice[0] = f"[FoamCAD] {shown_title}: {kernel_words(exc)}\n"
            return None
        finally:
            running[0] = False
            if dirty[0]:
                dirty[0] = False
                request_preview()

    def apply_by_hand():
        if running[0] == "preview":
            once_previewed(apply_by_hand)
            return
        dock._foamcad_done = True  # M7 D-B044-7: a colour map the tool drew stays after Done (Deviation reads it)
        if done_closes_empty(dock):  # BUG-4255: Done with nothing picked has nothing to commit: it closes, as Cancel
            close_options()
            return
        if (after_commit[0] is not None and not closed[0] and not committing[0] and flush_input()
                and done_closes_unedited(after_commit[0], commit_picks(), touched_since_open())):
            close_options()  # BUG-4197 (ruling Q5): nothing edited since the last commit; Enter still commits
            # M7 D-B076-6: said, so a second Done that writes nothing (an export) is not silent
            from .statusbar import user_message  # noqa: PLC0415
            user_message(tr("{title}: nothing changed since the last Done, so nothing was applied again; the tool "
                            "closed. Enter applies the same values again.").format(title=shown_title) + "\n")
            return
        apply_values()
        if keeps_commit_on_close("done", committing[0]):
            detached[0] = True  # BUG-3617: closing the form now leaves this commit to finish

    apply_button.clicked.connect(lambda: apply_by_hand())  # not clicked(bool) as ``after``
    if preview_button is not None:
        preview_button.clicked.connect(lambda: run(preview, tr("preview:")))

    def close_options():
        waiting = deferred_receipt[0]
        if waiting is not None and not waiting.done and not detached[0]:
            waiting.cancel()  # Cancel/Esc/another tool while a scheduled apply is pending: kill its worker
            cancel_noted[0] = True  # BUG-3769: the cancel was silent; a commit that still lands reports itself
            user_warning(cancelled_apply_text(shown_title))
        end_interaction()
        _retire(dock)
        try:
            from .ruler import activate_ruler

            activate_ruler("", None)
        except Exception:  # noqa: BLE001 - supplementary viewport furniture
            pass
        try:
            from .toolmode import disarm

            disarm("Options closed", close_options=False)
        except Exception:
            pass
        try:
            import FoamGui
            FoamGui.Selection.clearSelection()
            view = FoamGui.activeDocument().activeView()
            if hasattr(view, 'redraw'):
                view.redraw()
        except Exception:
            pass

    def closed_by_user():
        """Cancel, Close or Esc: the last commit's report belongs to the form the tool reopens by itself, so a tool
        the user closed and opened again does not start on "applied (one undo step)"."""
        _COMMIT_CARRY[0] = None
        _STAYS_OPEN[0] = False  # OD-1: Esc ends a double-clicked tool's run
        waiting = deferred_receipt[0]
        goes_on = waiting is not None and not waiting.done and detached[0]
        close_options()
        if goes_on:  # Esc ends it instead: `escape` took the mark away
            from .statusbar import user_message  # noqa: PLC0415
            user_message(still_applying_text(shown_title))

    close_button.clicked.connect(closed_by_user)

    def tool_lifetime(watched, event):
        if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide):
            end_interaction()
            if getattr(dock, '_foamcad_replacing', False) or _find() is not dock:
                return False
            _ACTIVE_TOOL[0] = ""
            try:
                from .statusbar import set_tool_context
                from .ruler import activate_ruler
                from .toolmode import disarm

                set_tool_context()
                activate_ruler("", None)
                disarm("Options closed", close_options=False)
            except Exception:
                pass
        return False

    dock._foamcad_lifetime = _event_filter(tool_lifetime, dock)
    dock.installEventFilter(dock._foamcad_lifetime)

    shortcut_type = getattr(QtGui, 'QShortcut', None) or QtWidgets.QShortcut
    escape_key = shortcut_type(QtGui.QKeySequence(QtCore.Qt.Key_Escape), dock)
    escape_key.activated.connect(escape)
    ctrl_enter = shortcut_type(QtGui.QKeySequence(QtCore.Qt.CTRL | QtCore.Qt.Key_Return), dock)
    ctrl_enter.activated.connect(apply_values)
    ctrl_enter2 = shortcut_type(QtGui.QKeySequence(QtCore.Qt.CTRL | QtCore.Qt.Key_Enter), dock)
    ctrl_enter2.activated.connect(apply_values)

    def rebase(own=False):
        """BUG-3282: the change its own opener was still making (the recompute of the Paste that opened this Move)
        is the form's model too: with nothing edited it is not a reason to open the form again (BUG-3237).
        M7 D-B075-8: ``own`` - a commit the form's own header button made (Balloon all parts) is the form's model
        too, edits or not; a stale state it raised meanwhile is cleared."""
        nonlocal baseline_stamp
        if not closed[0] and not committing[0] and (own or (not changed_fields() and not listed_picks(dock))):
            baseline_stamp = model_stamp(document)
            held.clear()
            held_fields.clear()
            fields_stamp[0] = baseline_stamp
            if own and preview_state[0] == lifecycle.PREVIEW_STALE:
                set_state(lifecycle.PREVIEW_PENDING)

    dock._foamcad_rebase = rebase

    # A tool belongs to the document whose selection it captured. Never carry
    # a preview across a document switch, close, or native editing session.
    context_timer = QtCore.QTimer(dock)
    context_timer.setInterval(200)
    followed = [None]  # D5, F-14-2: the model change the form has already answered

    def check_context():
        _keep_bubble_off(dock)  # BUG-4713
        if running[0] or in_native_command():  # BUG-3282: not inside a native command's event processing
            return
        gui_document = FoamGui.activeDocument()
        try:
            editing = gui_document is not None and gui_document.getInEdit() is not None
            current = _selection_stamp()
        except Exception:  # noqa: BLE001 - the GUI document may be deleted
            editing = True
            current = None
        if allow_edit:
            editing = not editing
        if FoamApp.ActiveDocument is not document or editing or current is None:
            if FoamApp.ActiveDocument is not document:
                leave("document_switch")  # says so when a pending value is dropped
            clear_preview()
            context_timer.stop()
            _retire(dock)
            return
        watch_views()
        if not committing[0]:
            # D5: an undo (or any edit) under the open tool says so at once, not only at the next preview; an old
            # 'committed' would claim a result the undo removed. generation() is constant time (None: no stamp).
            from .model_state import generation
            stamp = generation(document)
            hold_picks(stamp)
            if stamp is not None and stamp != baseline_stamp and stamp != followed[0]:
                if preview_state[0] != lifecycle.PREVIEW_STALE:
                    set_state(lifecycle.PREVIEW_STALE)
                    status.setText(stale_text(rereads()))
                if dragging() or time.monotonic() - last_request[0] < 0.8:
                    return  # F-14-2: not under the hand of a user who drags or types; the next look takes it
                followed[0] = stamp
                if listed_picks(dock):
                    follow_lists()
                elif (opening or rereads()) and not own_target():
                    committing[0] = True  # deferred: the re-open retires this form, whose own timer is running
                    QtCore.QTimer.singleShot(0, follow_model)
                    return
        if picking[0] is not None:
            last_seen[0] = current  # 2C.1: view picks feed the active pick field, not the tool's target
            return
        if current != _COMMAND_SELECTION[0]:
            _COMMAND_SELECTION[0] = None  # BUG-2596: the mark lasts until the view shows another selection
        if (not follows_selection and unarmed_pick_applies(current, last_seen[0], _COMMAND_SELECTION[0])
                and take_unarmed_pick(current)):
            return
        if follows_selection and current != last_seen[0]:
            show_target(follow=target_text())
        response = selection_response(
            selection_stamp, current, last_seen[0],
            follows_selection=follows_selection,
            can_retarget=bool(opening) or still_lost() and bool(rereads()),
            places_clicks=getattr(dock, '_foamcad_places_clicks', bool)(),
            own_target=own_target(),
            commanded=_COMMAND_SELECTION[0],
        )
        last_seen[0] = current
        if response == "retarget":
            # 2B.2: a pending value of an auto_apply tool is applied first, then the tool opens on the pick
            if leave("next_pick") in ("none", "keep"):
                QtCore.QTimer.singleShot(0, retarget)
        elif response == "extend":
            # Owner 2026-11-22: a Ctrl+click that only adds to the target extends it; the typed values carry over
            # to the re-opened form and nothing is applied yet.
            QtCore.QTimer.singleShot(0, extend)
        elif response == "hold" and getattr(dock, "_foamcad_context_summary", False):
            show_target(follow=target_text())  # M7 D-B038-5: an armed tool's picks are its own, not a stray pick
        elif response == "hold":
            show_target(tr('the new pick is not a valid target here. Clear the selection '
                        'to apply on this target, or reopen the tool on the new pick.'))
        elif response == "keep":
            action = leave("empty_click")
            trace_canvas("options: the selection was cleared: %s (%s)" % (action, status.text()[:120]))
            if action in ("none", "keep"):
                show_target(tr('kept (an empty click does not change the target).'))
            if kept_click_restores(action) and not closed[0]:
                try:
                    restore_selection(selection_stamp)  # BUG-3720: the picks stay, in the view and for Enter
                    last_seen[0] = _selection_stamp()
                except Exception:  # noqa: BLE001 - the form keeps its captured target either way
                    trace_canvas("options: could not put the target back in the view")

    def take_unarmed_pick(current):
        """BUG-2448: no field armed, so a new view pick fills the first empty pick field that takes it, or says
        what the tool expects; either way the target stays and nothing is committed. False: the form's target
        rules apply (no empty pick field)."""
        seen = set(view_refs(last_seen[0], document))
        shown = {f.name for f in pick_fields if widgets[f.name][0].isVisibleTo(body)
                 and widgets[f.name][0].isEnabled()}
        # BUG-3687/3863: a pick inside another file's part is named by its component of this document
        route, name, text = unarmed_pick(fields, {f.name: _raw(f, widgets[f.name]) for f in pick_fields},
                                         [ref for ref in view_refs(current, document) if ref not in seen], shown=shown)
        if route == "none":
            return False
        if route == "fill":
            model = pick_model(fields, {f.name: _raw(f, widgets[f.name]) for f in pick_fields})
            for ref in text:
                model.add_to(name, ref)
            show_picks(model)
            filled = next(f for f in pick_fields if f.name == name)
            status.setText("%s: %s." % (filled.label, pick_shown(text, document) if filled.show_labels
                                         else pick_text(text)))
        else:
            status.setText(text + ".")
        if route == "fill" and not selection_stamp:
            # BUG-4424: a form with no target (Drawing Dimension after its commit) keeps the pick in the view: it is
            # what the field holds, and the tool pressed again opens on it. Put back, the view went empty, so what
            # the tool pressed again opened on depended on whether this poll had run first.
            last_seen[0] = current
            return True
        with lifecycle.selection_quiet():  # the view goes back to the tool's target
            FoamGui.Selection.clearSelection()
            for document_name, object_name, subs in last_seen[0]:
                for sub in subs or ('',):
                    FoamGui.Selection.addSelection(document_name, object_name, sub)
        last_seen[0] = _selection_stamp()
        return True

    def retarget():
        # A valid new pick re-opens the same tool on it; an invalid one leaves
        # this form on its captured target.
        if closed[0] or _find() is not dock:
            return
        changed = {}
        for field in fields:
            raw = _raw(field, widgets[field.name])
            if field.name in edited and raw != initial[field.name]:
                changed[field.name] = (field.kind, raw)
        refused_pick_text()  # PLAN-027 B: only a refusal of this re-run is shown below
        _COMMIT_CARRY[0] = None  # BUG-4190: the last commit's report is not about the new pick
        rerun(changed, repeat.isChecked(), command=rereads())
        if not closed[0] and _find() is dock:
            # BUG-3951: the command's own refusal names the picks it will not use; the form keeps its target
            show_target(retarget_note(refused_pick_text(), shown_title))

    def extend():
        """Owner 2026-11-22: re-open on the larger target; if the tool refuses it, the view goes back to this form's
        own target so Enter, OK and click-away still apply here. BUG-5038: what a selection command made (Select All)
        stays selected."""
        commanded = _COMMAND_SELECTION[0]
        retarget()
        if closed[0] or _find() is not dock:
            return
        if commanded is not None and _selection_stamp() == commanded:
            return
        with lifecycle.selection_quiet():
            FoamGui.Selection.clearSelection()
            for document_name, object_name, subs in selection_stamp or ():
                for sub in subs or ('',):
                    FoamGui.Selection.addSelection(document_name, object_name, sub)
        last_seen[0] = _selection_stamp()

    def settle():
        """BUG-3282 (lane D run 7): a Paste asks before it runs. A model change (the Cut's delete landing) is taken
        in now, not at the next 200 ms check, whose re-find then ran inside the Paste's turn; True while the form's
        re-find is still going."""
        if not closed[0] and not committing[0]:
            check_context()
        return not closed[0] and committing[0]

    dock._foamcad_settle = settle
    context_timer.timeout.connect(check_context)
    context_timer.start()
    _watch_bubble()  # BUG-4713

    canvas_press = [None]

    def empty_canvas_click(point, stamp, sheet=False):
        """D9 (BUG-3029/3096): a click on empty canvas that left the selection as it was (a tool with no
        target selection, Camera) commits at the box value; one that changed it is ``check_context``'s.
        ``sheet``: the click was on a drawing page (BUG-3391), whose own selection says whether it hit a view."""
        if closed[0]:
            return None  # an earlier form of the tool: its filter outlives it until the dock is deleted
        if getattr(dock, '_foamcad_places_clicks', bool)():
            return trace_canvas("options: the tool's own click places a point")  # BUG-4658: Enter finishes
        if _find() is not dock or committing[0]:
            return trace_canvas("options: tool state dock=%s committing=%s" % (_find() is dock, committing[0]))
        if picking[0] is None and _selection_stamp() != stamp:  # a picking field keeps its own selection
            if (not _selection_stamp() and stamp and follows_selection and not listed_picks(dock)
                    and (pending_value(any_setting=True) or typed_value(fields, edited))):  # BUG-3484
                # BUG-3343 (W7-X3): a tool that acts on the selection (Offset Entities) with a typed value: the
                # click that cleared its target is an empty click; the target comes back for the commit
                restore_selection(stamp)
                trace_canvas("options: the click cleared the target of a selection tool with a typed value")
            elif _selection_stamp() or not (follows_selection and listed_picks(dock)):
                return trace_canvas("options: the click changed the selection")
            else:
                # BUG-3029: a pick-list tool (Fill, Boundary) follows the selection, so check_context never sees
                # it cleared; its input is the listed picks, and the click that cleared the selection is an
                # empty click
                trace_canvas("options: the click cleared the selection of a pick-list tool")
        if sheet:
            if _sheet_places():
                return trace_canvas("options: the panel's own sheet click places and commits")
            trace_canvas("options: empty sheet click commits")
            leave("empty_click")
            return None
        view = getattr(FoamGui.activeDocument(), 'ActiveView', None) if FoamGui.activeDocument() else None
        try:
            hit = view.getObjectsInfo(point) if view is not None else None
        except Exception as exc:  # noqa: BLE001 - no view to ask: not a canvas click
            return trace_canvas("options: no view answer (%s)" % exc)
        if view is None or hit:
            return trace_canvas("options: a pick at %s: %s" % (point, str(hit)[:120]))  # not empty canvas
        trace_canvas("options: empty click at %s commits (picking %s)" % (point, picking[0] and picking[0][0]))
        if picking[0] is not None:
            stop_picking()  # nothing was picked: the field keeps its value and the tool commits (D9 C03)
        leave("empty_click")

    def sketch_handle_press(watched, pos, release=False):
        """BUG-3106: in sketch edit a press on the value arrow is the arrow's. The Sketcher would take it for the
        line or axis the arrow lies on when that is preselected (the press never reached the drag, about half
        the time); its preselection goes first, so the Sketcher lets the press through to the arrow. The
        release of a drag likewise: dragged along that line the cursor preselects it again, and the Sketcher
        took the release, leaving the arrow dragging (no later click counted)."""
        h = handle[0]
        if h is None or not hasattr(h, 'under_press'):
            return
        try:
            editing = FoamGui.activeDocument().getInEdit()
            if getattr(getattr(editing, 'Object', None), 'TypeId', '') != 'Sketcher::SketchObject':
                return
            ratio = watched.devicePixelRatioF()
            if release:
                if getattr(h, 'moving', False):
                    FoamGui.Selection.clearPreselection()
                return
            if h.under_press((round(pos.x() * ratio), round((watched.height() - pos.y()) * ratio - 1))):
                FoamGui.Selection.clearPreselection()
        except Exception:  # noqa: BLE001 - no GUI document or view: the press goes on as it is
            return

    def value_fields_shown():
        return [f.name for f in fields if f.kind in _VALUE_KINDS and widgets[f.name][0].isEnabled()
                and widgets[f.name][0].isVisibleTo(body)]

    def view_value_key(event, control=False):
        """BUG-3788: a digit typed in the view goes to the first value field when no in-canvas box takes it.
        BUG-4319: *control*: typed with the focus on a combo, check box or button of this form; the in-canvas box
        hears only the view, so the key goes to the field."""
        if closed[0]:
            return False
        held = bool(event.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier))
        shown = value_fields_shown()
        pill = getattr(handle[0], 'pill', None) if handle[0] is not None else None
        box = getattr(pill, 'widget', None)
        here = pill is not None and (box is None or lifecycle.in_shown_view(box))  # F-14-3
        if not view_key_to_field(event.text(), held=held, pill=here and not control, field=shown,
                                 picking=picking[0] is not None):
            return False
        if event.type() == QtCore.QEvent.ShortcutOverride:
            event.accept()  # the KeyPress follows instead of the stock view accelerator
            return True
        box = widgets[shown[0]][0]
        if not _has_keyboard(box):  # BUG-4266: the next key sent to the view adds to the value, as typed keys do
            # BUG-4319: OtherFocusReason, not ShortcutFocusReason: field_interaction queues a selectAll for a
            # shortcut focus, which ran after this key landed, so the next key replaced it. Select it here, once.
            box.setFocus(QtCore.Qt.OtherFocusReason)
            if hasattr(box, 'selectAll'):
                box.selectAll()  # the key replaces the shown value, as a click into the field and typing does
        QtWidgets.QApplication.sendEvent(box, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, event.key(),
                                                              event.modifiers(), event.text()))
        return True

    def canvas_mouse(watched, event):
        kind = event.type()
        if kind in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
            return view_value_key(event)
        if kind not in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease):
            return False
        if event.button() != QtCore.Qt.LeftButton:
            return False
        pos = event.position().toPoint() if hasattr(event, 'position') else event.pos()
        if kind == QtCore.QEvent.MouseButtonPress:
            # the selection before Coin handles the press: a click that changes it is check_context's
            canvas_press[0] = None if event.modifiers() else ((pos.x(), pos.y()), _selection_stamp())
            sketch_handle_press(watched, pos)
            return False
        press, canvas_press[0] = canvas_press[0], None
        if closed[0]:
            return False
        sketch_handle_press(watched, pos, release=True)
        if press is None or getattr(handle[0], 'moving', False) or not is_canvas_click(press[0], (pos.x(), pos.y())):
            trace_canvas("options: not a click (press %s, moving %s)" % (press and press[0], getattr(
                handle[0], 'moving', False)))
            return False
        ratio = watched.devicePixelRatioF()
        point = (round(pos.x() * ratio), round((watched.height() - pos.y()) * ratio - 1))
        sheet = _is_sheet_viewport(watched)
        QtCore.QTimer.singleShot(80, lambda: empty_canvas_click(point, press[1], sheet))
        return False

    def panel_press(_watched, event):
        """D9 C06 (BUG-3018): a click on the panel (a label, the background) takes the in-canvas box's text, as
        a click on a field does; a label takes no focus, so the box never lost it."""
        if event.type() == QtCore.QEvent.MouseButtonPress and not closed[0]:
            pill = getattr(handle[0], 'pill', None) if handle[0] is not None else None
            try:
                if pill is not None:
                    pill.take_typed_text()
            except RuntimeError:  # the box was deleted with its handle
                pass
        return False

    dock._foamcad_panel_press = _event_filter(panel_press, dock)
    for owner in (body, container):
        owner.installEventFilter(dock._foamcad_panel_press)

    dock._foamcad_canvas_filter = _event_filter(canvas_mouse, dock)
    view_area = window.findChild(QtWidgets.QMdiArea)
    views_watched = [-1]

    def watch_views():
        """F-14-3: called again by check_context: a window of the document made while the tool is open counts too."""
        tabs = len(view_area.subWindowList()) if view_area is not None else 0
        if tabs == views_watched[0]:
            return
        views_watched[0] = tabs
        viewports = _canvas_viewports(window)
        for viewport in viewports:
            viewport.installEventFilter(dock._foamcad_canvas_filter)  # removed with the dock (its parent)
        trace_canvas("options: %s watches %d 3D view(s)" % (tool_id, len(viewports)))

    try:
        watch_views()
    except Exception:  # noqa: BLE001 - no 3D view: Enter and Done still commit
        pass

    _fit_width(body)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    scroll.setFocusPolicy(QtCore.Qt.NoFocus)  # an empty scroll area is a dead Tab stop; its fields take focus
    scroll.setWidget(body)
    container_layout = QtWidgets.QVBoxLayout(container)
    container_layout.setContentsMargins(_OPTIONS_MARGIN, _OPTIONS_MARGIN,
                                        _OPTIONS_MARGIN, _OPTIONS_MARGIN)
    container_layout.setSpacing(_OPTIONS_SPACING)
    container_layout.addWidget(scroll, 1)
    # D-B025-2: a form taller than the panel ended in a field cut by the viewport right above "Keep tool open", which
    # read as the field drawn over that row. While the form scrolls, a rule marks where the scrolled part ends.
    fold = QtWidgets.QFrame(container)
    fold.setObjectName("FoamCADOptionsFold")
    fold.setFrameShape(QtWidgets.QFrame.HLine)
    fold.setFrameShadow(QtWidgets.QFrame.Sunken)
    fold.setVisible(False)
    scroll.verticalScrollBar().rangeChanged.connect(lambda _low, high: fold.setVisible(high > 0))
    container_layout.addWidget(fold)
    container_layout.addWidget(repeat)
    container_layout.addLayout(buttons)
    dock.setWidget(container)
    dock._foamcad_tool_id = tool_id
    dock._foamcad_title = title  # BUG-4233/4234: an armed tool's mode is named by this title (toolmode.is_own_form)
    dock._foamcad_fields = widgets

    def fields_on_screen():
        """BUG-2739 (D5): the fields a user can see now: row not hidden and, in a group, the group open."""
        return {field.name for field in fields
                if not any(control is not None and control.isHidden() for control in rows.get(field.name, ()))
                and (not field.group or field.group not in groups or groups[field.group][0].isChecked())}

    def show_field(name, visible):
        for control in rows[name]:
            control.setVisible(visible)
        if not visible:
            # BUG-3503: a field that is put away takes its error with it. Revolve End passing through Up To Face
            # marked the hidden Up to box, and that note then refused Done for Symmetric, which has no Up to.
            clear_field_error(name)
        if handle[0] is not None:
            handle[0].set_available(name, visible)

    dock._foamcad_show_field = show_field
    dock._foamcad_fields_on_screen = fields_on_screen  # BUG-4166: the in-canvas box's Tab steps only to these
    dock._foamcad_view_value_key = view_value_key  # BUG-4266/4319: toolmode's key filter hands it value keys

    def drop_target():
        """BUG-4424: a form that empties its own picks after a commit (Drawing Dimension, BUG-4213) has no target
        left. It kept the one it opened on, so the next selection poll took the emptied view for an empty click and
        selected the dimensioned edge again; the next pick then went into the Edge box while the view went back to
        that old edge, and the tool pressed again opened on it (a second dimension of the same edge)."""
        nonlocal selection_stamp
        selection_stamp = ()
        captured_picks[0] = None
        last_seen[0] = _selection_stamp()

    dock._foamcad_drop_target = drop_target
    dock._foamcad_has_value_field = lambda: bool(value_fields_shown())
    dock._foamcad_set_label = lambda name, text: rows[name][0].setText(text)  # D9: a row label that follows a choice
    dock._foamcad_groups = groups
    dock._foamcad_status = status
    dock._foamcad_allow_edit = allow_edit
    dock._foamcad_apply_button = apply_button
    dock._foamcad_values = values
    dock._foamcad_apply = apply_values
    dock._foamcad_enter = enter_values  # D5: Enter asks once before it applies untouched defaults
    dock._foamcad_preview = (lambda: run(preview, tr("preview:"))) if preview else None
    if not preview:  # M7 D-B041-3: a tool reopened on its result with no preview shows the commit's report at once
        opening_report = carried("", False, stamp=model_stamp(document))
        if opening_report:
            status.setText(opening_report)
    dock._foamcad_preview_timer = preview_timer
    dock._foamcad_request_preview = request_preview
    dock._foamcad_close = closed_by_user
    dock._foamcad_leave = leave  # PLAN-021 2B.2: every way of leaving a pending value
    dock._foamcad_auto_apply = auto  # BUG-2608: a drag release applies only a tool that applies on leaving
    dock._foamcad_escape = escape  # one Esc, one layer (2B.3)
    dock._foamcad_receipt = lambda: deferred_receipt[0]  # a tool switch waits for it (2B)
    # C2-host surface (Plan/artifacts/plan015-W2-20261022/N9-10/C2-host.md).
    dock._foamcad_preview_state = lambda: preview_state[0]
    dock._foamcad_can_commit = lambda: lifecycle.commit_gate(
        preview_state[0], has_preview=preview is not None, invalid=invalid_flag[0])[0]
    # BUG-3225 (D9 C14): an edit not committed yet. A form kept open after its commit holds none, so an agent's change
    # beside it is not refused (agent_session.panel_holds_document); a typed value or listed picks still hold it.
    dock._foamcad_pending_edit = lambda: bool(changed_fields()) or listed_picks(dock)
    # W7-X32 (BUG-3509): a tool's own control that sets a field for the user (Thicken's Reverse Direction button and
    # its arrow set the hidden Reverse box) says so here: what it writes is the user's edit, as a typed value is.
    dock._foamcad_note_edit = edited.add
    dock._foamcad_hint = show_target
    dock._foamcad_picking = lambda: picking[0] is not None
    dock._foamcad_keep_open = repeat.isChecked
    dock._foamcad_keep_box = repeat  # OD-1: a double click on the ribbon ticks it
    dock._foamcad_target = lambda: captured_target
    dock._foamcad_own_target = False  # D-B033-2: set again by a form whose fields are its target; never left over

    def set_invalid(text):
        """A tool's own validation failed: explain it beside the form and block Done."""
        set_state(lifecycle.PREVIEW_ERROR, text)
        invalid_flag[0] = preview is None
        status.setText(text)

    def clear_invalid():
        invalid_flag[0] = False
        if preview_state[0] == lifecycle.PREVIEW_ERROR:
            set_state(lifecycle.PREVIEW_PENDING if preview is not None else lifecycle.PREVIEW_NONE)
        if refusal_shown[0] and status.text() == refusal_shown[0]:  # M7 D-B076-4: its cause may have changed
            status.setText("")
        refusal_shown[0] = ""

    dock._foamcad_set_invalid = set_invalid
    dock._foamcad_clear_invalid = clear_invalid
    dock._foamcad_revert_field = pending.revert

    def rebase_field(widget, late_default=False):
        """A tool that fills a field itself re-bases Esc's revert. BUG-4816: ``late_default`` is a default measured
        after the form opened: no edit for D5's Enter, and an error line about the value it replaced goes."""
        pending.begin(widget)
        if not late_default:
            return
        for field in fields:
            if widgets[field.name][0] is widget:
                clear_field_error(field.name)
                if opened_raws[0] is not None:
                    opened_raws[0][field.name] = _raw(field, widgets[field.name])

    dock._foamcad_rebase_field = rebase_field
    dock.request_commit = apply_values
    dock.request_cancel = close_options
    dock.request_preview = request_preview
    dock.setMinimumWidth(260)
    structure = window.findChild(QtWidgets.QDockWidget, "FoamCADStructure")
    dock.setMinimumHeight(options_min_height(*_structure_slot(window, structure)))  # BUG-4416
    try:
        if _dock_under_structure(window, structure, dock):
            window.resizeDocks([structure, dock], [250, 480], QtCore.Qt.Vertical)
    except Exception:  # noqa: BLE001 - docking can be restored by the user
        pass
    dock.show()
    dock.raise_()
    # BUG-107: the tool takes the keyboard, so Esc/Enter reach its fields and
    # not a modeless window (the recovery dialog) that happened to be active.
    focus_name = initial_focus_field(fields, {name: w.isEnabled() for name, (w, _) in widgets.items()},
                                     {name: w.isVisible() for name, (w, _) in widgets.items()})
    first = widgets[focus_name][0] if focus_name else None
    if first is not None:
        window.activateWindow()
        first.setFocus(QtCore.Qt.OtherFocusReason)
        _select_untyped(first)
        pick_first = getattr(header_widget, "_foamcad_picking", None)
        # M7 D-B032-6/9: a header that is the tool's report (Auto-Prep's steps, Wrap's passages) asks to open at the top
        if (callable(pick_first) and pick_first()) or getattr(header_widget, "_foamcad_open_at_top", False):
            # BUG-3607: a pick-first tool (Sweep, Loft...) whose list still waits for its pick opens at the top, the
            # pick lists in view; the value box keeps the focus for typing
            scroll.verticalScrollBar().setValue(0)
        else:
            scroll.ensureWidgetVisible(first, 0)  # BUG-3336: the value box below the fold comes into view
            # D-B029-1: with no x margin; the default 50 px scrolled a full-width box's body sideways, cutting labels
            scroll.horizontalScrollBar().setValue(0)
        # BUG-2179: a tool that opens with a live preview and a selection of several objects
        # (Sweep Pull on a curved face) had its focus taken back by the view in the turns after
        # show(), so Esc/Enter went to the viewport. Re-assert once, only from "nobody" or the
        # view; a field the tool itself focused (a handle's line edit) is left alone.
        def reclaim_focus(target=first, panel=dock):
            try:
                if not panel.isVisible() or not target.isEnabled():
                    return
                app = QtWidgets.QApplication.instance()
                current = app.focusWidget() if app is not None else None
                if app is None or app.activeModalWidget() is not None or app.activePopupWidget() is not None:
                    return
                if current is not None and (panel.isAncestorOf(current) or current.window() is not window):
                    return
                if isinstance(current, (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox)):
                    return  # BUG-5167: the value box in the view is being typed in; its next digit replaced the first
                if current is None or current is _view_widget(window) or _view_widget(window).isAncestorOf(current):
                    target.setFocus(QtCore.Qt.OtherFocusReason)
                    _select_untyped(target)
            except RuntimeError:  # the dock closed before the timer fired
                pass
        for delay_ms in (0, 120):
            QtCore.QTimer.singleShot(delay_ms, reclaim_focus)
    # D5: after the command's own set-up of its form. BUG-4136: an armed tool's Enter opens the form and asks for a
    # value in one go (toolmode.complete) before this runs; the ask stands, so the next Enter applies.
    QtCore.QTimer.singleShot(0, lambda: note_opened(keep_primed=True))
    _install_escape_filter()
    hook_selection_commands(lambda name: FoamGui.Command.get(name))  # BUG-2596: Edit > Select All marks too
    if preview is not None:
        preview_timer.timeout.connect(lambda: run(preview))
        for widget, units in widgets.values():
            for control in (widget, units):
                if control is None:
                    continue
                for signal_name in ('valueChanged', 'currentIndexChanged', 'textEdited', 'toggled'):
                    signal = getattr(control, signal_name, None)
                    if signal is not None:
                        signal.connect(lambda *_: request_preview())
                        break
        preview_timer.start()
    else:
        # BUG-1630: without a preview nothing else notices an edit, so a shown refusal lifts on the first change.
        for widget, units in widgets.values():
            for control in (widget, units):
                if control is None:
                    continue
                # M7 D-B076-4: textChanged - a path a Save as button writes is a change too
                for signal_name in ('valueChanged', 'currentIndexChanged', 'textChanged', 'toggled'):
                    signal = getattr(control, signal_name, None)
                    if signal is not None:
                        signal.connect(lambda *_: clear_invalid())
                        break
    def field_edited(name):
        """A1-13: the field's error line goes. BUG-5185: and one about text another box has already put back: that
        box shows a number again, and the user has gone on to another field (Done at once stays refused)."""
        clear_field_error(name)
        for other in list(reverted_notes):
            problem = getattr(widgets[other][0], "_foamcad_problem", None)
            if problem is not None and not problem():
                clear_field_error(other)

    for name, (widget, units) in widgets.items():  # A1-13: an error line lifts on the field's next edit
        controls = [widget, units]
        if isinstance(widget, QtWidgets.QAbstractSpinBox):
            controls.append(widget.lineEdit())
        for control in controls:
            if control is None:
                continue
            for signal_name in ('textEdited', 'valueChanged', 'currentIndexChanged', 'toggled'):
                signal = getattr(control, signal_name, None)
                if signal is not None:
                    signal.connect(lambda *_, key=name: field_edited(key))
                    break
    dock._foamcad_mark_field_error = mark_field_error
    dock._foamcad_mark_faces = lambda refs, rgb=MARK_TINT: mark_faces(refs, rgb, owner=dock)  # A6-17: ([]) clears
    # Handle installation is optional in headless/offscreen widget tests.
    # Failure leaves exact input functional and is reported, never swallowed.
    if preview is not None:
        try:
            from .manipulator import attach
            handle[0] = attach(dock, fields)
            dock._foamcad_handle = handle[0]
        except Exception as exc:
            FoamApp.Console.PrintWarning(f"[FoamCAD] Handle unavailable: {exc}\n") if hasattr(FoamApp.Console, 'PrintWarning') else None
    try:
        from .ruler import activate_ruler

        if FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").GetBool("ShowRuler", False):
            activate_ruler(tool_id, dock)
    except Exception:  # noqa: BLE001 - exact entry remains usable without the ruler
        pass
    return dock


def _install_escape_filter():  # pragma: no cover - GUI
    """Let Esc cancel the open tool from the tree, viewport or window (P2 #22).

    The dock's own Esc shortcut loses to the 3D view and the tree, which claim
    Esc first. This filter accepts the ShortcutOverride and cancels, except
    where ``should_cancel_on_escape`` leaves Esc to its owner.
    """
    if _ESCAPE_FILTER[0] is not None:
        return
    QtCore, _, QtWidgets = _qt()
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    try:
        from .toolmode import armed
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from toolmode import armed  # type: ignore[no-redef]
    text_types = (QtWidgets.QLineEdit, QtWidgets.QTextEdit,
                  QtWidgets.QPlainTextEdit, QtWidgets.QAbstractSpinBox)

    def cancellable_dock(focus):
        dock = _find()
        if dock is None or getattr(dock, '_foamcad_close', None) is None:
            return None
        try:
            gui_document = FoamGui.activeDocument()
            editing = gui_document is not None and gui_document.getInEdit() is not None
        except Exception:  # noqa: BLE001 - the GUI document may be closing
            editing = True
        if getattr(dock, '_foamcad_allow_edit', False):
            editing = False
        ok = should_cancel_on_escape(
            dock_visible=dock.isVisible(),
            armed=armed() is not None,
            modal=QtWidgets.QApplication.activeModalWidget() is not None,
            popup=QtWidgets.QApplication.activePopupWidget() is not None,
            editing=editing,
            focus_is_text=isinstance(focus, text_types),
            focus_in_dock=focus is not None and dock.isAncestorOf(focus),
        )
        return dock if ok else None

    key_events = (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress)

    class EscapeFilter(QtCore.QObject):
        def eventFilter(self, watched, event, kind=None):  # noqa: N802 - Qt API
            kind = event.type() if kind is None else kind  # BUG-2662: the dispatcher passes the type it read
            if kind not in key_events:  # every event in the application passes here: no enum lookups
                return False
            if not hasattr(event, "key"):  # a key event Python sees as a bare QEvent (W6-C test-order noise)
                return False
            if (kind == QtCore.QEvent.ShortcutOverride and event.key() == QtCore.Qt.Key_Space
                    and not event.modifiers()
                    and isinstance(watched, (QtWidgets.QCheckBox, QtWidgets.QPushButton))
                    and watched is QtWidgets.QApplication.focusWidget()):
                # Space in a dock checkbox or button is that widget's, not
                # FoamCAD's Space shortcut (Std_ToggleVisibility, ISSUE-26).
                dock = _find()
                if dock is not None and dock.isAncestorOf(watched):
                    event.accept()
                    return True
                return False
            if event.key() != QtCore.Qt.Key_Escape or event.modifiers() & ~QtCore.Qt.KeypadModifier:
                return False
            focus = QtWidgets.QApplication.focusWidget()
            # Act once, on the widget the key is delivered to. BUG-2551: a key press sent to an ancestor of the
            # focus (QTest.keyClick(dock, Esc)) counts too, since the override claimed on the focus below
            # keeps the dock's own Esc shortcut quiet; a real key reaches an ancestor only if the focus passed it.
            if not isinstance(watched, QtWidgets.QWidget) or (
                    focus is not None and watched is not focus
                    and not (kind == QtCore.QEvent.KeyPress and watched.isAncestorOf(focus))):
                return False
            dock = cancellable_dock(focus)
            if dock is None:
                return False
            if kind == QtCore.QEvent.ShortcutOverride:
                event.accept()  # claim Esc before the view's or tree's shortcut
                return True
            # One Esc, one layer: drag, typed edit, pending value, then the tool (ISSUE-26, 2B.3).
            escape_layer = getattr(dock, '_foamcad_escape', None)
            if escape_layer is not None:
                escape_layer()
                return True
            revert = getattr(dock, '_foamcad_revert_field', None)
            field = focus if focus is not None else watched
            if revert is not None and dock.isAncestorOf(field) and revert(field):
                return True
            if _cancel_drag(dock):
                return True
            dock._foamcad_close()
            return True

    from . import event_dispatch  # noqa: PLC0415

    _ESCAPE_FILTER[0] = EscapeFilter(app)
    event_dispatch.install(app, _ESCAPE_FILTER[0], key_events)  # BUG-2662


def show_context_summary(tool_id: str, title: str = "", ask: str = ""):  # pragma: no cover - GUI
    """Show plan-defined contextual affordances when no exact form is active (*title*: the armed command's own
    name; D-B048-11: Fix All armed with nothing selected was titled by its family, "Options — Repair"). ``ask``:
    what the armed tool waits for ("Pick a face"), shown on the Target line in place of the generic "Pick a
    target" (M7 D-B038-6)."""
    dock = show_options(
        tool_id,
        title or tool_id,
        (),
        lambda _values: None,
        # BUG-4191: no value is named; Combine, Draft... have none, and their options open on the pick
        instructions=tr("Pick the target; the tool's options open on it, and Enter or Done applies them."),
        prompt=tr("Pick the target; the tool's options open on it."),
    )
    if dock is not None:
        dock._foamcad_context_summary = True
        dock._foamcad_apply_button.setEnabled(False)
        if ask:
            name_target(dock, ask)
        # BUG-3597/4177: a kept-open tool re-armed for a new pick after its commit (Pocket, Mirror...) keeps the
        # commit's report and its warnings (a void sealed inside the material); the bare prompt dropped them.
        report = _carried(tool_id, "", False)
        if report:
            dock._foamcad_status.setText(report)
    return dock


def toolmode_title(mode) -> str:
    """The armed mode's own name: its prompt's head ("Fix All" of "Fix All — pick the body to repair")."""
    return str(getattr(mode, "prompt", "") or "").split(" — ")[0].strip()


def _complete_armed_tool():  # pragma: no cover - GUI
    try:
        from .toolmode import complete
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from toolmode import complete
    return complete()


def toggle_options():  # pragma: no cover - GUI
    dock = _find()
    if dock is None:
        return show_context_summary(tr("Select"))
    dock.setVisible(not dock.isVisible())
    return dock


def active_tool() -> str:
    """The tool whose contextual surface is currently installed."""
    return _ACTIVE_TOOL[0]


def lifecycle_snapshot() -> dict:  # pragma: no cover - requires a GUI session
    """The shared tool lifecycle as one read-back record (C2-host).

    ``phase``: idle, targeting (armed or context summary, no form values yet) or
    editing (a form holds a captured target). ``preview``: toolmode.PREVIEW_*.
    Read-only; checks use it next to real input, never instead of it.
    """
    dock = _find()
    armed = lifecycle.armed()
    visible = dock is not None and dock.isVisible()
    summary = bool(visible and getattr(dock, '_foamcad_context_summary', False))
    if visible and not summary:
        phase = lifecycle.PHASE_EDITING
    elif armed is not None or summary:
        phase = lifecycle.PHASE_TARGETING
    else:
        phase = lifecycle.PHASE_IDLE
    state = getattr(dock, '_foamcad_preview_state', None) if dock is not None else None
    can_commit = getattr(dock, '_foamcad_can_commit', None) if dock is not None else None
    status = getattr(dock, '_foamcad_status', None) if dock is not None else None
    keep = getattr(dock, '_foamcad_keep_open', None) if dock is not None else None
    target = getattr(dock, '_foamcad_target', None) if dock is not None else None
    return {
        'phase': phase,
        'tool_id': getattr(dock, '_foamcad_tool_id', '') if visible else '',
        'armed': armed.tool_id if armed is not None else '',
        'preview': state() if state else lifecycle.PREVIEW_NONE,
        'can_commit': bool(can_commit()) if can_commit else False,
        'keep_open': bool(keep()) if keep else False,
        'status': status.text() if status is not None else '',
        'target': target() if callable(target) else str(target or ''),  # BUG-4632 tools set a fixed name
    }


__all__ = [
    "DOCK_NAME", "OptionField", "TOOL_SCHEMAS", "show_options",
    "show_context_summary", "toggle_options", "active_tool", "lifecycle_snapshot",
]
