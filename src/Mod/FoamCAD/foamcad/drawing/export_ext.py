# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-5: SVG export, print to scale, DWG through an installed converter.

- ``DRAWING.EXPORT.SVG``  the sheet as one SVG in millimetres (TechDraw's own SVG export when a GUI session is up,
  else the FoamCAD vector rendition shared with the PDF and DXF routes);
- ``DRAWING.PRINT``       a print-ready one-page PDF at a chosen paper size and print scale (100 % keeps the sheet's
  own scale; ``fit`` shrinks or grows the sheet to the paper); the file is what any printer driver prints;
- ``DRAWING.EXPORT.DWG``  the sheet as DXF plus the exact command of an installed converter (ODA File Converter or
  LibreDWG).  FoamCAD runs no external program (``Test/test_security.py``), so without a converter the operation
  refuses with what to install, and with one it writes the DXF and says what to run.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from . import dxf as DXF
from . import handlers as HD
from . import model as M
from . import model_ext as X
from . import pdf as P

OP_SVG = "DRAWING.EXPORT.SVG"
OP_PRINT = "DRAWING.PRINT"
OP_DWG = "DRAWING.EXPORT.DWG"

#: paper sizes in millimetres, landscape (long side first)
PAPERS = {"A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0), "A1": (841.0, 594.0),
          "A0": (1189.0, 841.0), "Letter": (279.4, 215.9), "Tabloid": (431.8, 279.4)}
PAPER_CHOICES = ("sheet",) + tuple(PAPERS)

_STYLE = {"solid": 'stroke="#000" stroke-width="0.5"', "thin": 'stroke="#000" stroke-width="0.25"',
          "hidden": 'stroke="#000" stroke-width="0.25" stroke-dasharray="2 1.2"'}


# ------------------------------------------------------------------ pure


def build_svg(width, height, lines, texts, title="FoamCAD drawing"):
    """Bytes of an SVG of the sheet: ``width`` x ``height`` mm, one polyline per line, one text per text."""
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n',
             '<svg xmlns="http://www.w3.org/2000/svg" width="%smm" height="%smm" viewBox="0 0 %s %s">\n'
             % (P._num(width), P._num(height), P._num(width), P._num(height)),
             "<title>%s</title>\n" % escape(str(title)),
             '<rect x="0" y="0" width="%s" height="%s" fill="#fff" stroke="none"/>\n' % (P._num(width), P._num(height)),
             '<g fill="none" stroke-linecap="round" stroke-linejoin="round">\n']
    for points, style in lines:
        pts = list(points)
        if len(pts) < 2:
            continue
        parts.append('<polyline points="%s" %s/>\n' % (" ".join("%s,%s" % (P._num(x), P._num(height - y)) for x, y in pts),
                                                       _STYLE.get(style, _STYLE["solid"])))
    parts.append("</g>\n")
    for x, y, string, size, *turn in texts:
        turned = ' transform="rotate(%s %s %s)"' % (P._num(-turn[0]), P._num(x), P._num(height - y)) if turn and turn[0] else ""
        parts.append('<text x="%s" y="%s"%s font-family="Arial, Helvetica, sans-serif" font-size="%s" fill="#000">%s</text>\n'
                     % (P._num(x), P._num(height - y), turned, P._num(size), escape(str(string))))
    parts.append("</svg>\n")
    return "".join(parts).encode("utf-8")


def inspect_svg(data):
    """Facts of an SVG read back with an XML parser: size in mm, polyline and text counts, texts."""
    if not isinstance(data, (bytes, bytearray)):
        with open(data, "rb") as handle:
            data = handle.read()
    root = ET.fromstring(bytes(data))
    ns = "{http://www.w3.org/2000/svg}"
    size = lambda attr: float(re.match(r"[0-9.]+", root.get(attr)).group(0))  # noqa: E731
    texts = ["".join(t.itertext()) for t in root.iter(ns + "text")]
    return {"root": root.tag.replace(ns, ""), "width_mm": size("width"), "height_mm": size("height"),
            "polylines": len(list(root.iter(ns + "polyline"))), "texts": texts}


def parse_print_scale(text):
    """The factor of a print scale: ``fit`` -> None, ``1:2`` -> 0.5, ``2:1`` -> 2.0, ``50%`` -> 0.5, ``0.5`` -> 0.5."""
    t = str(text).strip().lower()
    if t == "fit":
        return None
    match = re.fullmatch(r"([0-9.]+)\s*:\s*([0-9.]+)", t)
    if match:
        a, b = float(match.group(1)), float(match.group(2))
        if a > 0 and b > 0:
            return a / b
    match = re.fullmatch(r"([0-9.]+)\s*%", t)
    if match and float(match.group(1)) > 0:
        return float(match.group(1)) / 100.0
    try:
        value = float(t)
        if value > 0:
            return value
    except ValueError:
        pass
    raise M.DrawingError("print scale %r is not 'fit', a ratio such as 1:2 or 2:1, a percentage such as 50%%, or a "
                         "factor greater than zero" % (text,))


