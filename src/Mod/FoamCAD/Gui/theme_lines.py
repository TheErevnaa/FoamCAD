# SPDX-License-Identifier: LGPL-2.1-or-later
"""Default line colour that follows the 3D background (BUG-129).

The stock upstream Dark preference pack sets a #1f1f1f background but keeps
the near-black #191919 default line colour, so wire-only results (curves,
sketches outside edit, projections) are almost invisible. FoamCAD sets the
default line colour to white on a dark background and black on a light one,
at start-up and whenever the background preference changes. A line colour
the user chose themselves is left alone: only the stock near-black and the
two values set here are replaced. Objects whose line or point colour is
still one of those automatic values follow too (BUG-4640: a document made on
the dark background kept white edges on the light one, so Wireframe drew white
on white), in the open documents and in a document opened later; a colour the
user gave an object, or per-edge colours from a file, stay.

The colour choice is pure (no FoamCAD or Qt import) and unit-tested.
"""

from __future__ import annotations

from .dock_style import contrast_ratio

VIEW = "User parameter:BaseApp/Preferences/View"
LINE_KEY = "DefaultShapeLineColor"
#: Packed 0xRRGGBBAA values, as FoamCAD stores colours.
STOCK_LINE = 0x191919FF  # Gui/ViewParams.h default, 421075455
WHITE, BLACK = 0xFFFFFFFF, 0x000000FF
#: The View parameters that decide what the 3D background looks like.
COLOUR_KEYS = ("BackgroundColor", "BackgroundColor2", "BackgroundColor3", "BackgroundColor4")
BACKGROUND_KEYS = ("Simple", "Gradient", "RadialGradient", "UseBackgroundColorMid") + COLOUR_KEYS


def _hex(packed) -> str:
    return "#%06x" % ((int(packed) >> 8) & 0xFFFFFF)


def background_colours(simple, mid, colours) -> list:
    """The packed colours the background is drawn with.

    *colours* maps BackgroundColor..BackgroundColor4 to packed values; a
    gradient runs from BackgroundColor2 to BackgroundColor3, through
    BackgroundColor4 when *mid* is set.
    """
    if simple:
        return [colours["BackgroundColor"]]
    used = [colours["BackgroundColor2"], colours["BackgroundColor3"]]
    return used + [colours["BackgroundColor4"]] if mid else used


def line_colour_for(background) -> int:
    """White or black, whichever has the better worst-case contrast on *background*."""
    worst = {c: min(contrast_ratio(_hex(c), _hex(b)) for b in background) for c in (WHITE, BLACK)}
    return WHITE if worst[WHITE] > worst[BLACK] else BLACK


def updated_line_colour(current, background):
    """The new default line colour, or None to keep *current* (a user's own choice)."""
    if current not in (STOCK_LINE, WHITE, BLACK):
        return None
    wanted = line_colour_for(background)
    return None if wanted == current else wanted


#: line and point colours of a view object that follow the background (BUG-4640)
FOLLOWING = ("LineColor", "PointColor")


def packed(colour) -> int:
    """A view property's colour (r, g, b[, a]) in 0..1 as a packed 0xRRGGBBAA, alpha ignored (FF)."""
    r, g, b = (max(0, min(255, int(round(float(c) * 255)))) for c in tuple(colour)[:3])
    return (r << 24) | (g << 16) | (b << 8) | 0xFF


def follows_background(colour, wanted) -> bool:
    """*colour* (a view property's tuple) is an automatic line colour that is not *wanted* (packed)."""
    current = packed(colour)
    return current in (STOCK_LINE, WHITE, BLACK) and current != wanted


def names_to_recolour(colours, wanted, edges_decide=False) -> list:
    """The names in *colours* ({FOLLOWING name: view colour or None}) that take the colour *wanted*. *edges_decide*:
    vertices only with their edges. New objects have near-black vertices beside white edges, and a document with
    edges that fit the background was made on such a background: it keeps its look (BUG-5014)."""
    names = [n for n, colour in colours.items() if colour is not None and follows_background(colour, wanted)]
    return [] if edges_decide and "LineColor" not in names else names


def as_tuple(colour) -> tuple:
    return tuple(((int(colour) >> shift) & 0xFF) / 255.0 for shift in (24, 16, 8)) + (0.0,)


