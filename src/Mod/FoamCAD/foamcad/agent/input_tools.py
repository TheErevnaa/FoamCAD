# SPDX-License-Identifier: LGPL-2.1-or-later
"""The GUI input MCP tools: `input_pointer`, `input_keys`, `input_probe`, `ui_state` (PLAN-023A).

They drive and read a live FoamCAD window with simulated Qt events sent to
FoamCAD's own widgets, never operating-system input, so several sessions can
run side by side and a person's own typing does not disturb them. They change
no model by themselves: no facade op and no revision of their own; whatever
the driven GUI tool commits is that tool's normal undo step. Each call is an
`INPUT` session event.

Off by default. A FoamCAD window serves them only when it was started with
the environment variable ``FOAMCAD_MCP_INPUT=1`` (the GUI host reads it when
a document's session starts), and the MCP server forwards them only when it
was started with it too (``Launch-FoamCAD-MCP.ps1 -AllowInput`` sets it for
the server and for a FoamCAD the launcher starts). Off, the tools are listed
but refused with ``details.reason == "input_disabled"``.

Controls where a person approves or reviews (the Agent Proposals panel,
named-region review decisions, the agent-access preference) are refused as
targets, so the tools cannot stand in for a human decision.

This module is pure: schemas, value checks and the blocked-target rule the
MCP layer and the GUI host share. `Gui/input_tools.py` applies them.
"""
from __future__ import annotations

import math
import os
import unicodedata
from typing import Any, Iterable, Mapping, NoReturn

from .errors import CadApiError, ErrorCode

#: The opt-in: "1" in the environment of the FoamCAD window and of the MCP server.
ENV = "FOAMCAD_MCP_INPUT"

ACTIONS = ("move", "click", "double_click", "press", "release", "drag", "scroll")
BUTTONS = ("left", "right", "middle")
MODIFIERS = ("ctrl", "shift", "alt")

#: Key names `input_keys` accepts (case-insensitive), as Qt names them; a single
#: printable character (a letter, digit or punctuation) is a key too.
KEY_NAMES = ("Escape", "Enter", "Return", "Tab", "Backtab", "Delete", "Backspace", "Insert", "Home", "End",
             "PageUp", "PageDown", "Up", "Down", "Left", "Right", "Space", *(f"F{n}" for n in range(1, 13)))
_KEY_ALIASES = {"esc": "Escape", "del": "Delete", "pgup": "PageUp", "pgdown": "PageDown"}

#: Milliseconds the call waits, by default, for its events to be delivered and handled.
DEFAULT_WAIT_MS = 2000

#: objectName -> why: widgets (and everything inside them) where a person approves or reviews.
BLOCKED_WIDGETS = {
    "FoamCADAgentProposals": "the Agent Proposals panel, where a person confirms or rejects an agent's proposal",
    "FoamCADRegionsReviewBanner": "the named-region review queue's Accept all, a human review decision",
    "FoamCADRegionsAcceptMapping": "Accept Mapping, a human review decision (SEM.REVIEW.RESOLVE)",
    "FoamCADRegionsRejectMapping": "Reject Mapping, a human review decision (SEM.REVIEW.RESOLVE)",
    "FoamCADRegionsReviewNote": "the reviewer note of a human review decision",
    "FoamCADPref_AgentSessionsAutomatic": "the preference that gives agents access to documents, a permission",
}

#: Menu entries (English text, without '&') that are human review decisions.
BLOCKED_ACTIONS = ("Accept mapping", "Reject mapping")

_POINT = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 3}
_WIDGET = {"type": "string", "description": "objectName of a widget anywhere in the FoamCAD window, its docks, "
                                            "panels and open dialogs or menus (ui_state lists the names it sees); "
                                            "the first visible match is used"}
_WAIT = {"type": "integer", "description": f"Milliseconds to wait for the events to be handled, 0..60000 (default "
                                          f"{DEFAULT_WAIT_MS}); an action that opens a menu or a dialog returns "
                                          "with completed=false and the menu or dialog named"}

