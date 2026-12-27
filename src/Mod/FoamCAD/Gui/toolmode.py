# SPDX-License-Identifier: LGPL-2.1-or-later
"""Armed-tool state for the direct tools (R5 WP-H: P1-P4).

R5's thesis in one sentence: **SpaceClaim tools are modes you inhabit;
FoamCAD commands are transactions you fire.** Everything in this file exists
to close that one gap, and nothing else.

Before this module a direct command read the selection, applied once, and was
gone. Clicking Pull with nothing picked printed an error and left the user
where they started -- so the ribbon click had to come *after* the pick, every
time, for every face. Here a command with an empty selection **arms** instead
of refusing: the tool stays armed, the status prompt says what to pick, the
selection filter narrows to what the tool can actually consume, and each
qualifying pick re-applies it until Esc.

Four properties are the whole feature, and they are the four P-items:

  * **P1** the armed tool survives its own application, so five faces are five
    picks and no ribbon trips;
  * **P2** an empty selection arms rather than erroring, which is what lets a
    user pick *through* a tool;
  * **P3** the options form appears at arming, before the first pick, so the
    distance is set when the pick lands rather than after it;
  * **P4** Enter completes and Esc cancels-to-Select, in every tool, because
    that is the convention a user's hands learn first.

The split in this file is the same one `viewprovider.py` and `toolguides.py`
make, and for the same reason: the registry and the state machine are pure
functions of data, testable with no FoamCAD, no display and no event loop
(`Test/test_toolmode.py`), while the half that needs a live session -- the
event filter, the selection observer, the command re-fire -- is quarantined
below the ``# runtime`` divider and marked ``no cover``.

Architecture Contract 7: this file is Gui-side. It holds no geometry and
performs no edit. Arming a tool changes *presentation state*; the edit still
happens where it always did, inside the Facade command the button already
invoked.
"""

from __future__ import annotations

from dataclasses import dataclass
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr, trn
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr, trn  # type: ignore[no-redef]


#: Uniform completion and cancellation keys (P4). Named rather than inlined so
#: the probe asserts the convention rather than re-stating it.
KEY_COMPLETE = "Return"
KEY_CANCEL = "Escape"

#: The pick vocabulary. Deliberately the same five tokens `statusbar`'s GP7
#: selection filter already uses -- a tool that accepts exactly one of them can
#: hand it straight to `set_selection_filter`, and a second vocabulary would
#: mean translating between two spellings of "Face" forever.
KINDS = ("Body", "Component", "Face", "Edge", "Vertex")


@dataclass(frozen=True)
class ToolMode:
    """One tool's arming contract.

    `command` is the FoamCAD command name so a ribbon button maps onto a mode
    without a lookup table; `operation` is the Facade operation id so a command
    *instance* can find its own mode from `self.operation_id` without a reverse
    map and without importing the command modules.
    """

    tool_id: str
    command: str
    operation: str
    accepts: tuple[str, ...]
    prompt: str
    minimum: int = 1


def _mode(tool_id, command, operation, accepts, prompt, minimum=1):
    return ToolMode(tool_id, command, operation, accepts, prompt, minimum)


#: Every command whose first act is to read a viewport selection.
#:
#: The membership rule is mechanical, not editorial: a command belongs here if
#: and only if it reaches the selection through `_selected`, `_require_faces`
#: or `_selected_edges` -- those three are where P2's arming hook lives, so a
#: mode for anything else would be a promise nothing keeps. The headless test
#: asserts the correspondence in both directions.
TOOL_MODES: dict[str, ToolMode] = {name: mode for name, mode in (
    # ---- pull ------------------------------------------------------------
    ("FoamCAD_Pull", _mode(
        "Pull", "FoamCAD_Pull", "DIRECT.PULL.PLANAR", ("Face", "Edge"),
        "Pull — pick faces to offset along their normal, or edges to round or pull into a surface")),
    ("FoamCAD_PullRadius", _mode(
        "Pull", "FoamCAD_PullRadius", "DIRECT.PULL.CYLINDRICAL", ("Face",),
        "Pull Radius — pick cylindrical faces")),
    ("FoamCAD_DirectPullSketchRegion", _mode(
        "Pull", "FoamCAD_DirectPullSketchRegion", "DIRECT.PULL.SKETCH_REGION",
        ("Body",), "Pull Sketch Region — pick a closed sketch")),
    ("FoamCAD_DirectPullEdgeRound", _mode(
        "Pull", "FoamCAD_DirectPullEdgeRound", "DIRECT.PULL.EDGE_ROUND", ("Edge",),
        "Round Edge — pick the edges to round")),
    ("FoamCAD_DirectPullConical", _mode(
        "Pull", "FoamCAD_DirectPullConical", "DIRECT.PULL.CONICAL", ("Face",),
        "Conical Pull — pick the face to draft")),
    ("FoamCAD_DirectPullRevolve", _mode(
        "Pull", "FoamCAD_DirectPullRevolve", "DIRECT.PULL.REVOLVE", ("Face",),
        "Revolve Pull — pick the face to revolve")),
    ("FoamCAD_DirectPullSweep", _mode(
        "Pull", "FoamCAD_DirectPullSweep", "DIRECT.PULL.SWEEP",
        ("Face", "Body", "Edge"),
        "Sweep Pull — pick source face(s), then a path", 2)),
    ("FoamCAD_DirectPullUpTo", _mode(
        "Pull", "FoamCAD_DirectPullUpTo", "DIRECT.PULL.UP_TO", ("Face",),
        "Pull Up To — pick the source face, then the face to stop at", 2)),
    # ---- move ------------------------------------------------------------
    ("FoamCAD_MoveFace", _mode(
        "Move", "FoamCAD_MoveFace", "DIRECT.MOVE.FACE", ("Face",),
        # BUG-3908: what Move takes is said before the pick (a curved face is refused only once picked)
        "Move — pick planar faces, or the wall of a hole or boss; neighbours extend or trim")),
    ("FoamCAD_DirectMoveBody", _mode(
        "Move", "FoamCAD_DirectMoveBody", "DIRECT.MOVE.BODY", ("Body",),
        "Move Body — pick the body to place")),
    ("FoamCAD_DirectMoveComponent", _mode(
        "Move", "FoamCAD_DirectMoveComponent", "DIRECT.MOVE.COMPONENT", ("Component",),
        "Move Component — pick the component to place")),
    ("FoamCAD_OffsetFace", _mode(
        "Offset", "FoamCAD_OffsetFace", "DIRECT.OFFSET.FACE", ("Face",),
        "Offset Face — pick the faces to offset")),
    # ---- fill ------------------------------------------------------------
    ("FoamCAD_Fill", _mode(
        "Fill", "FoamCAD_Fill", "DIRECT.FILL.FACE_SET", ("Face",),
        "Fill — pick the faces to remove and cap")),
    ("FoamCAD_FillHole", _mode(
        "Fill", "FoamCAD_FillHole", "DIRECT.FILL.HOLE", ("Body", "Face"),
        "Fill Holes — pick the holes, or a body to fill every internal hole")),
    ("FoamCAD_FillRound", _mode(
        "Fill", "FoamCAD_FillRound", "DIRECT.FILL.ROUND", ("Face",),
        "Fill Round — pick the round to remove")),
    ("FoamCAD_DirectFillLoopPatch", _mode(
        "Fill", "FoamCAD_DirectFillLoopPatch", "DIRECT.FILL.LOOP_PATCH", ("Body",),
        "Patch Loop — pick the body carrying the open loop")),
    # ---- combine and split ----------------------------------------------
    ("FoamCAD_DirectCombineMerge", _mode(
        "Combine", "FoamCAD_DirectCombineMerge", "DIRECT.COMBINE.MERGE", ("Body",),
        "Merge — pick the surviving body, then the tool body", 2)),
    ("FoamCAD_DirectCombineSubtract", _mode(
        "Combine", "FoamCAD_DirectCombineSubtract", "DIRECT.COMBINE.SUBTRACT", ("Body",),
        "Subtract — pick the body to keep, then the body to remove", 2)),
    ("FoamCAD_DirectCombineIntersect", _mode(
        "Combine", "FoamCAD_DirectCombineIntersect", "DIRECT.COMBINE.INTERSECT", ("Body",),
        "Intersect — pick both bodies", 2)),
    ("FoamCAD_DirectSplitBody", _mode(  # BUG-3724: a face of another body is a cutter (its Cutter face box)
        "Split", "FoamCAD_DirectSplitBody", "DIRECT.SPLIT.BODY", ("Body", "Face"),
        "Split Body — pick the body, then the cutter", 2)),
    ("FoamCAD_DirectSplitFace", _mode(
        "Split", "FoamCAD_DirectSplitFace", "DIRECT.SPLIT.FACE", ("Body",),
        "Split Face — pick the body, then the cutter", 2)),
    ("FoamCAD_DirectImprint", _mode(
        "Split", "FoamCAD_DirectImprint", "DIRECT.IMPRINT", ("Body",),
        "Imprint — pick the body, then the body to imprint", 2)),
    # ---- repair and dress-up --------------------------------------------
    ("FoamCAD_DirectReplaceFace", _mode(
        "Replace", "FoamCAD_DirectReplaceFace", "DIRECT.REPLACE_FACE.ANALYTIC", ("Face",),
        "Replace Face — pick the face to replace analytically")),
    ("FoamCAD_DirectReplaceFaceNurbs", _mode(
        "Replace", "FoamCAD_DirectReplaceFaceNurbs", "DIRECT.REPLACE_FACE.NURBS", ("Face",),
        "Replace NURBS — pick the face to replace, then the replacement face", 2)),
    ("FoamCAD_DirectShell", _mode(
        "Shell", "FoamCAD_DirectShell", "DIRECT.SHELL", ("Face",),
        "Shell Faces — pick the faces to open")),
    ("FoamCAD_Draft", _mode(
        "Draft", "FoamCAD_Draft", "CAD.DRAFT", ("Face",),
        "Draft — pick the faces to taper")),
    # ---- modelling and repair tools that open a form on a pick (BUG-1551, BUG-1573) ----
    ("FoamCAD_Fillet", _mode(
        "Fillet", "FoamCAD_Fillet", "CAD.FILLET", ("Edge", "Face"),
        "Fillet — pick the edges to round (or the faces of a full round)")),
    ("FoamCAD_Chamfer", _mode(
        # PLAN-027 RP2 (BUG-3710): a face pick chamfers the face's edges, as Fillet does (BUG-3614)
        "Chamfer", "FoamCAD_Chamfer", "CAD.CHAMFER", ("Edge", "Face", "Vertex"),
        "Chamfer — pick the edges to cut (or a face: its edges), or the vertices of a corner chamfer")),
    ("FoamCAD_Pad", _mode(
        "Pad", "FoamCAD_Pad", "CAD.PAD", ("Body", "Face"),
        "Pad — pick the sketch (or its regions) to extrude")),
    ("FoamCAD_Pocket", _mode(
        "Pocket", "FoamCAD_Pocket", "CAD.POCKET", ("Body",),
        "Pocket — pick the solid, then the sketch profile to cut", 2)),
    ("FoamCAD_PrepFillHoles", _mode(
        "Repair", "FoamCAD_PrepFillHoles", "PREP.FILL_HOLES", ("Body",),
        "Fill All Holes — pick the body whose holes to close")),
    ("FoamCAD_PrepFixTopology", _mode(
        "Repair", "FoamCAD_PrepFixTopology", "PREP.FIX_TOPOLOGY", ("Body",),
        "Fix Topology — pick the body to repair")),
    ("FoamCAD_RepairFixAll", _mode(
        "Repair", "FoamCAD_RepairFixAll", "PREP.FIX", ("Body",),
        "Fix All — pick the body to repair")),
    ("FoamCAD_VolumeExtract", _mode(
        "Volume", "FoamCAD_VolumeExtract", "CFD.EXTRACT_INTERNAL", ("Body", "Face"),
        "Volume Extract — pick the walls that enclose the fluid")),
)}


#: Modes indexed by Facade operation id. A command instance knows its
#: `operation_id` and nothing else about how it was registered, and that is the
#: only handle the P2 hook has when it fires from inside `_selected`.
#:
#: Every operation here is distinct, and the headless test asserts it: two modes
#: sharing an operation would make one of them unreachable through the hook, and
#: a mode that never arms is worse than no mode at all because the plan claims
#: it does.
MODES_BY_OPERATION: dict[str, ToolMode] = {
    mode.operation: mode for mode in TOOL_MODES.values()
}


def mode_for(command: str):
    """The mode a command name arms, or None if the command is one-shot."""
    return TOOL_MODES.get(str(command or ""))


def mode_for_command(command: str, buttons=None):
    """BUG-4108: the mode *command* arms, also for a command with no `TOOL_MODES` row (Thicken): the mode its
    ribbon button's operation and label resolve to, as an empty selection arms it; None when no button runs it."""
    mode = mode_for(command)
    if mode is not None or not command:
        return mode
    if buttons is None:
        try:
            from .ribbon_spec import iter_buttons  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from ribbon_spec import iter_buttons  # type: ignore[no-redef]  # noqa: PLC0415
        buttons = [button for _tab, _group, button in iter_buttons()]
    button = next((b for b in buttons if getattr(b, "action", "") == command and getattr(b, "facade", "")), None)
    if button is None:
        return None
    return resolve_mode(button.facade, getattr(button, "label", ""), command=command, buttons=buttons)


