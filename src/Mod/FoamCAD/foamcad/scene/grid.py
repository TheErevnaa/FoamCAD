# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica
# Ported from ShowRoom (HelperTools/dynamic_grid.py), LGPL-2.1-or-later; modified for FoamCAD: the geometry and
# the placement are pure functions here, drawn by Gui/scene_fx/grid_view.py.
"""The dynamic grid's geometry and where it sits (PLAN-028 A5), without Coin or the document.

``Dynamic`` keeps the grid at the lowest point of what the view shows (``position``); the lines run from -half to
+half in steps of ``Spacing`` (``extent``), at most ``MAX_LINES`` a direction. ``fit`` sizes a grid from the scene
box as upstream: the square grid reaches well beyond the model, the compass rose is a circle just around it.
"""

from __future__ import annotations

import math

MAX_LINES = 2000  # per direction: more only freezes the view
ROSE_SEGMENTS = 96
#: upstream: the rose's circle is dashed (pattern, width); its ticks and the axes are 2 px
ROSE_DASH, ROSE_DASH_WIDTH = 0xCCCC, 1.6
#: upstream: the compass letters (14 px, dark grey) sit at 1.2 x the radius
ROSE_LETTERS, LETTER_AT, LETTER_SIZE, LETTER_RGB = "NESW", 1.2, 14, (0x3a / 255.0, 0x3f / 255.0, 0x4a / 255.0)
#: upstream: the rose is rounded more finely than the square grid when it is fitted
NICE_STEPS = (1, 2, 5, 10)
ROSE_NICE_STEPS = (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10)


def nice(value: float, steps=NICE_STEPS) -> float:
    """Round up to a round number: 1, 2 or 5 times a power of ten by default (upstream ``_nice``)."""
    if value <= 0:
        return 1.0
    power = 10 ** math.floor(math.log10(value))
    for step in steps:
        if value <= step * power + 1e-9:
            return step * power
    return 10 * power


def fit(box, style: str = "Grid"):
    """(size, spacing) for a grid over ``box`` (xmin, ymin, zmin, xmax, ymax, zmax), or None for an empty one.

    As upstream ``fit_to_model``: size = nice(1.5 x diagonal) for the grid, nice(diagonal) with the finer steps
    for the rose; spacing = nice(1.5 x diagonal) / 20. Deviation (GR04/GR05 improved): fractions are kept, so a
    model under 13 mm gets a spacing under 1 mm (upstream stores whole millimetres)."""
    if box is None:
        return None
    diagonal = math.dist(box[:3], box[3:])
    if not math.isfinite(diagonal) or diagonal <= 0:
        return None
    grid_side = nice(diagonal * 1.5)
    side = nice(diagonal, ROSE_NICE_STEPS) if style == "Compass rose" else grid_side
    return max(side, 1.0), max(grid_side / 20.0, 0.01)


def extent(size: float, spacing: float) -> tuple[int, float, bool]:
    """(steps each side of the axis, spacing, limited): the grid's half side is ``steps * spacing``."""
    size, spacing = max(float(size), 1e-9), max(float(spacing), 1e-9)
    steps = max(int(math.floor((size / 2.0) / spacing + 1e-9)), 1)
    limited = steps > MAX_LINES // 2
    return (MAX_LINES // 2 if limited else steps), spacing, limited


def square_lines(steps: int, spacing: float) -> tuple[list, list]:
    """(points, vertices per line) of the grid lines, the two axes left out (they are drawn in their colours)."""
    half = steps * spacing
    points, counts = [], []
    for i in range(-steps, steps + 1):
        if i == 0:
            continue
        v = i * spacing
        points += [(-half, v, 0.0), (half, v, 0.0), (v, -half, 0.0), (v, half, 0.0)]
        counts += [2, 2]
    return points, counts


def axes(half: float) -> list:
    """[(rgb, (start, end))]: X red, Y green (upstream (0, 1, 0))."""
    return [((1.0, 0.0, 0.0), ((-half, 0.0, 0.0), (half, 0.0, 0.0))),
            ((0.0, 1.0, 0.0), ((0.0, -half, 0.0), (0.0, half, 0.0)))]


def _compass(deg: float) -> tuple[float, float]:
    t = math.radians(deg)
    return math.sin(t), math.cos(t)


def rose_circle(half: float) -> list:
    """The rose's circle (drawn dashed), starting at north (+Y)."""
    return [(half * math.sin(t), half * math.cos(t), 0.0)
            for t in (i * 2.0 * math.pi / ROSE_SEGMENTS for i in range(ROSE_SEGMENTS + 1))]


def rose_ticks(half: float) -> list:
    """[(inner, outer)] of the four ticks: from the circle out to 1.08 x the radius (upstream)."""
    out = []
    for deg in (0, 90, 180, 270):
        dx, dy = _compass(deg)
        out.append(((dx * half, dy * half, 0.0), (dx * half * 1.08, dy * half * 1.08, 0.0)))
    return out


def rose_letters(half: float) -> list:
    """[(letter, (x, y, z))]: N E S W at ``LETTER_AT`` x the radius."""
    return [(ROSE_LETTERS[i], (dx * half * LETTER_AT, dy * half * LETTER_AT, 0.0))
            for i, (dx, dy) in enumerate(_compass(deg) for deg in (0, 90, 180, 270))]


def rose(half: float) -> tuple[list, list]:
    """(points, vertices per line) of the compass rose's lines: the circle, then the four ticks."""
    circle = rose_circle(half)
    points, counts = list(circle), [len(circle)]
    for inner, outer in rose_ticks(half):
        points += [inner, outer]
        counts.append(2)
    return points, counts


def ground_outline(half: float, style: str) -> list:
    """The ground plane: a square under the grid, a disc under the rose."""
    if style == "Compass rose":
        return [(half * 1.3 * math.cos(t), half * 1.3 * math.sin(t), 0.0)
                for t in (i * 2.0 * math.pi / ROSE_SEGMENTS for i in range(ROSE_SEGMENTS))]
    return [(-half, -half, 0.0), (half, -half, 0.0), (half, half, 0.0), (-half, half, 0.0)]


def position(box, dynamic: bool, z_offset: float, center: bool, base=None) -> tuple[float, float, float]:
    """Where the grid's centre goes: a dynamic grid on the lowest point of ``box`` plus ``z_offset`` (centred under
    the box when ``center``); a fixed one, or one over an empty scene, at the origin raised by ``z_offset``.

    ``base`` is the grid's Placement base (PLAN-028 PC, GR02), as upstream: a fixed grid, or one over an empty
    scene, sits at it; a dynamic one keeps its x, y unless centred. Deviation: ``z_offset`` still raises a fixed
    grid, as it did before the Placement (upstream uses it for the dynamic grid only), so no stored grid moves.
    A grid saved before it had a Placement passes None and keeps the behaviour above."""
    if base is None:
        if not dynamic or box is None:
            return 0.0, 0.0, float(z_offset)
        x, y = ((box[0] + box[3]) / 2.0, (box[1] + box[4]) / 2.0) if center else (0.0, 0.0)
        return x, y, box[2] + float(z_offset)
    bx, by, bz = (float(c) for c in base)
    if not dynamic or box is None:
        return bx, by, bz + float(z_offset)
    x, y = ((box[0] + box[3]) / 2.0, (box[1] + box[4]) / 2.0) if center else (bx, by)
    return x, y, box[2] + float(z_offset)