#: (name, description, properties, required) rows appended to `mcp.TOOLS`.
TOOLS = [
    ("input_pointer", "Simulated mouse input to the attached live FoamCAD window (Qt events, not the OS mouse; off "
     "unless FoamCAD and the server were started with FOAMCAD_MCP_INPUT=1). Target: the 3D view (`point` [x, y] in "
     "view pixels, origin top-left, as ui_state's view size; or [x, y, z] a model point in mm projected to the "
     "view; the session document's view, brought to the front when another tab is shown: the result's "
     "view_document and raised_view say so; while the session document's drawing page is the tab in front, an "
     "[x, y] point is in that sheet's pixels, as ui_state's windows view_size, and goes to the sheet: the result's "
     "drawing_page says so), or a widget by objectName (`widget`, optional `point` [x, y] "
     "inside it, default the middle of what takes the click (a check box's box and text), or `item`: the text of a "
     "list/tree/table row, menu entry, tab, button or check box inside it, or the label of a field; "
     "several distinct buttons with that text are refused, each named by objectName). The reply's pressed.at is in the "
     "frame of `point` and `path` (the named widget, or view pixels); pressed.receiver_at is in the widget that took "
     "the press (a tree's viewport). `item` without `widget` picks an "
     "entry of the open popup menu or list, else a control of the open modal dialog (a Preferences page by its name "
     "in the page tree, a check box by its text; ui_state `modal` lists them); a control of a modal dialog named "
     "by `widget` or `item` is scrolled into view first. While a modal dialog is open a bare `point` is refused "
     "(outside_modal): name a control, or pass widget=<the dialog's objectName> with point in its own pixels. A right click on a widget also sends its context-menu event. Driven "
     "tools commit as the GUI does (one undo step each); this tool makes no revision of its own. Controls where a "
     "person approves or reviews are refused; native OS dialogs cannot be reached. With input enabled FoamCAD's own "
     "file dialogs are Qt dialogs (objectName FoamCADFileDialog: type a path into fileNameEdit and press Enter)",
     {"action": {"type": "string", "enum": list(ACTIONS),
                 "description": "click = move, press, release; drag = press at path[0], moves through path, "
                                "release at the end; press/release alone hold a button across calls"},
      "button": {"type": "string", "enum": list(BUTTONS), "description": "Default left"},
      "modifiers": {"type": "array", "items": {"type": "string", "enum": list(MODIFIERS)}},
      "point": {**_POINT, "description": "[x, y] pixels (3D view, or inside `widget`), or [x, y, z] mm (3D view)"},
      "path": {"type": "array", "items": _POINT, "minItems": 2, "maxItems": 50,
               "description": "drag: points in the frame of `point`; the first is pressed, the last released"},
      "steps": {"type": "integer", "description": "drag: mouse moves between consecutive path points, 1..100 "
                                                  "(default 8), so tools see the intermediate positions"},
      "delta": {"type": "integer", "description": "scroll: wheel notches -20..20, positive = away from the user"},
      "widget": _WIDGET,
      "item": {"type": "string", "description": "Text of the row, menu entry, tab or button to click (exact, "
                                                "case-insensitive), or a field by the label beside it; a tree row is "
                                                "scrolled to and its parents expanded"},
      "wait_ms": _WAIT},
     ("action",)),
    ("input_keys", "Simulated key input to the attached live FoamCAD window (Qt events, not the OS keyboard; off "
     "unless enabled as input_pointer). `text` is typed first, then each of `keys` is pressed and released in "
     "order. Keys go to the focused widget of the window (an open menu or dialog first), to the 3D view "
     "(target=view), to the focused control of the open modal dialog (target=modal: refused with reason no_modal "
     "when none is open, so they never reach the main window) or to a widget by objectName. Shortcuts (Ctrl+Z, Esc closing a tool) fire as for a real key "
     "press. Controls where a person approves or reviews are refused",
     {"keys": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 50,
               "description": "Key chords: optional Ctrl+ / Shift+ / Alt+ then a key name (" + ", ".join(KEY_NAMES[:17])
                              + ", F1..F12) or one character, e.g. Escape, Enter, Shift+Tab, Ctrl+Z, Ctrl+Shift+S, "
                                "Delete, A"},
      "text": {"type": "string", "description": "Characters to type, up to 2000; a line break is pressed as Return "
                                                "and a tab as Tab, as on a keyboard (no other control characters)"},
      "target": {"type": "string", "enum": ["focus", "view", "modal"], "description": "Default focus"},
      "widget": _WIDGET,
      "wait_ms": _WAIT},
     ()),
    ("input_probe", "Read what is under a point of the attached live FoamCAD window, without input: for a 3D view "
     "`point` the object, sub-element (FaceN/EdgeN/VertexN) and 3D point picked there, and the view pixel; for "
     "`window_point` [x, y] (main-window pixels) the widget there (objectName, class, text, its parents' "
     "objectNames); for `widget` its class, text and geometry in the window. Always reports the current "
     "preselection and selection; a view `point` also names the open tool's handle a press there would take "
     "(`view.handle`, an id of ui_state's `handles`, else null). A dragger in front (the Section View jack, a "
     "tool handle, a light gizmo's badge or grip: `name` light_gizmo) takes a click there: `view.blocked_by` names it, `hit` "
     "is null and the object is in `behind`. `view.drawing_page`: the session document's drawing page is in front, so "
     "an input_pointer click at that [x, y] goes to the sheet, not to this 3D view. "
     "In sketch edit `hit` is the sketch element a click takes (EdgeN, VertexN, ExternalEdgeN, ConstraintN, RootPoint, "
     "H_Axis/V_Axis; `hit.sketch_edit`)",
     {"point": {**_POINT, "description": "[x, y] view pixels or [x, y, z] mm (projected to the view)"},
      "window_point": {**_POINT, "maxItems": 2, "description": "[x, y] pixels in the main window, origin top-left"},
      "widget": _WIDGET},
     ()),
    ("ui_state", "Read the attached live FoamCAD window (with none attached, the server's window is read without "
     "attaching and the reply says `attached` false): active workbench, armed tool and edit mode, the open tool "
     "panel (or `panel`) with every field (objectName, label, kind, value, enabled, visible, and rect [x, y, w, h] "
     "in panel pixels, the part the panel's scroll viewport shows (`full_rect`: the whole field): click it with "
     "input_pointer widget=<panel objectName>; `in_view` false: the field is "
     "scrolled out of the panel and a click at its rect lands on what shows there, so scroll it in first or name "
     "the field's own objectName) and its `messages` (a refused "
     "value's note per field and the panel's status line: objectName, text), visible docks, open "
     "popup menus with their entries (text, enabled, checked), open dialogs (title, class, text, buttons; "
     "`blocked` when it is a human review), `modal`: the open modal dialog (objectName, title, `window_rect` in "
     "main-window pixels, `global_rect`, buttons, every field shown with rect in the dialog's own pixels as `frame` "
     "says, and for Preferences `pages`: each group's pages and the `current` [group, page]), null with none; status-bar text, focus, undo/redo, the document's `modified` mark "
     "(the tab's '*') and `documents` (every open document: name, label, modified, undo), active document, the 3D view "
     "size, and `handles`: every live in-canvas handle of the open tool (id, `option` = the panel field it "
     "drives, role linear|angle, value, `value_box` = the in-canvas box it is typed into, `pixel` [x, y] in view pixels to press, `grabbable` = a press there takes "
     "it, `inside`, `edge_on`, and `drag_path`: an input_pointer drag path that grows the value; linear handles "
     "add `increase` (screen direction) and `pixels_per_mm`). The panel's FoamCADHandleChooser combo picks which "
     "dimension carries the handle. `pill`: the floating value box (objectName, `value_box`, `visible`, `view_rect` "
     "[x, y, w, h] in view pixels, `global_rect` on the desktop, `inside_view`, the handle `anchor` and the edited "
     "body's `model_rect` [left, top, right, bottom] in view pixels, `dragged`), null with no tool box. `screenshot` saves a PNG of the whole window as seen (open menus and dialogs drawn on top) or of one "
     "widget (`screenshot_widget`). `windows`: the main window's tabs (3D views and drawing pages: title, "
     "objectName, class, `front`, and for a drawing page `view_size` [w, h], the frame of input_pointer's [x, y] "
     "`point` while it is in front); `activate_window` brings one to the front first, as clicking its tab does "
     "(a drawing page's objectName is the page's Name). Off unless enabled as input_pointer",
     {"panel": {"type": "string", "description": "objectName of a dock, panel or dialog to list the fields of; "
                                                 "default the open tool options panel or task panel"},
      "activate_window": {"type": "string", "description": "Title or objectName of a window tab (as `windows` "
                                                           "lists them) to bring to the front before the read"},
      "screenshot": {"type": "string", "description": "Absolute .png path to write"},
      "screenshot_widget": {"type": "string", "description": "objectName of the widget or dock to capture "
                                                             "instead of the whole window"}},
     ()),
]

