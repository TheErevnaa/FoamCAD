# SPDX-License-Identifier: LGPL-2.1-or-later
"""How a typed number is read (PLAN-038, F-14-1): the App side of the one rule; the C++ side is src/Gui/NumberText.h.

1. A sign that forms no proper thousands group is the decimal sign: 0,5  12,75  1234,567  0,125.
2. Both signs in one number: the last is the decimal sign, the ones before must be proper groups.
3. One sign with exactly three digits behind it: the format's decimal sign and a sign the format does not use are
   decimal; the format's group sign separates thousands, unless it is the decimal sign of the window's language: unclear.
4. The same sign twice or more separates thousands if all groups are proper.

A file or a list of numbers has no format: see ``Cells`` and ``split_list``. Whatever is unclear or no number is a
ValueError with the reason. ``Test/p38_number_cases.py`` is the one table that checks both sides. Pure.
"""

from __future__ import annotations

import math
import re

_THREE = re.compile(r"[1-9][0-9]{0,2}(?:[^0-9][0-9]{3})+")
_APOSTROPHE = "['\u2019]"
_INDIAN = re.compile(r"[1-9][0-9]?(?:[^0-9][0-9]{2})+[^0-9][0-9]{3}")


def _kind(text: str) -> tuple:
    """``(digits before, digits behind, last sign, what)`` of one number; what: "plain", "decimal", "thousands",
    "either" (one sign, three digits behind it: rule 3) or "" (no number)."""
    signs = re.findall("[^0-9]", text)
    if not signs:
        return text, "", "", "plain"
    last = signs[-1]
    head, _, tail = text.rpartition(last)
    whole = re.sub("[^0-9]", "", head)
    if len(set(signs)) > 1:  # rule 2
        before = set(signs[:-1])
        good = last in ".," and len(before) == 1 and last not in before and (
            _THREE.fullmatch(head) or _INDIAN.fullmatch(head))
        return whole, tail, last, "decimal" if good else ""
    if _THREE.fullmatch(text) or _INDIAN.fullmatch(text):
        return whole, tail, last, "thousands" if len(signs) > 1 else "either"
    return whole, tail, last, "decimal" if len(signs) == 1 and last in ".," else ""  # rule 1


def _unclear(text: str, whole: str, decimal: str, tail: str) -> str:
    return f"'{text}' is unclear: type {whole + tail} or {whole + decimal + tail}."


def _plain(text: str, decimal: str, group: str, window_decimal: str) -> str:
    """One number (digits with signs between them) with a point as decimal sign and without groups."""
    whole, tail, sign, what = _kind(text)
    if what == "either":  # rule 3
        if sign == group == window_decimal:
            raise ValueError(_unclear(text, whole, decimal, tail))
        what = "thousands" if sign == group else "decimal"
    if not what:
        raise ValueError(f"'{text}' is not a number.")
    return whole + "." + tail if what == "decimal" else whole + tail


def _tokens(text: str, group: str):
    """Names, cell addresses and texts in << >>, which are not read; numbers; everything else."""
    # A format that groups with a narrow space: people type any space ("1 1/2" is no such number); either apostrophe
    sign = ("[ \u00a0\u202f](?=[0-9]+(?![0-9/]))" if group.isspace() else
            _APOSTROPHE if re.fullmatch(_APOSTROPHE, group) else re.escape(group) or "[.,]")
    return re.finditer(r"(?P<skip><<(?:\\.|[^\\>]|>(?!>))*>>|[^\W\d]\w*(?:\.[^\W\d]\w*)*)"
                       r"|(?P<number>[.,]?[0-9]+(?:(?:[.,]|%s)[0-9]+)*)|(?P<other>\s+|.)" % sign, text, re.DOTALL)


def _semicolon_inside(text: str) -> bool:
    """Whether a semicolon separates the arguments of the function whose bracket opened just before *text*."""
    depth = 0
    for char in text:
        if char == ";" and depth == 0:
            return True
        depth += {"(": 1, ")": -1}.get(char, 0)
        if depth < 0:
            break
    return False


