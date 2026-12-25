# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-6-21: a drawing view never shows the box of a lightweight component.

A view follows its sources live, so making a component lightweight would redraw it as a box. Its sources are taken
out for that time: the view draws one hidden object with their exact shapes instead, keeps its lines, and is out of
date (``assembly_handlers.stale_views``) until the parts are exact again and the sources come back. Making or
refreshing a view of a lightweight component is refused.
"""

from __future__ import annotations

import json

PROPERTY = "FoamCADKeptLinesOf"  # on the hidden object: JSON list of the names of the sources it stands for
VIEW = "TechDraw::DrawViewPart"


def _names(obj):
    try:
        return json.loads(getattr(obj, PROPERTY, "") or "[]")
    except ValueError:
        return []


def _views(doc) -> list:
    return [o for o in doc.Objects if o.isDerivedFrom(VIEW)]


def is_kept(view) -> bool:
    return any(hasattr(o, PROPERTY) for o in view.Source)


def sources(view) -> list:
    """What *view* is a drawing of: its sources, also while it keeps their lines."""
    out = []
    for obj in view.Source:
        found = [view.Document.getObject(name) for name in _names(obj)] if hasattr(obj, PROPERTY) else [obj]
        out += [o for o in found if o is not None]
    return out


def stand_ins_in(objects) -> bool:
    """Whether a component among or below *objects* is lightweight."""
    from ..cad.assembly_export import stand_ins  # noqa: PLC0415

    return bool(stand_ins(objects)[0])


def shows_box(view) -> bool:
    """Whether a component that *view* draws is lightweight: the view is out of date, or has a box drawn by an
    earlier version."""
    return stand_ins_in(sources(view))


def refuse(ctx, objects) -> None:
    """Refuse to draw *objects* while a component among or below them is lightweight; one without its part file is
    named as not drawn."""
    from ..cad.assembly_export import stand_ins  # noqa: PLC0415
    from ..cad.assembly_operations import missing_part  # noqa: PLC0415
    from ..cad.assembly_scale import _error, lightweight_text  # noqa: PLC0415

    light, gone = stand_ins(objects)
    if light:
        raise _error(ctx, lightweight_text(light, "draw"))
    for obj in gone:
        ctx.warnings.append(f"{missing_part(obj)}. It is not drawn")


def keep(ctx, components) -> None:
    """Before *components* become lightweight: the views that draw them keep their lines."""
    from ..cad.assembly_export import components_below, stand_ins  # noqa: PLC0415
    from ..facade.envelope import EntityRef  # noqa: PLC0415

    doc = ctx.document
    wanted, copies, held = {id(o) for o in components}, {}, []
    for view in _views(doc) if wanted and hasattr(doc, "Objects") else ():
        shown = list(view.Source)
        if is_kept(view) or not any(id(o) in wanted for o in components_below(shown)) or stand_ins(shown)[0]:
            continue
        names = json.dumps([o.Name for o in shown])
        if names not in copies:
            copies[names] = _copy(doc, shown, names)
            ctx.created.append(EntityRef("object", copies[names].Name))
        view.Source = [copies[names]]
        ctx.modified.append(EntityRef("object", view.Name))
        held.append(str(view.Label))
    if held:
        label = ", ".join(held[:3]) + (", …" if len(held) > 3 else "")
        ctx.warnings.append(f"Drawing views that show these parts keep their lines and are out of date until the parts "
                            f"are exact again: {label}")


def _copy(doc, objects, names):
    from ..cad.assembly_export import placed_compound  # noqa: PLC0415

    copy = doc.addObject("Part::Feature", "KeptLines")
    copy.addProperty("App::PropertyString", PROPERTY, "FoamCAD", "Sources whose exact shape a drawing view keeps "
                     "while they are lightweight")
    setattr(copy, PROPERTY, names)
    copy.Shape = placed_compound(objects)
    copy.Label = "Exact shape kept for drawing views"
    copy.Visibility = False
    return copy


def give_back(ctx) -> None:
    """The views whose components are all exact again follow them again; a kept shape no view draws is removed."""
    from ..facade.envelope import EntityRef  # noqa: PLC0415

    doc = ctx.document
    copies = [o for o in getattr(doc, "Objects", ()) if hasattr(o, PROPERTY)]
    if not copies:
        return
    views = _views(doc)
    for view in views:
        if is_kept(view) and sources(view) and not shows_box(view):
            view.Source = sources(view)
            ctx.modified.append(EntityRef("object", view.Name))
    for copy in copies:
        if not any(copy in view.Source for view in views):
            name = copy.Name
            doc.removeObject(name)
            ctx.deleted.append(EntityRef("object", name))