INPUT_TOOLS = tuple(row[0] for row in TOOLS)


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the opt-in is set in *environ* (default this process's environment)."""
    return (os.environ if environ is None else environ).get(ENV, "") == "1"


def disabled_error(where: str) -> CadApiError:
    """The structured refusal of an input tool while the opt-in is off; *where* says which side is off."""
    return CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                       f"GUI input tools are off in {where}; start FoamCAD and the MCP server with "
                       f"{ENV}=1 (Launch-FoamCAD-MCP.ps1 -AllowInput) to use them",
                       retryable=False, details={"reason": "input_disabled", "where": where})


def blocked_error(why: str) -> CadApiError:
    return CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                       f"Refused: the target is {why}. Input tools never stand in for a person's decision",
                       retryable=False, details={"reason": "blocked_target", "why": why})


def plain_text(text: str) -> str:
    """Menu or button text as compared: no '&' mnemonic, no trailing "...", case-folded."""
    return text.replace("&", "").strip().rstrip(".").strip().casefold()


def blocked(names: Iterable[str], actions: Iterable[str] = (), translated: Iterable[str] = ()) -> str:
    """Why a target is refused, or "".

    *names* are the objectNames of the target widget and its parents (and of
    the active modal dialog); *actions* are menu entry texts the event can
    trigger; *translated* are `BLOCKED_ACTIONS` in the interface language.
    """
    for name in names:
        if name in BLOCKED_WIDGETS:
            return BLOCKED_WIDGETS[name]
    refused = {plain_text(text) for text in (*BLOCKED_ACTIONS, *translated)}
    for text in actions:
        if plain_text(text) in refused:
            return f"the menu entry {text.replace('&', '')!r}, a human review decision (SEM.REVIEW.RESOLVE)"
    return ""


