# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-592 / DR-4 / DR-5: what the headless vector rendition (PDF, DXF, SVG, print) draws beyond views and dimensions.

``sheet_content`` (handlers.py) collects the lines and texts of a sheet from the TechDraw objects; this module adds
the template artwork (border, grid references, title block of the stock SVG template), hatching (a ``DrawGeomHatch``
or the default cut-face hatch of a section view), leaders and notes, SVG symbols (surface finish, GD&T, datums, weld
tiles) and the revision table.  The parsing and hatch geometry are pure functions (no FoamCAD), tested by
``Test/test_drawing_ext.py``.
"""

from __future__ import annotations

import math
import os
import re
import xml.etree.ElementTree as ET

# ------------------------------------------------------------------ pure: SVG -> lines and texts

_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_TOKEN = re.compile(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
BEZIER_STEPS = 8


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _style(element):
    """{property: value} from the ``style`` attribute and the presentation attributes of an element."""
    out = {}
    for key in ("stroke", "stroke-width", "fill", "font-size", "text-anchor", "display"):
        if element.get(key) is not None:
            out[key] = element.get(key)
    for part in (element.get("style") or "").split(";"):
        if ":" in part:
            key, value = part.split(":", 1)
            out[key.strip()] = value.strip()
    return out


def _number(text, default=0.0):
    match = _NUM.search(str(text or ""))
    return float(match.group(0)) if match else default


def _matrix(text):
    """The 2x3 matrix (a, b, c, d, e, f) of an SVG ``transform`` attribute (translate, scale, rotate, matrix)."""
    result = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        v = [float(n) for n in _NUM.findall(args)]
        if name == "translate":
            m = (1.0, 0.0, 0.0, 1.0, v[0], v[1] if len(v) > 1 else 0.0)
        elif name == "scale":
            m = (v[0], 0.0, 0.0, v[1] if len(v) > 1 else v[0], 0.0, 0.0)
        elif name == "rotate":
            a = math.radians(v[0])
            cx, cy = (v[1], v[2]) if len(v) > 2 else (0.0, 0.0)
            ca, sa = math.cos(a), math.sin(a)
            m = (ca, sa, -sa, ca, cx - ca * cx + sa * cy, cy - sa * cx - ca * cy)
        elif name == "matrix" and len(v) == 6:
            m = tuple(v)
        else:
            continue
        result = _compose(result, m)
    return result


def _compose(p, q):
    """``p`` applied after ``q`` (parent matrix p, child matrix q)."""
    return (p[0] * q[0] + p[2] * q[1], p[1] * q[0] + p[3] * q[1], p[0] * q[2] + p[2] * q[3], p[1] * q[2] + p[3] * q[3],
            p[0] * q[4] + p[2] * q[5] + p[4], p[1] * q[4] + p[3] * q[5] + p[5])


def _apply(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def path_polylines(d):
    """The polylines (lists of (x, y)) of an SVG path ``d``; curves are sampled, arcs become chords."""
    tokens = _TOKEN.findall(d or "")
    out, current, pos, start, i, cmd = [], [], (0.0, 0.0), (0.0, 0.0), 0, ""
    last_ctrl = None

    def take(n):
        nonlocal i
        vals = [float(t) for t in tokens[i:i + n]]
        i += n
        return vals

    while i < len(tokens):
        if re.fullmatch(r"[A-Za-z]", tokens[i]):
            cmd = tokens[i]
            i += 1
            if cmd in "Zz":
                if current:
                    current.append(start)
                    out.append(current)
                    current = []
                pos = start
                continue
        rel = cmd.islower()
        c = cmd.upper()
        try:
            if c == "M":
                x, y = take(2)
                pos = (pos[0] + x, pos[1] + y) if rel else (x, y)
                if current:
                    out.append(current)
                current, start = [pos], pos
                cmd = "l" if rel else "L"
            elif c == "L":
                x, y = take(2)
                pos = (pos[0] + x, pos[1] + y) if rel else (x, y)
                current.append(pos)
            elif c == "H":
                (x,) = take(1)
                pos = (pos[0] + x if rel else x, pos[1])
                current.append(pos)
            elif c == "V":
                (y,) = take(1)
                pos = (pos[0], pos[1] + y if rel else y)
                current.append(pos)
            elif c == "C":
                x1, y1, x2, y2, x, y = take(6)
                if rel:
                    x1, y1, x2, y2, x, y = (x1 + pos[0], y1 + pos[1], x2 + pos[0], y2 + pos[1], x + pos[0], y + pos[1])
                for k in range(1, BEZIER_STEPS + 1):
                    t = k / BEZIER_STEPS
                    u = 1 - t
                    current.append((u ** 3 * pos[0] + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t ** 3 * x,
                                    u ** 3 * pos[1] + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * y))
                pos = (x, y)
            elif c == "Q":
                x1, y1, x, y = take(4)
                if rel:
                    x1, y1, x, y = x1 + pos[0], y1 + pos[1], x + pos[0], y + pos[1]
                for k in range(1, BEZIER_STEPS + 1):
                    t = k / BEZIER_STEPS
                    u = 1 - t
                    current.append((u * u * pos[0] + 2 * u * t * x1 + t * t * x, u * u * pos[1] + 2 * u * t * y1 + t * t * y))
                pos = (x, y)
            elif c == "A":
                _rx, _ry, _rot, _large, _sweep, x, y = take(7)
                pos = (pos[0] + x, pos[1] + y) if rel else (x, y)
                current.append(pos)
            else:  # S, T: smooth curves are drawn to their end point
                n = 4 if c == "S" else 2
                vals = take(n)
                x, y = vals[-2], vals[-1]
                pos = (pos[0] + x, pos[1] + y) if rel else (x, y)
                current.append(pos)
        except ValueError:
            break
    if current:
        out.append(current)
    return out


def svg_primitives(svg_text, fields=None, min_text_mm=0.5):
    """``(lines, texts, width, height)`` of an SVG document in its own millimetres, y up from the bottom.

    ``lines``: ``[(points, style)]`` with style ``"solid"`` (stroke width >= 0.5) or ``"thin"``; ``texts``:
    ``[(x, y, string, size_mm)]``.  ``fields`` maps a template ``editable`` field name to the text it shows.  Elements with
    no stroke and no text (pure fills, such as trimming marks) are drawn as outlines.
    """
    fields = fields or {}
    root = ET.fromstring(svg_text)
    box = [float(n) for n in _NUM.findall(root.get("viewBox") or "")]
    width_attr, height_attr = root.get("width"), root.get("height")
    if len(box) == 4:
        vx, vy, vw, vh = box
    else:
        vx, vy, vw, vh = 0.0, 0.0, _number(width_attr, 100.0), _number(height_attr, 100.0)
    unit = 1.0
    if width_attr and "mm" in width_attr and vw:
        unit = _number(width_attr) / vw
    elif width_attr and "cm" in width_attr and vw:
        unit = _number(width_attr) * 10.0 / vw
    elif width_attr and "in" in width_attr and vw:
        unit = _number(width_attr) * 25.4 / vw
    width, height = vw * unit, vh * unit
    lines, texts = [], []

    def point(m, x, y):
        px, py = _apply(m, x, y)
        return ((px - vx) * unit, height - (py - vy) * unit)

    def walk(element, matrix, inherited):
        tag = _local(element.tag)
        if tag in ("defs", "metadata", "title", "desc", "clipPath", "mask", "pattern", "style"):
            return
        style = dict(inherited)
        style.update(_style(element))
        if style.get("display") == "none":
            return
        m = _compose(matrix, _matrix(element.get("transform")))
        stroke_w = _number(style.get("stroke-width"), 1.0) * unit * math.sqrt(abs(m[0] * m[3] - m[1] * m[2]))
        kind = "solid" if stroke_w >= 0.5 else "thin"
        if tag == "path":
            for poly in path_polylines(element.get("d")):
                if len(poly) > 1:
                    lines.append(([point(m, x, y) for x, y in poly], kind))
        elif tag == "rect":
            x, y = _number(element.get("x")), _number(element.get("y"))
            w, h = _number(element.get("width")), _number(element.get("height"))
            if w > 0 and h > 0:
                lines.append(([point(m, *p) for p in ((x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y))], kind))
        elif tag == "circle" or tag == "ellipse":
            cx, cy = _number(element.get("cx")), _number(element.get("cy"))
            rx = _number(element.get("r") if tag == "circle" else element.get("rx"))
            ry = rx if tag == "circle" else _number(element.get("ry"))
            if rx > 0 and ry > 0:
                lines.append(([point(m, cx + rx * math.cos(a * math.pi / 12), cy + ry * math.sin(a * math.pi / 12))
                               for a in range(25)], kind))
        elif tag == "line":
            lines.append(([point(m, _number(element.get("x1")), _number(element.get("y1"))),
                           point(m, _number(element.get("x2")), _number(element.get("y2")))], kind))
        elif tag in ("polyline", "polygon"):
            nums = [float(n) for n in _NUM.findall(element.get("points") or "")]
            pts = [point(m, nums[k], nums[k + 1]) for k in range(0, len(nums) - 1, 2)]
            if tag == "polygon" and pts:
                pts.append(pts[0])
            if len(pts) > 1:
                lines.append((pts, kind))
        elif tag == "text":
            string = "".join(element.itertext()).strip()
            name = next((v for k, v in element.attrib.items() if k.endswith("editable")), None)
            if name is not None and name in fields:
                string = str(fields[name])
            size = _number(style.get("font-size"), 3.5) * unit * math.sqrt(abs(m[0] * m[3] - m[1] * m[2]))
            if string and size >= min_text_mm:
                x, y = _number(element.get("x")), _number(element.get("y"))
                for child in element:
                    if _local(child.tag) == "tspan" and child.get("x") is not None:
                        x, y = _number(child.get("x")), _number(child.get("y"), y)
                        break
                px, py = point(m, x, y)
                shift = len(string) * size * 0.5
                anchor = style.get("text-anchor", "start")
                px -= shift / 2.0 if anchor == "middle" else shift if anchor == "end" else 0.0
                texts.append((px, py, string, size))
            return
        for child in element:
            walk(child, m, style)

    walk(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), {})
    return lines, texts, width, height


# ------------------------------------------------------------------ pure: crop windows and dimension lines

DIMENSION_LINE = 0.35  # mm: the line width TechDraw's spacing, overhang and gaps are multiples of


def clip_polyline(points, box):
    """BUG-4834: the pieces of a polyline inside ``box`` (left, bottom, right, top)."""
    pieces = []
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        t0, t1 = 0.0, 1.0
        for delta, room in ((x0 - x1, x0 - box[0]), (x1 - x0, box[2] - x0), (y0 - y1, y0 - box[1]), (y1 - y0, box[3] - y0)):
            if delta < 0.0:
                t0 = max(t0, room / delta)
            elif delta > 0.0:
                t1 = min(t1, room / delta)
            elif room < 0.0:
                t1 = -1.0
        if t0 > t1:
            continue
        a, b = [(x0 + t * (x1 - x0), y0 + t * (y1 - y0)) for t in (t0, t1)]
        if pieces and t0 == 0.0 and pieces[-1][-1] == a:
            pieces[-1].append(b)
        else:
            pieces.append([a, b])
    return pieces


def text_width(string, size):
    """Width (mm) of a label, near enough for its line."""
    return 0.5 * size * len(string)


def _reading(angle):
    """``angle`` turned to read from below or from the right: in [-90, 90] degrees (radians in and out)."""
    while angle > math.pi / 2 + 1e-9:
        angle -= math.pi
    while angle < -math.pi / 2 - 1e-9:
        angle += math.pi
    return angle


def _span_lines(origin, angle, low, high, label, half, arrows, size):
    """The dimension line through ``origin`` at ``angle`` from ``low`` to ``high``, run out to a label centred at
    ``label`` (its half width ``half``), with an arrowhead at each of ``arrows`` (positions, pointing out of the span; a
    label beside the span turns them round, onto a tail outside it)."""
    ux, uy = math.cos(angle), math.sin(angle)

    def at(s):
        return (origin[0] + s * ux, origin[1] + s * uy)

    start, end = min(low, label - half), max(high, label + half)
    turned = start < low or end > high
    heads = []
    for s in arrows:
        out = 1.0 if s == high else -1.0
        if turned:
            start, end = min(start, s + 2.0 * out * size), max(end, s + 2.0 * out * size)
        heads += _arrow(at(s), at(s + (out if turned else -out)), size)
    return [([at(start), at(end)], "thin")] + heads


def _extension_line(point, cross, hint):
    """From the measured ``point`` over the dimension line at ``cross`` (``hint``: its direction when they meet)."""
    over = 8.0 * DIMENSION_LINE
    dx, dy = cross[0] - point[0], cross[1] - point[1]
    length = math.hypot(dx, dy)
    ux, uy = (dx / length, dy / length) if length > 1e-7 else (math.cos(hint), math.sin(hint))
    start = point if length > over else (cross[0] - over * ux, cross[1] - over * uy)
    return [([start, (cross[0] + over * ux, cross[1] + over * uy)], "thin")]


def dimension_lines(kind, points, label, width, height, arrow=3.5, radius=0.0):
    """BUG-4835: ``(lines, turn)`` of a dimension as the drawing window draws it (ISO, label along its line): ``turn``
    is the label's angle in degrees. ``label`` is the centre of the text, ``width`` and ``height`` its size, ``arrow``
    the arrowhead length (0: none). ``points`` by ``kind``: 'horizontal', 'vertical' and 'aligned' the two measured
    points; 'diameter' the centre; 'radius' the centre, and for an arc its two ends and its middle; 'angle' a point on
    each side, then the vertex."""
    half, clear = width / 2.0 + DIMENSION_LINE, height / 2.0 + 2.0 * DIMENSION_LINE
    if kind in ("horizontal", "vertical", "aligned"):
        a, b = points
        turn = {"horizontal": 0.0, "vertical": math.pi / 2}.get(kind)
        if turn is None:
            turn = _reading(math.atan2(b[1] - a[1], b[0] - a[0]))
        ux, uy = math.cos(turn), math.sin(turn)
        origin = (label[0] + clear * uy, label[1] - clear * ux)  # the line lies under the text
        cross = [((p[0] - origin[0]) * ux + (p[1] - origin[1]) * uy) for p in (a, b)]
        lines = _span_lines(origin, turn, min(cross), max(cross), 0.0, half, cross if arrow else (), arrow)
        for p, s in zip((a, b), cross):
            lines += _extension_line(p, (origin[0] + s * ux, origin[1] + s * uy), turn + math.pi / 2)
        return lines, math.degrees(turn)
    if kind == "angle":
        a, b, vertex = points
        out = math.atan2(label[1] - vertex[1], label[0] - vertex[0])
        far = math.hypot(label[0] - vertex[0], label[1] - vertex[1])
        turn = _reading(out + math.pi / 2)
        side = 1.0 if math.cos(turn - out - math.pi / 2) > 0.0 else -1.0  # -1: the text reads with its foot outwards
        r = far + side * clear
        r = r if r > 0.0 else far
        start = math.atan2(a[1] - vertex[1], a[0] - vertex[0])
        sweep = math.remainder(math.atan2(b[1] - vertex[1], b[0] - vertex[0]) - start, 2.0 * math.pi)
        if sweep < 0.0:
            start, sweep = start + sweep, -sweep
        where = start + sweep / 2.0 + math.remainder(out - start - sweep / 2.0, 2.0 * math.pi)
        reach = math.atan(half / r) if r > 1e-7 else 0.0
        low, high = min(start, where - reach), max(start + sweep, where + reach)
        turned = low < start or high > start + sweep
        tail = 2.0 * arrow / r if r > 1e-7 else 0.0
        if turned:
            low, high = min(low, start - tail), max(high, start + sweep + tail)

        def at(angle):
            return (vertex[0] + r * math.cos(angle), vertex[1] + r * math.sin(angle))

        steps = max(2, int(math.degrees(high - low) / 3.0) + 1)
        lines = [([at(low + (high - low) * k / steps) for k in range(steps + 1)], "thin")]
        for angle, outward in ((start, -1.0), (start + sweep, 1.0)):
            if arrow:
                toward = angle + (outward if turned else -outward) * math.pi / 2
                tip = at(angle)
                lines += _arrow(tip, (tip[0] + math.cos(toward), tip[1] + math.sin(toward)), arrow)
        for p, angle in ((a, start), (b, start + sweep)) if math.isclose(
                math.remainder(math.atan2(a[1] - vertex[1], a[0] - vertex[0]) - start, 2.0 * math.pi), 0.0,
                abs_tol=1e-9) else ((b, start), (a, start + sweep)):
            lines += _extension_line(p, at(angle), angle)
        return lines, math.degrees(turn)

    def leader(origin):
        """Direction from ``origin`` past the label, its text angle, and how far along it the label's centre is."""
        dx, dy = label[0] - origin[0], label[1] - origin[1]
        far = math.hypot(dx, dy)
        raw = math.atan2(dy, dx)
        if far <= clear:
            return raw, 0.0, 0.0
        side = -1.0 if abs(raw) <= math.pi / 2 else 1.0
        angle = raw + side * math.asin(clear / far)
        return angle, _reading(angle), math.sqrt(far * far - clear * clear)

    center = points[0]
    angle, turn, along = leader(center)
    if kind == "diameter":
        return (_span_lines(center, angle, -radius, radius, along, half, (-radius, radius) if arrow else (), arrow),
                math.degrees(turn))
    if len(points) > 1:  # an arc: its radius line meets it on the label's side, on the far side, or not at all
        first, last, middle = [math.atan2(p[1] - center[1], p[0] - center[0]) for p in points[1:]]
        reach = max(abs(math.remainder(first - middle, 2.0 * math.pi)), abs(math.remainder(last - middle, 2.0 * math.pi)))

        def on_arc(test):
            return abs(math.remainder(test - middle, 2.0 * math.pi)) <= reach + 1e-9

        if not on_arc(angle):
            if on_arc(angle + math.pi):
                return (_span_lines(center, angle + math.pi, 0.0, radius, -along, half, (radius,) if arrow else (), arrow),
                        math.degrees(turn))
            tip = points[3]
            angle, turn, along = leader(tip)
            toward = (tip[0] + math.cos(angle), tip[1] + math.sin(angle))
            end = (tip[0] + (along + half) * math.cos(angle), tip[1] + (along + half) * math.sin(angle))
            return ([([tip, end], "thin")] + (_arrow(tip, toward, arrow) if arrow else []), math.degrees(turn))
    return _span_lines(center, angle, 0.0, radius, along, half, (radius,) if arrow else (), arrow), math.degrees(turn)


