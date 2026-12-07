# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 0-D: the uniform interaction contract (plan section 3a) as data, and its judge. Pure Python.

``ITEMS``: one row per contract item the live check (Test/interaction_contract_gui_check.py) drives. ``judge``
turns what was observed into the contract verdict (the section 3a draft), and ``outcome`` into a short word that is
compared with Pull's, the reference tool (``vs_pull``: SAME / DIFF). ``ribbon_tools`` lists every ribbon button,
menu entries included, from ``Gui/ribbon_spec.py``, so a new tool cannot skip the check.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    key: str
    row: str  # the section 3a row it belongs to
    does: str  # what the check does
    expect: str  # the section 3a draft


ITEMS = (
    Item("C01_click_other_field", "Type, click outside", "type a value, click another field of the panel",
         "value accepted, preview updates, no commit, tool open"),
    Item("C02_click_panel", "Type, click outside", "type a value, click the panel background (a label)",
         "value accepted, preview updates, no commit, tool open"),
    Item("C03_click_canvas", "Type, click empty canvas", "type a value, click empty canvas",
         "D9: commits at the box value, exactly 1 undo step, tool stays open/armed"),
    Item("C04_tab", "Type, Tab", "type a value, press Tab",
         "value accepted, preview updates, focus moves to the next field"),
    Item("C05_drag_handle", "Drag a handle", "drag the in-canvas handle along its axis",
         "preview follows; on release the field shows the dragged value, accepted; no commit"),
    Item("C06_label_type", "In-canvas label", "type into the in-canvas dimension label, click the panel",
         "same as the panel field: accepted on click outside"),
    Item("C07_enter_field", "Enter", "type a value, Enter in the field", "commits: exactly 1 undo step"),
    Item("C08_enter_panel", "Enter", "type a value, click the panel background, Enter",
         "commits: exactly 1 undo step"),
    Item("C09_enter_canvas", "Enter", "type a value, Enter with the canvas focused", "commits: exactly 1 undo step"),
    Item("C10_esc", "Esc", "type a value, press Esc until the tool closes",
         "one press: tool closed, 0 undo steps, preview removed"),
    Item("C11_invalid", "Invalid value", "type text that is not a value, click the panel, then Enter",
         "refused in place with a reason; last valid value stays; nothing commits"),
    Item("C12_buttons", "OK/Done and Cancel", "read the panel's buttons",
         "a commit button (OK/Done) and Cancel, same position and wording in every panel"),
    Item("C13_preview", "Preview", "change a value and time the preview",
         "starts as soon as inputs are sufficient; same delay and busy cue in every tool"),
    Item("C14_after_commit", "After commit", "after an Enter commit, is the tool still open",
         "the same in every tool as in Pull"),
)
ITEM_KEYS = tuple(i.key for i in ITEMS)
COLUMNS = ("tool", "tab", "group", "button", "action", "facade", "item", "row", "observed", "outcome", "contract",
           "vs_pull", "evidence", "note")


def _yes(v):
    return v is True


def outcome(key: str, obs: dict) -> str:
    """A short comparable word for what happened (compared with Pull's for ``vs_pull``)."""
    if obs.get("na"):
        return "n/a"
    if obs.get("error"):
        return "error"
    if key in ("C01_click_other_field", "C02_click_panel", "C03_click_canvas", "C04_tab", "C06_label_type"):
        if obs.get("committed"):
            return "committed"
        if not (obs.get("tool_open", True) or obs.get("armed")):
            return "tool closed"
        return "accepted" if obs.get("accepted") else "not accepted"
    if key == "C05_drag_handle":
        if not obs.get("moved"):
            return "no drag"
        if obs.get("committed"):
            return "commits on release"
        return "accepted" if obs.get("accepted") else "moved, not accepted"
    if key in ("C07_enter_field", "C08_enter_panel", "C09_enter_canvas"):
        return "%s undo" % obs.get("undo_delta")
    if key == "C10_esc":
        return "%s press(es), %s undo" % (obs.get("presses"), obs.get("undo_delta"))
    if key == "C11_invalid":
        return "refused" if obs.get("refused") and not obs.get("committed") else (
            "committed" if obs.get("committed") else "not refused")
    if key == "C12_buttons":
        return "/".join(obs.get("buttons") or []) or "none"
    if key == "C13_preview":
        return "ready" if obs.get("ready") else "no preview"
    if key == "C14_after_commit":
        return "stays open" if obs.get("tool_open") else "closes"
    return "?"


COMMIT_WORDS = ("ok", "done", "apply", "finish", "accept")
CANCEL_WORDS = ("cancel", "close")