#: BUG-4404: the longest widget or message text the input tools return whole; far above any refusal FoamCAD shows.
TEXT_LIMIT = 4000


def clip_text(text: str, limit: int = TEXT_LIMIT) -> str:
    """*text* whole up to *limit* characters; a longer one is cut there and says so with its full length (BUG-4404:
    ui_state and input_probe cut refusals at 500 / 200 characters without a mark, hiding their end)."""
    if len(text) <= limit:
        return text
    return f"{text[:limit]}... [clipped: {len(text)} characters in all]"


#: Characters of `text` that are keys, not text: a line break is Return (CR LF is one), a tab is Tab (BUG-2917).
TEXT_KEYS = {"\n": "Return", "\r": "Return", "\t": "Tab"}


def text_runs(text: str) -> list[tuple[str, str]]:
    """`input_keys` *text* as ("text", characters) and ("key", key name) parts, in order (BUG-2917).

    A line break typed into a multi-line field is the Return key on a keyboard; sending it as a character
    aborted FoamCAD (QTest has no key for it).
    """
    runs: list[tuple[str, str]] = []
    chars: list[str] = []
    for char in text.replace("\r\n", "\n"):
        if char in TEXT_KEYS:
            if chars:
                runs.append(("text", "".join(chars)))
                chars = []
            runs.append(("key", TEXT_KEYS[char]))
        else:
            chars.append(char)
    if chars:
        runs.append(("text", "".join(chars)))
    return runs