# ------------------------------------------------------------------ pure: section, detail and break marks, notes

TEXT_EM = 1.34  # letter em of a TechDraw text over its size property


def centred_text(string, x, y, size):
    """A level text of letter em ``size`` centred at (x, y)."""
    return (x - text_width(string, size) / 2.0, y - 0.35 * size, string, size)


def chain_line(points, dash=8.4, gap=1.05, dot=0.35):
    """The long dashes and dots of a cut line along a polyline (ISO 128 line 4, 0.35 mm wide)."""
    out, on, left = [], True, dash
    steps = [dash, gap, dot, gap]
    k = 0
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        length = math.dist((x0, y0), (x1, y1))
        done = 0.0
        while length - done > 1e-9:
            go = min(left, length - done)
            if on:
                a, b = done / length, (done + go) / length
                out.append(([(x0 + a * (x1 - x0), y0 + a * (y1 - y0)), (x0 + b * (x1 - x0), y0 + b * (y1 - y0))], "thin"))
            done, left = done + go, left - go
            if left <= 1e-9:
                k = (k + 1) % 4
                left, on = steps[k], k % 2 == 0
    return out


def cutting_line(points, look, symbol, arrow, em, extension, iso=True, cut=True, marks=True):
    """``(lines, texts)`` of a section's line on its base view: the cut through ``points`` (sheet mm), at each end an
    arrow along ``look`` (square to its own piece of the line) with its extension and the letter, and a short thick mark
    at each end and bend."""
    lines, texts = chain_line(points) if cut else [], []
    for end, inner in ((points[0], points[1]), (points[-1], points[-2])):
        length = math.dist(end, inner)
        dx, dy = -(inner[1] - end[1]) / length, (inner[0] - end[0]) / length
        if dx * look[0] + dy * look[1] < 0.0:
            dx, dy = -dx, -dy

        def at(s, end=end, dx=dx, dy=dy):
            return (end[0] + s * dx, end[1] + s * dy)

        if iso:  # the arrow touches the line from the cut-off side
            tip, foot, letter = at(0.0), at(-arrow - extension), at(-arrow - extension - 1.05 * em)
            lines.append(([at(-arrow), foot], "thin"))
        else:
            tip, letter = at(arrow + extension), at(arrow + extension + 1.05 * em)
            lines.append(([end, at(extension)], "thin"))
        lines += _arrow(tip, (tip[0] - dx, tip[1] - dy), arrow)
        texts.append(centred_text(symbol, letter[0], letter[1], em))
    if marks:
        for k, point in enumerate(points):
            before = points[k - 1] if k else (2 * point[0] - points[1][0], 2 * point[1] - points[1][1])
            after = points[k + 1] if k + 1 < len(points) else (2 * point[0] - before[0], 2 * point[1] - before[1])
            legs = []
            for other in (before, after):
                part = 0.5 * arrow / math.dist(point, other)
                legs.append((point[0] + part * (other[0] - point[0]), point[1] + part * (other[1] - point[1])))
            lines.append(([legs[0], point, legs[1]], "solid"))
    return lines, texts


