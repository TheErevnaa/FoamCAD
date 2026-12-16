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


#: BUG-4633: where the theme's name lives, and the 3D view's background the theme packs set.
MAIN_WINDOW = "User parameter:BaseApp/Preferences/MainWindow"
VIEW = "User parameter:BaseApp/Preferences/View"


def running_theme(theme, sheet, background):
    """The theme pack a profile runs (pure): *theme* when set; else, for the FreeCAD.qss sheet every stock pack
    shares, Light or Dark after the 3D view's *background* (packed RGBA) the pack set; else "" (Preferences then
    matches the sheet's own name, or picks Classic for a profile with no sheet, as before).

    An empty Theme with FreeCAD.qss made Preferences pick FreeCAD Light, the last pack whose name holds "FreeCAD",
    whatever the user ran, and switch the window to it."""
    if theme:
        return theme
    name = str(sheet or "").replace("\\", "/").rsplit("/", 1)[-1]
    if name.lower() != "freecad.qss":
        return ""
    red, green, blue = (int(background) >> 24) & 255, (int(background) >> 16) & 255, (int(background) >> 8) & 255
    return "FreeCAD Light" if (max(red, green, blue) + min(red, green, blue)) / 510.0 > 0.5 else "FreeCAD Dark"


class _ThemeGuard:  # pragma: no cover - FoamCAD
    """BUG-4633: the theme is kept when something empties its name (Preferences' Reset removes it), so the
    Preferences dialog never switches the theme unless its theme box is changed."""

    def __init__(self, theme):
        self.theme = theme

    def onChange(self, group, name):  # noqa: N802 - FoamCAD API
        if name != "Theme":
            return
        value = group.GetString("Theme", "")
        if value:
            self.theme = value
        elif self.theme:
            group.SetString("Theme", self.theme)


_guard = None
#: The group the guard is attached through: FoamCAD detaches an observer when that wrapper is collected.
_guard_group = None


def install_theme_guard():  # pragma: no cover - FoamCAD
    global _guard, _guard_group
    import FoamApp  # noqa: PLC0415

    group = FoamApp.ParamGet(MAIN_WINDOW)
    theme = running_theme(group.GetString("Theme", ""), group.GetString("StyleSheet", ""),
                          FoamApp.ParamGet(VIEW).GetUnsigned("BackgroundColor", 0))
    if theme and not group.GetString("Theme", ""):
        group.SetString("Theme", theme)
    if _guard is None:
        _guard = _ThemeGuard(theme)
        _guard_group = group
        group.Attach(_guard)