def mode_for_operation(operation: str):
    """The mode a Facade operation arms, or None."""
    return MODES_BY_OPERATION.get(str(operation or ""))


# ---- arm-then-pick for every tool (PLAN-021 2C.2) ---------------------------
#
# `TOOL_MODES` is the reviewed table of tools with a pick contract and its own
# tests. Every other command that reads the selection arms too: a command can
# register its own contract (`register_mode`), and one with neither gets a
# generic prompt built from its title and the kinds it takes, so an empty
# selection is never a status-bar error. A mode is always the *command's own*:
# two commands sharing an operation (Move and Move with Relations) never arm
# each other (BUG-2342).

#: Contracts registered at run time by commands without a `TOOL_MODES` row.
_REGISTERED: dict[str, ToolMode] = {}
#: Registered commands whose first act is to open an exact-entry form, so a
#: ready selection may fire them (as `FORM_OPENING_COMMANDS`).
_REGISTERED_FORMS: set[str] = set()

_ARTICLES = {"Body": "a body", "Component": "a component", "Face": "a face",
             "Edge": "an edge", "Vertex": "a vertex"}


def tool_title(menu_text, fallback="") -> str:
    """A menu label as a prompt title: no accelerator ``&``, no trailing dots."""
    title = str(menu_text or "").replace("&", "").strip().rstrip(".\u2026").strip()
    return title or str(fallback or "")


def role_prompt(title, roles=(), accepts=KINDS, *, enter=True) -> str:
    """The status prompt of a tool waiting for its picks (2C.2).

    ``roles`` names each input in order (``("the profile", "the axis")``);
    without roles the prompt names the kinds the tool takes. The head before
    `` — `` is what `describe` keeps, so it is the tool's title.
    """
    roles = [str(role) for role in roles if role]
    if roles:
        what = ", then ".join(roles)
    else:
        kinds = [_ARTICLES.get(kind, kind.lower()) for kind in (accepts or KINDS)]
        what = kinds[0] if len(kinds) == 1 else ", ".join(kinds[:-1]) + " or " + kinds[-1]
    tail = ", then press Enter" if enter else ""
    return "%s — pick %s%s" % (tool_title(title, "Tool"), what, tail)


def armed_ask(prompt) -> str:
    """M7 D-B038-6: what an armed tool waits for, from its prompt ("Iso Curve — pick a face" -> "Pick a face"); the
    targeting panel's Target line shows it. Empty when the prompt names no pick."""
    if not str(prompt or "").partition(" — ")[2].lower().startswith("pick"):
        return ""
    tail = tr(prompt).partition(" — ")[2].split("  ·  ")[0].strip()
    return tail[:1].upper() + tail[1:]


def register_mode(command, operation, accepts=KINDS, prompt="", *, minimum=1,
                  tool_id="", roles=(), opens_form=False) -> ToolMode:
    """Give *command* its own arming contract without a `TOOL_MODES` row (2C.2).

    ``opens_form``: the command's first act is an exact-entry form, so a ready
    selection fires it; otherwise it fires on Enter. Registering again replaces
    the contract. A `TOOL_MODES` row always wins over a registration.
    """
    command = str(command or "")
    title = tool_title(tool_id, command)
    accepts = tuple(accepts or KINDS)
    mode = ToolMode(title, command, str(operation or ""), accepts,
                    prompt or role_prompt(title, roles, accepts, enter=not opens_form),
                    max(1, int(minimum or 1)))
    _REGISTERED[command] = mode
    if opens_form:
        _REGISTERED_FORMS.add(command)
    else:
        _REGISTERED_FORMS.discard(command)
    return mode


def opens_form(command) -> bool:
    """Whether a ready selection may fire *command* (it opens a form whose Done commits)."""
    return command in FORM_OPENING_COMMANDS or command in _REGISTERED_FORMS


def command_for(operation, menu_text="", buttons=None) -> str:
    """The ribbon command behind a command instance, from what it knows of itself.

    A command instance has its `operation_id` and `menu_text`, not its
    registered name. A ribbon control whose label and facade both match wins;
    otherwise the one control running that operation. Several and no label
    match, or none: ``""``.
    """
    operation = str(operation or "")
    if buttons is None:
        try:
            from .ribbon_spec import iter_buttons  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from ribbon_spec import iter_buttons  # type: ignore[no-redef]  # noqa: PLC0415
        buttons = [button for _tab, _group, button in iter_buttons()]
    title = tool_title(menu_text).lower()
    actions = []
    for button in buttons:
        action = getattr(button, "action", "")
        if not action or not operation or getattr(button, "facade", "") != operation:
            continue
        if title and tool_title(getattr(button, "label", "")).lower() == title:
            return action
        if action not in actions:
            actions.append(action)
    return actions[0] if len(actions) == 1 and not title else ""


def resolve_mode(operation, menu_text="", *, command="", accepts=None, minimum=1,
                 hint="", buttons=None):
    """The mode an empty selection arms for this command (2C.2), or None.

    1. the command's own `TOOL_MODES` row or registration;
    2. a command sharing another tool's operation gets *its own* mode with that
       tool's pick kinds, so it fires itself (BUG-2342);
    3. any other known command gets a generic prompt from its title and
       ``hint`` (the command's `selection_hint`, read as its input roles);
    4. a command that cannot be named keeps the operation's mode, as before.
    """
    operation = str(operation or "")
    command = str(command or "") or command_for(operation, menu_text, buttons)
    own = TOOL_MODES.get(command) or _REGISTERED.get(command) if command else None
    if own is not None:
        return own
    base = mode_for_operation(operation)
    if not command:
        return base
    title = tool_title(menu_text, base.tool_id if base else command)
    kinds = tuple(accepts) if accepts else (base.accepts if base else KINDS)
    roles = (str(hint).strip().rstrip("."),) if hint else ()  # "the solid, then the sketch profile"
    prompt = role_prompt(title, roles, kinds, enter=not opens_form(command))
    count = int(minimum or 0) or (base.minimum if base else 1)
    return ToolMode(title, command, operation, kinds, prompt, max(1, count))


def kind_of(subelement: str) -> str:
    """The pick kind a FoamCAD sub-element name denotes.

    An empty sub-element is the whole object, which the selection filter spells
    "Body"; anything else is named by its prefix. An unrecognised prefix is
    reported as-is rather than coerced, so a future sub-element type shows up in
    a prompt as itself instead of being silently filed under Body.
    """
    name = str(subelement or "")
    if not name:
        return "Body"
    for kind in ("Face", "Edge", "Vertex"):
        if name.startswith(kind):
            return kind
    return name


def kind_of_pick(obj, subelement="") -> str:
    """Classify an occurrence independently of the shape it displays."""
    if subelement:
        return kind_of(subelement)
    if getattr(obj, "TypeId", "") in ("App::Link", "Assembly::AssemblyLink"):
        return "Component"
    if getattr(obj, "TypeId", "") == "App::DocumentObjectGroup":  # BUG-004: a folder is not a body
        return "Folder"
    return "Body"


# BUG-2459: counted kind nouns, translated whole (never an English "s" suffix).
_COUNTED = {"Face": ("%d face", "%d faces"), "Edge": ("%d edge", "%d edges"),
            "Vertex": ("%d vertex", "%d vertices"), "Body": ("%d body", "%d bodies"),
            "Component": ("%d component", "%d components"), "Folder": ("%d folder", "%d folders"),
            "Dimension": ("%d dimension", "%d dimensions"), "Item": ("%d item", "%d items")}
_MORE = {"Face": ("%d more face", "%d more faces"), "Edge": ("%d more edge", "%d more edges"),
         "Vertex": ("%d more vertex", "%d more vertices"), "Body": ("%d more body", "%d more bodies"),
         "Component": ("%d more component", "%d more components"),
         "Entity": ("%d more entity", "%d more entities")}


def selection_summary(kinds) -> str:
    """The status-bar chip for a selection: `2 faces`, `3 bodies`, `4 items` (BUG-004)."""
    kinds = list(kinds)
    if not kinds:
        return tr("Nothing selected")
    kind = kinds[0] if len(set(kinds)) == 1 else "Item"  # i18n-ok: kind code
    if kind not in _COUNTED:  # a kind code with no counted phrase is shown as it is
        return "%d %s" % (len(kinds), kind.lower())  # i18n-ok: unknown kind code
    return trn(*_COUNTED[kind], len(kinds)) % len(kinds)


def accepts(mode: ToolMode, subelement: str) -> bool:
    """Whether *mode* can consume a pick of this sub-element."""
    return kind_of(subelement) in mode.accepts


def qualifying(mode: ToolMode, picks) -> tuple[str, ...]:
    """The subset of *picks* the tool can actually use."""
    return tuple(pick for pick in picks if accepts(mode, pick))


def ready(mode: ToolMode, picks) -> bool:
    """Whether the armed tool has enough qualifying picks to apply."""
    picks = tuple(picks)
    if len(picks) < mode.minimum or len(qualifying(mode, picks)) != len(picks):
        return False
    if mode.command in ("FoamCAD_Pull", "FoamCAD_FillHole"):
        return len({kind_of(pick) for pick in picks}) == 1
    return True


def filter_for(mode: ToolMode) -> str:
    """The GP7 selection filter to impose while *mode* is armed.

    A tool that takes exactly one kind narrows the filter to it, which is the
    parity behaviour: the tool decides what is pickable, so a stray edge click
    during a face tool is rejected at the source instead of producing a refusal
    two steps later. A tool that takes several kinds cannot narrow to one
    without lying, so it leaves the filter on Smart.
    """
    return mode.accepts[0] if len(mode.accepts) == 1 else "Smart"


def describe(mode: ToolMode, picks) -> str:
    """The status-bar prompt for an armed tool at this pick count (P2/P4).

    Always ends in the Enter/Esc convention, because P4's acceptance criterion
    is that the convention is *uniform* -- a tool that states it only sometimes
    has not taught it.
    """
    prompt = tr(mode.prompt)
    head = prompt.split(" — ")[0]
    have = len(qualifying(mode, picks))
    if have and not ready(mode, picks) and len(tuple(picks)) >= mode.minimum:
        return tr("%s — remove incompatible picks  ·  Esc to cancel") % head
    if have == 0:
        return tr("{prompt}  ·  Esc to cancel").format(prompt=prompt)
    if have < mode.minimum:
        missing = mode.minimum - have
        kind = mode.accepts[0] if len(mode.accepts) == 1 else "Entity"  # i18n-ok: kind code
        more = _MORE.get(kind, ("%d more " + kind.lower(), "%d more " + kind.lower() + "s"))  # i18n-ok: unknown
        return tr("{head} — pick {more}  ·  Esc to cancel").format(head=head, more=trn(*more, missing) % missing)
    return tr("%s — %d picked  ·  Enter to apply, Esc to cancel") % (head, have)


#: BUG-3710: a pick kind in words, for a refusal that names what was picked.
_PICK_WORDS = {"Face": "face", "Edge": "edge", "Vertex": "vertex", "Body": "whole body",
               "Component": "component", "Folder": "folder"}


def not_ready_reason(mode: ToolMode, picks) -> str:
    """BUG-3479 (W7-X17): why Enter / Done on an armed tool that is not `ready` applies nothing (it only
    re-announced the prompt, so it read as a silent no-op)."""
    head, _, ask = tr(mode.prompt).partition(" — ")
    have = len(qualifying(mode, picks))
    if have and len(tuple(picks)) >= mode.minimum:
        return tr("Not applied: remove the picks {head} cannot use").format(head=head)  # BUG-4188: uniform wording
    if have == 0 and tuple(picks):
        # BUG-3710: a pick the tool cannot use (a whole body for Chamfer) is named, not "nothing is picked"
        kinds = ", ".join(tr(_PICK_WORDS.get(kind, kind.lower())) for kind in dict.fromkeys(map(kind_of, picks)))
        return tr("Not applied: {head} cannot use the picked {kinds}; {ask}").format(
            head=head, kinds=kinds, ask=ask or tr("pick what it acts on first"))
    if have == 0:
        return tr("Not applied: nothing is picked for {head}; {ask}").format(
            head=head, ask=ask or tr("pick what it acts on first"))
    missing = mode.minimum - have
    kind = mode.accepts[0] if len(mode.accepts) == 1 else "Entity"  # i18n-ok: kind code
    more = _MORE.get(kind, ("%d more " + kind.lower(), "%d more " + kind.lower() + "s"))  # i18n-ok: unknown
    return tr("Not applied: {head} needs {more}").format(head=head, more=trn(*more, missing) % missing)