def zigzag(a, b, pieces=8, width=3.0):
    """A break line from ``a`` to ``b`` in ``pieces`` strokes, ``width`` mm wide."""
    length = math.dist(a, b)
    nx, ny = -(b[1] - a[1]) / length, (b[0] - a[0]) / length
    out = []
    for k in range(pieces + 1):
        side = width / 2.0 if k % 2 else -width / 2.0
        out.append((a[0] + (b[0] - a[0]) * k / pieces + side * nx, a[1] + (b[1] - a[1]) * k / pieces + side * ny))
    return out


# ------------------------------------------------------------------ pure: hatching

#: pattern name of PAT/FCPAT.pat -> [(angle degrees, spacing mm at scale 1)]
PATTERN_FAMILIES = {"Diagonal4": [(45.0, 4.0)], "Diagonal5": [(-45.0, 4.0)], "Diamond2": [(45.0, 2.0), (-45.0, 2.0)],
                    "Diamond": [(45.0, 1.0), (-45.0, 1.0)], "Diamond4": [(45.0, 4.0), (-45.0, 4.0)],
                    "Square": [(90.0, 5.0), (0.0, 5.0)], "Horizontal5": [(0.0, 5.0)], "Vertical5": [(90.0, 5.0)]}
#: the hatch of a section's cut face when nothing else was chosen (ISO 128-50 general: 45 degrees, thin)
DEFAULT_CUT_HATCH = [(45.0, 3.0)]