def judge(key: str, obs: dict) -> str:
    """PASS / FAIL / N/A / NOT-RUN against the section 3a draft."""
    if obs.get("na"):
        return "N/A"
    if obs.get("error") or obs.get("not_run"):
        return "NOT-RUN"
    if key == "C03_click_canvas":
        # D9 (owner, 2026-11-19, INTERACTION-CONTRACT.md "Owner's decision"): a click on empty canvas commits at
        # the value in the box, one undo step, and the tool stays armed, as Pull does. The 3a draft said "no commit".
        # BUG-3448: "open" as C14 counts it: the options form is open or the tool is armed again (Draft re-arms).
        ok = obs.get("undo_delta") == 1 and bool(obs.get("tool_open", False) or obs.get("armed"))
        return "PASS" if ok else "FAIL"
    if key in ("C01_click_other_field", "C02_click_panel", "C06_label_type"):
        ok = _yes(obs.get("accepted")) and not obs.get("committed") and obs.get("tool_open", False)
        return "PASS" if ok else "FAIL"
    if key == "C04_tab":
        ok = _yes(obs.get("accepted")) and not obs.get("committed") and obs.get("focus_moved")
        return "PASS" if ok else "FAIL"
    if key == "C05_drag_handle":
        ok = _yes(obs.get("moved")) and _yes(obs.get("accepted")) and not obs.get("committed") \
            and (obs.get("previews_during_drag") or 0) > 0
        return "PASS" if ok else "FAIL"
    if key in ("C07_enter_field", "C08_enter_panel", "C09_enter_canvas"):
        return "PASS" if obs.get("undo_delta") == 1 else "FAIL"
    if key == "C10_esc":
        ok = obs.get("presses") == 1 and obs.get("undo_delta") == 0 and obs.get("closed") \
            and not obs.get("preview_left")
        return "PASS" if ok else "FAIL"
    if key == "C11_invalid":
        ok = _yes(obs.get("refused")) and _yes(obs.get("reason_shown")) and _yes(obs.get("last_valid_kept")) \
            and not obs.get("committed")
        return "PASS" if ok else "FAIL"
    if key == "C12_buttons":
        words = [b.lower() for b in obs.get("buttons") or []]
        ok = any(any(w in b for w in COMMIT_WORDS) for b in words) and any(
            any(w in b for w in CANCEL_WORDS) for b in words)
        return "PASS" if ok else "FAIL"
    if key == "C13_preview":
        return "PASS" if obs.get("ready") else "FAIL"
    if key == "C14_after_commit":
        reference = obs.get("reference")
        if reference is None:
            return "PASS" if obs.get("committed") else "NOT-RUN"
        return "PASS" if obs.get("committed") and outcome(key, obs) == reference else "FAIL"
    return "NOT-RUN"


def vs_pull(key: str, obs: dict, pull_outcomes: dict) -> str:
    ref = pull_outcomes.get(key)
    if ref is None:
        return ""
    mine = outcome(key, obs)
    if key == "C12_buttons":  # same wording and order
        return "SAME" if mine == ref else "DIFF"
    return "SAME" if mine == ref else "DIFF"


# ----------------------------------------------------------------------------------------------- tool list

def ribbon_tools(spec) -> list:
    """Every button and menu entry of ``ribbon_spec.RIBBON_SPEC`` as dicts (tab, group, button, action, facade,
    status, menu_of), in ribbon order; an action reached from two places is listed once (first place)."""
    out, seen = [], set()
    for tab in spec:
        for group in tab.groups:
            for button in group.buttons:
                for entry, parent in [(button, "")] + [(m, button.label) for m in button.menu]:
                    if entry.action in seen:
                        continue
                    seen.add(entry.action)
                    out.append({"tab": tab.label, "group": group.label, "button": entry.label,
                                "action": entry.action, "facade": entry.facade, "status": entry.status,
                                "menu_of": parent, "workbench": tab.workbench})
    return out


def gap(rows: list, reference_tool: str = "Pull") -> dict:
    """Per tool: items PASS / FAIL / N/A / NOT-RUN against the contract, and items that DIFF from Pull."""
    out = {}
    for row in rows:
        tool = out.setdefault(row["tool"], {"PASS": 0, "FAIL": 0, "N/A": 0, "NOT-RUN": 0, "diff_from_pull": []})
        tool[row["contract"]] = tool.get(row["contract"], 0) + 1
        if row.get("vs_pull") == "DIFF" and row["tool"] != reference_tool:
            tool["diff_from_pull"].append(row["item"])
    return out


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