def has_options(tool_id: str) -> bool:
    """Whether the armed tool has a contextual schema to put on screen (P3).

    P3 says the options panel swaps content the instant a tool is armed. For a
    tool with no entry in the approved `TOOL_SCHEMAS` there is nothing to swap
    to: it arms with the targeting panel alone (BUG-4163; before, on the status
    prompt alone). `TOOL_SCHEMAS` is an approved shell
    contract asserted exactly by `Test/test_gui_shell.py`; widening it to make
    P3 look complete would be changing the spec to fit the report.

    `Test/test_toolmode.py` records which side of this line every modal tool
    falls on, so the gap is a stated number rather than a silence.
    """
    try:
        from .ribbon_spec import TOOL_SCHEMAS  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from ribbon_spec import TOOL_SCHEMAS  # type: ignore[no-redef]  # noqa: PLC0415

    return bool(TOOL_SCHEMAS.get(str(tool_id or ""), ()))


def modal_tools() -> tuple[str, ...]:
    """Distinct tool ids that have at least one armed command.

    This is the list P7 has to cover: every tool a user can inhabit needs a
    guide column, and the probe compares this against `toolguides.GUIDES`.
    """
    seen = []
    for mode in TOOL_MODES.values():
        if mode.tool_id not in seen:
            seen.append(mode.tool_id)
    return tuple(seen)


# ------------------------------------------------- C2-host: lifecycle contract
#
# PLAN-015 section 8.1, written once as pure functions so every host, every
# family check and the unit tests read the same rules (Plan/artifacts/
# plan015-W2-20261022/N9-10/C2-host.md is the prose).

#: Tool phases. Idle: no tool. Targeting: an armed tool waits for picks (no
#: form yet or a context summary). Editing: a form is open on a captured target.
PHASE_IDLE, PHASE_TARGETING, PHASE_EDITING = "idle", "targeting", "editing"
PHASES = (PHASE_IDLE, PHASE_TARGETING, PHASE_EDITING)

#: Preview sub-state while editing. ``none``: the tool has no preview or nothing
#: was asked yet. ``pending``: values changed or a job runs. ``ready``: the last
#: preview matches the values on screen. ``error``: it was refused or raised for
#: the values on screen. ``stale``: the model or the target changed under it.
PREVIEW_NONE, PREVIEW_PENDING, PREVIEW_READY = "none", "pending", "ready"
PREVIEW_ERROR, PREVIEW_STALE = "error", "stale"
PREVIEW_STATES = (PREVIEW_NONE, PREVIEW_PENDING, PREVIEW_READY, PREVIEW_ERROR, PREVIEW_STALE)

#: Preview states that bind the status line: a selection or target hint must
#: not replace them (BUG-1212 class), and Done is refused in them.
PREVIEW_BLOCKING = frozenset({PREVIEW_ERROR, PREVIEW_STALE})

#: D9 (owner, 2026-11-19; BUG-2960/3020): a popup or a modal dialog keeps its own Esc; otherwise one Esc
#: closes the tool. Typed text, a picking field and a pending value are part of the tool and go with it; an Esc
#: during a handle drag cancels only the drag, the next one closes the tool (BUG-4419, lead decision 2026-12-02).
#: Cancelling drops the preview and restores the native view; the undo stack is never touched.
ESCAPE_ORDER = ("popup", "modal", "drag", "tool")
#: Enter goes to the first owner that wants it; the tool commits only if none does.
ENTER_ORDER = ("popup", "modal", "pill", "button", "field", "tool")


def escape_owner(*, popup=False, modal=False, field_edit=False, dragging=False,
                 pending=False, tool_open=False) -> str:
    """Which layer a single Esc closes: popup, modal, drag or tool (D9).

    ``field_edit`` (typed text) and ``pending`` (a value not yet applied) are inside the tool: the same Esc drops
    them and closes it. ``dragging`` (an in-canvas handle drag): the Esc cancels only the drag and the next one
    closes the tool (BUG-4419). ``""`` when nothing owns the key.
    """
    if popup:
        return "popup"
    if modal:
        return "modal"
    if dragging:
        return "drag"
    return "tool" if (tool_open or field_edit or pending) else ""


def enter_owner(*, popup=False, modal=False, pill=False, focus="", tool_open=False) -> str:
    """Which owner an Enter reaches: popup, modal, pill, button, field or tool.

    ``pill``: an in-canvas dimension pill is visible (it owns Enter). ``focus``:
    ``"button"`` (a push button or check box has focus: Enter activates it, so a
    second commit is never queued), ``"text"`` (a field: Enter interprets its text
    and commits the tool once), anything else: the tool.
    """
    if popup:
        return "popup"
    if modal:
        return "modal"
    if pill:
        return "pill"
    if focus == "button":
        return "button"
    if focus == "text":
        return "field"
    return "tool" if tool_open else ""


def sent_to_unfocused_view(receiver_in_view, focus_in_view) -> bool:
    """BUG-4304: a key delivered to the 3D view while the keyboard is outside it (the form's field took the focus
    when it opened; the view takes keys sent to it unfocused, input_keys' ``target: view``). It is the view's key:
    Enter completes the armed tool. A form with an in-canvas handle caught it on the view; the many-body Pattern
    form has none (no preview), so the key went to the view and nothing committed."""
    return bool(receiver_in_view and not focus_in_view)


def armed_key_action(key, *, popup=False, modal=False, pill=False, focus="", form=False) -> str:
    """What the application key filter does with Esc or Enter while a tool is armed (PLAN-021 2B.3).

    ``key``: ``"escape"`` or ``"enter"``. ``focus``: as ``enter_owner``, plus ``"text_outside"`` for a
    text field that is not the tool's (tree rename, property editor). ``form``: the armed tool's options
    form is open and closes itself. Returns ``"pass"`` (the key's owner has it),
    ``"form_escape"`` (the form closes the tool, D9), ``"disarm"`` or ``"complete"``.
    """
    if key == "escape":
        if popup or modal or focus == "text_outside":
            return "pass"
        return "form_escape" if form else "disarm"
    owner = enter_owner(popup=popup, modal=modal, pill=pill,
                        focus="text" if focus == "text_outside" else focus, tool_open=True)
    return "complete" if owner == "tool" else "pass"


def commit_gate(preview_state, *, has_preview=True, in_flight=False, invalid=False, detail=""):
    """Whether Done may run now, and the plain reason when not.

    A refused or stale preview cannot be committed: the user corrects the values
    (which makes the preview pending again) or reopens the tool. A pending
    preview does not block: Done applies the values on screen and drops the job.
    A commit already in flight is refused so Enter plus OK is one commit.
    ``invalid`` (BUG-1630): a tool without a preview reported its own validation failure
    (``_foamcad_set_invalid``); Done is refused until a value changes, as for a refused preview.
    ``detail`` (BUG-3375): the preview's own refusal. It is the reason, so it comes first and whole; the generic
    "correct the values" line is only for a refusal without one (a repair with nothing to repair has no wrong value).
    """
    if in_flight:
        return False, tr("A commit is already running.")
    if invalid:
        if detail:  # W7-X24 (D9 C11): a second Done keeps the tool's own reason, not a generic line
            return False, tr("Not applied: {reason}").format(reason=refusal_reason(detail))
        return False, tr("These values were refused. Change a value to continue.")
    if has_preview and preview_state == PREVIEW_ERROR:
        if detail:
            return False, tr("Not applied: {reason}").format(reason=refusal_reason(detail))
        return False, tr("The preview was refused for these values. Correct them to continue.")
    if has_preview and preview_state == PREVIEW_STALE:
        return False, tr("The model or the target changed. Reopen this tool on the current geometry.")
    return True, ""


def refusal_reason(detail) -> str:
    """A preview refusal's text without its status code ("ROLLED_BACK: ...", "refused: ...", "Not applied: ...")
    and, PLAN-027 RW (BUG-3928), without an operation id or other internal words (``messages.user_text``)."""
    from foamcad.facade.messages import user_text  # noqa: PLC0415

    text = str(detail or "").strip()
    return user_text(text, sentence=False) or text


def preview_state_for(status) -> str:
    """The preview sub-state a lifecycle status value stands for.

    ``RUNNING``/``CANCELLED`` (a background job in flight, or one found stale and
    asked again): pending. ``FAILED``/``ROLLED_BACK``: error. Anything else the
    facade planned, previewed or skipped by policy: ready.
    """
    value = str(getattr(status, "value", status) or "")
    if value in ("RUNNING", "CANCELLED", "REQUESTED"):
        return PREVIEW_PENDING
    if value in ("FAILED", "ROLLED_BACK"):
        return PREVIEW_ERROR
    return PREVIEW_READY


def hint_allowed(preview_state) -> bool:
    """Whether a selection or target hint may be written to the status line."""
    return preview_state not in PREVIEW_BLOCKING


#: BUG-4266: keys that start a typed value (as ``manipulator.pill_takes_key`` and the options form take them).
VALUE_START_KEYS = "0123456789.-+"


def control_searches_values(items, editable=False) -> bool:
    """BUG-4420: whether a focused combo of a form uses value keys itself. An editable combo takes them as text, and
    a list whose entries start with one (a drawing Scale: 1:2, 2:1) finds its entry by them, as any combo's keyboard
    search does; such a combo keeps the key instead of handing it to the form's first value field (Base View's
    "1:2" typed on Scale went into Position X)."""
    return bool(editable) or any(str(item)[:1] in VALUE_START_KEYS for item in items if str(item))


def view_value_key_action(text, *, held=False, pill=False, canvas=False, tool_open=False, form=False,
                          control=False, keeps=False) -> str:
    """BUG-4266 (PLAN-026 defect 6): what a value key typed in the 3D view does while a tool is open.

    The stock single-key view accelerators (0-6: Isometric, Front, Top ...) took a digit typed before any pick,
    so typing "2.5" with Pull armed and nothing selected turned the camera. ``""``: not this rule (another key,
    Ctrl/Alt held, an in-canvas box owns typing, the focus is not the view, no tool open). ``"hold"``: the
    accelerator is held back and the open form takes the key (``options_host.view_value_key``). ``"hint"``: no
    value field to take it (no form, or the targeting form an armed tool shows before its pick): the key is
    consumed and the status says to pick first. ``form``: the open form shows a value field.
    BUG-4319: ``control``: the focus is on a combo, check box or button of the open form; the accelerator is held
    back too, and the form's first value field takes the key (else the control keeps it). The in-canvas box hears
    only the view, so a pill on screen (Hole's Diameter) does not take a key typed on the control (R14-A).
    BUG-4420: ``keeps``: that control uses the key itself (`control_searches_values`); ``"keep"``: the accelerator
    is held back and the control gets the key."""
    if not (text and len(text) == 1 and text in VALUE_START_KEYS) or held or not tool_open:
        return ""
    if control:
        return "keep" if keeps else "hold"
    if pill or not canvas:
        return ""
    return "hold" if form else "hint"


def typed_before_pick(mode) -> str:
    """BUG-4266: the status line for a value typed before the armed tool has its target."""
    head, _, ask = tr(mode.prompt).partition(" — ")
    return tr("{head}: {ask}, then type the value").format(head=head, ask=ask or tr("pick what it acts on first"))


def tool_key_blocked(*, focus_text=False, modal=False, popup=False, pill=False, editing=False) -> bool:
    """Typing guard: whether a bare tool key (P, M, F, ... Delete) must go to the focus.

    A text field, a modal dialog, a popup, a visible dimension pill and native
    edit mode own their keys. Printable keys typed into a field never start a tool.
    """
    return bool(focus_text or modal or popup or pill or editing)


# --------------------------------------------------------------- runtime
#
# Everything below needs a live FoamCAD GUI session. Imports are deferred, as
# in `viewprovider.py`, so the pure half above stays importable headless.

#: The armed mode, or None. A list because module-level rebinding from nested
#: scopes is exactly the pattern `statusbar` and `options_host` already use.
_ARMED = [None]
_ARMED_DOC = [None]     # G-N7: name of the document the armed tool was armed on
_DOC_OBSERVER = [None]
#: The selection filter in force before arming, restored on disarm.
_PRIOR_FILTER = ["Smart"]
#: Reentrancy guard: applying a tool changes the selection, and a selection
#: change is what re-fires the tool. Without this, one pick is an infinite loop.
_FIRING = [False]
#: Whether the last observed selection already satisfied the mode. The tool
#: fires on the *transition* into ready, not on every notification, so a command
#: that reflects its result back into the selection does not re-trigger itself.
_WAS_READY = [False]
_FILTER = [None]
_OBSERVER = [None]

