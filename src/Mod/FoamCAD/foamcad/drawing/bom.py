# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q12 / CR-16: the pure side of assembly drawings (no FoamCAD import).

- the bill of materials: rows derived from an assembly manifest (``foamcad.cad.assembly_export.assembly_manifest``)
  by counting leaf occurrences per source part, so a repeated part is one row with its quantity;
- the BOM table: spreadsheet cells, a fallback layout for the PDF / DXF rendition, JSON for the drawing view;
- balloons: the item a balloon shows is looked up by *part*, so it follows the part when the numbers shift;
- dimension tolerances: the over/under pair TechDraw stores and the text a fallback rendition prints;
- section and detail views: the cut axis and side, where the view lands beside its base, the detail scale.
"""

from __future__ import annotations

import json
import math

from . import model as M

#: (row key, column header); the first column is the item number a balloon shows.
COLUMNS = (("item", "Item"), ("part", "Part"), ("description", "Description"), ("material", "Material"),
           ("quantity", "Qty"))
CELL_COLUMNS = "ABCDE"
#: Text width and row height of the fallback table, millimetres (text 3.5 mm tall).
CHAR_MM = 2.0
ROW_MM = 6.0
PAD_MM = 2.0
SECTION_AXES = ("x", "y", "z")
SECTION_SIDES = ("+", "-")
DEFAULT_MAGNIFICATION = 4.0


# ------------------------------------------------------------------ bill of materials


def _hidden(path, hidden):
    return any(part in hidden for part in str(path).split("/")[1:])


def bom_rows(manifest, hidden=()):
    """BOM rows of an assembly manifest: one per source part, ``quantity`` = leaf occurrences.

    ``hidden`` names occurrences or containers an active configuration hides; a leaf under any of them is
    not counted.  Items number 1..n in label order, so the table reads the same after every rebuild.
    """
    hidden = set(hidden)
    counts = {}
    for node in manifest.get("nodes", ()):
        if not node.get("leaf_part") or _hidden(node.get("path", ""), hidden):
            continue
        source = node["source"]
        key = (source["object"], source.get("label") or source["object"], source.get("document", ""))
        entry = counts.setdefault(key, {"quantity": 0, "metadata": node.get("metadata") or {},
                                        "material": node.get("material") or {},
                                        "occurrence": node.get("label") or ""})
        entry["quantity"] += 1
    documents = {}   # BUG-3696: the part files that have an object of this name
    for obj, _label, document in counts:
        documents.setdefault(obj, set()).add(document)
    rows = []
    for (obj, label, document), entry in sorted(counts.items(), key=lambda kv: (kv[0][1].lower(), kv[0][0], kv[0][2])):
        meta = entry["metadata"]
        rows.append({"item": len(rows) + 1, "part": meta.get("part_number") or label,
                     "source_object": obj if len(documents[obj]) == 1 else part_key(document, obj),
                     "source_document": document, "occurrence": entry["occurrence"],
                     "source_label": label, "part_number": meta.get("part_number", ""),
                     "description": meta.get("description", ""), "material": meta.get("material", ""),
                     # PLAN-034 R4b: the library id and density behind the Material column (not table columns)
                     "material_id": entry["material"].get("material_id", ""),
                     "density_kg_m3": entry["material"].get("density_kg_m3"),
                     "quantity": entry["quantity"]})
    from ..cad.assembly_export import occurrence_names  # noqa: PLC0415 - BUG-4095: cad imports drawing at load
    return occurrence_names(rows, "part")


def part_key(document, obj):
    """The name of a part in a BOM where several part files have an object ``obj`` (BUG-3696)."""
    return "%s#%s" % (document, obj)


def is_part(source, part_name):
    """Whether ``source`` (a drawn definition) is the BOM part ``part_name``."""
    if "#" not in part_name:
        return source.Name == part_name
    return part_key(getattr(source.Document, "Name", ""), source.Name) == part_name


def total_quantity(rows):
    return sum(int(r["quantity"]) for r in rows)


def table_cells(rows, total=True):
    """{'A1': 'Item', ...}: header, one row per BOM item, and a total line."""
    cells = {"%s1" % col: head for col, (_key, head) in zip(CELL_COLUMNS, COLUMNS)}
    for number, row in enumerate(rows, start=2):
        for col, (key, _head) in zip(CELL_COLUMNS, COLUMNS):
            cells["%s%d" % (col, number)] = str(row[key])
    if total:
        last = len(rows) + 2
        cells["B%d" % last] = "Total"
        cells["E%d" % last] = str(total_quantity(rows))
    return cells


def table_range(rows, total=True):
    return "A1", "%s%d" % (CELL_COLUMNS[-1], len(rows) + 1 + (1 if total else 0))


def table_layout(rows, total=True):
    """(column widths mm, row height mm) of the fallback rendition."""
    cells = table_cells(rows, total)
    widths = []
    for col in CELL_COLUMNS:
        longest = max(len(text) for addr, text in cells.items() if addr[0] == col)
        widths.append(longest * CHAR_MM + 2 * PAD_MM)
    return widths, ROW_MM


def rows_to_json(rows):
    return json.dumps(rows, sort_keys=True)


def rows_from_json(text):
    try:
        rows = json.loads(text)
    except (TypeError, ValueError):
        return []
    return rows if isinstance(rows, list) else []


# ------------------------------------------------------------------ balloons


def balloon_state(rows, source_object):
    """What a balloon on part ``source_object`` shows against the current BOM rows."""
    for row in rows:
        if row["source_object"] == source_object:
            return {"status": M.STATUS_OK, "item": row["item"], "quantity": row["quantity"], "reason": ""}
    return {"status": M.STATUS_DANGLING, "item": None, "quantity": 0,
            "reason": "part %s is no longer in the bill of materials (removed or hidden by the active "
                      "configuration); the balloon was not moved to another part" % source_object}


def auto_balloon_rows(rows, drawn, ballooned):
    """PLAN-021 A5-25: the BOM rows DRAWING.BALLOON.AUTO balloons, in item order: parts ``drawn`` in the view
    and not already ``ballooned`` there (pure)."""
    return [row for row in rows if row["source_object"] in drawn and row["source_object"] not in ballooned]


def bom_for_view(assembly, sheet, tables):
    """The BOM table a view of ``assembly`` on ``sheet`` takes its items from (pure): ``tables`` is
    [(table, its assembly, its sheet)]; one on the same sheet first, else the first of that assembly, else None."""
    if not assembly:
        return None
    mine = [t for t in tables if t[1] == assembly]
    same = [t for t in mine if t[2] == sheet]
    return (same or mine or [(None,)])[0][0]


# ------------------------------------------------------------------ tolerances


def tolerance_pair(plus, minus):
    """(over, under, equal) for a +plus/-minus tolerance; ``under`` is negative as TechDraw stores it."""
    values = []
    for label, value in (("plus", plus), ("minus", minus)):
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise M.DrawingError("tolerance %s must be a number, got %r" % (label, value)) from None
        if not math.isfinite(number) or number < 0:
            raise M.DrawingError("tolerance %s must be zero or positive (the sign is applied for you), got %r"
                                 % (label, value))
        values.append(number)
    over, under = values
    return over, (-under if under else 0.0), bool(over > 0 and abs(over - under) < 1e-12)


def tolerance_label(value, over, under, equal):
    """``100 +-0.1`` / ``100 +0.2 -0.05`` as the fallback rendition prints it."""
    if equal:
        return "%g ±%g" % (value, over)
    return "%g +%g -%g" % (value, over, abs(under))


# ------------------------------------------------------------------ section and detail views


def section_normal(axis, side="+"):
    """Direction the viewer looks from: the model axis ``axis`` with sign ``side``."""
    if axis not in SECTION_AXES:
        raise M.DrawingError("unknown section axis %r; choose one of %s" % (axis, ", ".join(SECTION_AXES)))
    if side not in SECTION_SIDES:
        raise M.DrawingError("unknown section side %r; choose '+' or '-'" % (side,))
    sign = 1.0 if side == "+" else -1.0
    return tuple(sign if name == axis else 0.0 for name in SECTION_AXES)


def section_neighbour(base_direction, base_xdirection, normal):
    """Which projected-view slot (right/left/top/bottom/back) the section occupies beside its base view.

    A cut looking along the base view's own direction has no slot beside the base: it is ``None``.
    """
    for which in M.PROJECTED_VIEWS:
        direction, _x = M.projected_frame(base_direction, base_xdirection, which)
        if sum(a * b for a, b in zip(direction, normal)) > 1.0 - 1e-6:
            return which
    return None


def section_frame(base_direction, base_xdirection, normal):
    """(direction, xdirection) of a section view cut with ``normal`` out of a base view.

    TechDraw does not derive the screen-x axis itself when a section is built from a script (it leaves it
    parallel to the direction for a side cut), so it is set explicitly: the projected-view frame when the cut
    is a neighbour slot of the base, else the base's screen-x with its ``normal`` part removed.
    """
    which = section_neighbour(base_direction, base_xdirection, normal)
    if which is not None:
        return tuple(normal), M.projected_frame(base_direction, base_xdirection, which)[1]
    x, up, _d = M.view_frame(base_direction, base_xdirection)
    for candidate in (x, up):
        along = sum(a * b for a, b in zip(candidate, normal))
        flat = tuple(c - along * n for c, n in zip(candidate, normal))
        length = math.sqrt(sum(c * c for c in flat))
        if length > 1e-6:
            return tuple(normal), tuple(c / length for c in flat)
    raise M.DrawingError("the section normal has no usable screen axis")


def section_origin(box, axis, offset):
    """Point on the cut plane: the box centre with ``axis`` set to ``offset`` (default the middle)."""
    index = SECTION_AXES.index(axis)
    lo, hi = box[index], box[index + 3]
    centre = [(box[i] + box[i + 3]) / 2.0 for i in range(3)]
    if offset is not None:
        if not lo - 1e-9 <= offset <= hi + 1e-9:
            raise M.DrawingError("the section plane at %s=%g misses the model, which spans %g to %g"
                                 % (axis, offset, lo, hi))
        centre[index] = float(offset)
    return tuple(centre)


def view_local(box, direction, xdirection, point):
    """(u, v) mm of a model point in a view of the source ``box``: TechDraw centres a view on the box."""
    x, up, _d = M.view_frame(direction, xdirection)
    centre = [(box[i] + box[i + 3]) / 2.0 for i in range(3)]
    rel = [p - c for p, c in zip(point, centre)]
    return sum(a * b for a, b in zip(rel, x)), sum(a * b for a, b in zip(rel, up))


def closed_up(at, spans, gap):
    """Where coordinate ``at`` is drawn once the removed ``spans`` [(low, high), ...] are closed to ``gap`` each, as
    TechDraw's broken view does it: what lies below a break moves up to it (BUG-4880)."""
    return at + sum((high - max(at, low)) * (1.0 - gap / (high - low)) for low, high in spans if at < high)


