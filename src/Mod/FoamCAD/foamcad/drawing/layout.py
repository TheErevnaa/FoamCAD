# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1822: sheet layout arithmetic for the default placement of drawing items (no FoamCAD import).

Everything is a rectangle ``(x0, y0, x1, y1)`` in sheet millimetres (origin lower-left, y up).  The handlers measure
what is already on the sheet, then ask :func:`free_slot` for the free place nearest to where the item would like to
be, so a default placement never leaves the paper (``MARGIN_MM`` clearance), never lands on another view, table or
label, and gives a stable answer for the same sheet.
"""

from __future__ import annotations

#: Clearance every default-placed item keeps from the paper edge, millimetres.
MARGIN_MM = 12.0
#: Clearance between a default-placed item and what is already on the sheet.
GAP_MM = 6.0
#: One SVG user unit of a TechDraw spreadsheet view, millimetres (96 dpi): column widths and row heights are in these.
PX_MM = 25.4 / 96.0
#: Rough size of a text label on the sheet (3.5 mm characters): width per character and height.
LABEL_CHAR_MM = 2.2
LABEL_HEIGHT_MM = 5.0
#: A balloon bubble, millimetres across.
BALLOON_MM = 9.0


def inflate(rect, amount):
    return (rect[0] - amount, rect[1] - amount, rect[2] + amount, rect[3] + amount)


def overlaps(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def inside(rect, sheet, margin=MARGIN_MM):
    return rect[0] >= margin and rect[1] >= margin and rect[2] <= sheet[0] - margin and rect[3] <= sheet[1] - margin


def around(centre, size):
    return (centre[0] - size[0] / 2.0, centre[1] - size[1] / 2.0, centre[0] + size[0] / 2.0, centre[1] + size[1] / 2.0)


def centre_of(rect):
    return (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0


def label_size(text):
    return (max(1, len(str(text))) * LABEL_CHAR_MM, LABEL_HEIGHT_MM)


def free_slot(sheet, size, preferred, obstacles, margin=MARGIN_MM, gap=GAP_MM, step=2.0):
    """Centre of the free rectangle of ``size`` nearest to ``preferred``, or ``None`` when nothing fits.

    The rectangle stays ``margin`` inside the sheet and ``gap`` clear of every obstacle.  Candidates lie on a ``step``
    grid; ties go to the lower-left one, so the answer does not depend on dictionary or object order.
    """
    half_w, half_h = size[0] / 2.0, size[1] / 2.0
    lo_x, hi_x = margin + half_w, sheet[0] - margin - half_w
    lo_y, hi_y = margin + half_h, sheet[1] - margin - half_h
    if lo_x > hi_x or lo_y > hi_y:
        return None
    blocked = [inflate(o, gap) for o in obstacles]
    px = min(max(preferred[0], lo_x), hi_x)
    py = min(max(preferred[1], lo_y), hi_y)
    best = None
    nx = int((hi_x - lo_x) / step) + 1
    ny = int((hi_y - lo_y) / step) + 1
    for i in range(nx + 1):
        x = min(lo_x + i * step, hi_x)
        for j in range(ny + 1):
            y = min(lo_y + j * step, hi_y)
            rect = around((x, y), size)
            if any(overlaps(rect, b) for b in blocked):
                continue
            key = ((x - px) ** 2 + (y - py) ** 2, y, x)
            if best is None or key < best[0]:
                best = (key, (x, y))
    return None if best is None else best[1]


def table_size(column_px, row_px):
    """(width, height) mm of a TechDraw spreadsheet view whose columns and rows have these sizes in SVG units."""
    return sum(column_px) * PX_MM, sum(row_px) * PX_MM


def column_px(width_mm):
    return max(1, int(round(width_mm / PX_MM)))