def parse_chord(chord: Any) -> tuple[tuple[str, ...], str]:
    """'Ctrl+Shift+S' -> (('ctrl', 'shift'), 'S'); a key name is returned as Qt names it."""
    if not isinstance(chord, str) or not chord:
        _refuse("each key must be a non-empty string such as 'Escape' or 'Ctrl+Z'")
    if chord == "+":
        mods, key = [], "+"
    elif chord.endswith("++"):  # 'Ctrl++' is Ctrl and the plus key
        mods, key = chord[:-2].split("+"), "+"
    else:
        *mods, key = chord.split("+")
    modifiers = []
    for mod in mods:
        if mod.strip().lower() not in MODIFIERS:
            _refuse(f"{chord!r}: {mod!r} is not a modifier; use Ctrl, Shift or Alt")
        modifiers.append(mod.strip().lower())
    lowered = key.strip().lower()
    if lowered in _KEY_ALIASES:
        return tuple(modifiers), _KEY_ALIASES[lowered]
    for known in KEY_NAMES:
        if known.lower() == lowered:
            return tuple(modifiers), known
    if len(key) == 1 and key.isprintable():
        return tuple(modifiers), key
    _refuse(f"{chord!r}: unknown key {key!r}; use one of {', '.join(KEY_NAMES)} or a single character")


def _refuse(text: str) -> NoReturn:
    raise CadApiError(ErrorCode.INVALID_INPUT, text)


def _point(value: Any, key: str, dims: tuple[int, ...] = (2, 3)) -> None:
    if not (isinstance(value, list) and len(value) in dims and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value)):
        _refuse(f"{key} must be {' or '.join(f'{d} numbers' for d in dims)}")
    if len(value) == 2 and not all(-1e5 <= v <= 1e5 for v in value):
        _refuse(f"{key} pixels must be within -100000..100000")


def _integer(args: dict, key: str, low: int, high: int) -> None:
    if key in args and not (isinstance(args[key], int) and not isinstance(args[key], bool)
                            and low <= args[key] <= high):
        _refuse(f"{key} must be an integer in {low}..{high}")


def _name(args: dict, key: str) -> None:
    if key in args and not (isinstance(args[key], str) and args[key].strip()):
        _refuse(f"{key} must be a non-empty string")


