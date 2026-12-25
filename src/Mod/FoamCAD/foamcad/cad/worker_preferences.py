# SPDX-License-Identifier: LGPL-2.1-or-later
"""The user's preferences that modelling operations read, sent to the pool workers with each task (BUG-4766).

A worker is a process of its own: it read the profile's file when it started, so a preference changed in the session
(smooth lines of a new drawing view, refine after a Boolean) had no effect on a routed operation. `export` lists the
groups below in the window's process, `apply` makes the worker's copy equal to them before it runs the task. Only
these groups travel: none of them holds an account, a password, a network or add-on setting.
"""

from __future__ import annotations

ROOT = "User parameter:BaseApp/Preferences/"
#: Groups sent with everything below them.
GROUPS = ("Mod/TechDraw", "Mod/Part", "Mod/PartDesign", "Mod/Import", "Mod/Draft", "Mod/Arch", "Mod/BIM",
          "Mod/Assembly", "Mod/Sketcher", "Mod/Measure", "Mod/Mesh", "Mod/Spreadsheet", "Mod/FoamCAD/Scene")
#: Groups sent without their subgroups (View: the default colours and line widths).
FLAT_GROUPS = ("View",)

#: What `ParameterGrp.GetContents()` calls a kind -> the ending of its Set... / Rem... methods.
_KINDS = {"String": "String", "Integer": "Int", "Float": "Float", "Boolean": "Bool", "Unsigned Long": "Unsigned"}


def _walk(path, group, deep, out):
    contents = group.GetContents()
    if contents:
        out[path] = [list(entry) for entry in contents]
    if deep:
        for name in group.GetGroups():
            _walk(path + "/" + name, group.GetGroup(name), True, out)


def export() -> dict | None:
    """``{group path: [[kind, name, value], ...]}`` of this process; None outside FoamCAD (plain CPython)."""
    try:
        from FoamApp import ParamGet  # noqa: PLC0415
    except ImportError:
        return None
    out: dict = {}
    for names, deep in ((GROUPS, True), (FLAT_GROUPS, False)):
        for name in names:
            _walk(name, ParamGet(ROOT + name), deep, out)
    return out


def apply(sent: dict | None) -> int:
    """Make this process's groups equal to `sent` (an `export`); returns how many values were set or removed."""
    mine = export() if sent is not None else None
    if mine is None:
        return 0
    from FoamApp import ParamGet  # noqa: PLC0415

    changes = 0
    for path in {*mine, *sent}:
        have = {(kind, name): value for kind, name, value in mine.get(path, ())}
        want = {(kind, name): value for kind, name, value in sent.get(path, ())}
        if have == want:
            continue
        group = ParamGet(ROOT + path)
        for kind, name in have.keys() - want.keys():
            getattr(group, "Rem" + _KINDS[kind])(name)
            changes += 1
        for (kind, name), value in want.items():
            if have.get((kind, name)) != value or (kind, name) not in have:
                getattr(group, "Set" + _KINDS[kind])(name, value)
                changes += 1
    return changes
