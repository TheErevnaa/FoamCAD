# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-19: command-line coordinate entry for the Drafting point tools.

Draft asks for a point in three fields (X, Y, Z), one Enter each, and the mouse may overwrite a typed value
after a second. Here the field that has the focus (X, or Length) also takes a whole point, CAD style:

    10,20        absolute, working-plane coordinates (10;20 too; a third number is the height)
    @5,0         relative to the last point
    @25<30       relative polar: distance 25 at 30 degrees in the working plane
    25<30        polar from the working-plane origin

Each number may carry a unit (``1 in``, ``30 deg``) and is read by the one number rule (`number_box`, F-14-1): beside
a semicolon ``12,5`` is 12.5 in every number format. Enter hands the point to the stock
``DraftToolBar.validatePoint`` -- the same path as the three fields -- so every Draft tool that takes points
takes these. While such text is typed the mouse does not move the point. Draft's one-letter shortcuts still
work: the syntax uses no letters.

`parse_coordinate` is pure; the rest needs the Draft GUI.
"""

from __future__ import annotations

import math
import re
import time
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
    from . import number_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]
    import number_box  # type: ignore[no-redef]
from foamcad.cad.number_text import split_list, to_plain


def is_coordinate_text(text: str, decimal: str = ".") -> bool:
    """Whether `text` is meant as a whole point (not one number for the field)."""
    text = text.strip()
    if not text:
        return False
    if text.startswith("@") or ";" in text or "<" in text:
        return True
    return decimal != "," and "," in text


def _number(token: str, to_mm, what: str, plain) -> float:
    token = token.strip()
    if not token:
        raise ValueError(tr("a %s is missing") % what)
    token = plain(token)
    try:
        return float(token)
    except ValueError:
        pass
    if to_mm is None:
        raise ValueError(tr("%r is not a number") % token)
    try:
        return float(to_mm(token))
    except Exception as exc:  # noqa: BLE001 - the unit parser raises its own types
        raise ValueError(tr("%r is not a %s (%s)") % (token, what, exc)) from None


def _split(body: str) -> list:
    """The numbers of a point without a semicolon, in a format with a decimal point: commas separate. ValueError when
    they could be decimal signs as well (``1,5, 2,5``)."""
    parts = body.split(",")
    if all(part.strip() for part in parts) and re.fullmatch(r"[-+0-9.,eE\s]+", body):
        return split_list(body)
    return parts


def parse_coordinate(text: str, decimal: str = ".", to_mm=None, to_deg=None, plain=None):
    """``(dx, dy, dz), relative`` in working-plane millimetres for a typed point.

    `to_mm` / `to_deg` turn a token with a unit into millimetres / degrees (FoamApp.Units in the GUI); without
    them only plain numbers are accepted. `plain` writes a typed number with a point (`number_box.plain` of the field;
    without it the format that has the sign `decimal`). Raises ValueError with the reason for text that is not a point.
    """
    plain = plain or (lambda token: to_plain(token, decimal, "," if decimal == "." else ".", decimal))
    raw = text.strip()
    relative = raw.startswith("@")
    body = raw[1:].strip() if relative else raw
    if not body:
        raise ValueError(tr("type x,y  @dx,dy  or  @distance<angle"))
    if "<" in body:
        distance, _, angle = body.partition("<")
        if "<" in angle:
            raise ValueError(tr("one < only: distance<angle"))
        d = _number(distance, to_mm, tr("distance"), plain)
        token = plain(angle.strip())
        try:
            a = float(token)
        except ValueError:
            if to_deg is None:
                raise ValueError(tr("%r is not an angle") % token) from None
            try:
                a = float(to_deg(token))
            except Exception as exc:  # noqa: BLE001
                raise ValueError(tr("%r is not an angle (%s)") % (token, exc)) from None
        r = math.radians(a)
        return (d * math.cos(r), d * math.sin(r), 0.0), relative
    separator = ";" if (";" in body or decimal == ",") else ","
    parts = body.split(separator) if separator == ";" else _split(body)
    if len(parts) not in (2, 3):
        raise ValueError(tr("two or three numbers: x%sy[%sz]") % (separator, separator))
    values = [_number(p, to_mm, tr("coordinate"), plain) for p in parts]
    if len(values) == 2:
        values.append(0.0)
    return tuple(values), relative


# --------------------------------------------------------------------------- GUI


def _units():  # pragma: no cover - GUI
    import FoamApp  # noqa: PLC0415

    def to_mm(token):
        return FoamApp.Units.Quantity(token).getValueAs("mm").Value

    def to_deg(token):
        return FoamApp.Units.Quantity(token).getValueAs("deg").Value

    return to_mm, to_deg


def _decimal(field):  # pragma: no cover - GUI
    return number_box.signs(field)[0]


def enter_point(toolbar, text) -> bool:  # pragma: no cover - GUI
    """Hand a typed point to the stock point path; False (with the reason on the status bar) when it is not one."""
    from .statusbar import user_error  # noqa: PLC0415

    to_mm, to_deg = _units()
    field = toolbar.xValue
    try:
        (x, y, z), relative = parse_coordinate(text, _decimal(field), to_mm, to_deg,
                                               lambda token: number_box.plain(field, token))
    except ValueError as exc:
        user_error(tr("[FoamCAD] Point: %s\n") % kernel_words(exc))
        return False
    saved = toolbar.globalMode, toolbar.relativeMode
    toolbar.x, toolbar.y, toolbar.z = x, y, z
    toolbar.globalMode, toolbar.relativeMode = False, relative   # working-plane coordinates, as typed
    try:
        toolbar.validatePoint()
    finally:
        toolbar.globalMode, toolbar.relativeMode = saved
    _show_numbers(toolbar, (x, y, z))
    return True


def _show_numbers(toolbar, values):  # pragma: no cover - GUI
    """BUG-2944: the boxes show the point just taken as numbers, not the typed "10,20" left verbatim in X."""
    toolbar.display_point_active = True  # the boxes' own valueChanged must not move the point
    try:
        for name, value in zip(("xValue", "yValue", "zValue"), values):
            box = getattr(toolbar, name, None)
            if box is not None:
                box.setText(("%g" % value).replace(".", _decimal(box)))
    finally:
        toolbar.display_point_active = False


def _hold_mouse(toolbar):  # pragma: no cover - GUI
    """The mouse must not overwrite a point being typed: stock re-enables it after `MouseDelay` seconds unless a
    new input started, so mark one."""
    toolbar.mouse = False
    toolbar.mouse_delay_input_start = time.time()


def _attach(toolbar):  # pragma: no cover - GUI
    from PySide import QtCore  # noqa: PLC0415

    fields =[getattr(toolbar, name, None) for name in ("xValue", "lengthValue")]
    for field in fields:
        if field is None or field.property("foamcadCoordinateEntry"):
            continue
        field.setProperty("foamcadCoordinateEntry", True)
        field.setToolTip((field.toolTip() + "\n" if field.toolTip() else "")
                         + tr("Or type a whole point: x,y  @dx,dy  @distance<angle, then Enter"))

        def edited(text, _toolbar=toolbar, _field=field):
            if is_coordinate_text(text, _decimal(_field)):
                _hold_mouse(_toolbar)

        field.textEdited.connect(edited)

        class _Enter(QtCore.QObject):
            def eventFilter(self, watched, event, _toolbar=toolbar):
                if (event.type() == QtCore.QEvent.KeyPress
                        and event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter)
                        and is_coordinate_text(watched.text(), _decimal(watched))):
                    if enter_point(_toolbar, watched.text()):
                        watched.selectAll()
                    return True   # never let the stock field parse "10,20" as one number
                return False

        keeper = _Enter(field)   # parented to the field: lives and dies with it
        field.installEventFilter(keeper)
        field._foamcad_coordinate_entry = keeper   # and keep the Python wrapper alive


#: BUG-3354 (W7-X3): the stock Draft value fields a typed value is checked in before Enter or Tab takes it.
VALUE_FIELDS = ("xValue", "yValue", "zValue", "lengthValue", "angleValue", "radiusValue")


def value_problem(text: str, to_quantity, field=None, whole_point: bool = True) -> str | None:
    """BUG-3354 (W7-X3): why the text typed in a Draft value field is refused, or None (pure). An empty field and
    a whole point ("10,20", for X and Length) are the stock path's; anything else must read as a number or a
    quantity ("12", "1 in", "2*5 mm"). `whole_point`: the field takes one. Stock left "abc" in the box and went on silently (Polyline even closed)."""
    text = str(text or "").strip()
    if not text or whole_point and is_coordinate_text(text, number_box.signs(field)[0]):
        return None
    try:
        text = number_box.plain(field, text)
    except ValueError as exc:
        return str(exc)
    try:
        to_quantity(text)
    except Exception:  # noqa: BLE001 - any parse failure is a refusal
        return tr("'{text}' is not a number or a length; type a value such as 12 or 12 mm").format(text=text)
    return None


#: BUG-3475 (W7-X17): Draft's in-command shortcuts that end the tool or drop its points, and the toolbar button
#: each needs shown (None: always). Stock ran them on the first letter typed in a field, so "abc" in Polyline ran
#: Exit (A) and ended the command with nothing made and no reason.
ENDING_SHORTCUTS = {"Exit": "finishButton", "Close": "closeButton", "Wipe": "wipeButton", "Undo": None}


def held_shortcut(text: str, letters) -> bool:
    """BUG-3475: whether the stock shortcut check must not run on this edit (pure): the field's text starts with
    the letter of an ending shortcut (*letters*: letter -> name). Such a letter acts only alone and on Enter
    (`typed_shortcut`); anything longer is a value the Enter check refuses with the reason."""
    text = str(text or "")
    return bool(text) and text[0].upper() in letters


def typed_shortcut(text: str, letters):
    """BUG-3475: the ending shortcut a field holding just its letter names on Enter, or None (pure)."""
    text = str(text or "").strip().upper()
    return letters.get(text) if len(text) == 1 else None


def _ending_letters():  # pragma: no cover - GUI
    from draftutils import params  # noqa: PLC0415

    letters = {}
    for name in ENDING_SHORTCUTS:
        letter = str(params.get_param("inCommandShortcut" + name) or "").strip().upper()
        if len(letter) == 1:
            letters[letter] = name
    return letters


def _run_shortcut(toolbar, name, letter):  # pragma: no cover - GUI
    """Run the ending shortcut *name* through the stock check; False when its button is not shown (the letter
    is then refused as a value)."""
    button = ENDING_SHORTCUTS[name]
    if button is not None and not getattr(getattr(toolbar, button, None), "isVisible", lambda: False)():
        return False
    type(toolbar)._foamcad_stock_special(toolbar, letter)
    return True


def _check_values(toolbar):  # pragma: no cover - GUI
    """Enter or Tab with an unreadable value in a Draft field is refused with the reason (BUG-3354)."""
    from PySide import QtCore  # noqa: PLC0415

    import FoamApp  # noqa: PLC0415

    for name in VALUE_FIELDS:
        field = getattr(toolbar, name, None)
        if field is None or field.property("foamcadValueCheck"):
            continue
        field.setProperty("foamcadValueCheck", True)

        class _Check(QtCore.QObject):
            def eventFilter(self, watched, event, _name=name):
                if event.type() != QtCore.QEvent.KeyPress or event.key() not in (
                        QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter, QtCore.Qt.Key_Tab, QtCore.Qt.Key_Backtab):
                    return False
                if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                    letters = _ending_letters()
                    shortcut = typed_shortcut(watched.text(), letters)
                    if shortcut is not None and _run_shortcut(toolbar, shortcut, watched.text().strip().upper()):
                        return True  # BUG-3475: the letter alone + Enter runs its shortcut
                why = value_problem(watched.text(), FoamApp.Units.Quantity, watched, _name in ("xValue", "lengthValue"))
                if why is None:
                    return False
                from .statusbar import user_error  # noqa: PLC0415

                user_error(tr("[FoamCAD] Draft: %s\n") % why)
                watched.setToolTip(why)
                watched.selectAll()
                return True  # the field keeps the focus and its text; nothing is taken

        keeper = _Check(field)   # parented to the field: lives and dies with it
        field.installEventFilter(keeper)
        field._foamcad_value_check = keeper


def install_coordinate_entry() -> bool:  # pragma: no cover - GUI
    """Patch `DraftToolBar.pointUi` so every point prompt takes typed points. Idempotent."""
    try:
        import DraftGui  # noqa: PLC0415
    except ImportError:
        return False
    cls = DraftGui.DraftToolBar
    if getattr(cls, "_foamcad_coordinate_entry", False):
        return True
    stock = cls.pointUi
    stock_task = getattr(cls, "taskUi", None)

    def point_ui(self, *args, **kwargs):
        result = stock(self, *args, **kwargs)
        _attach(self)
        return result

    def task_ui(self, *args, **kwargs):
        result = stock_task(self, *args, **kwargs)
        _check_values(self)  # BUG-3354: every Draft tool's fields are made here
        from . import draft_placement  # noqa: PLC0415 - BUG-3358: Name/Layer/Plane group

        draft_placement.attach(self)
        return result

    stock_special = getattr(cls, "checkSpecialChars", None)

    def check_special_chars(self, txt):  # BUG-3475: an ending shortcut waits for Enter (`held_shortcut`)
        if held_shortcut(txt, _ending_letters()):
            self.setMouseMode(mode=False)  # the mouse must not overwrite the text being typed
            self.updateSnapper()
            return None
        return stock_special(self, txt)

    cls.pointUi = point_ui
    if stock_task is not None:
        cls.taskUi = task_ui
    if stock_special is not None:
        cls._foamcad_stock_special = stock_special
        cls.checkSpecialChars = check_special_chars  # setupToolBar connects the fields to it on every taskUi
    cls._foamcad_coordinate_entry = True
    from . import draft_placement  # noqa: PLC0415

    draft_placement.install()
    return True


__all__ = ["ENDING_SHORTCUTS", "VALUE_FIELDS", "enter_point", "held_shortcut", "install_coordinate_entry",
           "is_coordinate_text", "parse_coordinate", "typed_shortcut", "value_problem"]
