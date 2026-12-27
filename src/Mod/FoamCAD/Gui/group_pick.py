# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5177: a Symmetry / Pattern group picked for a tool is the member it shows (foamcad.cad.group_input).

The group has no place of its own, so the tools' forms and arrows could not stand on it. The selection is put on the
member before the tool reads it. The facade makes the same change for a group named by a command.
"""

from __future__ import annotations

#: Picked whole, the group itself is meant: the pattern is scaled with its spacing; Mirror mirrors the group.
WHOLE = ("FoamCAD_Scale", "FoamCAD_Mirror")
MOVES = ("FoamCAD_DirectMoveBody", "FoamCAD_MoveFace")


def member_picks(tool, picks):
    """`picks` [(object, "FaceN" or "", point)] with the groups in it replaced, or None when nothing changes."""
    from foamcad.cad import group_input, relation_group  # noqa: PLC0415

    out, changed = [], False
    whole = [obj for obj, sub, _point in picks if not sub]
    for obj, sub, point in picks:
        kind = sub.rstrip("0123456789")
        if relation_group.relation(obj) and getattr(obj, "Group", None):
            if kind in ("Face", "Edge", "Vertex") and sub != kind:
                found = group_input.locate(obj, kind, int(sub[len(kind):]))
                if found is not None:
                    obj, sub, changed = found[0], f"{kind}{found[1]}", True
            elif not sub and tool not in WHOLE:
                shown = group_input.shown_members(obj)
                if shown and (len(shown) == 1 or tool in MOVES):
                    member = (relation_group.group_source(obj) or shown[0]) if len(shown) > 1 else shown[0]
                    if member not in whole:  # BUG-5225: both picked: left so, for the tool to say it is one body twice
                        obj, changed = member, True
        out.append((obj, sub, point))
    return out if changed else None


def on_members(tool):  # pragma: no cover - requires a GUI session
    import FoamGui  # noqa: PLC0415

    picks = []
    for entry in FoamGui.Selection.getSelectionEx():
        points = list(entry.PickedPoints)
        picks += [(entry.Object, str(sub), points[i] if i < len(points) else None)
                  for i, sub in enumerate(entry.SubElementNames or ("",))]
    picks = member_picks(tool, picks)
    if picks is None:
        return
    FoamGui.Selection.clearSelection()
    for obj, sub, point in picks:
        place = (point.x, point.y, point.z) if point is not None else ()
        FoamGui.Selection.addSelection(obj.Document.Name, obj.Name, sub, *place)