# Only these commands are known to open an exact-entry form. An observer must
# never invoke a command whose Activated() writes geometry directly.
FORM_OPENING_COMMANDS = frozenset({
    "FoamCAD_Pull", "FoamCAD_PullRadius", "FoamCAD_DirectPullSketchRegion",
    "FoamCAD_DirectPullEdgeRound", "FoamCAD_DirectPullConical",
    "FoamCAD_DirectPullRevolve", "FoamCAD_DirectPullSweep",
    "FoamCAD_DirectPullUpTo", "FoamCAD_MoveFace",
    "FoamCAD_DirectMoveBody", "FoamCAD_DirectMoveComponent",
    "FoamCAD_OffsetFace", "FoamCAD_Fill", "FoamCAD_DirectCombineMerge",
    "FoamCAD_DirectReplaceFace", "FoamCAD_DirectReplaceFaceNurbs",
    "FoamCAD_DirectShell", "FoamCAD_Draft",
    # BUG-1551 / BUG-1573: each only opens a form whose Done commits
    "FoamCAD_Fillet", "FoamCAD_Chamfer", "FoamCAD_Pad", "FoamCAD_Pocket",
    "FoamCAD_PrepFillHoles", "FoamCAD_PrepFixTopology", "FoamCAD_RepairFixAll",
    "FoamCAD_VolumeExtract",
    # BUG-2407: each opens its form on a ready pick, as Move/Pull/Pad do (they waited for Enter before)
    "FoamCAD_Hole", "FoamCAD_DirectEditRelations", "FoamCAD_Rib", "FoamCAD_Wrap",
    # BUG-3376: armed with nothing picked, the pick opened no form and Enter applied the defaults unseen
    "FoamCAD_CurveIso", "FoamCAD_CurveMeshSection", "FoamCAD_Sketch3DEdit",
    # W7-X32b (BUG-3514): armed (A2-12), the face pick opened no form and only Enter went on; it only opens a form
    "FoamCAD_Dome",
    # PLAN-027 B (BUG-3964): Shell armed first, the face picks opened no form; it only opens its form
    "FoamCAD_Shell",
    # PLAN-027 B (BUG-3898): as BUG-3376; the pick showed no options and Enter applied hidden defaults
    "FoamCAD_SurfaceExtend", "FoamCAD_SurfaceDeleteFace",
    # BUG-3724: the body and cutter picks open the Split panel (Cutter face, Extend, Keep); Enter applied unseen
    "FoamCAD_DirectSplitBody", "FoamCAD_DirectSplitFace", "FoamCAD_DirectImprint",
})


def armed():
    """The currently armed mode, or None."""
    return _ARMED[0]


def _qt():  # pragma: no cover - GUI
    try:
        from PySide import QtCore, QtGui, QtWidgets  # noqa: PLC0415
    except ImportError:  # pragma: no cover - older FoamCAD shim
        from PySide import QtCore, QtGui  # type: ignore[no-redef]  # noqa: PLC0415

        QtWidgets = QtGui
    return QtCore, QtGui, QtWidgets


def _picks():  # pragma: no cover - GUI
    """Current selection as sub-element names, whole objects as an empty name."""
    import FoamGui  # noqa: PLC0415

    names = []
    for entry in FoamGui.Selection.getSelectionEx():
        subs = list(getattr(entry, "SubElementNames", ()) or ())
        names.extend(subs if subs else [kind_of_pick(entry.Object)])
    return names


def _has_required_entry_count(mode):  # pragma: no cover - GUI
    if mode.command not in ("FoamCAD_DirectPullSweep", "FoamCAD_DirectPullUpTo"):
        return True
    import FoamGui  # noqa: PLC0415
    if mode.command == "FoamCAD_DirectPullUpTo":
        # Source and target faces may lie on one body (TI-A-27).
        return len(_picks()) >= 2
    return len(FoamGui.Selection.getSelectionEx()) >= 2


def _statusbar():  # pragma: no cover - GUI
    try:
        from . import statusbar  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import statusbar  # type: ignore[no-redef]  # noqa: PLC0415
    return statusbar


def _announce(mode):  # pragma: no cover - GUI
    try:
        prompt = describe(mode, _picks())
        if not _has_required_entry_count(mode):
            prompt = tr("{prompt}  ·  Esc to cancel").format(prompt=tr(mode.prompt))
        _statusbar().set_tool_context(mode.tool_id, prompt, hint=True)
    except Exception:  # noqa: BLE001 - status furniture is supplementary
        pass


def _selection_filter():  # pragma: no cover - GUI
    try:
        return _statusbar().selection_filter()
    except Exception:  # noqa: BLE001
        return "Smart"


def _guides():  # pragma: no cover - GUI
    try:
        from . import toolguides  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import toolguides  # type: ignore[no-redef]  # noqa: PLC0415
    return toolguides


def arm(command, *, show_options=True):  # pragma: no cover - GUI
    """Arm the tool a command drives (P1, P2, P3).

    Returns the mode, or None when the command is one-shot -- in which case the
    caller carries on refusing exactly as it did before, because a command with
    no mode has no arming contract to fall back on.
    """
    import FoamApp  # noqa: PLC0415

    mode = command if isinstance(command, ToolMode) else mode_for(command)
    if mode is None:
        return None

    # The previous form may receive Close and Hide events during a switch.
    # Retire it as a replacement before publishing the next armed mode.
    try:
        from .options_host import _dispose_existing  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import _dispose_existing  # type: ignore[no-redef]  # noqa: PLC0415
    _dispose_existing()
    # W1-B2 sweep: a Draft tool still running ends first (Draft Line kept its panel and point callbacks
    # while Pull ran)
    try:
        from .commands_drafting import end_active_draft_tool  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from commands_drafting import end_active_draft_tool  # type: ignore[no-redef]  # noqa: PLC0415
    try:
        end_active_draft_tool()
    except Exception as exc:  # noqa: BLE001 - the FoamCAD tool arms whatever the Draft tool does
        FoamApp.Console.PrintLog("[FoamCAD] ending the Draft tool: %s\n" % exc)

    if _ARMED[0] is None:
        _PRIOR_FILTER[0] = _selection_filter()
    _ARMED[0] = mode
    active = getattr(FoamApp, "ActiveDocument", None)
    _ARMED_DOC[0] = active.Name if active is not None else None   # G-N7: the tool ends with this document
    _WAS_READY[0] = False
    note_tool(mode.command)
    _install_filter()
    _observe()
    _sync_greedy(mode, len(_picks()))

    try:
        _statusbar().set_selection_filter(filter_for(mode))
    except Exception:  # noqa: BLE001 - the tool arms with or without the chip
        pass

    # P3: the options form belongs to the *armed* tool, not to the applied one.
    # `show_context_summary` is the tool's own schema, so its variants are on
    # screen and choosable before the first pick lands rather than after it.
    # BUG-4163: a tool with no schema (Fillet, Pad, Draft...) shows the same targeting panel, as it already
    # does when it is kept open after a commit (D14, BUG-3934); armed from the ribbon it looked like nothing ran.
    if show_options:
        try:
            from .options_host import show_context_summary, toolmode_title  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from options_host import show_context_summary, toolmode_title  # type: ignore[no-redef]  # noqa: PLC0415
        try:
            show_context_summary(mode.tool_id, toolmode_title(mode), ask=armed_ask(mode.prompt))
        except Exception:  # noqa: BLE001 - arming must survive a missing schema
            pass

    # P7: the guide column belongs to the armed tool too. Routing this
    # through arming rather than through `show_options` is what gives the
    # five tools with no options schema -- Offset, Split, Replace, Shell,
    # Draft -- their sub-modes on screen; previously only the tools that
    # opened a form ever reached `show_tool_guides`.
    # BUG-4416: only when the user turned the column on (as `show_options` asks); shown regardless, it opened the
    # right dock area and narrowed the 3D view under the pointer between the arm and the first click.
    try:
        guides = _guides()
        if mode.tool_id in guides.GUIDES and guides.guides_enabled():
            guides.show_tool_guides(mode.tool_id)
        else:
            guides.hide_tool_guides()
    except Exception:  # noqa: BLE001 - the tool arms with or without guides
        pass

    _announce(mode)
    FoamApp.Console.PrintMessage(
        "[FoamCAD] %s armed — %s\n" % (mode.tool_id, describe(mode, _picks()))
    )
    return mode


def disarm(reason="", *, close_options=True):  # pragma: no cover - GUI
    """Return to Select (P4's Esc). Idempotent."""
    import FoamApp  # noqa: PLC0415

    mode = _ARMED[0]
    _ARMED[0] = None
    _WAS_READY[0] = False
    _sync_greedy(None, 0)
    if mode is None:
        return None
    if close_options:
        try:
            from .options_host import _dispose_existing  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from options_host import _dispose_existing  # type: ignore[no-redef]  # noqa: PLC0415
        _dispose_existing("cancel")  # Esc or Select: a pending value is dropped, not applied
    try:
        _statusbar().set_selection_filter(_PRIOR_FILTER[0])
    except Exception:  # noqa: BLE001
        pass
    try:
        _statusbar().set_tool_context("", "")
    except Exception:  # noqa: BLE001
        pass
    try:
        _guides().hide_tool_guides()
    except Exception:  # noqa: BLE001 - disarming must always complete
        pass
    if reason:
        FoamApp.Console.PrintMessage(
            "[FoamCAD] %s disarmed — %s\n" % (mode.tool_id, reason)
        )
    return mode


def fire(mode=None):  # pragma: no cover - GUI
    """Apply the armed tool once and stay armed (P1).

    The tool is *not* re-implemented here. This runs the same command the
    ribbon button runs, which reads the same selection and calls the same
    Facade operation -- persistence is a property of the state around the
    command, never of a second code path through it (3.5).
    """
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    mode = mode or _ARMED[0]
    if mode is None or _FIRING[0]:
        return None
    _FIRING[0] = True
    try:
        FoamGui.runCommand(mode.command)
    except Exception as exc:  # noqa: BLE001 - a refusal must not disarm the tool
        FoamApp.Console.PrintError("[FoamCAD] %s: %s\n" % (mode.tool_id, exc))
    finally:
        _FIRING[0] = False
    return mode


def applied(operation):  # pragma: no cover - GUI
    """OD-1: a tool with no form of its own (Shell, Draft) that ran once ends, unless a double click started it."""
    from .options_host import _find, stays_open  # noqa: PLC0415

    mode = _ARMED[0]
    if mode is not None and mode.operation == operation and not stays_open() and not is_own_form(_find(), mode):
        disarm("applied once")


class selection_quiet:
    """Selection churn inside this block is the tool's own, not a new pick.

    A preview clears and restores the selection around its private document
    (preview.show). Seen by the observer, the restore is a transition into
    ready, so an armed form-opening tool re-ran its command and rebuilt the
    form under the user's typing (BUG-1410).
    """

    def __enter__(self):
        self._prior, _FIRING[0] = _FIRING[0], True
        return self

    def __exit__(self, *_exc):
        _FIRING[0] = self._prior
        return False


def enter_call(dock):
    """What Enter calls on an open form: its Enter (D5: asks once before untouched defaults), else its apply."""
    return getattr(dock, "_foamcad_enter", None) or getattr(dock, "_foamcad_apply", None)


def is_own_form(dock, mode) -> bool:
    """Whether the open form `dock` is the armed `mode`'s own (its values are what Enter applies; not the targeting
    summary).

    BUG-4233/BUG-4234: a form names itself by its ``tool_id`` (the surface tools pass their class name,
    "SurfaceExtend", "SurfacePlanar") while the armed mode is named by the command's title ("Extend Surface",
    "Planar Surface"). Matched by tool id only, Enter with the focus on a combo or in the view re-ran the command,
    which rebuilt the form at its defaults and applied nothing; the form's title names it as well.
    BUG-4352: the mode's tool id is its family ("Offset" for Offset Face, whose form is "Pull" / "Offset Face"), so
    Enter in the view re-ran Offset Face and its preview instead of committing; the mode's own title (its prompt's
    head, "Offset Face") names it too.
    """
    if dock is None or mode is None or getattr(dock, "_foamcad_context_summary", False):
        return False
    names = {str(getattr(dock, "_foamcad_tool_id", "") or ""), tool_title(getattr(dock, "_foamcad_title", ""))}
    own = {str(mode.tool_id or ""), str(getattr(mode, "prompt", "") or "").split(" — ")[0].strip()}
    return bool(own & (names - {""}) - {""})


def complete():  # pragma: no cover - GUI
    """P4's Enter: apply what is on screen, then stay in the tool.

    When the tool's exact-entry form is open, Enter presses *its* Apply rather
    than re-running the command: the form holds values the user has typed, and
    re-running would discard them and rebuild it from defaults.
    """
    import FoamGui  # noqa: PLC0415

    mode = _ARMED[0]
    if mode is None:
        return None
    _, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    try:
        from .options_host import DOCK_NAME  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import DOCK_NAME  # type: ignore[no-redef]  # noqa: PLC0415
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME) if window else None
    apply = enter_call(dock)
    if not ready(mode, _picks()) or not _has_required_entry_count(mode):
        if not ready(mode, _picks()):
            _statusbar().user_error("[FoamCAD] %s\n" % not_ready_reason(mode, _picks()))  # BUG-3479: not silent
        _announce(mode)
        return mode
    if apply is not None and is_own_form(dock, mode):
        apply()
    else:
        before = dock
        fire(mode)
        # BUG-3372: a command that answers by opening its form (Iso Curve, Mesh Section) applied nothing, though
        # the prompt said "Enter to apply"; Enter applies the form it just opened at what it shows, one undo step.
        dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME) if window else None
        apply = enter_call(dock)
        if apply is not None and dock is not before and not getattr(dock, "_foamcad_context_summary", False):
            apply()
    _announce(mode)
    return mode


