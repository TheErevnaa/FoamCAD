# SPDX-License-Identifier: LGPL-2.1-or-later
"""How large a note is drawn on the sheet, read from its font file (BUG-4881: its leader stops at the text).

TechDraw draws a rich annotation with Qt; this package has no Qt, and a leader is made in processes without a window,
so the widths come from the font's own tables. Kerning is left out.
"""

from __future__ import annotations

import functools
import html as _html
import os
import re
import struct

MM_PER_EM_POINT = 0.353 * 96.0 / 72.0  # QGIRichAnno::convertTextSizes, and Qt's 96 dots an inch
MARGIN_MM = 0.4  # Qt's margin of a text document, 4 sheet units
FRAME_MM = 1.0  # QGIRichAnno draws its frame this much larger than the text on every side
DEFAULT_FAMILY = "Segoe UI"  # what the window uses when the note names no font


@functools.lru_cache(maxsize=None)
def font_file(family):
    """Path of the regular font of ``family``, or None."""
    try:
        import winreg  # noqa: PLC0415

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
            name = winreg.QueryValueEx(key, "%s (TrueType)" % family)[0]
    except (ImportError, OSError):
        return None
    path = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts", name)
    return path if os.path.isfile(path) else None


@functools.lru_cache(maxsize=None)
def metrics(path):
    """``(line height, {character code: advance})`` of a TrueType font, in em."""
    with open(path, "rb") as handle:
        data = handle.read()

    def u16(at):
        return struct.unpack_from(">H", data, at)[0]

    tables = {data[12 + 16 * i:16 + 16 * i]: struct.unpack_from(">I", data, 20 + 16 * i)[0] for i in range(u16(4))}
    em = float(u16(tables[b"head"] + 18))
    last = u16(tables[b"hhea"] + 34) - 1
    height = (u16(tables[b"OS/2"] + 74) + u16(tables[b"OS/2"] + 76)) / em
    cmap = tables[b"cmap"]
    starts = [cmap + struct.unpack_from(">I", data, cmap + 8 + 8 * i)[0] for i in range(u16(cmap + 2))]
    sub = next(at for at in starts if u16(at) == 4)  # the Unicode table every TrueType font of Windows has
    count = u16(sub + 6) // 2
    ends, begins = sub + 14, sub + 16 + 2 * count
    advances = {}
    for i in range(count):
        first, delta, jump = (u16(begins + 2 * count * k + 2 * i) for k in range(3))
        for code in range(first, min(u16(ends + 2 * i), 0xFFFE) + 1):
            glyph = code if not jump else u16(begins + 4 * count + 2 * i + jump + 2 * (code - first))
            if glyph or not jump:
                glyph = (glyph + delta) & 0xFFFF
            if glyph:
                advances[code] = u16(tables[b"hmtx"] + 4 * min(glyph, last)) / em
    return height, advances


def _font(family):
    for name in (family, DEFAULT_FAMILY):
        path = font_file(name) if name else None
        if path:
            try:
                return metrics(path)
            except (KeyError, StopIteration, struct.error, OSError):
                pass
    return 1.33, {}


def note_em(html):
    """Letter em (mm) of a note's first text size."""
    return float((re.findall(r"font-size:(\d+)", html or "") or [14])[0]) * MM_PER_EM_POINT


def text_mm(html):
    """``(width, height)`` in mm of a note's HTML as the window draws it: one line a paragraph or line break."""
    body = re.sub(r"(?s)<head>.*?</head>", "", html or "")
    width = height = 0.0
    for part in re.findall(r"(?s)<p\b.*?</p>", body) or [body]:
        points = re.findall(r"font-size:(\d+)", part) or re.findall(r"font-size:(\d+)", body) or [14]
        family = re.search(r"font-family:'([^']*)'", part) or re.search(r"font-family:'([^']*)'", body)
        line, advances = _font(family.group(1) if family else "")
        em = max(float(p) for p in points) * MM_PER_EM_POINT
        for row in re.split(r"<br\s*/?>", part):
            text = " ".join(_html.unescape(re.sub(r"<[^>]+>", "", row)).split())
            width = max(width, em * sum(advances.get(ord(c), 0.6) for c in text))
            height += em * line
    return width + 2.0 * MARGIN_MM, height + 2.0 * MARGIN_MM


def note_box(html, frame=True):
    """``(left, right, down, up)`` in mm from the place of a note to the sides of its frame (or of its text)."""
    width, height = text_mm(html)
    more = FRAME_MM if frame else 0.0
    return width / 2.0 + more, width / 2.0 + more, height / 2.0 + more, height / 2.0 + more


#: Helvetica's advance widths, 1/1000 em, of the characters 32 to 126: the font of the PDF this package writes (pdf.py)
_HELVETICA = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556,
    556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556,
    556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584)
_HELVETICA_MORE = {"⌀": 778, "Ø": 778, "°": 400, "±": 584, "×": 584}


def printed_width(text, size):
    """Width (mm) of ``text`` printed at letter size ``size`` (mm)."""
    return size / 1000.0 * sum(_HELVETICA[ord(c) - 32] if " " <= c <= "~" else _HELVETICA_MORE.get(c, 556) for c in text)


def cut(centre, box):
    """Where a line from (0, 0) to ``centre`` meets the ``box`` (left, right, down, up) around it; ``centre`` itself
    when the line starts inside the box."""
    left, right, down, up = box
    x, y = -centre[0], -centre[1]  # from the text back to the arrow
    parts = [side / abs(way) for way, side in ((x, right if x > 0 else left), (y, up if y > 0 else down)) if way]
    part = min(parts, default=1.0)
    return tuple(centre) if part >= 1.0 else (centre[0] + x * part, centre[1] + y * part)