def recolour_document(gui_doc, wanted, edges_decide=False) -> int:  # pragma: no cover - FoamCAD
    """Give *gui_doc*'s objects whose line/point colour follows the background the colour *wanted* (packed).

    A display change only: the document's modified flag is left as it was. Returns the count of objects changed.
    """
    changed = 0
    try:
        modified = gui_doc.Modified
        objects = list(gui_doc.Document.Objects)
    except Exception:  # noqa: BLE001 - document closing
        return 0
    for obj in objects:
        view = getattr(obj, "ViewObject", None)
        if view is None:
            continue
        array = getattr(view, "LineColorArray", None) or ()
        if len({tuple(c) for c in array}) > 1:
            continue  # per-edge colours from the file (ISSUE-22)
        names = names_to_recolour({name: getattr(view, name, None) for name in FOLLOWING}, wanted, edges_decide)
        for name in names:
            setattr(view, name, as_tuple(wanted))
        changed += bool(names)
    try:
        gui_doc.Modified = modified
    except Exception:  # noqa: BLE001
        pass
    return changed


def recolour_open_documents(wanted) -> int:  # pragma: no cover - FoamCAD
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    count = 0
    for name in list(FoamApp.listDocuments()):
        gui_doc = FoamGui.getDocument(name)
        if gui_doc is not None:
            count += recolour_document(gui_doc, wanted)
    return count


def apply_line_colour(group):  # pragma: no cover - FoamCAD
    simple = group.GetBool("Simple", True) or not (group.GetBool("Gradient", False)
                                                   or group.GetBool("RadialGradient", False))
    colours = {key: group.GetUnsigned(key, WHITE) for key in COLOUR_KEYS}
    background = background_colours(simple, group.GetBool("UseBackgroundColorMid", False), colours)
    new = updated_line_colour(group.GetUnsigned(LINE_KEY, STOCK_LINE), background)
    if new is not None:
        group.SetUnsigned(LINE_KEY, new)
    if group.GetUnsigned(LINE_KEY, STOCK_LINE) in (WHITE, BLACK):
        recolour_open_documents(line_colour_for(background))  # BUG-4640


def _current_wanted():  # pragma: no cover - FoamCAD
    """The automatic line colour now (packed), or None when the user chose their own default."""
    import FoamApp  # noqa: PLC0415

    group = FoamApp.ParamGet(VIEW)
    current = group.GetUnsigned(LINE_KEY, STOCK_LINE)
    return current if current in (WHITE, BLACK) else None


class _OpenObserver:  # pragma: no cover - FoamCAD
    """BUG-4640: a document opened later gets the same treatment once its view objects exist."""

    def slotCreatedDocument(self, doc):  # noqa: N802 - BUG-4770: no restore-finished slot reaches Python
        from PySide import QtCore  # noqa: PLC0415

        from .scene_fx import nodes  # noqa: PLC0415

        name = doc.Name
        QtCore.QTimer.singleShot(0, lambda: nodes.when_read(name, lambda _doc: self._recolour(name)))

    @staticmethod
    def _recolour(name):
        import FoamApp  # noqa: PLC0415
        import FoamGui  # noqa: PLC0415

        wanted = _current_wanted()
        if wanted is None or name not in FoamApp.listDocuments():
            return
        gui_doc = FoamGui.getDocument(name)
        if gui_doc is not None:
            recolour_document(gui_doc, wanted, edges_decide=True)


class _BackgroundObserver:  # pragma: no cover - FoamCAD
    def onChange(self, group, name):
        if name in BACKGROUND_KEYS:
            apply_line_colour(group)


_observer = None
_open_observer = None
#: The group the observer is attached through: FoamCAD detaches an observer
#: when that Python wrapper is collected, so it must outlive this module call.
_group = None


def install_theme_lines():  # pragma: no cover - FoamCAD
    global _observer, _group, _open_observer
    import FoamApp  # noqa: PLC0415

    group = FoamApp.ParamGet(VIEW)
    apply_line_colour(group)
    if _observer is None:
        _observer = _BackgroundObserver()
        _group = group
        group.Attach(_observer)
    if _open_observer is None:
        _open_observer = _OpenObserver()
        FoamApp.addDocumentObserver(_open_observer)
    from .canvas_theme import install_theme_guard  # noqa: PLC0415 - BUG-4633: the theme's own guard, same turn

    install_theme_guard()


__all__ = ["BLACK", "STOCK_LINE", "WHITE", "as_tuple", "background_colours", "follows_background",
           "install_theme_lines", "line_colour_for", "packed", "updated_line_colour"]