def selection_changed():  # pragma: no cover - GUI
    """Open a safe exact form on readiness; the form applies on Enter, Done or leaving (PLAN-021 2B)."""
    mode = _ARMED[0]
    if mode is None or _FIRING[0]:
        return None
    if armed_document_gone(_ARMED_DOC[0], _open_document_names()):
        # BUG-3518: the deferred G-N7 disarm has not run yet; the pick is in another document, so the tool ends
        # now rather than opening its form there and having the late disarm close that form
        return document_closed(_ARMED_DOC[0])
    picks = _picks()
    _sync_greedy(mode, len(picks))
    now = ready(mode, picks) and _has_required_entry_count(mode)
    was, _WAS_READY[0] = _WAS_READY[0], now
    _announce(mode)
    try:
        from .options_host import _find  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import _find  # type: ignore[no-redef]  # noqa: PLC0415
    dock = _find()
    if dock is not None and getattr(dock, "_foamcad_context_summary", False):
        dock._foamcad_apply_button.setEnabled(now)
    own_form = is_own_form(dock, mode)
    if refires_on_pick(now, was, opens_form(mode.command), own_form):
        return fire(mode)
    return None


def greedy_picking(minimum, count) -> bool:
    """BUG-2999: while an armed tool that takes two or more picks is still short of them, a plain click adds to
    the picks (as Ctrl+click does) instead of replacing the first one; the status line already asks for more."""
    return int(minimum or 1) >= 2 and int(count) < int(minimum)


_GREEDY = [False]  # FoamCAD turned greedy selection on and must turn it off again (BUG-2999)


def _sync_greedy(mode, count):  # pragma: no cover - GUI
    """Selection style for the armed tool (``greedy_picking``); restores the normal style only when FoamCAD set it."""
    import FoamGui  # noqa: PLC0415

    want = mode is not None and greedy_picking(mode.minimum, count)
    if want == _GREEDY[0]:
        return
    try:
        FoamGui.Selection.setSelectionStyle(1 if want else 0)
        _GREEDY[0] = want
    except Exception:  # noqa: BLE001 - picking still works with Ctrl+click
        pass


def refires_on_pick(now, was, opens, own_form_open) -> bool:
    """Whether a pick that makes the armed tool ready re-runs its command.

    Not while the tool's own form is open: that form commits its pending value on the old target first and
    then re-opens on the new pick (``next_pick``). Re-running here closed it first, dropping the typed value
    (round B, seen live on build 2: tool first, a typed 5 mm then a side-face click made no undo step).
    """
    return bool(now and not was and opens and not own_form_open)


def document_closed(name):
    """open-190 G-N7: the armed tool ends when the document it was armed on closes; its guide column and status
    chip went on showing (the next document's selection then drove a tool armed for a closed one)."""
    if _ARMED[0] is not None and name and name == _ARMED_DOC[0]:
        _ARMED_DOC[0] = None
        return disarm("its document was closed")
    return None


def document_deleting(name):
    """BUG-3518: the armed tool's pick rules (selection filter, greedy picking) end with its document at once; the
    rest of `document_closed` runs a turn later. A body selected in the next document before that turn was
    rejected by the closed document's Face filter (a7: Pattern after Draft opened on an empty selection)."""
    if _ARMED[0] is None or not name or name != _ARMED_DOC[0]:
        return False
    _sync_greedy(None, 0)
    try:
        _statusbar().set_selection_filter(_PRIOR_FILTER[0])
    except Exception:  # noqa: BLE001 - the late disarm restores it again
        pass
    return True


def armed_document_gone(armed_doc, open_names) -> bool:
    """BUG-3518: the document the tool was armed on (``_ARMED_DOC``) is no longer among *open_names*."""
    return bool(armed_doc) and armed_doc not in set(open_names or ())


def _open_document_names():  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    return list(FoamApp.listDocuments())


def _observe():  # pragma: no cover - GUI
    """Install the selection observer once (and the document observer that ends a tool with its document)."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    if _OBSERVER[0] is not None:
        return _OBSERVER[0]

    class ToolModeDocuments:
        def slotDeletedDocument(self, doc):  # noqa: N802 - FoamCAD API
            try:
                name = doc.Name
            except Exception:  # noqa: BLE001 - a half-deleted document: nothing to match
                return
            from PySide6 import QtCore  # noqa: PLC0415

            document_deleting(name)
            QtCore.QTimer.singleShot(0, lambda: document_closed(name))   # not inside the delete itself

    documents = ToolModeDocuments()
    FoamApp.addDocumentObserver(documents)
    _DOC_OBSERVER[0] = documents

    class ToolModeObserver:
        def addSelection(self, *_args):  # noqa: N802 - FoamCAD API
            selection_changed()

        def removeSelection(self, *_args):  # noqa: N802 - FoamCAD API
            selection_changed()

        def clearSelection(self, *_args):  # noqa: N802 - FoamCAD API
            selection_changed()

        def setSelection(self, *_args):  # noqa: N802 - FoamCAD API
            selection_changed()

    observer = ToolModeObserver()
    FoamGui.Selection.addObserver(observer)
    _OBSERVER[0] = observer
    return observer


def _in_viewport(widget):  # pragma: no cover - GUI
    while widget is not None:
        try:
            if "View3DInventor" in widget.metaObject().className():
                return True
            widget = widget.parentWidget()
        except Exception:
            return False
    return False


#: A5-28: the TechDraw page view's widget classes; Delete there runs FoamCAD_Delete (DRAWING.DELETE).
DRAWING_PAGE_CLASSES = ("TechDrawGui::QGVPage", "TechDrawGui::MDIViewPage")


def delete_key_surface(class_names) -> str:
    """Where a Delete key landed, from the class names of the widget and its parents (innermost first):
    ``"tree"``, ``"page"`` (a drawing page), ``"view"`` (the 3D view) or ``""`` (anywhere else)."""
    for name in class_names:
        name = str(name)
        if name == "Gui::TreeWidget":
            return "tree"
        if name in DRAWING_PAGE_CLASSES:
            return "page"
        if "View3DInventor" in name:
            return "view"
    return ""


def _class_chain(widget):  # pragma: no cover - GUI
    names = []
    while widget is not None:
        try:
            names.append(widget.metaObject().className())
            widget = widget.parentWidget()
        except Exception:  # noqa: BLE001 - a widget being deleted
            break
    return names


def focus_owns_enter(focus, dock, editor_types) -> bool:
    """True when Enter belongs to the focused editor, not to the open options form (PLAN-021, lane 3B).

    A text or spin editor outside the options dock (the in-place sketch dimension box, a stock on-view
    parameter box, the dimension pill) takes its own Enter; one inside the dock is the form's own field.
    """
    if focus is None or not isinstance(focus, editor_types):
        return False
    try:
        return not (dock is not None and (focus is dock or dock.isAncestorOf(focus)))
    except RuntimeError:  # a deleted dock: the editor keeps its key
        return True


def _editor_types(QtWidgets):  # pragma: no cover - GUI
    return (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)


def key_owner(watched, focus, editor_types):
    """BUG-4944: whose key this is: the editor it was sent to, else the focus. In an inactive window no widget has
    the focus, and a key sent to the in-place dimension box was then the open form's."""
    return watched if isinstance(watched, editor_types) else focus


def _commit_open_options(watched, event):  # pragma: no cover - GUI
    """Enter in the viewport commits a tool opened on a preselection (TI-F-007).

    A preselected tool opens its form without arming, so the armed-tool Enter
    above never sees it. A visible dimension pill owns Enter itself.
    """
    import FoamGui  # noqa: PLC0415

    QtCore, _, QtWidgets = _qt()
    if event.key() not in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
        return False
    if event.modifiers() & (QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier):
        return False
    if QtWidgets.QApplication.activeModalWidget() is not None:
        return False
    # BUG-3028: after a pick in the Structure tree the tree has the keyboard; its Enter commits the open tool
    # as the view's does (a rename editor in the tree is a text field and keeps its own Enter, below).
    # F-8-13: so does a drawing page after a click on the sheet.
    if not _in_viewport(watched) and delete_key_surface(_class_chain(watched)) not in ("tree", "page"):
        return False
    window = FoamGui.getMainWindow()
    if window is None:
        return False
    try:
        from .options_host import DOCK_NAME  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import DOCK_NAME  # type: ignore[no-redef]  # noqa: PLC0415
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME)
    apply = enter_call(dock)
    if apply is None or not dock.isVisible():
        return _commit_open_card(QtWidgets)
    editors = _editor_types(QtWidgets)
    if focus_owns_enter(key_owner(watched, QtWidgets.QApplication.focusWidget(), editors), dock, editors):
        return False
    if canvas_box_has_keys(QtWidgets):
        return False
    QtCore.QTimer.singleShot(0, apply)
    return True


def is_canvas_box(name) -> bool:
    """The in-canvas value boxes: the floating pill and the canvas labels (``FoamCADCanvasLabel_<field>``, lane
    2-B). Keys typed in either are the box's, never a tool shortcut or the form's Enter."""
    name = str(name or "")
    return name == "FoamCADFloatingPill" or name.startswith("FoamCADCanvasLabel_")


def in_shown_view(box) -> bool:  # pragma: no cover - GUI
    """F-14-3: whether an in-canvas *box* is in the view the user works in. A second window of the document hears its
    own keys; the box of the tool stays in the window the tool was opened in."""
    try:
        from .input_context import current_tab  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from input_context import current_tab  # type: ignore[no-redef]  # noqa: PLC0415
    _, _, QtWidgets = _qt()
    area = box.window().findChild(QtWidgets.QMdiArea)
    tab = current_tab(area) if area is not None and area.isAncestorOf(box) else None
    return tab is None or tab.isAncestorOf(box)


def canvas_box_has_keys(QtWidgets) -> bool:  # pragma: no cover - GUI
    """A floating pill is up, or the focus is in a canvas label: the box takes Enter and letters itself. A
    label stays on screen with its tool, so only one holding the focus counts."""
    if any(widget.objectName() == "FoamCADFloatingPill" and widget.isVisible() and in_shown_view(widget)
           for widget in QtWidgets.QApplication.allWidgets()):
        return True
    widget = QtWidgets.QApplication.focusWidget()
    while widget is not None:
        if str(widget.objectName()).startswith("FoamCADCanvasLabel_"):
            return True
        widget = widget.parentWidget()
    return False


def tool_dock_key(key, *, modifiers=False, popup=False, modal=False, options_open=False, where="") -> str:
    """What Esc or Enter does for an open tool dock (``panel.TOOL_DOCKS``; D9, BUG-2869/2993/2967):
    ``"escape"`` closes it, ``"commit"`` presses its commit button, ``""`` leaves the key alone. *where*: the
    key's receiver is ``"dock"`` (inside the tool dock), ``"view"``, ``"tree"``, ``"ribbon"`` (Esc only) or ``""``
    (anywhere else)."""
    if key not in ("escape", "enter") or modifiers or popup or modal or options_open:
        return ""
    if where == "ribbon":  # BUG-3154: the ribbon keeps the focus after its tile opened the tool; Esc still closes it
        return "escape" if key == "escape" else ""
    if where not in ("dock", "view", "tree"):
        return ""
    return "escape" if key == "escape" else "commit"


def _in_ribbon(widget):  # pragma: no cover - GUI
    while widget is not None:
        try:
            if widget.metaObject().className() == "RibbonScroll" or widget.objectName().startswith("FoamCADRibbon"):
                return True
            widget = widget.parentWidget()
        except Exception:  # noqa: BLE001 - a widget deleted under the key
            return False
    return False


def task_escape_forwards(*, task_open, where, popup=False, modal=False, options_open=False,
                         modifiers=False, editing=False) -> bool:
    """P24-W4CELLS-001 (D9): Esc in the Structure tree goes to the open stock task panel (Material, Placement...
    opened from the tree menu leave the focus in the tree, where Esc never reached the panel). A menu, a dialog,
    the Options form and the 3D view keep their own Esc.

    BUG-3382 (W7-X3): so does Esc on the ribbon, where a ribbon button that opened a task panel leaves the focus
    (Activate Assembly needed Cancel). Not while an object is in edit (a sketch, an active assembly): leaving the
    edit stays the view's Esc."""
    if where == "ribbon" and editing:
        return False
    return bool(task_open and where in ("tree", "ribbon") and not (popup or modal or options_open or modifiers))