def hatch_segments(loops, family, scale=1.0, rotation=0.0, offset=(0.0, 0.0)):
    """Line segments of a hatch inside the closed ``loops`` (lists of (x, y)), even-odd filled.

    ``family`` is ``[(angle degrees, spacing mm)]``; ``scale`` multiplies the spacing; ``rotation`` turns the whole
    pattern.  Loops nested in each other make holes.
    """
    out = []
    for angle, spacing in family:
        step = spacing * scale
        if not step > 1e-6:
            continue
        a = math.radians(angle + rotation)
        ux, uy = math.cos(a), math.sin(a)      # along the hatch lines
        nx, ny = -uy, ux                        # across them
        offsets = [px * nx + py * ny for loop in loops for px, py in loop]
        if not offsets:
            continue
        origin = offset[0] * nx + offset[1] * ny
        k0 = math.ceil((min(offsets) - origin) / step)
        k1 = math.floor((max(offsets) - origin) / step)
        for k in range(k0, k1 + 1):
            c = origin + k * step
            hits = []
            for loop in loops:
                for (x0, y0), (x1, y1) in zip(loop, loop[1:] + loop[:1]):
                    d0, d1 = x0 * nx + y0 * ny - c, x1 * nx + y1 * ny - c
                    if (d0 > 0.0) == (d1 > 0.0):  # half-open: a vertex exactly on the line counts once
                        continue
                    t = d0 / (d0 - d1)
                    x, y = x0 + t * (x1 - x0), y0 + t * (y1 - y0)
                    hits.append(x * ux + y * uy)
            hits.sort()
            for j in range(0, len(hits) - 1, 2):
                if hits[j + 1] - hits[j] > 1e-6:
                    out.append(((c * nx + hits[j] * ux, c * ny + hits[j] * uy),
                                (c * nx + hits[j + 1] * ux, c * ny + hits[j + 1] * uy)))
    return out