def print_layout(sheet_mm, paper, factor, margin):
    """``(paper_mm, factor, offset_mm)``: the paper (oriented like the sheet), the scale and where the scaled sheet starts.

    Raises DrawingError when the scaled sheet does not fit the printable area."""
    sw, sh = sheet_mm
    if paper == "sheet":
        pw, ph = sw, sh
        margin = 0.0  # the sheet is its own paper: nothing is lost at the edge
    else:
        long_side, short_side = PAPERS[paper]
        pw, ph = (long_side, short_side) if sw >= sh else (short_side, long_side)
    avail_w, avail_h = pw - 2 * margin, ph - 2 * margin
    fit = min(avail_w / sw, avail_h / sh)
    if factor is None:
        factor = fit
    elif factor > fit * (1 + 1e-9):
        raise M.DrawingError("at print scale %s the sheet (%.0f x %.0f mm) is %.0f x %.0f mm, more than the %.0f x %.0f mm "
                             "the %s paper can print inside its %.0f mm margin; choose 'fit' (%.0f%%), a smaller scale or "
                             "bigger paper" % (_percent(factor), sw, sh, sw * factor, sh * factor, avail_w, avail_h, paper,
                                               margin, fit * 100.0))
    return (pw, ph), factor, ((pw - sw * factor) / 2.0, (ph - sh * factor) / 2.0)


def _percent(factor):
    return ("%.1f%%" % (factor * 100.0)).replace(".0%", "%")


def converter_command(converter, dxf_path, dwg_path):
    """The command line (a list) that turns ``dxf_path`` into ``dwg_path`` with ``converter``."""
    name = os.path.basename(converter).lower()
    if name.startswith("odafileconverter"):
        folder_in, folder_out = os.path.dirname(os.path.abspath(dxf_path)), os.path.dirname(os.path.abspath(dwg_path))
        return [converter, folder_in, folder_out, "ACAD2018", "DWG", "0", "1", os.path.basename(dxf_path)]
    return [converter, "-y", "-o", os.path.abspath(dwg_path), os.path.abspath(dxf_path)]


# ------------------------------------------------------------------ handlers


def _prepare(ctx, page, op, label):
    """Wait for view geometry, refresh tracked objects and warn about each flagged one; returns the dangling dimensions."""
    H = HD._h()
    drawn = [v for v in page.Views if hasattr(v, "getVisibleEdges")]  # BUG-4859: sections, details, broken views too
    for view in drawn:
        HD._await_view(ctx, view)
    from . import assembly_handlers as AH  # noqa: PLC0415 - it imports this package's handlers
    from . import kept_lines as KL  # noqa: PLC0415

    KL.refuse(ctx, [o for v in page.Views if v.isDerivedFrom(HD.VIEW) for o in KL.sources(v)])
    # In the GUI the refresh below would only start a stale view's drawing, and an export keeps no model change
    from . import follow  # noqa: PLC0415 - it imports this package's handlers

    if HD._gui_up():
        late = AH.stale_views(H._doc(ctx), page)
    else:  # F-8-1: the refresh below never moves a view of an older drawing to the body that replaced its source
        late = [v.Name for v in page.Views if v.isDerivedFrom(HD.VIEW) and follow.behind(v)]
    ctx.warnings.extend(follow.pieces_texts(H._doc(ctx), page.Name))
    if late:
        raise HD._fail("%s: %s out of date and must be drawn again first; use Refresh Drawing (DRAWING.REFRESH), then export"
                       % (op, "view %s is" % late[0] if len(late) == 1 else "views %s are" % ", ".join(late)))
    extra = {}
    rows = HD.refresh_document(H._doc(ctx), page.Name, extra)
    HD.warn_misplaced(ctx, op, [page])
    HD.warn_real_distances(ctx, op, [page])
    from . import titleblock as TB  # noqa: PLC0415

    fields, scale = getattr(page.Template, "EditableTexts", None) or {}, TB.sheet_scale(page)
    if fields.get("scale") and scale is not None and fields["scale"] != TB.scale_field(scale):  # F-8-12
        ctx.warnings.append("%s: the title block shows the scale %s, the sheet has %s; run Refresh Drawing"
                            % (op, fields["scale"], TB.scale_field(scale)))
    dangling = [r["dimension"] for r in rows if r["status"] == M.STATUS_DANGLING]
    for name in dangling:
        ctx.warnings.append("%s: dimension %s is dangling and prints as DANGLING" % (op, name))
    for row in rows:
        if row["status"] == M.STATUS_REVIEW:
            ctx.warnings.append("%s: dimension %s needs review and prints as REVIEW" % (op, row["dimension"]))
    for key, name_key in (("callouts", "callout"), ("annotations", "annotation"), ("marks", "mark")):
        for row in extra.get(key, []):
            if row["status"] != M.STATUS_OK:
                ctx.warnings.append("%s: %s %s is %s: %s" % (op, key[:-1], row[name_key], row["status"], row["reason"]))
    return dangling