def _task_escape(watched, event, override):  # pragma: no cover - GUI
    import FoamGui  # noqa: PLC0415

    QtCore, QtGui, QtWidgets = _qt()
    if event.key() != QtCore.Qt.Key_Escape:
        return False
    focus = QtWidgets.QApplication.focusWidget()
    if focus is None or watched is not focus:
        return False  # once, on the receiver of the key
    try:
        task_open = bool(FoamGui.Control.activeDialog())
        from .options_host import _find  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - no task control yet, or FoamCAD's flat module path
        return False
    options = _find()
    where = "tree" if delete_key_surface(_class_chain(watched)) == "tree" else ("ribbon" if _in_ribbon(watched) else "")
    try:
        editing = FoamGui.activeDocument() is not None and FoamGui.activeDocument().getInEdit() is not None
    except Exception:  # noqa: BLE001 - a document closing under the key
        editing = True
    if not task_escape_forwards(
            task_open=task_open, where=where,
            popup=QtWidgets.QApplication.activePopupWidget() is not None,
            modal=QtWidgets.QApplication.activeModalWidget() is not None,
            options_open=options is not None and options.isVisible(),
            modifiers=bool(event.modifiers() & ~QtCore.Qt.KeypadModifier), editing=editing):
        return False
    task_view = next((w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QWidget)
                      if w.metaObject().className() == "Gui::TaskView::TaskView"), None)
    if task_view is None:
        return False
    if override:
        event.accept()  # claim Esc before the tree's own shortcut
        return True
    QtWidgets.QApplication.sendEvent(task_view, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape,
                                                                QtCore.Qt.NoModifier))
    return True


def _tool_dock_key(watched, event, override):  # pragma: no cover - GUI
    QtCore, _, QtWidgets = _qt()
    key = {QtCore.Qt.Key_Escape: "escape", QtCore.Qt.Key_Return: "enter",
           QtCore.Qt.Key_Enter: "enter"}.get(event.key(), "")
    if not key:
        return False
    try:
        from . import panel  # noqa: PLC0415
        from .options_host import _find  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import panel  # type: ignore[no-redef]  # noqa: PLC0415
        from options_host import _find  # type: ignore[no-redef]  # noqa: PLC0415
    dock = panel.open_tool_dock()
    if dock is None:
        return False
    focus = QtWidgets.QApplication.focusWidget()
    if focus is not None and watched is not focus and not _in_viewport(watched):
        return False  # act once, on the receiver of the key (the 3D view takes keys sent to it unfocused)
    if key == "enter" and isinstance(focus, QtWidgets.QAbstractButton) and watched is focus:
        return False  # a focused button takes its own Enter
    if dock.isAncestorOf(watched) if isinstance(watched, QtWidgets.QWidget) else False:
        where = "dock"
    elif _in_viewport(watched):
        where = "view"
    else:
        where = "tree" if delete_key_surface(_class_chain(watched)) == "tree" else ""
        where = where or ("ribbon" if _in_ribbon(watched) else "")
    options = _find()
    action = tool_dock_key(
        key, modifiers=bool(event.modifiers() & (QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier
                                                 | QtCore.Qt.ControlModifier)),
        popup=QtWidgets.QApplication.activePopupWidget() is not None,
        modal=QtWidgets.QApplication.activeModalWidget() is not None,
        options_open=options is not None and options.isVisible(), where=where)
    if not action or (action == "commit" and not panel.has_commit_button(dock)):
        return False  # BUG-3320: a dock with no commit button leaves Enter alone
    if override:
        if action == "escape":
            event.accept()  # claim Esc before the view's or tree's own shortcut
            return True
        return False
    run = panel.escape_tool_dock if action == "escape" else panel.commit_tool_dock
    QtCore.QTimer.singleShot(0, lambda: run(dock))
    return True


def draft_escape_ends(still_running, same_command) -> bool:
    """BUG-2773: after Esc reached a stock Draft tool, the tool is ended when that same tool is still running
    (Draft Point and Draft Edit kept running with their panel open; D9: one Esc closes the tool)."""
    return bool(still_running and same_command)


def _draft_escape(watched, event):  # pragma: no cover - GUI
    """Esc with a stock Draft tool running: let Draft handle it, then end the tool if it is still the same one.
    Never consumes the key."""
    import FoamApp  # noqa: PLC0415

    QtCore, _, QtWidgets = _qt()
    if event.key() != QtCore.Qt.Key_Escape or event.modifiers() & ~QtCore.Qt.KeypadModifier:
        return
    if QtWidgets.QApplication.activePopupWidget() is not None or QtWidgets.QApplication.activeModalWidget() is not None:
        return
    focus = QtWidgets.QApplication.focusWidget()
    if focus is not None and watched is not focus:
        return  # once, on the receiver of the key
    command = getattr(FoamApp, "activeDraftCommand", None)
    if command is None:
        return

    def end_if_same():
        now = getattr(FoamApp, "activeDraftCommand", None)
        if not draft_escape_ends(now is not None, now is command):
            return
        try:
            from .commands_drafting import end_active_draft_tool  # noqa: PLC0415
            from .drafting_panels import drop_unfinished  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from commands_drafting import end_active_draft_tool  # type: ignore[no-redef]  # noqa: PLC0415
            from drafting_panels import drop_unfinished  # type: ignore[no-redef]  # noqa: PLC0415
        try:
            drop_unfinished(now)  # BUG-3356: Esc never commits a Polyline's points
            end_active_draft_tool()
        except Exception as exc:  # noqa: BLE001 - Esc must never raise into the event loop
            FoamApp.Console.PrintLog("[FoamCAD] Esc ending the Draft tool: %s\n" % exc)

    # after Draft's own Esc handling: this filter runs before the widget, so Draft's queued (0 ms) callbacks are
    # posted after ours; the second turn runs after them. BUG-3357: a 150 ms timer did not fire between key
    # presses sent back to back (an MCP client's Esc, ui_state, Esc), so Draft Edit and Trimex took 3-4 presses.
    QtCore.QTimer.singleShot(0, lambda: QtCore.QTimer.singleShot(0, end_if_same))


def escape_clears_selection(*, escape, modifiers, in_view, popup, modal, task_open, editing, draft_running,
                            selected, options_open=False) -> bool:
    """BUG-3615: Esc in the 3D view with nothing else to close clears the selection (Select is where Esc lands,
    A1-12; SpaceClaim's Esc drops the picks). A stale face or edge selection stayed highlighted and the next tool
    previewed on it. Every owner of its own Esc (a menu, a dialog, a task panel, an edit, a Draft tool) keeps it.

    BUG-3998: so does an open Options form. The in-canvas box is a child of the 3D view, so with the focus in it
    Esc counted as "in the view": it cleared the target, the form took the cleared selection for an empty click
    and committed the typed value (one undo step, the tool stayed open) instead of closing with nothing applied."""
    return bool(escape and not modifiers and in_view and selected
                and not (popup or modal or task_open or editing or draft_running or options_open))


def _clear_selection_escape(watched, event):  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    QtCore, _, QtWidgets = _qt()
    if event.key() != QtCore.Qt.Key_Escape:
        return False
    focus = QtWidgets.QApplication.focusWidget()
    if focus is not None and watched is not focus:
        return False  # once, on the receiver of the key
    try:
        doc = FoamGui.activeDocument()
        editing = doc is not None and doc.getInEdit() is not None
        task_open = bool(FoamGui.Control.activeDialog())
    except Exception:  # noqa: BLE001 - a document closing under the key
        return False
    try:
        from .options_host import _find  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import _find  # type: ignore[no-redef]  # noqa: PLC0415
    options = _find()
    if not escape_clears_selection(
            escape=True, modifiers=bool(event.modifiers() & ~QtCore.Qt.KeypadModifier), in_view=_in_viewport(watched),
            popup=QtWidgets.QApplication.activePopupWidget() is not None,
            modal=QtWidgets.QApplication.activeModalWidget() is not None, task_open=task_open, editing=editing,
            draft_running=getattr(FoamApp, "activeDraftCommand", None) is not None,
            selected=FoamGui.Selection.hasSelection(), options_open=options is not None and options.isVisible()):
        return False
    FoamGui.Selection.clearSelection()
    return True


def _commit_open_card(QtWidgets):  # pragma: no cover - GUI
    """BUG-3021: Enter with the 3D view focused commits an open assembly card (Mate, Place, ...), as it commits
    an open Options form. A text field outside the card keeps its Enter."""
    focus = QtWidgets.QApplication.focusWidget()
    if focus is not None and isinstance(focus, _editor_types(QtWidgets)) and not _in_viewport(focus):
        return False
    try:
        from . import assembly_card_host  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import assembly_card_host  # type: ignore[no-redef]  # noqa: PLC0415
    return assembly_card_host.commit_open_card()


def escape_closes_card(escape, popup, modal, options_open, in_main, editing) -> bool:
    """BUG-3209: whether an Esc closes the open assembly card: the main window holds the keyboard (the activation
    came back to it, not to the card), no menu, dialog or options form owns the key and no text field is edited."""
    return bool(escape and in_main and not (popup or modal or options_open or editing))


def _close_open_card(watched, event):  # pragma: no cover - GUI
    """BUG-3209: Esc with the main window holding the keyboard closes the open card, as Enter commits it."""
    import FoamGui  # noqa: PLC0415

    QtCore, _, QtWidgets = _qt()
    if event.modifiers() & ~QtCore.Qt.KeypadModifier:
        return False
    focus = QtWidgets.QApplication.focusWidget()
    receiver = focus if focus is not None else watched
    if watched is not receiver:
        return False  # once, on the receiver of the key
    window = FoamGui.getMainWindow()
    try:
        from .options_host import DOCK_NAME  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import DOCK_NAME  # type: ignore[no-redef]  # noqa: PLC0415
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME) if window is not None else None
    if not escape_closes_card(
            event.key() == QtCore.Qt.Key_Escape, QtWidgets.QApplication.activePopupWidget() is not None,
            QtWidgets.QApplication.activeModalWidget() is not None, dock is not None and dock.isVisible(),
            window is not None and isinstance(receiver, QtWidgets.QWidget) and receiver.window() is window,
            isinstance(focus, _editor_types(QtWidgets)) and not _in_viewport(focus)):
        return False
    try:
        from . import assembly_card_host  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        import assembly_card_host  # type: ignore[no-redef]  # noqa: PLC0415
    return assembly_card_host.close_open_card()


#: SpaceClaim's single-key tools (TI-F-012, D-04): the key reaches the command
#: only from the 3D view, outside sketch edit, where Sketcher's own P/D/S live.
#: None of these is a stock FoamCAD single-key accelerator (those are 0-6 and
#: Space). In the 3D view they win over stock two-key sequences that begin with
#: the same letter (S,B / S,F / C,S / X,S / F,S); the cheat-sheet can turn the
#: whole set off so those sequences and user-assigned keys apply again.
TOOL_KEYS = {
    "P": "FoamCAD_Pull", "M": "FoamCAD_MoveFace", "F": "FoamCAD_Fill",
    "C": "FoamCAD_DirectCombineMerge", "Q": "FoamCAD_Measure",
    "X": "FoamCAD_SectionPanel", "K": "FoamCAD_CreateSketch",
    "H": "FoamCAD_HideSelection", "I": "FoamCAD_IsolateSelection",
    "S": "FoamCAD_CommandSearch",
}
#: A4-16: the Shift layer of the single keys (SpaceClaim's Shift+H shows everything again).
SHIFT_TOOL_KEYS = {"H": "FoamCAD_ShowAll"}
#: A4-16: a key whose second press undoes the first -- I in an isolated document exits isolation.
TOGGLE_KEYS = {"FoamCAD_IsolateSelection": "FoamCAD_ExitIsolation"}


#: A1-12: the explicit Select state -- no tool armed. Esc (one layer at a time, ESCAPE_ORDER) ends in it.
SELECT = "Select"
#: A1-12: S stays Command Search. Select is not a key of its own: it is where Esc lands, so the two never
#: collide (SpaceClaim's S-for-Select is Esc here; a tool key from Select arms that tool).
SELECT_KEY = "Esc"


def state_name(mode=None) -> str:
    """The interaction state the status bar names: the armed tool's id, or ``SELECT``."""
    return str(getattr(mode, "tool_id", "") or "") or SELECT


def current_state(open_tool="") -> str:
    """A1-12: the armed tool's id, else the tool whose options form is open, else ``SELECT``.

    A tool opened on a selection (selection first) has a form but is not armed (round B, seen live).
    ``open_tool`` overrides the form lookup (unit tests).
    """
    if _ARMED[0] is not None:
        return state_name(_ARMED[0])
    if not open_tool:
        try:
            from .options_host import _ACTIVE_TOOL  # noqa: PLC0415
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from options_host import _ACTIVE_TOOL  # type: ignore[no-redef]  # noqa: PLC0415
        open_tool = _ACTIVE_TOOL[0]
    return str(open_tool or "") or SELECT


def key_table(include_select=False) -> dict:
    """Every viewport key as the cheat sheet writes it: "P", ..., "Shift+H".

    S is Command Search; Select is Esc (``SELECT_KEY``), added as ``{"Esc": "Select"}`` with
    ``include_select`` for the cheat sheet (A1-12).
    """
    table = dict(TOOL_KEYS)
    table.update({"Shift+" + key: name for key, name in SHIFT_TOOL_KEYS.items()})
    if include_select:
        table[SELECT_KEY] = SELECT
    return table


def viewport_key_command(letter, shift=False, isolated=False):
    """The command a letter key (with or without Shift) starts in the 3D view, or None."""
    name = (SHIFT_TOOL_KEYS if shift else TOOL_KEYS).get(str(letter or "").upper())
    return TOGGLE_KEYS.get(name, name) if isolated else name


