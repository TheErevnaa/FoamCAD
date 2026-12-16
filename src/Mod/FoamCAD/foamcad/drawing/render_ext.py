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


# ------------------------------------------------------------------ with FoamCAD: contributions to a sheet


def template_content(page):
    """(lines, texts) of the stock SVG template of ``page`` in sheet millimetres (empty without a readable template)."""
    template = getattr(page, "Template", None)
    path = getattr(template, "Template", "") if template is not None else ""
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

    edges = list(view.getVisibleEdges())
    if not edges:
        return []
    loops = []
    try:
        wires = TechDraw.edgeWalker(edges, True)
    except Exception:  # noqa: BLE001 - open or tangled edges: no outline, so no hatch
        return []
    for wire in wires:
        if not wire.isClosed():
            continue
        points = []
        for edge in wire.OrderedEdges:
            pts = edge.discretize(Deflection=deflection)
            ordered = [(p.x, p.y) for p in pts]
            if points and abs(points[-1][0] - ordered[0][0]) + abs(points[-1][1] - ordered[0][1]) > 1e-6:
                ordered.reverse()
            points.extend(ordered if not points else ordered[1:])
        if len(points) > 2:
            loops.append(points)
    return loops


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
        family = PATTERN_FAMILIES.get(obj.NamePattern, DEFAULT_CUT_HATCH)
        if not faces:
            out += _view_hatch(view, family, float(obj.ScalePattern), float(obj.PatternRotation), num)
            continue
        # BUG-892: each named face is filled on its own wire, as TechDraw fills a face (one wire, no holes).
        loops = face_loops(view_loops(view))
        for name in faces:
            index = int(name[4:]) if name.startswith("Face") and name[4:].isdigit() else -1
            if 0 <= index < len(loops):
                out += _view_hatch(view, family, float(obj.ScalePattern), float(obj.PatternRotation), num,
                                   [loops[index]])
    for view in page.Views:
        if view.TypeId in ("TechDraw::DrawViewSection", "TechDraw::DrawComplexSection") and view.Name not in hatched:
            out += _view_hatch(view, DEFAULT_CUT_HATCH, 1.0, 0.0, num)
    return out


def _view_hatch(view, family, scale, rotation, num, loops=None):
    loops = view_loops(view) if loops is None else loops
    if not loops:
        return []
    cx, cy = num(view.X), num(view.Y)
    segments = hatch_segments(loops, family, scale, rotation)
    return [([(cx + a[0], cy + a[1]), (cx + b[0], cy + b[1])], "thin") for a, b in segments]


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


def annotation_content(page, num, lines, texts):
    """Leaders and notes, SVG symbol views, weld tiles and the revision table of ``page``."""
    from . import model_ext as X  # noqa: PLC0415

    leaders = {}
    for obj in page.Views:
        if obj.TypeId == "TechDraw::DrawLeaderLine" and obj.LeaderParent is not None:
            parent = obj.LeaderParent
            scale = num(parent.Scale)
            tip = (num(parent.X) + num(obj.X) * scale, num(parent.Y) + num(obj.Y) * scale)
            pts = [(tip[0] + p.x, tip[1] - p.y) for p in obj.WayPoints]
            leaders[obj.Name] = (tip, pts)
            if len(pts) > 1:
                lines.append((pts, "thin"))
                lines.extend(_arrow(pts[0], pts[1]))
    for obj in page.Views:
        tid = obj.TypeId
        if tid == "TechDraw::DrawRichAnno":
            lead = getattr(obj, "AnnoParent", None)
            if lead is not None and lead.Name in leaders:
                tip, _pts = leaders[lead.Name]
                x, y = tip[0] + num(obj.X), tip[1] + num(obj.Y)
            else:
                x, y = num(obj.X), num(obj.Y)
            size = float(getattr(obj, "FcTextSize", "") or 3.5)  # BUG-4706: the letter height the note was given
            for k, line in enumerate(_html_text(obj.AnnoText)):
                texts.append((x + 1.0, y - 1.0 - 4.5 * size / 3.5 * k, line, size))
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
