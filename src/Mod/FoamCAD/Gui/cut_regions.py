# SPDX-License-Identifier: LGPL-2.1-or-later
"""Cut takes a body's region names along; the first Paste into the same document gives them back (F-11-22)."""

from __future__ import annotations

from dataclasses import replace

try:
    from .i18n import tr
    from .statusbar import user_warning
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    from statusbar import user_warning  # type: ignore[no-redef]

#: What the last Cut took: {"doc": name, "objects": [(name, (type, faces))], "regions": [...]}; None after a Copy.
_CUT = None


def forget() -> None:
    global _CUT
    _CUT = None


def _kind(obj) -> tuple:
    return obj.TypeId, len(getattr(getattr(obj, "Shape", None), "Faces", ()) or ())


def _facade(doc):
    try:
        from .commands import session
    except ImportError:  # pragma: no cover - flat import path
        from commands import session  # type: ignore[no-redef]
    return session(doc)


def remember(objects) -> None:
    """Keep the regions of `objects` (what a Cut has just copied) for the Paste."""
    global _CUT
    _CUT = None
    names = {obj.Name for obj in objects}
    doc = getattr(objects[0], "Document", None) if objects else None
    if doc is None:
        return
    facade = _facade(doc)
    kept = []
    for region in list(facade._regions.regions.values()):
        row = facade._regions.membership(region.sem_id, facade.head)
        members = [m for m in row.members if m.object_name in names]
        if members:
            kept.append((replace(region), replace(row, members=members, lost=list(row.lost))))
    if kept:
        _CUT = {"doc": doc.Name, "regions": kept,
                "objects": [(obj.Name, _kind(obj)) for obj in doc.Objects if obj.Name in names]}


def give_back(doc, new) -> None:
    """Name the pasted objects `new` as the cut ones were, inside the Paste's undo step."""
    global _CUT
    cut, _CUT = _CUT, None
    if cut is None:
        return
    names = {obj.Name for obj in new}
    pasted = [obj for obj in doc.Objects if obj.Name in names]
    if doc.Name == cut["doc"] and [_kind(obj) for obj in pasted] == [kind for _name, kind in cut["objects"]]:
        renamed = {name: obj.Name for (name, _k), obj in zip(cut["objects"], pasted)}
        lost = _facade(doc).give_back_names(cut["regions"], renamed)
    else:
        lost = [region for region, _row in cut["regions"]]
    if lost:
        user_warning(tr("[FoamCAD] Paste: the names of the cut body did not come along: %s. Name the pasted body "
                        "again.\n") % ", ".join(region.display_name for region in lost))
