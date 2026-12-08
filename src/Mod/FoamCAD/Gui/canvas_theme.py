# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4633: the colours of the in-canvas boxes (value pill, dimension boxes, chips) follow the theme.

They were always dark (a near-black box, white text), so in the Light theme the value box stood out black.
The dark set keeps the old panel and text; BUG-4641: no sky blue anywhere. The border is the theme's own border
colour (FoamCAD Dark GeneralBorderColor = darken(#191919, 200), white when focused like its hover border), and black
in the Light theme; the box titles are plain text colour instead of the blue accent.
"""

#: Each style template fills these with ``%(key)s``; ``panel``, ``field`` and ``border`` are RGB triples for ``rgba()``.
DARK = {"panel": "24, 28, 36", "field": "0, 0, 0", "value": "#ffffff", "accent": "#ffffff",
        "text": "#e5e9f0", "soft": "#d8dee9",
        "border": "12, 12, 12", "focus": "#ffffff"}
LIGHT = {"panel": "250, 251, 253", "field": "255, 255, 255", "value": "#111111", "accent": "#000000",
         "text": "#2e3440", "soft": "#3b4252",
         "border": "0, 0, 0", "focus": "#000000"}


def colours(light):
    """The colour set for a light (True) or dark (False) theme."""
    return dict(LIGHT if light else DARK)


def light_theme():  # pragma: no cover - Qt
    """Whether the interface is light: the application palette's window colour (it follows the theme)."""
    from PySide import QtGui, QtWidgets
    return QtWidgets.QApplication.palette().color(QtGui.QPalette.Window).lightness() > 127


def themed(template, **extra):  # pragma: no cover - Qt
    """*template* with the current theme's colours (and *extra* keys) filled in."""
    return template % dict(colours(light_theme()), **extra)