def _target(ctx, op, suffix):
    params = ctx.command.params
    target = os.fspath(HD._h()._require(ctx, "path"))
    if not target.lower().endswith(suffix):
        raise HD._fail("%s: the output path must end in %s" % (op, suffix))
    if os.path.exists(target) and not params.get("overwrite", False):
        raise HD._fail("%s: %s exists; pass overwrite=true to replace it" % (op, target))
    HD.output_folder(op, target)
    return target


def _write(target, data):
    temporary = target + ".part"
    with open(temporary, "wb") as handle:
        handle.write(data)
    os.replace(temporary, target)


def export_svg(ctx) -> None:
    """DRAWING.EXPORT.SVG: the sheet as an SVG."""
    import FoamApp  # noqa: PLC0415

    H = HD._h()
    HD._td()
    page = HD._typed(ctx, H._require(ctx, "sheet"), HD.PAGE, "a drawing sheet")
    target = _target(ctx, OP_SVG, ".svg")
    dangling = _prepare(ctx, page, OP_SVG, "svg")
    engine = None
    if FoamApp.GuiUp:
        try:
            import TechDrawGui  # noqa: PLC0415

            TechDrawGui.exportPageAsSvg(page, target)
            info = inspect_svg(target)
            if info["root"] == "svg":
                engine = "techdraw_gui"
        except Exception as exc:  # noqa: BLE001 - fall back, and say so
            ctx.warnings.append("%s: TechDraw's own SVG export failed (%s); wrote the FoamCAD vector rendition instead"
                                % (OP_SVG, exc))
    if engine is None:
        width, height = HD._sheet_size(page)
        lines, texts = HD.sheet_content(page)
        _write(target, build_svg(width, height, lines, texts, title=str(page.Label)))
        engine = "foamcad_vector"
    try:
        info = inspect_svg(target)
    except ET.ParseError as exc:
        raise HD._fail("%s: the written file is not valid SVG (%s)" % (OP_SVG, exc)) from None
    if info["root"] != "svg":
        raise HD._fail("%s: the written file is not an SVG document" % OP_SVG)
    ctx.artifacts.append(HD._artifact("drawing_svg", {
        "sheet": page.Name, "path": os.path.abspath(target), "engine": engine, "bytes": os.path.getsize(target),
        "width_mm": info["width_mm"], "height_mm": info["height_mm"], "polylines": info["polylines"],
        "texts": len(info["texts"]), "dangling": dangling}))


#: BUG-892: a GUI session registers a callable here that prints a sheet's content on a real printer; the kernel
#: never imports Gui. ``None`` in a headless session.
PRINTER = [None]


def send_to_printer(ctx, content) -> bool:
    """Hand ``content`` (a dict of lines, texts, sheet_mm, paper_mm, factor, offset_mm, title) to the registered
    printer hook. False, with a warning, when this session has none; the PDF is already written either way."""
    hook = PRINTER[0]
    if hook is None:
        ctx.warnings.append("%s: no printer is available in this session (it has no GUI); the PDF was written"
                            % OP_PRINT)
        return False
    hook(content)
    return True


