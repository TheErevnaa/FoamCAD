# SPDX-License-Identifier: LGPL-2.1-or-later
"""UX-10: high-contrast and colour-blind presets, from stock Qt palette roles and a small stylesheet.

``default`` leaves FoamCAD's own theme alone. ``high-contrast`` is a black/white/yellow
palette plus a window stylesheet that forces it over the theme and draws a thick focus
ring; every text pair is at least 7:1 (WCAG AAA). ``colour-blind`` changes nothing about
light or dark; it replaces the selection and highlight colours (palette and the 3D
view's own) with Okabe-Ito colours that stay apart under red-green and blue-yellow
deficiency, and tells them apart by lightness too.

The colour tables and ``contrast_ratio`` are pure; ``apply`` is the Qt part.
"""

from __future__ import annotations
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

MODES = ("default", "high-contrast", "colour-blind")  # i18n-ok: mode codes
PREF_PATH = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
PREF_KEY = "AccessibilityMode"

_HIGH_CONTRAST = {
    "Window": "#000000", "WindowText": "#FFFFFF", "Base": "#000000", "AlternateBase": "#1A1A1A",
    "Text": "#FFFFFF", "Button": "#000000", "ButtonText": "#FFFF00", "BrightText": "#FFFFFF",
    "Highlight": "#FFFF00", "HighlightedText": "#000000", "Link": "#00FFFF", "LinkVisited": "#FF80FF",
    "ToolTipBase": "#FFFFFF", "ToolTipText": "#000000", "PlaceholderText": "#CCCCCC",
}
#: Okabe-Ito blue as the highlight, with white text on it (5.1:1).
_COLOUR_BLIND = {"Highlight": "#0072B2", "HighlightedText": "#FFFFFF", "Link": "#0072B2"}
_SELECTION = {
    "colour-blind": {"selection": "#E69F00", "highlight": "#56B4E9"},
    "high-contrast": {"selection": "#FFFF00", "highlight": "#00FFFF"},
}

_HIGH_CONTRAST_QSS = (
    "QWidget { color: #FFFFFF; background-color: #000000; selection-background-color: #FFFF00;"
    " selection-color: #000000; }\n"
    "QToolButton:focus, QPushButton:focus, QComboBox:focus, QLineEdit:focus, QTabBar::tab:focus"
    " { border: 2px solid #FFFF00; }\n"
    "QToolButton:hover, QPushButton:hover { border: 1px solid #FFFFFF; }\n"
    "QToolTip { color: #000000; background-color: #FFFFFF; border: 1px solid #000000; }\n"
)


def palette_for(mode: str):
    """Role name -> ``#RRGGBB`` overrides for *mode*; None for ``default``."""
    if mode == "default":
        return None
    if mode == "high-contrast":
        return dict(_HIGH_CONTRAST)
    if mode == "colour-blind":
        return dict(_COLOUR_BLIND)
    raise ValueError(tr("Accessibility mode must be one of {items} (got {mode!r}).").format(
                         items=', '.join(MODES), mode=mode))  # i18n-ok: codes in a programming-error message


def selection_colours(mode: str):
    """The 3D view's selection and highlight colours for *mode*; None keeps the user's own."""
    palette_for(mode)  # validates the name
    entry = _SELECTION.get(mode)
    return dict(entry) if entry else None


def window_sheet(current: str, mode: str) -> str:
    """The main-window sheet for *mode*: *current* with the high-contrast block put in or taken out.

    BUG-4099: built from the live sheet, never from a copy kept at the first call, so a block another installer
    added later (``dock_style``'s check-box contrast) stays. An unchanged mode returns *current* as it is.
    """
    current = current or ""
    block = "\n" + _HIGH_CONTRAST_QSS
    if mode == "high-contrast":
        return current if block in current else current + block
    return current.replace(block, "")


def _luminance(colour: str) -> float:
    channels = [int(colour.lstrip("#")[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(first: str, second: str) -> float:
    """WCAG contrast ratio of two ``#RRGGBB`` colours (1 to 21)."""
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# -- live part ---------------------------------------------------------------

_KEPT = {}


def current_mode() -> str:  # pragma: no cover - GUI host
    import FoamApp

    value = FoamApp.ParamGet(PREF_PATH).GetString(PREF_KEY, "default")
    return value if value in MODES else "default"


def _packed(colour: str) -> int:  # pragma: no cover - GUI host
    return (int(colour.lstrip("#"), 16) << 8) | 0xFF


def apply(mode: str | None = None, window=None) -> str:  # pragma: no cover - GUI host
    """Apply *mode* (default: the saved one) to the running application and remember it."""
    import FoamApp
    import FoamGui
    from PySide import QtGui, QtWidgets

    mode = current_mode() if mode is None else mode
    overrides = palette_for(mode)
    window = window or FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    if "palette" not in _KEPT:
        _KEPT["palette"] = QtGui.QPalette(app.palette())
    palette = QtGui.QPalette(_KEPT["palette"])
    for role_name, colour in (overrides or {}).items():
        palette.setColor(getattr(QtGui.QPalette, role_name), QtGui.QColor(colour))
    app.setPalette(palette)
    wanted = window_sheet(window.styleSheet(), mode)
    if wanted != window.styleSheet():  # BUG-4100: every set repolishes the whole window
        window.setStyleSheet(wanted)

    view = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
    saved = FoamApp.ParamGet(PREF_PATH + "/Accessibility")
    colours = selection_colours(mode)
    if colours is not None:
        if not saved.GetBool("Kept", False):  # keep the user's own choice to put back
            saved.SetUnsigned("SelectionColor", view.GetUnsigned("SelectionColor", 0x1CAD1CFF))
            saved.SetUnsigned("HighlightColor", view.GetUnsigned("HighlightColor", 0xE1E114FF))
            saved.SetBool("Kept", True)
        view.SetUnsigned("SelectionColor", _packed(colours["selection"]))
        view.SetUnsigned("HighlightColor", _packed(colours["highlight"]))
    elif saved.GetBool("Kept", False):
        view.SetUnsigned("SelectionColor", saved.GetUnsigned("SelectionColor", 0x1CAD1CFF))
        view.SetUnsigned("HighlightColor", saved.GetUnsigned("HighlightColor", 0xE1E114FF))
        saved.SetBool("Kept", False)

    FoamApp.ParamGet(PREF_PATH).SetString(PREF_KEY, mode)
    try:  # the ribbon reads its shading off the window palette
        from . import ribbon

        dock = ribbon._SHELL[0]
        shade = ribbon._chrome_qss(window) if dock is not None else ""
        if dock is not None and dock.styleSheet() != shade:  # BUG-4100: a set repolishes the whole ribbon
            dock.setStyleSheet(shade)
    except Exception as exc:  # noqa: BLE001 - the preset still applies without a re-shaded ribbon
        FoamApp.Console.PrintWarning(f"[FoamCAD] accessibility: ribbon re-shade: {exc}\n")
    return mode