def _isolated():  # pragma: no cover - GUI
    try:
        from .commands_ux import is_isolated
    except ImportError:  # pragma: no cover - flat path
        from commands_ux import is_isolated  # type: ignore[no-redef]
    return is_isolated()
#: Delete in the 3D view or the model tree deletes through CAD.DELETE
#: (BUG-032/033, BUG-049); outside sketch edit only, and FoamCAD_Delete hands
#: what it does not own to Std_Delete.
DELETE_KEY_COMMAND = "FoamCAD_Delete"
#: Shift+Delete also deletes the operands nothing else uses (CAD.DELETE operands=True).
DELETE_WITH_HISTORY_KEY_COMMAND = "FoamCAD_DeleteWithHistory"
#: BUG-2596: Ctrl+A in the 3D view and in the model tree is FoamCAD_SelectAll (Std_SelectAll with its count,
#: marked as the user's selection) instead of the viewer's or the tree's own select-all, which no open tool could
#: tell from a pick. In sketch edit Ctrl+A stays the Sketcher's select-all (every element of the sketch), reached
#: through Std_SelectAll's QAction, which marks it too.
SELECT_ALL_KEY_COMMAND = "FoamCAD_SelectAll"
#: Meta commands that "Repeat last tool" must never offer.
_NOT_REPEATABLE = frozenset({
    "FoamCAD_CommandSearch", "FoamCAD_KeyboardShortcuts", "FoamCAD_QuickStart",
    "FoamCAD_WhatsNew", "FoamCAD_RecentFiles", "FoamCAD_ProjectFiles", "FoamCAD_Samples",
    "FoamCAD_IsolateSelection", "FoamCAD_ExitIsolation",
})
_LAST_TOOL = [""]


def note_tool(action):
    """Remember a FoamCAD modeling tool the user started, for "Repeat" (D-05)."""
    action = str(action or "")
    if action not in _NOT_REPEATABLE and (mode_for(action) is not None
                                          or action in TOOL_KEYS.values()):
        _LAST_TOOL[0] = action
    return _LAST_TOOL[0]


def last_tool():
    return _LAST_TOOL[0]


def viewport_keys_enabled():  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415
    return FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").GetBool("ViewportKeys", True)


def assembly_in_edit(gui_doc) -> bool:
    """Whether an assembly is active, that is in edit (Activate assembly is setEdit on it); read as the stock
    UtilsAssembly.activeAssembly does, since the assembly's view provider in edit does not give its object."""
    from foamcad.cad.assembly_export import is_assembly  # noqa: PLC0415

    try:
        obj = gui_doc.ActiveView.getActiveObject("assembly")
        return is_assembly(obj) and bool(obj.ViewObject.isInEditMode())
    except (AttributeError, RuntimeError):  # no view, or a view (a drawing page) with no active objects
        return False


def _tool_key_command(watched, event):  # pragma: no cover - GUI
    """The command a bare tool key in the viewport starts, or None."""
    import FoamGui  # noqa: PLC0415

    QtCore, _, QtWidgets = _qt()
    try:
        if event.isAutoRepeat():
            return None
        modifiers = event.modifiers() & ~QtCore.Qt.KeypadModifier
        if event.key() == QtCore.Qt.Key_A and modifiers == QtCore.Qt.ControlModifier:
            name = SELECT_ALL_KEY_COMMAND
        elif event.key() == QtCore.Qt.Key_Delete:
            name = {QtCore.Qt.NoModifier: DELETE_KEY_COMMAND,
                    QtCore.Qt.ShiftModifier: DELETE_WITH_HISTORY_KEY_COMMAND}.get(modifiers)
            if _ARMED[0] is not None or isinstance(
                    watched, (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox)):
                return None
        elif modifiers not in (QtCore.Qt.NoModifier, QtCore.Qt.ShiftModifier):
            return None
        else:
            shift = modifiers == QtCore.Qt.ShiftModifier
            name = viewport_key_command(event.text(), shift)
            if name in TOGGLE_KEYS and _isolated():
                name = TOGGLE_KEYS[name]
    except (AttributeError, RuntimeError):
        return None
    if name is None or tool_key_blocked(
            focus_text=isinstance(QtWidgets.QApplication.focusWidget(), (
                QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox, QtWidgets.QTextEdit,
                QtWidgets.QPlainTextEdit)),
            modal=QtWidgets.QApplication.activeModalWidget() is not None,
            popup=QtWidgets.QApplication.activePopupWidget() is not None):
        return None  # the typing guard: a field, dialog or popup owns its keys
    if name in (DELETE_KEY_COMMAND, DELETE_WITH_HISTORY_KEY_COMMAND) and delete_key_surface(
            _class_chain(watched)) in ("tree", "page"):
        pass  # the tree's right-click Delete is FoamCAD's too (BUG-049); a drawing page's too (A5-28)
    elif name == SELECT_ALL_KEY_COMMAND and delete_key_surface(_class_chain(watched)) == "tree":
        pass  # BUG-2596: Ctrl+A in the model tree selects as the view's does, marked; not the tree's own select-all
    elif not _in_viewport(watched) or (name != SELECT_ALL_KEY_COMMAND and not viewport_keys_enabled()):
        return None  # the ViewportKeys preference is the single-letter tool keys; Ctrl+A is not one
    gui_doc = FoamGui.ActiveDocument
    if gui_doc is None or (gui_doc.getInEdit() is not None and not (
            name == DELETE_KEY_COMMAND and assembly_in_edit(gui_doc))):
        return None  # BUG-4729: an active assembly is in edit; Del there is still FoamCAD Delete's
    if canvas_box_has_keys(QtWidgets):
        return None
    return name


def _run_tool_key(watched, event):  # pragma: no cover - GUI
    """Start a tool from its single key; claim the key before any shortcut does.

    ShortcutOverride is accepted so a native sequence that begins with the
    same letter ("F, S") does not swallow it as a partial match.
    """
    import FoamGui  # noqa: PLC0415

    QtCore, _, _ = _qt()
    kind = event.type()
    if kind not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
        return False
    name = _tool_key_command(watched, event)
    if name is None:
        return False
    if kind == QtCore.QEvent.ShortcutOverride:
        event.accept()  # QShortcutMap reads the flag; the KeyPress follows
        return True
    note_tool(name)
    letter_key = name not in (DELETE_KEY_COMMAND, DELETE_WITH_HISTORY_KEY_COMMAND, SELECT_ALL_KEY_COMMAND)
    from .options_host import run_once  # noqa: PLC0415

    def start():
        from . import ribbon  # noqa: PLC0415

        if letter_key and not ribbon.action_availability(name)[0]:
            ribbon._explain_unavailable(name)  # PLAN-038 F-13-5: H and I with nothing selected said nothing
        else:
            run_once(name)

    QtCore.QTimer.singleShot(0, start)
    return True


def undo_redo_command(key, *, ctrl=False, shift=False, alt=False) -> str:
    """The stock command an undo/redo chord runs ("" for any other key): Ctrl+Z undo; Ctrl+Y and Ctrl+Shift+Z
    redo (BUG-3092: the second redo chord, as in SpaceClaim and SolidWorks)."""
    if not ctrl or alt:
        return ""
    key = str(key).upper()
    if key == "Z":
        return "Std_Redo" if shift else "Std_Undo"
    return "Std_Redo" if key == "Y" and not shift else ""


def stock_shortcut_fires(command_active, action_enabled, chord_is_stock) -> bool:
    """Whether the stock shortcut runs the chord itself. BUG-3108: after an undo the action's enabled state is
    refreshed by a 150 ms timer, so a fast Ctrl+Y met a disabled Redo action and was dropped; FoamCAD runs the
    command when it is active but its action is still disabled, or when the chord is not the stock one."""
    return bool(chord_is_stock and action_enabled) or not command_active


def field_keeps_chord(command, undo_available, redo_available) -> bool:
    """Whether a focused text field keeps an undo/redo chord for its own edit history. BUG-3515: after Done a
    D9-kept tool reopens its panel with focus in a freshly filled field that has nothing to undo, and Ctrl+Z
    there did nothing at all; a field with no history of its own passes the chord on to the document."""
    return bool(undo_available) if command == "Std_Undo" else bool(redo_available)