def opened_up(at, spans, gap):
    """``closed_up`` read back."""
    for low, high in sorted(spans, reverse=True):  # the uppermost break does not move the ones above it
        if at >= high:
            break
        at -= (high - low - gap) if at <= high - gap else (high - at) * ((high - low) / gap - 1.0)
    return at


def turned(point, degrees):
    """(x, y) turned by ``degrees`` counterclockwise, as TechDraw draws a view by its Rotation (BUG-4848)."""
    if not degrees:
        return float(point[0]), float(point[1])
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return point[0] * c - point[1] * s, point[0] * s + point[1] * c


def detail_spec(base_scale, radius, magnification):
    """Scale and radius of a detail view; ``magnification`` is relative to the base view (default 4)."""
    if not radius > 0:
        raise M.DrawingError("the detail radius must be greater than zero")
    factor = DEFAULT_MAGNIFICATION if magnification is None else float(magnification)
    if not factor > 0:
        raise M.DrawingError("the detail magnification must be greater than zero")
    return {"scale": float(base_scale) * factor, "radius": float(radius)}


def detail_fit(requested, base_scale, radius, place):
    """(scale, spot) of a detail view: ``requested`` if ``place(size_mm)`` finds a free spot for it, else the largest
    standard scale below it that does (BUG-3640, owner D35). ``place`` returns a sheet point or None.

    Scales at or below the base view's are not tried (such a detail magnifies nothing); when nothing fits the answer
    is (requested, None) and the caller keeps its old fallback.
    """
    smaller = [s for s in M.STANDARD_SCALES if float(base_scale) + 1e-9 < s < float(requested) - 1e-9]
    for scale in [float(requested)] + smaller:
        spot = place(2.0 * float(radius) * scale)
        if spot is not None:
            return scale, spot
    return float(requested), None


def section_fit(base_scale, size, place):
    """(scale, spot) of a section view that has no free place at its base view's scale: the largest standard scale
    below it whose view (``size`` at the base scale, shrunk alike) ``place`` finds a spot for (BUG-4236, as D35 does
    for details). (base_scale, None) when nothing fits."""
    for scale in [s for s in M.STANDARD_SCALES if s < float(base_scale) - 1e-9]:
        ratio = scale / float(base_scale)
        spot = place((size[0] * ratio, size[1] * ratio))
        if spot is not None:
            return scale, spot
    return float(base_scale), None


def detail_reduced_text(requested, scale):
    """The status-line note when `detail_fit` dropped the scale."""
    return ("detail scale reduced from %s to %s, the largest standard scale that fits a free place on the sheet"
            % (M.scale_text(requested), M.scale_text(scale)))
