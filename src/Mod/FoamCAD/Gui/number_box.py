# SPDX-License-Identifier: LGPL-2.1-or-later
"""Typed numbers in FoamCAD's own boxes (PLAN-038, F-14-1): `foamcad.cad.number_text` with the number format of the box.

Qt deletes the format's group sign wherever it stands, so ``12,5`` was 125 in an English format and ``12.5`` was 125
in a German one. The stock boxes read by the same rule in ``src/Gui/NumberText.cpp``.
"""

from __future__ import annotations

try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
from foamcad.cad.number_text import to_plain


def signs(widget=None) -> tuple:  # pragma: no cover - GUI
    """(decimal sign, group sign) of the number format of *widget*, and the decimal sign of the window's language."""
    try:
        import FoamGui  # noqa: PLC0415
        from PySide import QtCore  # noqa: PLC0415
    except ImportError:  # no window, no language: the format of the program's own texts
        return ".", ",", "."

    locale = widget.locale() if hasattr(widget, "locale") else QtCore.QLocale()
    locales = getattr(FoamGui, "supportedLocales", dict)()  # the stand-in of the offscreen tests has none
    language = QtCore.QLocale(locales.get(FoamGui.getLocale(), "en") if locales else "en")
    return locale.decimalPoint(), locale.groupSeparator(), language.decimalPoint()


def bare(widget, text) -> str:
    """*text* of a spin box without its prefix and suffix."""
    text = str(text)
    prefix, suffix = getattr(widget, "prefix", str)(), getattr(widget, "suffix", str)()
    if prefix and text.startswith(prefix):
        text = text[len(prefix):]
    if suffix and text.endswith(suffix):
        text = text[:-len(suffix)]
    return text.strip()


def plain(widget, text) -> str:
    """The typed *text* with a point as decimal sign and no groups; ValueError, in the window's language, if unclear."""
    try:
        return to_plain(bare(widget, text), *signs(widget))
    except ValueError as exc:
        raise ValueError(kernel_words(exc)) from None


def problem(widget, text) -> str:
    """Why the numbers in *text* cannot be read, "" when they can."""
    try:
        plain(widget, text)
    except ValueError as exc:
        return str(exc)
    return ""


def cell_text(text) -> str:
    """`plain` for a cell that shows its number with a point in every format: the point typed there is decimal."""
    _, group, language = signs()
    try:
        return to_plain(str(text).strip(), ".", group if group != "." else "", language)
    except ValueError as exc:
        raise ValueError(kernel_words(exc)) from None


def shown(widget, value) -> str:
    """*value* as the boxes in the view show it (`%.4g`), with the format's decimal sign where a point would be read as
    a group sign."""
    text = "%.4g" % value
    decimal, group, _ = signs(widget)
    return text.replace(".", decimal) if group == "." else text


def number_spin_box(parent=None):  # pragma: no cover - GUI
    """A QDoubleSpinBox that reads a typed number by the one rule; an unclear one is refused with the reason and the
    value before it stays."""
    if not _CLASS:
        from PySide import QtGui, QtWidgets  # noqa: PLC0415

        base, state = QtWidgets.QDoubleSpinBox, QtGui.QValidator

        class NumberSpinBox(base):
            def _native(self, text):
                """*text* as Qt reads it."""
                return self.prefix() + plain(self, text).replace(".", self.locale().decimalPoint()) + self.suffix()

            def validate(self, text, pos):  # noqa: N802 - Qt API
                if text == self.specialValueText() or not bare(self, text):
                    return base.validate(self, text, pos)
                try:
                    native = self._native(text)
                except ValueError:
                    return state.Intermediate, text, pos
                found = base.validate(self, native, len(native))
                return (found[0] if isinstance(found, (tuple, list)) else found), text, pos

            def valueFromText(self, text):  # noqa: N802 - Qt API
                if text == self.specialValueText() or not bare(self, text):
                    return base.valueFromText(self, text)
                try:
                    return base.valueFromText(self, self._native(text))
                except ValueError:
                    return self.value()

            def fixup(self, text):
                why = problem(self, text) if bare(self, text) else ""
                if why:
                    from .statusbar import say  # noqa: PLC0415

                    say(tr("%s. The value before it is kept.") % why.rstrip("."), 8000)
                    QtWidgets.QToolTip.showText(self.mapToGlobal(self.rect().bottomLeft()), why, self)
                    return text  # Qt would take the commas out in an English format: 1,2,3 -> 123
                return base.fixup(self, text)

        _CLASS.append(NumberSpinBox)
    return _CLASS[0](parent) if parent is not None else _CLASS[0]()


_CLASS: list = []


def ask_number(parent, title, label, value, name=""):  # pragma: no cover - GUI
    """``QInputDialog.getDouble`` with a `number_spin_box`: ``(number, accepted)``. An unclear number is told and the
    dialog stays. *name* is the dialog's object name, its box is ``name + "_value"``."""
    from PySide import QtWidgets  # noqa: PLC0415

    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle(title)
    box = number_spin_box(dialog)
    if name:
        dialog.setObjectName(name)
        box.setObjectName(name + "_value")
    box.setDecimals(6)
    box.setRange(-1.0e9, 1.0e9)
    box.setValue(float(value))
    box.selectAll()
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
    layout = QtWidgets.QVBoxLayout(dialog)
    for widget in (QtWidgets.QLabel(label, dialog), box, buttons):
        layout.addWidget(widget)

    typed = [""]  # Enter and OK make the box put the value before an unreadable text back, before `accept`
    box.lineEdit().textEdited.connect(lambda text: typed.__setitem__(0, text))

    def accept():
        text, typed[0] = typed[0], ""
        why = problem(box, text)
        if why:
            QtWidgets.QToolTip.showText(box.mapToGlobal(box.rect().bottomLeft()), why, box)
            box.setFocus()
        else:
            dialog.accept()

    buttons.button(QtWidgets.QDialogButtonBox.Ok).setAutoDefault(True)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    accepted = bool(dialog.exec())
    number = box.value()
    dialog.deleteLater()
    return number, accepted