def loop_area(loop):
    return 0.5 * sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(loop, loop[1:] + loop[:1]))


def face_loops(loops):
    """``loops`` in TechDraw's face order: ``FaceN`` of a view is the N-th closed wire of its edge walk, biggest
    enclosed area first, wires of no area dropped (``DrawViewPart::findFacesNew``).  Face0 is the outline."""
    return sorted((loop for loop in loops if abs(loop_area(loop)) > 1e-6), key=lambda loop: -abs(loop_area(loop)))


def holes_of(loops, index):
    """BUG-5180: the outlines directly inside ``loops[index]`` (``face_loops`` order: biggest first). Pure."""
    def within(a, b):  # outlines of a drawing do not cross: one point of *a* tells
        (x, y), hit = a[0], False
        for (x0, y0), (x1, y1) in zip(b, b[1:] + b[:1]):
            if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
                hit = not hit
        return hit

    nested = [loop for loop in loops[index + 1:] if within(loop, loops[index])]
    return [loop for i, loop in enumerate(nested) if not any(within(loop, other) for other in nested[:i])]


# ------------------------------------------------------------------ with FoamCAD: contributions to a sheet


def template_file(page):
    """The SVG template of ``page``: the copy the document holds, which the window draws (BUG-4961: the file it was
    copied from may be missing, for example on another computer), else that file; "" without one."""
    template = getattr(page, "Template", None)
    copy = getattr(template, "PageResult", "")
    return copy if copy and os.path.isfile(copy) else getattr(template, "Template", "")


def template_content(page):
    """(lines, texts) of the stock SVG template of ``page`` in sheet millimetres (empty without a readable template)."""
    template, path = getattr(page, "Template", None), template_file(page)
    if not path:
        return [], []
    try:
        with open(path, "rb") as handle:
            text = handle.read()
        fields = {}
        try:
            fields = dict(template.EditableTexts)
        except Exception:  # noqa: BLE001 - a template with no editable map shows its own defaults
            pass
        lines, texts, _w, _h = svg_primitives(text, fields)
        return lines, texts
    except (OSError, ET.ParseError):
        return [], []


def view_loops(view, deflection=0.05):
    """Closed outlines (point lists in view coordinates, already scaled) found in a view's visible edges."""
    import TechDraw  # noqa: PLC0415

    edges = list(view.getVisibleEdges(True))  # BUG-4831: y up, as the sheet
    if not edges:
        return []
    loops = []
    try:
        wires = TechDraw.edgeWalker(edges, True)
    except Exception:  # noqa: BLE001 - open or tangled edges: no outline, so no hatch
        return []
    for wire in wires:
        points = wire_points(wire, deflection) if wire.isClosed() else []
        if len(points) > 2:
            loops.append(points)
    return loops


