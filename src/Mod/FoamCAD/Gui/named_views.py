# SPDX-License-Identifier: LGPL-2.1-or-later
"""UX-3: named (saved) views: the name rules and what restoring one changes.

A view is stored on the document as a camera in the one camera store
(``foamcad.cad.camera_ops``, ``CAD.CAMERA.SET``; BUG-2779 / BUG-2855), with the
draw style and object visibility it was saved with. Everything here is pure
(plain dicts in, values out) so it is unit-testable without Qt or FoamCAD;
``commands_views`` does the live part.
"""

from __future__ import annotations

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

MAX_NAME = 60
#: The modes ``View3DInventorViewer::setOverrideMode`` accepts (Std_DrawStyle's seven entries).
DRAW_STYLES = ("As Is", "Point", "Wireframe", "Hidden Line", "No Shading", "Shaded", "Flat Lines")


def clean_name(name: str, existing=()) -> str:
    """A usable view name, or a ValueError that says what to change."""
    name = " ".join(str(name).split())
    if not name:
        raise ValueError(tr("Give the view a name."))
    if len(name) > MAX_NAME:
        raise ValueError(tr("Use at most {MAX_NAME} characters for a view name (this has {count}).").format(
                             MAX_NAME=MAX_NAME, count=len(name)))
    if name.casefold() in {str(item).casefold() for item in existing}:
        raise ValueError(tr("A view named {name!r} already exists; pick another name or delete it first.").format(
                             name=name))
    return name


def style_to_apply(view: dict, current: str) -> str | None:
    """The draw style restoring *view* must set on a viewer now in *current*, or None to leave it.

    Views saved before styles were kept have none; a name the viewer would not know is never sent.
    """
    style = view.get("style", "")
    if style not in DRAW_STYLES or style == current:
        return None
    return style


def visibility_changes(view: dict, objects) -> list[tuple[str, bool]]:
    """(name, visible) for each of *objects* (name -> currently visible) that restoring *view* flips.

    A view saved without a display state changes nothing; an object created
    after the view was saved is left as it is.
    """
    if "hidden" not in view:
        return []
    hidden, shown = set(view["hidden"]), set(view.get("shown", ()))
    changes = []
    for name, visible in objects.items():
        if name not in hidden and name not in shown:
            continue
        want = name not in hidden
        if want != bool(visible):
            changes.append((name, want))
    return changes