def to_plain(text: str, decimal: str = ".", group: str = ",", window_decimal: str = ".") -> str:
    """*text* with every number in it written with a point and without groups, all else as it is.

    In the brackets of a function a semicolon, or a comma where the comma is not the format's decimal sign, separates
    the arguments; both come out as a comma, which `foamcad.param.formula` reads. ValueError when a number is unclear."""
    out, brackets = [], []  # brackets: (it holds the arguments of a function, semicolons separate them)
    after_name = after_operand = False
    for match in _tokens(text, group):
        token = match.group(0)
        inside, semicolon = brackets[-1] if brackets else (False, False)
        if match.lastgroup == "skip":
            out.append(token)
            after_name = after_operand = True
        elif match.lastgroup == "number":
            token = re.sub(rf"\s|{_APOSTROPHE}", group, token)
            parts = [token]
            if inside and not semicolon and decimal != ",":
                parts = token.split(",")
            elif after_operand and token.startswith(","):
                parts = ["", token[1:]]
            out.append(",".join(_plain(part, decimal, group, window_decimal) for part in parts))
            after_name, after_operand = False, True
        else:
            out.append("," if token == ";" and inside else token)
            if token == "(":
                brackets.append((after_name, _semicolon_inside(text[match.end():])))
                after_name = after_operand = False
            elif token == ")":
                if brackets:
                    brackets.pop()
                after_name, after_operand = False, True
            elif not token.isspace():
                after_name, after_operand = False, token in "]\"'"
    return "".join(out)


def _number(plain: str, text: str) -> float:
    try:
        value = float(plain)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise ValueError(f"'{text}' is not a number.")
    return value


def read(text: str, decimal: str = ".", group: str = ",", window_decimal: str = ".") -> float:
    """The number a person typed: *decimal* and *group* are the signs of the number format, *window_decimal* is the
    decimal sign of the window's language."""
    text = str(text).strip()
    return _number(to_plain(text, decimal, group, window_decimal), text)


# ------------------------------------------------------------ files and lists: no number format, the same on every PC

_CELL = re.compile("([-+]?)([.,]?[0-9]+(?:[.,'\u2019\u00a0\u202f][0-9]+)*)(?:\\.(?![0-9]))?((?:[eE][-+]?[0-9]+)?)"
                   r"\s*(.*)", re.DOTALL)


class Cells:
    """The numbers in the cells of one file. The point is decimal. What the comma is in ``1,234``, the other cells say
    when they show one decimal sign only; else that cell is refused. ``1.234`` is refused only when the others show
    a decimal comma and no decimal point.

        cells = Cells(texts of all cells)
        number, unit = cells.read("12,5 mm")      # 12.5, "mm"
    """

    def __init__(self, texts):
        self._decimals = set()
        for text in texts:
            match = _CELL.fullmatch(str(text).strip())
            _, _, sign, what = _kind(match.group(2)) if match else ("", "", "", "")
            if what == "decimal":
                self._decimals.add(sign)
            elif what == "thousands" and sign in ".,":
                self._decimals.add("." if sign == "," else ",")

    def read(self, text: str) -> tuple:
        """``(number, the text behind it)``."""
        text = str(text).strip()
        match = _CELL.fullmatch(text)
        if not match:
            raise ValueError(f"'{text}' is not a number.")
        minus, digits, exponent, unit = match.groups()
        whole, tail, sign, what = _kind(digits)
        group = "" if sign in (".", ",") else sign
        if what == "either" and not group:
            if sign == "," and self._decimals == {"."}:
                group = ","
            elif sign == "," and self._decimals != {","} or sign == "." and self._decimals == {","}:
                raise ValueError(_unclear(digits, whole, ".", tail))
        return _number(minus + _plain(digits, ".", group, "") + exponent, text), unit


def split_list(text: str, count: int = 0) -> list:
    """The numbers of one list, still as texts (each for ``list_number``). A semicolon, tab or space between the numbers
    makes the comma the decimal sign (``1,5;2,5`` and ``1,5 2,5``); a list with commas only stays a list (``1,2,3`` and
    ``1, 2, 3``). *count*: how many numbers belong there. ValueError when it is unclear (``1,5, 2,5``)."""
    every = [part for part in re.split(r"[,;\s]+", text) if part]
    cells = [part.rstrip(",") for part in re.split(r"[;\s]+", text.strip()) if part.rstrip(",")]
    commas = [cell for cell in cells if "," in cell and re.fullmatch("[-+0-9.,eE]+", cell)]
    if not commas or len(cells) == 1 != count or count and len(every) == count != len(cells):
        return every
    try:
        for cell in commas:
            list_number(cell)
    except ValueError:
        return every  # 1.5,2.5 3.5: these commas separate
    if re.search(r",\s|\s,", text.strip()):
        raise ValueError(f"'{text.strip()}' is unclear: write a point as decimal sign, or a semicolon between the "
                         "numbers.")
    return cells


def list_number(text: str) -> float:
    """One number of ``split_list``."""
    return read(text, ",", "", "")


def read_list(text: str, count: int = 0) -> list:
    """The numbers of one list (``split_list``)."""
    return [list_number(part) for part in split_list(text, count)]