def wire_points(wire, deflection):
    chains = [[(p.x, p.y) for p in edge.discretize(Deflection=deflection)] for edge in wire.OrderedEdges]

    def apart(a, b):
        return abs(a[0] - b[0]) + abs(a[1] - b[1])

    points = []
    for chain in chains:
        after = points[-1] if points else None
        if after is None and len(chains) > 1:  # the first edge has to end where the second begins or ends
            ends = (chains[1][0], chains[1][-1])
            turned = min(apart(chain[-1], p) for p in ends) > min(apart(chain[0], p) for p in ends)
        else:
            turned = after is not None and apart(after, chain[0]) > 1e-6
        if turned:
            chain = chain[::-1]
        points += chain[1:] if points else chain
    return points


def _drawn_on(obj):
    """The objects ``obj`` hangs on in the drawing window: the view of a dimension, balloon, leader or hatch, the leader
    of a note or weld, the crop window of a view."""
    out = [getattr(obj, name, None) for name in ("SourceView", "LeaderParent", "AnnoParent", "Leader")]
    if obj.TypeId == "TechDraw::DrawGeomHatch":
        out.append(obj.Source[0] if obj.Source else None)
    out += [ref[0] for ref in (getattr(obj, "References2D", None) or [])[-1:]]
    out += [o for o in getattr(obj, "InList", ()) or () if o.TypeId == "TechDraw::DrawViewClip"]
    return [o for o in out if o is not None and hasattr(o, "TypeId")]


def shown(obj):
    """BUG-4833: whether the drawing window shows ``obj``: neither it nor anything it hangs on is switched off."""
    return bool(getattr(obj, "Visibility", True)) and all(shown(o) for o in _drawn_on(obj))


def _crop_box(obj, num):
    """(left, bottom, right, top) of the crop window ``obj`` is seen through, or None."""
    if obj.TypeId == "TechDraw::DrawViewClip":
        x, y, w, h = num(obj.X), num(obj.Y), num(obj.Width) / 2.0, num(obj.Height) / 2.0
        return x - w, y - h, x + w, y + h
    return next((box for box in (_crop_box(o, num) for o in _drawn_on(obj)) if box), None)


def add_seen(obj, num, lines, texts, new_lines, new_texts):
    """Add what ``obj`` draws to ``lines`` and ``texts``, cut at the crop window it is seen through (BUG-4834)."""
    box = _crop_box(obj, num)
    if box is None:
        lines += new_lines
        texts += new_texts
        return
    for points, style in new_lines:
        lines += [(piece, style) for piece in clip_polyline(points, box)]
    texts += [t for t in new_texts if box[0] <= t[0] <= box[2] and box[1] <= t[1] <= box[3]]


def crop_frame(clip, num):
    """The outline of a crop window (``DrawViewClip``) that shows its frame."""
    if not clip.ShowFrame:
        return []
    x0, y0, x1, y1 = _crop_box(clip, num)
    return [([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], "solid")]


def _setting(obj, name, group, getter, preference, default):
    """A display property of ``obj``; in a headless session TechDraw's preference for it."""
    shows = getattr(obj, "ViewObject", None)
    if shows is not None and hasattr(shows, name):
        return getattr(shows, name)
    return _preference(group, getter, preference, default)


def _preference(group, getter, name, default):
    from .handlers import _dimension_preference  # noqa: PLC0415

    return _dimension_preference(getter, name, default, group)


def view_marks(view, page, num):
    """BUG-4893: ``(lines, texts)`` of what the window draws on ``view`` for the other views: the line, arrows and
    letters of its sections, the circle and letter of its details; and a broken view's own break lines."""
    from . import dims_ext as DX  # noqa: PLC0415

    lines, texts = [], []
    for other in page.Views:
        if getattr(other, "BaseView", None) != view:
            continue
        if other.isDerivedFrom("TechDraw::DrawViewDetail"):
            if not other.ShowHighlight:
                continue
            x, y = DX.sheet_point(view, *DX.drawn_at(view)(DX.whole_point(other, 0.0, 0.0)))  # BUG-4929: turned, broken too
            r = num(other.Radius) * num(view.Scale)
            if _preference("Decorations", "GetInt", "MattingStyle", 0):
                points = [(x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r), (x - r, y - r)]
            else:
                points = [(x + r * math.cos(a * math.pi / 36), y + r * math.sin(a * math.pi / 36)) for a in range(73)]
            lines.append((points, "hidden"))
            em = TEXT_EM * _preference("Labels", "GetFloat", "LabelSize", 5.0)
            angle = num(_setting(view, "HighlightAdjust", "Decorations", "GetFloat", "HighlightAdjust", 0.0)) % 360.0
            a = math.radians(angle)
            texts.append((x + r * math.cos(a) - (text_width(other.Reference, em) if 90.0 < angle < 270.0 else -0.4),
                          y + r * math.sin(a) + (0.35 * em if angle <= 180.0 else -0.8 * em), other.Reference, em))
        elif other.isDerivedFrom("TechDraw::DrawViewSection") and \
                _setting(view, "ShowSectionLine", "Decorations", "GetBool", "ShowSectionLine", True):
            drawn = _section_marks(view, other, num, DX)
            lines += drawn[0]
            texts += drawn[1]
    if view.isDerivedFrom("TechDraw::DrawBrokenView"):
        kind = str(_setting(view, "BreakLineType", "Decorations", "GetInt", "BreakType", 2))
        for broken in view.Breaks if kind not in ("0", "None") else ():
            for edge in broken.Shape.Edges:
                ends = [view.mapPoint3dToView(v.Point) for v in (edge.Vertexes[0], edge.Vertexes[-1])]
                a, b = [DX.sheet_point(view, p.x, p.y) for p in ends]
                lines.append((zigzag(a, b) if kind in ("1", "ZigZag") else [a, b], "thin"))
    return lines, texts