def validate(tool: str, args: Any) -> dict:
    """Refuse a call the GUI could only half-honour, naming why; returns `args`."""
    if tool not in INPUT_TOOLS:
        _refuse(f"unknown input tool {tool!r}; expected one of {', '.join(INPUT_TOOLS)}")
    row = next(r for r in TOOLS if r[0] == tool)
    if not isinstance(args, dict):
        _refuse(f"{tool} arguments must be an object")
    unknown = sorted(set(args) - set(row[2]))
    if unknown:
        _refuse(f"{tool} does not accept {', '.join(unknown)}; it takes {', '.join(row[2])}")
    for key, spec in row[2].items():
        if key in args and "enum" in spec and args[key] not in spec["enum"]:
            _refuse(f"{key} must be one of {', '.join(spec['enum'])}")
    missing = [key for key in row[3] if key not in args]
    if missing:
        _refuse(f"{tool} needs {', '.join(missing)}")
    for key in ("widget", "item", "panel", "screenshot_widget"):
        _name(args, key)
    _integer(args, "wait_ms", 0, 60000)
    if tool == "input_pointer":
        action = args["action"]
        if "modifiers" in args and not (isinstance(args["modifiers"], list)
                                        and all(m in MODIFIERS for m in args["modifiers"])):
            _refuse(f"modifiers must be a list of {', '.join(MODIFIERS)}")
        if "point" in args:
            _point(args["point"], "point")
        if action == "drag":
            path = args.get("path")
            if not isinstance(path, list) or not 2 <= len(path) <= 50:
                _refuse("drag needs path: 2..50 points")
            for index, point in enumerate(path):
                _point(point, f"path[{index}]")
            if len({len(point) for point in path}) > 1:
                _refuse("path points must all be [x, y] or all be [x, y, z]")
            clash = [key for key in ("point", "item", "delta") if key in args]
            if clash:
                _refuse(f"drag follows path; do not also pass {', '.join(clash)}")
        else:
            for key in ("path", "steps"):
                if key in args:
                    _refuse(f"{key} is for action=drag")
        _integer(args, "steps", 1, 100)
        if action == "scroll":
            _integer(args, "delta", -20, 20)
            if not args.get("delta"):
                _refuse("scroll needs delta: wheel notches -20..20, not 0")
            if "button" in args:
                _refuse("scroll takes no button")
        elif "delta" in args:
            _refuse("delta is for action=scroll")
        if action == "move" and "button" in args:
            _refuse("move takes no button (a button held by an earlier press stays held)")
        if "item" in args and "point" in args:
            _refuse("Pass item (a row, entry, tab or button by text) or point, not both")
        if "item" in args and action in ("drag", "scroll"):
            _refuse(f"item is not used with action={action}")
        if not {"point", "path", "widget", "item"} & set(args):
            _refuse("Name the target: point (3D view), widget, item (in the open menu, list or modal dialog) or path (drag)")
        three = len(args["point"]) == 3 if "point" in args else (
            "path" in args and len(args["path"][0]) == 3)
        if three and "widget" in args:
            _refuse("[x, y, z] model points are for the 3D view; inside a widget use [x, y] pixels")
    elif tool == "input_keys":
        if "keys" not in args and "text" not in args:
            _refuse("input_keys needs keys and/or text")
        if "keys" in args:
            if not isinstance(args["keys"], list) or not 1 <= len(args["keys"]) <= 50:
                _refuse("keys must list 1..50 key chords")
            for chord in args["keys"]:
                parse_chord(chord)
        if "text" in args and not (isinstance(args["text"], str) and args["text"] and len(args["text"]) <= 2000):
            _refuse("text must be 1..2000 characters")
        if "text" in args:
            control = sorted({f"U+{ord(c):04X}" for c in args["text"]
                              if unicodedata.category(c) in ("Cc", "Cs") and c not in TEXT_KEYS})
            if control:
                _refuse(f"text holds control characters ({', '.join(control)}); line breaks and tabs are typed "
                        "as Return and Tab, other keys go in keys (e.g. keys=['Escape'])")
        if "widget" in args and "target" in args:
            _refuse("Pass target or widget, not both")
    elif tool == "input_probe":
        if "point" in args:
            _point(args["point"], "point")
        if "window_point" in args:
            _point(args["window_point"], "window_point", (2,))
    elif tool == "ui_state":
        if "screenshot" in args:
            path = args["screenshot"]
            if not (isinstance(path, str) and os.path.isabs(path) and path.lower().endswith(".png")):
                _refuse("screenshot must be an absolute .png path")
        if "screenshot_widget" in args and "screenshot" not in args:
            _refuse("screenshot_widget names what to capture; pass screenshot (the .png path) too")
        if "activate_window" in args and not (isinstance(args["activate_window"], str)
                                              and args["activate_window"].strip()):
            _refuse("activate_window names a window tab: its title or objectName, as ui_state lists in windows")
    return args


__all__ = ["ACTIONS", "BLOCKED_ACTIONS", "BLOCKED_WIDGETS", "BUTTONS", "DEFAULT_WAIT_MS", "ENV", "INPUT_TOOLS",
           "KEY_NAMES", "MODIFIERS", "TEXT_KEYS", "TEXT_LIMIT", "TOOLS", "blocked", "blocked_error", "clip_text",
           "disabled_error", "enabled", "parse_chord", "plain_text", "text_runs", "validate"]
