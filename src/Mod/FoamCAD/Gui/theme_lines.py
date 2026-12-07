# SPDX-License-Identifier: LGPL-2.1-or-later
"""Default line colour that follows the 3D background (BUG-129).

The stock upstream Dark preference pack sets a #1f1f1f background but keeps
the near-black #191919 default line colour, so wire-only results (curves,
sketches outside edit, projections) are almost invisible. FoamCAD sets the
default line colour to white on a dark background and black on a light one,
at start-up and whenever the background preference changes. A line colour
the user chose themselves is left alone: only the stock near-black and the
two values set here are replaced. Objects already in a document keep their
own colour; new ones take the default.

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


def apply_line_colour(group):  # pragma: no cover - FoamCAD
    simple = group.GetBool("Simple", True) or not (group.GetBool("Gradient", False)
                                                   or group.GetBool("RadialGradient", False))
    colours = {key: group.GetUnsigned(key, WHITE) for key in COLOUR_KEYS}
    background = background_colours(simple, group.GetBool("UseBackgroundColorMid", False), colours)
    new = updated_line_colour(group.GetUnsigned(LINE_KEY, STOCK_LINE), background)
    if new is not None:
        group.SetUnsigned(LINE_KEY, new)


class _BackgroundObserver:  # pragma: no cover - FoamCAD
    def onChange(self, group, name):
        if name in BACKGROUND_KEYS:
            apply_line_colour(group)


_observer = None
#: The group the observer is attached through: FoamCAD detaches an observer
#: when that Python wrapper is collected, so it must outlive this module call.
_group = None


def install_theme_lines():  # pragma: no cover - FoamCAD
    global _observer, _group
    import FoamApp  # noqa: PLC0415

    group = FoamApp.ParamGet(VIEW)
    apply_line_colour(group)
    if _observer is None:
        _observer = _BackgroundObserver()
        _group = group
        group.Attach(_observer)


__all__ = ["BLACK", "STOCK_LINE", "WHITE", "background_colours", "install_theme_lines",
           "line_colour_for", "updated_line_colour"]