def _section_marks(view, section, num, DX):
    font = _preference("Dimensions", "GetFloat", "FontSize", 5.0)
    size = _preference("Dimensions", "GetFloat", "ArrowSize", 3.5)
    normal, origin = section.SectionNormal, section.SectionOrigin
    tail, head = DX.to_page(view, origin), DX.to_page(view, origin - normal)
    look = (head[0] - tail[0], head[1] - tail[1])
    wire = getattr(section, "CuttingToolWireObject", None)
    if wire is not None:
        points = [DX.to_page(view, v.Point) for v in wire.Shape.Wires[0].OrderedVertexes]
    else:
        length = math.hypot(*look)
        ux, uy = -look[1] / length, look[0] / length
        turn = math.radians(DX.rotation(view))  # TechDraw measures the turned view along the line's unturned direction
        wx, wy = ux * math.cos(turn) + uy * math.sin(turn), uy * math.cos(turn) - ux * math.sin(turn)
        along = [p.x * wx + p.y * wy for e in view.getVisibleEdges(True) for p in e.discretize(Deflection=0.02)]
        half = (max(along) - min(along)) / 2.0 * num(section.SectionLineStretch) + 2.0 * font
        points = [(tail[0] + s * half * ux, tail[1] + s * half * uy) for s in (-1.0, 1.0)]
    iso = _preference("Standards", "GetInt", "SectionLineStandard", 1) != 0
    return cutting_line(points, look, section.SectionSymbol,
                        num(_setting(section, "SectionLineArrowsize", "Dimensions", "GetFloat", "ArrowSize", 3.5)),
                        TEXT_EM * num(_setting(section, "SectionLineFontsize", "Dimensions", "GetFloat", "FontSize", 5.0)),
                        1.5 * size, iso, _setting(view, "IncludeCutLine", "Decorations", "GetBool", "IncludeCutLine", True),
                        _setting(view, "SectionLineMarks", "Decorations", "GetBool", "SectionLineMarks", iso))


def hatch_content(page, num):
    """Hatch segments (``[(points, "thin")]``) of the explicit ``DrawGeomHatch`` objects of ``page`` and of the cut face
    of every section view that has none."""
    out = []
    hatched = set()
    for obj in page.Document.Objects:
        if obj.TypeId != "TechDraw::DrawGeomHatch":
            continue
        source = obj.Source
        if not source:
            continue
        view, faces = source[0], source[1] if len(source) > 1 else []
        if view is None or view not in page.Views or view.TypeId == "TechDraw::DrawPage":
            continue
        hatched.add(view.Name)
        if not shown(view):  # the hatch's own switch does nothing in the window
            continue
        family = PATTERN_FAMILIES.get(obj.NamePattern, DEFAULT_CUT_HATCH)
        if not faces:
            out += _view_hatch(view, family, float(obj.ScalePattern), float(obj.PatternRotation), num)
            continue
        # BUG-892: each named face is filled on its own wire; BUG-5180: the faces inside it are left out.
        loops = face_loops(view_loops(view))
        for name in faces:
            index = int(name[4:]) if name.startswith("Face") and name[4:].isdigit() else -1
            if 0 <= index < len(loops):
                out += _view_hatch(view, family, float(obj.ScalePattern), float(obj.PatternRotation), num,
                                   [loops[index]] + holes_of(loops, index))
    for view in page.Views:
        if view.TypeId in ("TechDraw::DrawViewSection", "TechDraw::DrawComplexSection") and view.Name not in hatched \
                and shown(view):
            out += _view_hatch(view, DEFAULT_CUT_HATCH, 1.0, 0.0, num)
    return out


def _view_hatch(view, family, scale, rotation, num, loops=None):
    from .views_ext import cut_faces  # noqa: PLC0415

    faces = [loops] if loops is not None else cut_faces(view, num)
    if faces is None:
        faces = [view_loops(view)]
    from .handlers import _view_origin  # noqa: PLC0415

    cx, cy = _view_origin(view)
    segments = [s for face in faces for s in hatch_segments(face, family, scale, rotation)]
    out = []
    add_seen(view, num, out, [], [([(cx + a[0], cy + a[1]), (cx + b[0], cy + b[1])], "thin") for a, b in segments], [])
    return out