def _field_history(focus, QtWidgets):  # pragma: no cover - GUI
    """(undo, redo) available in the focused text field."""
    if isinstance(focus, (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
        document = focus.document()
        return document.isUndoAvailable(), document.isRedoAvailable()
    edit = focus if isinstance(focus, QtWidgets.QLineEdit) else focus.findChild(QtWidgets.QLineEdit)
    if edit is None:
        return True, True  # unknown: leave the chord to the field
    return edit.isUndoAvailable(), edit.isRedoAvailable()


_SWALLOW_KEY = [None]  # the KeyPress that follows a ShortcutOverride FoamCAD took (BUG-3108)


def _undo_redo_key(watched, event, override):  # pragma: no cover - GUI
    """BUG-3108 / BUG-3092: an undo or redo chord is never lost to a stale action state (see
    ``stock_shortcut_fires``). Text fields keep their own Ctrl+Z / Ctrl+Y."""
    import FoamGui  # noqa: PLC0415

    QtCore, QtGui, QtWidgets = _qt()
    key = event.key()
    if not override:
        if _SWALLOW_KEY[0] is not None and _SWALLOW_KEY[0] == (key, _flag(event.modifiers())):
            _SWALLOW_KEY[0] = None
            return True
        return False
    mods = event.modifiers()
    letter = {QtCore.Qt.Key_Z: "Z", QtCore.Qt.Key_Y: "Y"}.get(key, "")
    name = undo_redo_command(letter, ctrl=bool(mods & QtCore.Qt.ControlModifier),
                             shift=bool(mods & QtCore.Qt.ShiftModifier), alt=bool(mods & QtCore.Qt.AltModifier))
    if not name:
        return False
    app = QtWidgets.QApplication
    focus = app.focusWidget()
    if watched is not focus and focus is not None:
        return False  # act once, on the focus
    if app.activeModalWidget() is not None or app.activePopupWidget() is not None:
        return False
    text_field = isinstance(
        focus, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit, QtWidgets.QAbstractSpinBox))
    if text_field and field_keeps_chord(name, *_field_history(focus, QtWidgets)):
        return False
    command = FoamGui.Command.get(name)
    if command is None:
        return False
    try:
        active = bool(command.isActive())
        actions = command.getAction() or []
    except Exception:  # noqa: BLE001 - leave the chord to the stock shortcut
        return False
    chord = QtGui.QKeySequence(QtCore.QKeyCombination(mods, QtCore.Qt.Key(key)))
    stock = any(chord in action.shortcuts() for action in actions)
    enabled = any(action.isEnabled() for action in actions)
    if text_field and not active:
        return False
    if not text_field and stock_shortcut_fires(active, enabled, stock):
        return False  # a text field takes the stock chord's ShortcutOverride itself, so FoamCAD runs it there
    event.accept()
    _SWALLOW_KEY[0] = (key, _flag(mods))  # the KeyPress follows at once, in this same delivery

    def run():
        _SWALLOW_KEY[0] = None
        from . import native_tasks  # noqa: PLC0415 - NF-052: the one runCommand broker
        native_tasks.run_command(name)

    QtCore.QTimer.singleShot(0, run)
    return True


def _flag(value):  # pragma: no cover - GUI
    return int(getattr(value, "value", value))


def _install_filter():  # pragma: no cover - GUI
    """Install the application-wide Enter/Esc filter once (P4).

    Application-wide rather than viewport-only on purpose: while a tool is
    armed the user's hands are in the exact-entry form as often as in the
    viewport, and a convention that works in one and not the other is not a
    convention. The filter is inert whenever nothing is armed.
    """
    import FoamGui  # noqa: PLC0415

    if _FILTER[0] is not None:
        return _FILTER[0]
    QtCore, _, QtWidgets = _qt()
    window = FoamGui.getMainWindow()
    if window is None:
        return None

    key_events = (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress)

    class ToolKeyFilter(QtCore.QObject):
        def eventFilter(self, watched, event, kind=None):  # noqa: N802 - Qt API
            # BUG-2566: every event of the application passes here (thousands while a panel is built); only keys
            # mean anything below, so everything else leaves before any import or other lookup.
            kind = event.type() if kind is None else kind  # BUG-2662: the dispatcher passes the type it read
            if kind not in key_events:
                return False
            if _undo_redo_key(watched, event, kind == QtCore.QEvent.ShortcutOverride):
                return True
            if _run_tool_key(watched, event):
                return True
            if _ARMED[0] is None and _tool_dock_key(watched, event, kind == QtCore.QEvent.ShortcutOverride):
                return True
            if _ARMED[0] is None and kind == QtCore.QEvent.KeyPress:
                _draft_escape(watched, event)  # never consumes: before the task panel's Esc (BUG-3382) takes it
            if _ARMED[0] is None and _task_escape(watched, event, kind == QtCore.QEvent.ShortcutOverride):
                return True
            if _view_value_key(watched, event, kind == QtCore.QEvent.ShortcutOverride):
                return True
            if kind != QtCore.QEvent.KeyPress:
                return False
            if _ARMED[0] is None:
                return _commit_open_options(watched, event) or _close_open_card(watched, event) or (
                    _clear_selection_escape(watched, event))
            # A modal dialog owns its own keys: Esc there means "cancel this
            # dialog", not "cancel the tool", and stealing it would strand the
            # user inside a form they cannot leave.
            key = event.key()
            if key == QtCore.Qt.Key_Escape:
                name = "escape"
            elif key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                name = "enter"
            else:
                return False
            # PLAN-021 2B.3 (BUG-2343): the key goes to its innermost owner; Esc in an open form closes
            # one layer (typed text, pending value, then the tool), not the whole tool at once.
            dock, focus = _armed_form(), QtWidgets.QApplication.focusWidget()
            # The pill hears keys through the viewport only: with focus elsewhere (tree, window, nothing)
            # it never sees this Enter, so the tool completes (round B, r5 P4 on build 2).
            pill = _in_viewport(focus) and canvas_box_has_keys(QtWidgets)
            text_types = (QtWidgets.QLineEdit, QtWidgets.QTextEdit,
                          QtWidgets.QPlainTextEdit, QtWidgets.QAbstractSpinBox)
            if sent_to_unfocused_view(_in_viewport(watched), _in_viewport(focus)):
                kind = "canvas"  # BUG-4304: Enter sent to the view is the view's, wherever the keyboard is
            elif isinstance(focus, text_types):
                in_tool = (dock is not None and dock.isAncestorOf(focus)) or any(
                    is_canvas_box(w.objectName()) and w.isAncestorOf(focus)
                    for w in QtWidgets.QApplication.allWidgets())
                kind = "text" if in_tool else "text_outside"
            elif isinstance(focus, (QtWidgets.QPushButton, QtWidgets.QToolButton)):
                kind = "button"
            elif dock is not None and focus is not None and dock.isAncestorOf(focus):
                kind = "text"  # BUG-4233: a combo or check box of the form; its own filter applies the form
            else:
                kind = "canvas"
            action = armed_key_action(
                name, popup=QtWidgets.QApplication.activePopupWidget() is not None,
                modal=QtWidgets.QApplication.activeModalWidget() is not None,
                pill=pill, focus=kind, form=dock is not None)
            if action == "form_escape":
                dock._foamcad_escape()
            elif action == "disarm":
                disarm("Esc")
            elif action == "complete":
                complete()
            return action != "pass"

    from . import event_dispatch  # noqa: PLC0415

    key_filter = ToolKeyFilter(window)
    event_dispatch.install(QtWidgets.QApplication.instance(), key_filter, key_events)  # BUG-2662
    _FILTER[0] = key_filter
    keeper = _ViewActivationKeeper(window)
    _KEEPER[0] = keeper  # the dispatcher holds filters weakly
    event_dispatch.install(QtWidgets.QApplication.instance(), keeper, (QtCore.QEvent.ActivationChange,))
    return key_filter


#: BUG-3115: the last activation decisions of the keeper below, newest last (what a live check reads).
ACTIVATION_TRACE = []
_KEEPER = [None]


def view_activation_keeps_field(active, focus_visible, focus_in_views) -> bool:
    """BUG-3115: whether the keyboard goes back to the panel field that had it when the main window lost the
    activation. On re-activation the 3D view made itself the active sub-window and took the focus, so the typed
    digits went to the view and opened its value box (or no widget had the keyboard at all). Given back only when
    the window is active again, the field is still visible and the focus now sits in a view or nowhere (anything
    else the user did since is left alone)."""
    return bool(active and focus_visible and focus_in_views)


def activation_field(held, child_outside_views):
    """W7-X32 (BUG-3509): the panel field the keeper guards across a re-activation. A short deactivation (another
    window flashing in front) is often delivered after the window is already active again, so the keeper never
    sees it as a deactivation and holds nothing; the view then took the focus from the publish directory field.
    The field held at the deactivation wins, else the window's focus child when it sits outside the views."""
    return held if held is not None else child_outside_views


def _view_activation_keeper_class():  # pragma: no cover - GUI
    QtCore, _, QtWidgets = _qt()

    class ViewActivationKeeper(QtCore.QObject):
        """Remembers the panel field (outside the views) that had the keyboard when the window was deactivated
        and gives it back after the re-activation has run (BUG-3115)."""

        held = None

        def eventFilter(self, watched, event):  # noqa: N802 - Qt API
            # by class, not identity: the wrapper Qt hands the filter need not be the one parent() returns
            if not isinstance(watched, QtWidgets.QWidget) or not watched.inherits("Gui::MainWindow"):
                return False
            window = watched
            area = window.findChild(QtWidgets.QMdiArea)
            if not window.isActiveWindow():
                child = window.focusWidget()
                outside = child is not None and not (area is not None and area.isAncestorOf(child))
                self.held = child if outside else None
                ACTIVATION_TRACE.append("deactivated, focus child %s outside views %s" % (type(child).__name__, outside))
                return False
            child = window.focusWidget()
            outside = child is not None and not (area is not None and area.isAncestorOf(child))
            field, self.held = activation_field(self.held, child if outside else None), None
            ACTIVATION_TRACE.append("activated, held %s" % (type(field).__name__ if field is not None else None))
            if field is not None:
                QtCore.QTimer.singleShot(0, lambda: self.give_back(field, area))
            return False

        @staticmethod
        def give_back(field, area):
            try:
                focus = QtWidgets.QApplication.focusWidget()
                # BUG-5064: a text typed into an in-canvas box while FoamCAD was behind keeps the keyboard
                typed = isinstance(focus, QtWidgets.QLineEdit) and focus.isModified()
                keep = view_activation_keeps_field(field.window().isActiveWindow(), field.isVisible(),
                                                   focus is None or (area is not None and area.isAncestorOf(focus)
                                                                     and not typed))
                ACTIVATION_TRACE.append("give back %s (focus %s, active %s)" % (
                    keep, type(focus).__name__, field.window().isActiveWindow()))
                if keep:
                    field.setFocus(QtCore.Qt.ActiveWindowFocusReason)
            except RuntimeError:  # the field was deleted meanwhile
                pass

    return ViewActivationKeeper


def _ViewActivationKeeper(window):  # pragma: no cover - GUI  # noqa: N802 - a class built on first use
    return _view_activation_keeper_class()(window)


def _armed_form():  # pragma: no cover - GUI
    """The armed tool's open options form, when it closes its own Esc layers (PLAN-021 2B.3)."""
    import FoamGui  # noqa: PLC0415

    _, _, QtWidgets = _qt()
    try:
        from .options_host import DOCK_NAME  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import DOCK_NAME  # type: ignore[no-redef]  # noqa: PLC0415
    window = FoamGui.getMainWindow()
    dock = window.findChild(QtWidgets.QDockWidget, DOCK_NAME) if window else None
    if dock is None or not dock.isVisible() or getattr(dock, "_foamcad_escape", None) is None:
        return None
    return dock


def _view_value_key(watched, event, shortcut):  # pragma: no cover - GUI
    """BUG-4266: a value key typed in the view while a tool is open never reaches the 0-6 view accelerators."""
    text = event.text()
    if not (text and len(text) == 1 and text in VALUE_START_KEYS):
        return False
    QtCore, _, QtWidgets = _qt()
    text_types = _editor_types(QtWidgets)
    focus = key_owner(watched, QtWidgets.QApplication.focusWidget(), text_types)
    dock = _armed_form()
    if focus is None and dock is not None and isinstance(watched, QtWidgets.QWidget) and dock.isAncestorOf(watched):
        focus = watched  # BUG-4975: as key_owner, for a list or check box of the form in an inactive window
    control = (dock is not None and focus is not None and not isinstance(focus, text_types)
               and (dock.isAncestorOf(focus)  # BUG-4319: a combo, check box or button of the form
                    or _in_ribbon(focus)))  # BUG-5167: the ribbon may still hold the keyboard after its click
    has_field = getattr(dock, "_foamcad_has_value_field", None) if dock is not None else None
    keeps = (control and isinstance(focus, QtWidgets.QComboBox)  # BUG-4420: Scale's "1:2" searches the list
             and control_searches_values([focus.itemText(i) for i in range(focus.count())], focus.isEditable()))
    action = view_value_key_action(
        text, held=bool(event.modifiers() & (QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier)),
        pill=canvas_box_has_keys(QtWidgets),
        # BUG-4944: a value box in the view (the in-place dimension) keeps its digits, as it keeps its Enter
        canvas=focus is None or (_in_viewport(focus) and not isinstance(focus, text_types)),
        tool_open=_ARMED[0] is not None or dock is not None,
        # BUG-4266: the targeting form an armed tool shows before its pick has no value field to take the key
        form=bool(has_field()) if has_field is not None else dock is not None, control=control, keeps=keeps)
    if not action:
        return False
    if shortcut:
        event.accept()  # QShortcutMap reads the flag: no accelerator; the KeyPress follows
        return action == "hint"
    if action == "keep":
        return False  # BUG-4420: the combo searches its own entries with the key
    if action == "hold":
        if control:  # the key went to the control, not the view: the form moves it into its value field
            take = getattr(dock, "_foamcad_view_value_key", None)
            return bool(take is not None and take(event, control=True))
        return False  # the form's own view filter moves the key into its value field (BUG-3788)
    mode = _ARMED[0]
    if mode is not None:
        try:
            _statusbar().set_tool_context(mode.tool_id, typed_before_pick(mode), hint=True)
        except Exception:  # noqa: BLE001 - status furniture is supplementary
            pass
    return True


def pick_minimum(min_picks=0, required_selection=1) -> int:
    """How many picks an armed command waits for: its ``min_picks`` (Rib, Wrap: 2) when set, else its
    ``required_selection``, else one."""
    return max(1, int(min_picks or 0), int(required_selection or 0))


def short_of_picks(count, min_picks=0) -> bool:
    """True when a command with ``min_picks`` should arm and prompt rather than run on *count* picks. The
    default (0) is today's rule: only an empty selection arms."""
    return int(count) < max(1, int(min_picks or 0))


def arm_if_empty(operation, menu_text="", *, command="", accepts=None, minimum=1,
                 hint=""):  # pragma: no cover - GUI
    """P2's hook: arm the tool instead of refusing an empty selection.

    Called from the three places a command reads the selection. Returns True
    when the tool armed and the caller should return quietly; False only when
    the command cannot be named and has no mode (`resolve_mode`), in which case
    the caller prints its own error as before. Nothing about a *non-empty*
    selection changes.
    """
    mode = resolve_mode(operation, menu_text, command=command, accepts=accepts,
                        minimum=minimum, hint=hint)
    if mode is None:
        return False
    current = _ARMED[0]
    if current is not None and current.command == mode.command:
        # Already armed and still waiting for a pick. Re-announcing is the
        # honest response to a second click on the same button; re-arming would
        # rebuild the options form and discard what the user chose in it.
        _announce(current)
        return True
    return arm(mode) is not None


def replaces_armed(armed_command, command) -> bool:
    """BUG-3514: whether starting *command* ends the armed tool. Another tool's command replaces it, whether that
    command then opens, arms or refuses; the armed tool's own command (its re-fire, a second click) does not."""
    return bool(armed_command) and bool(command) and armed_command != command


def end_replaced_tool(command):  # pragma: no cover - GUI
    """BUG-3514: a tool command started while another tool is armed ends that tool first, as `arm` does on a
    switch: its form retires as a replacement and its pick filter goes back to the one before it. Before, a
    command that refused (Dome with no face picked) left the previous tool armed with its filter (Rib: whole
    bodies), so every later face pick arrived as a body."""
    current = _ARMED[0]
    if current is None or not replaces_armed(current.command, command):
        return None
    try:
        from .options_host import _dispose_existing  # noqa: PLC0415
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import _dispose_existing  # type: ignore[no-redef]  # noqa: PLC0415
    _dispose_existing()
    return disarm("%s started" % command, close_options=False)


def install_tool_mode():  # pragma: no cover - requires a GUI session
    """Bring the armed-tool machinery up with the rest of the GUI furniture."""
    _install_filter()
    _observe()
    return _FILTER[0]


__all__ = [
    "KEY_CANCEL", "KEY_COMPLETE", "KINDS", "MODES_BY_OPERATION", "TOOL_MODES",
    "ToolMode", "accepts", "arm", "arm_if_empty", "armed", "command_for", "complete", "end_replaced_tool", "field_keeps_chord",
    "SELECT", "SELECT_KEY", "current_state", "state_name",
    "delete_key_surface", "describe", "disarm", "filter_for", "fire", "focus_owns_enter", "has_options",
    "key_owner", "key_table",
    "viewport_key_command",
    "install_tool_mode", "kind_of",
    "modal_tools", "mode_for", "mode_for_operation", "not_ready_reason", "opens_form", "pick_minimum", "qualifying",
    "ready", "replaces_armed",
    "short_of_picks",
    "register_mode", "resolve_mode", "role_prompt", "selection_summary", "tool_title",
    "selection_changed",
]