def print_sheet(ctx) -> None:
    """DRAWING.PRINT: a print-ready one-page PDF at a paper size and print scale."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    page = HD._typed(ctx, H._require(ctx, "sheet"), HD.PAGE, "a drawing sheet")
    target = _target(ctx, OP_PRINT, ".pdf")
    paper = params.get("paper", "sheet")
    if paper not in PAPER_CHOICES:
        raise HD._fail("%s: paper must be one of %s" % (OP_PRINT, ", ".join(PAPER_CHOICES)))
    margin = HD._mm(ctx, params["margin"], "margin") if params.get("margin") is not None else 5.0
    if margin < 0:
        raise HD._fail("%s: margin must not be negative" % OP_PRINT)
    try:
        factor = parse_print_scale(params.get("scale", "1:1"))
        sheet_mm = HD._sheet_size(page)
        paper_mm, factor, offset = print_layout(sheet_mm, paper, factor, margin)
    except M.DrawingError as exc:
        raise HD._fail("%s: %s" % (OP_PRINT, exc)) from None
    dangling = _prepare(ctx, page, OP_PRINT, "print")
    lines, texts = HD.sheet_content(page)
    data = P.build_pdf(sheet_mm[0], sheet_mm[1], lines, texts, title=str(page.Label), page_mm=paper_mm, factor=factor,
                       offset_mm=offset)
    _write(target, data)
    HD.warn_lost_characters(ctx, OP_PRINT, texts)
    printed = False
    if params.get("send_to_printer"):
        printed = send_to_printer(ctx, {"lines": lines, "texts": texts, "sheet_mm": sheet_mm, "paper_mm": paper_mm,
                                        "factor": factor, "offset_mm": offset, "title": str(page.Label)})
    info = P.inspect_pdf(target)
    box = info["media_boxes"][0] if info["media_boxes"] else None
    if info["page_count"] != 1 or not info["header"].startswith("%PDF") or box is None:
        raise HD._fail("%s: the written file is not a one-page PDF (header %r, pages %r)"
                       % (OP_PRINT, info["header"], info["page_count"]))
    media_mm = [(box[2] - box[0]) / P.PT_PER_MM, (box[3] - box[1]) / P.PT_PER_MM]
    views = {v.Name: M.scale_text(HD._num(v.Scale) * factor) for v in HD._parents_views(page)}
    ctx.artifacts.append(HD._artifact("drawing_print", {
        "sheet": page.Name, "path": os.path.abspath(target), "paper": paper, "paper_mm": list(paper_mm),
        "media_mm": media_mm, "print_scale": factor, "print_scale_text": _percent(factor),
        "printed_view_scales": views, "offset_mm": list(offset), "bytes": info["bytes"],
        "page_count": info["page_count"], "dangling": dangling, "printed": printed}))


def find_converter(path=None, env=None):
    from ..cad import dxf_import  # noqa: PLC0415

    if path:
        return path if os.path.isfile(path) else None
    return dxf_import.find_dwg_converter(env)


def export_dwg(ctx) -> None:
    """DRAWING.EXPORT.DWG: DXF of the sheet plus the converter command that makes the DWG."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    page = HD._typed(ctx, H._require(ctx, "sheet"), HD.PAGE, "a drawing sheet")
    target = _target(ctx, OP_DWG, ".dwg")
    converter = find_converter(params.get("converter"))
    if converter is None:
        asked = " (%s was not found)" % params["converter"] if params.get("converter") else ""
        raise HD._fail("%s: DWG is a closed format and needs a converter that is installed on this computer%s. Install "
                       "ODA File Converter (free) or LibreDWG, then pass converter=<program> or set the "
                       "FOAMCAD_DWG_CONVERTER environment variable; or use DRAWING.EXPORT.DXF, which every CAD system "
                       "opens" % (OP_DWG, asked))
    dangling = _prepare(ctx, page, OP_DWG, "dwg")
    width, height = HD._sheet_size(page)
    lines, texts = HD.sheet_content(page)
    dxf_path = os.path.splitext(target)[0] + ".dxf"
    if os.path.exists(dxf_path) and not params.get("overwrite", False):
        raise HD._fail("%s: %s exists; pass overwrite=true to replace it" % (OP_DWG, dxf_path))
    _write(dxf_path, DXF.build_dxf(lines, texts, width=width, height=height))
    info = DXF.inspect_dxf(dxf_path)
    if not info["entities"].get("LINE"):
        raise HD._fail("%s: the written DXF has no geometry" % OP_DWG)
    command = converter_command(converter, dxf_path, target)
    ctx.warnings.append("%s: FoamCAD does not start other programs, so %s was not written. The DXF is ready at %s; run: %s"
                        % (OP_DWG, os.path.basename(target), dxf_path, " ".join('"%s"' % c if " " in c else c for c in command)))
    ctx.artifacts.append(HD._artifact("drawing_dwg", {
        "sheet": page.Name, "dwg_path": os.path.abspath(target), "dxf_path": os.path.abspath(dxf_path),
        "converter": converter, "command": command, "converted": False, "entities": info["entities"],
        "dangling": dangling}))


EXPORT_EXT_HANDLERS = {
    OP_SVG: export_svg,
    OP_PRINT: print_sheet,
    OP_DWG: export_dwg,
}