def _html_text(html):
    text = re.sub(r"<(?:br|/p|/div)\s*/?>", "\n", html or "")
    text = re.sub(r"<[^>]+>", "", text)
    for src, dst in (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&"), ("&quot;", '"'), ("&#176;", "°")):
        text = text.replace(src, dst)
    return [line.strip() for line in text.splitlines() if line.strip()]


def _arrow(tip, toward, size=2.5):
    dx, dy = toward[0] - tip[0], toward[1] - tip[1]
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    left = (tip[0] + ux * size - uy * size / 3.0, tip[1] + uy * size + ux * size / 3.0)
    right = (tip[0] + ux * size + uy * size / 3.0, tip[1] + uy * size - ux * size / 3.0)
    return [([left, tip, right, left], "solid")]


def _note_content(obj, x, y):
    """BUG-4895: ``(lines, texts)`` of a note centred, framed and as large as in the window, its middle at ``x, y``."""
    from . import text_size as TS  # noqa: PLC0415

    rows = _html_text(obj.AnnoText)
    if not rows:
        return [], []
    width, height = (side - 2.0 * TS.MARGIN_MM for side in TS.text_mm(obj.AnnoText))
    size = TS.note_em(obj.AnnoText)
    wide = max(TS.printed_width(row, size) for row in rows)
    size *= min(1.0, width / wide)  # the printed font can run wider than the window's, out of the frame
    left, step = x - min(width, wide) / 2.0, height / len(rows)
    texts = [(left, y + ((len(rows) - 1) / 2.0 - k) * step - 0.35 * size, row, size) for k, row in enumerate(rows)]
    if not obj.ShowFrame:
        return [], texts
    west, east, south, north = TS.note_box(obj.AnnoText)  # the sides its leader stops at (BUG-4881)
    return [([(x - west, y - south), (x + east, y - south), (x + east, y + north), (x - west, y + north),
              (x - west, y - south)], "thin")], texts


def annotation_content(page, num, lines, texts):
    """Leaders and notes, SVG symbol views, weld tiles and the revision table of ``page``."""
    from . import dims_ext as DX, model_ext as X  # noqa: PLC0415

    leaders = {}
    for obj in filter(shown, page.Views):
        if obj.TypeId == "TechDraw::DrawLeaderLine" and obj.LeaderParent is not None:
            pts = DX.leader_drawn(obj)  # BUG-4848: turned with its view
            leaders[obj.Name] = (pts[0], pts)
            if len(pts) > 1:
                add_seen(obj, num, lines, texts, [(pts, "thin")] + _arrow(pts[0], pts[1]), [])
    sheet_lines, sheet_texts = lines, texts
    for obj in filter(shown, page.Views):
        tid, lines, texts = obj.TypeId, [], []
        if tid == "TechDraw::DrawRichAnno":
            lead = getattr(obj, "AnnoParent", None)
            if lead is not None and lead.Name in leaders:
                tip, _pts = leaders[lead.Name]
                x, y = tip[0] + num(obj.X), tip[1] + num(obj.Y)
            else:
                x, y = num(obj.X), num(obj.Y)
            lines, texts = _note_content(obj, x, y)
        elif tid == "TechDraw::DrawViewAnnotation":
            for k, line in enumerate(obj.Text):
                texts.append((num(obj.X), num(obj.Y) - 4.5 * k, line, num(obj.TextSize) or 3.5))
        elif tid == "TechDraw::DrawViewSymbol":
            _symbol_content(obj.Symbol, num(obj.X), num(obj.Y), lines, texts,
                            num(obj.Scale) if obj.ScaleType == "Custom" else 1.0)  # BUG-4706: sized by its text
        elif tid == "TechDraw::DrawWeldSymbol":
            leader = obj.Leader
            if leader is None or leader.Name not in leaders:
                continue
            tip, pts = leaders[leader.Name]
            end = pts[-1] if len(pts) > 1 else tip
            for tile in [o for o in page.Document.Objects if o.TypeId == "TechDraw::DrawTileWeld" and o.TileParent == obj]:
                try:
                    with open(tile.SymbolFile, "rb") as handle:
                        svg = handle.read().decode("utf-8", "replace")
                except OSError:
                    continue
                _symbol_content(svg, end[0] + 6.0, end[1] + 3.0, lines, texts)
                if tile.LeftText:
                    texts.append((end[0] - 2.0, end[1] + 1.0, tile.LeftText, 3.0))
            if obj.TailText:
                texts.append((end[0] + 10.0, end[1] - 4.0, obj.TailText, 3.0))
            if obj.AllAround:
                lines.append(([(end[0] - 6.0 + 6.0 * math.cos(a * math.pi / 12), end[1] + 6.0 * math.sin(a * math.pi / 12))
                               for a in range(25)], "thin"))
        elif tid == "TechDraw::DrawViewSpreadsheet" and getattr(obj, "FcRole", "") == "revision_table":
            _revision_content(obj, num, X, lines, texts)
        add_seen(obj, num, sheet_lines, sheet_texts, lines, texts)


def _symbol_content(svg, cx, cy, lines, texts, scale=1.0):
    try:
        l, t, w, h = svg_primitives(svg)
    except ET.ParseError:
        return
    x0, y0 = cx - w * scale / 2.0, cy - h * scale / 2.0
    lines.extend(([(x0 + x * scale, y0 + y * scale) for x, y in pts], style) for pts, style in l)
    texts.extend((x0 + x * scale, y0 + y * scale, s, size * scale) for x, y, s, size in t)


def _revision_content(table, num, X, lines, texts):
    import json  # noqa: PLC0415

    rows = json.loads(table.FcRevRows) if getattr(table, "FcRevRows", "") else []
    if not rows:
        return
    cells = X.revision_cells(rows)
    widths, row_h = X.revision_layout(rows)
    count = len(rows) + 1
    left, top = num(table.X) - sum(widths) / 2.0, num(table.Y) + row_h * count / 2.0
    xs = [left]
    for w in widths:
        xs.append(xs[-1] + w)
    for r in range(count + 1):
        y = top - r * row_h
        lines.append(([(xs[0], y), (xs[-1], y)], "solid" if r in (0, 1, count) else "thin"))
    for x in xs:
        lines.append(([(x, top), (x, top - count * row_h)], "solid" if x in (xs[0], xs[-1]) else "thin"))
    for addr, text in cells.items():
        col, row = X.REVISION_CELLS.index(addr[0]), int(addr[1:])
        texts.append((xs[col] + 1.5, top - row * row_h + 1.8, text, 3.0))


def extra_content(page, num, lines, texts):
    """Add the template artwork (under everything), hatching and annotations of ``page`` to ``lines`` / ``texts``."""
    tl, tt = template_content(page)
    lines[:0] = tl
    texts[:0] = tt
    lines.extend(hatch_content(page, num))
    annotation_content(page, num, lines, texts)
