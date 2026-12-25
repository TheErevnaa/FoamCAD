# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-5: a minimal one-page vector PDF writer and an independent PDF structure reader (pure Python).

TechDraw's own PDF export (``TechDrawGui.exportPageAsPdf``) needs a GUI session.  This module is the
headless route: the handler gathers the sheet's geometry from the TechDraw objects and ``build_pdf`` draws
it (polylines, dashed hidden lines, text) on a single page.  ``inspect_pdf`` reads the structure back
(header, xref offsets, page tree) without any external tool, so a test or a check can prove a file is a
well-formed PDF with the expected page count whichever route wrote it.
"""

from __future__ import annotations

import math
import re

PT_PER_MM = 72.0 / 25.4
_REPLACEMENTS = {"⌀": "Ø", "°": "°", "±": "±"}


def _num(value):
    return ("%.3f" % value).rstrip("0").rstrip(".") or "0"


def _text_bytes(text, errors="replace"):
    for src, dst in _REPLACEMENTS.items():
        text = text.replace(src, dst)
    return text.encode("cp1252", errors)


def lost_characters(texts) -> int:
    """F-8-8: how many characters of ``texts`` (as ``build_pdf``) its font has not and are written as "?"."""
    return sum(len(_text_bytes(str(t[2]))) - len(_text_bytes(str(t[2]), "ignore")) for t in texts)


def _escape(raw):
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def build_pdf(width_mm, height_mm, lines=(), texts=(), title="FoamCAD drawing", page_mm=None, factor=1.0,
              offset_mm=(0.0, 0.0)):
    """Bytes of a one-page PDF.

    ``lines``: iterable of ``(points, style)``; points are ``[(x, y), ...]`` in sheet millimetres (origin
    lower-left, y up), style is ``"solid"``, ``"hidden"`` (dashed) or ``"thin"``.
    ``texts``: iterable of ``(x, y, string, size_mm)``.  ``page_mm`` (width, height) makes the paper larger or smaller
    than the sheet: the whole sheet is drawn scaled by ``factor`` and moved by ``offset_mm`` (print to scale).
    """
    ops = []
    styles = {"solid": ("0.5 w", "[] 0 d"), "thin": ("0.25 w", "[] 0 d"), "hidden": ("0.25 w", "[2 1.2] 0 d")}
    current = None
    for points, style in lines:
        pts = list(points)
        if len(pts) < 2:
            continue
        if style != current:
            width_op, dash_op = styles.get(style, styles["solid"])
            # line width is in user units (points): scale mm widths
            ops.append("%s %s" % (_num(float(width_op.split()[0]) * PT_PER_MM) + " w", dash_op))
            current = style
        ops.append("%s %s m" % (_num(pts[0][0] * PT_PER_MM), _num(pts[0][1] * PT_PER_MM)))
        for x, y in pts[1:]:
            ops.append("%s %s l" % (_num(x * PT_PER_MM), _num(y * PT_PER_MM)))
        ops.append("S")
    body = ("\n".join(ops) + "\n").encode("ascii")
    for x, y, string, size, *turn in texts:
        raw = _escape(_text_bytes(str(string)))
        body += (b"BT /F1 " + _num(size * PT_PER_MM).encode() + b" Tf " + _text_place(x * PT_PER_MM, y * PT_PER_MM, turn)
                 + b" (" + raw + b") Tj ET\n")
    if factor != 1.0 or tuple(offset_mm) != (0.0, 0.0):
        body = (("q %s 0 0 %s %s %s cm\n" % (_num(factor), _num(factor), _num(offset_mm[0] * PT_PER_MM),
                                              _num(offset_mm[1] * PT_PER_MM))).encode("ascii") + body + b"Q\n")
    media_w, media_h = page_mm if page_mm else (width_mm, height_mm)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] /Resources << /Font << /F1 5 0 R >> >> "
         "/Contents 4 0 R >>" % (_num(media_w * PT_PER_MM), _num(media_h * PT_PER_MM))).encode("ascii"),
        b"<< /Length " + str(len(body)).encode() + b" >>\nstream\n" + body + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        ("<< /Title (%s) /Producer (FoamCAD) >>" % title.replace("(", "").replace(")", "")).encode("latin-1", "replace"),
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += (b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return bytes(out)


def _text_place(x, y, turn):
    """The operator that puts a string at ``x, y`` (points); ``turn``: [] or [degrees] (a dimension along its line)."""
    if not (turn and turn[0]):
        return ("%s %s Td" % (_num(x), _num(y))).encode()
    c, s = math.cos(math.radians(turn[0])), math.sin(math.radians(turn[0]))
    return ("%.5f %.5f %.5f %.5f %s %s Tm" % (c, s, -s, c, _num(x), _num(y))).encode()


def add_text_layer(path, texts, sheet_mm):
    """BUG-1821: add an invisible, selectable text layer to a PDF written by TechDraw (Qt), in place.

    TechDraw's own writer draws every label as outlines, so the PDF has no text to search, copy or read back.
    ``texts`` are ``(x, y, string, size_mm[, turn])`` in sheet millimetres (as ``build_pdf``); ``sheet_mm`` is the sheet
    (width, height). The text is drawn with render mode 3 (invisible) over the outlines, in an incremental
    update: the original bytes are untouched. Returns the number of strings added; 0 when the file has a layout
    this does not handle (the file is then left as it was).
    """
    import os  # noqa: PLC0415

    with open(path, "rb") as handle:
        data = handle.read()
    texts = [t for t in texts if str(t[2]).strip()]
    page = re.search(rb"\n(\d+) 0 obj\n(<<\n/Type /Page\n.*?>>)\nendobj", data, re.S)
    start = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", data.rstrip() + b"\n")
    root = re.search(rb"/Root (\d+ 0 R)", data)
    size = re.search(rb"trailer\s*<<.*?/Size (\d+)", data, re.S)
    if not (texts and page and start and root and size) or b"/ObjStm" in data:
        return 0
    contents = re.search(rb"/Contents (\d+) 0 R", page.group(2))
    resources = re.search(rb"/Resources (\d+) 0 R", page.group(2))
    media = re.search(rb"/MediaBox \[\s*0 0 ([\d.]+) ([\d.]+)", page.group(2))
    if not (contents and resources and media):
        return 0
    res_no = int(resources.group(1))
    res = re.search(rb"\n%d 0 obj\n(<<.*?>>)\nendobj" % res_no, data, re.S)
    empty_font = re.search(rb"/Font\s*<<\s*>>", res.group(1)) if res is not None else None
    if res is None or (b"/Font" in res.group(1) and empty_font is None):
        return 0
    sx = float(media.group(1)) / (sheet_mm[0] * PT_PER_MM) if sheet_mm[0] else 1.0
    sy = float(media.group(2)) / (sheet_mm[1] * PT_PER_MM) if sheet_mm[1] else 1.0
    body = b"Q q 3 Tr\n"  # Q pops the "q" opened before the page, restoring the transform TechDraw left set
    for x, y, string, size_mm, *turn in texts:
        raw = _escape(_text_bytes(str(string)))
        body += (b"BT /FcText " + _num(size_mm * PT_PER_MM).encode() + b" Tf "
                 + _text_place(x * PT_PER_MM * sx, y * PT_PER_MM * sy, turn) + b" (" + raw + b") Tj ET\n")
    body += b"Q\n"
    first = int(size.group(1))
    text_no, font_no, open_no = first, first + 1, first + 2
    page_no = int(page.group(1))
    new_page = page.group(2).replace(
        contents.group(0), b"/Contents [%d 0 R %s 0 R %d 0 R]" % (open_no, contents.group(1), text_no), 1)
    font_entry = b"/Font << /FcText %d 0 R >>" % font_no
    if empty_font is not None:
        new_res = res.group(1).replace(empty_font.group(0), font_entry, 1)
    else:
        new_res = res.group(1).rstrip()[:-2].rstrip() + b"\n" + font_entry + b"\n>>"
    pieces = {
        page_no: new_page,
        res_no: new_res,
        text_no: b"<< /Length %d >>\nstream\n" % len(body) + body + b"endstream",
        open_no: b"<< /Length 2 >>\nstream\nq\nendstream",
        font_no: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    }
    out = bytearray(data)
    if not out.endswith(b"\n"):
        out += b"\n"
    offsets = {}
    for number in sorted(pieces):
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number + pieces[number] + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n"
    for number in sorted(offsets):
        out += b"%d 1\n%010d 00000 n \n" % (number, offsets[number])
    info = re.search(rb"/Info (\d+ 0 R)", data)
    out += (b"trailer\n<< /Size %d /Root %s /Prev %s" % (first + 3, root.group(1), start.group(1))
            + (b" /Info " + info.group(1) if info else b"") + b" >>\nstartxref\n%d\n%%%%EOF\n" % xref)
    temporary = str(path) + ".part"
    with open(temporary, "wb") as handle:
        handle.write(bytes(out))
    os.replace(temporary, path)
    return len(texts)


def extract_texts(data):
    """Every ``(string) Tj`` of the page content streams, for PDFs written by ``build_pdf`` (plain streams).

    A PDF with compressed content streams (TechDraw's own Qt writer) yields an empty list: its text cannot be
    read here, only its structure (``inspect_pdf``).
    """
    if not isinstance(data, (bytes, bytearray)):  # a path
        with open(data, "rb") as handle:
            data = handle.read()
    found = []
    for match in re.finditer(rb"\(((?:\\.|[^\\()])*)\)\s*Tj", bytes(data)):
        raw = re.sub(rb"\\(.)", rb"\1", match.group(1))
        found.append(raw.decode("cp1252", "replace"))
    return found


def _to_unicode(cmap):
    """A ToUnicode CMap's code -> text table (bfchar and bfrange entries)."""
    def text(hexa):
        return bytes.fromhex(hexa.decode("ascii")).decode("utf-16-be", "replace")

    table = {}
    for block in re.findall(rb"beginbfchar(.*?)endbfchar", cmap, re.S):
        for code, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            table[int(code, 16)] = text(dst)
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", cmap, re.S):
        for low, high, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]+>|\[[^\]]*\])", block):
            low, high = int(low, 16), int(high, 16)
            if dst.startswith(b"["):
                for offset, item in enumerate(re.findall(rb"<([0-9A-Fa-f]+)>", dst)):
                    table[low + offset] = text(item)
            else:
                start = int(dst[1:-1], 16)
                for offset in range(high - low + 1):
                    table[low + offset] = chr(start + offset)
    return table


def visible_texts(data):
    """BUG-1821: the text a PDF really draws, one string per BT..ET block, decoded through each font's ToUnicode map.

    Reads TechDraw's Qt writer (Flate content streams, Type0 Identity-H fonts) and ``build_pdf``. Text drawn with
    render mode 3 (invisible, as ``add_text_layer`` writes it) is not counted: only glyphs a reader sees.
    """
    import zlib  # noqa: PLC0415

    if not isinstance(data, (bytes, bytearray)):  # a path
        with open(data, "rb") as handle:
            data = handle.read()
    data = bytes(data)
    streams = {}
    for match in re.finditer(rb"(\d+) 0 obj\s*<<((?:(?!endobj).)*?)>>\s*stream\r?\n(.*?)endstream", data, re.S):
        raw = match.group(3)
        if b"/FlateDecode" in match.group(2):
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                continue
        streams[int(match.group(1))] = raw
    fonts = {}  # resource name -> (bytes per code, code -> text)
    for block in re.findall(rb"/Font\s*<<(.*?)>>", data, re.S):
        for name, number in re.findall(rb"/([^\s/<>\[\]()]+)\s+(\d+)\s+0\s+R", block):
            obj = re.search(rb"(?:^|\s)%s 0 obj\s*<<(.*?)endobj" % number, data, re.S)
            body = obj.group(1) if obj else b""
            unicode_ref = re.search(rb"/ToUnicode\s+(\d+)\s+0\s+R", body)
            table = _to_unicode(streams.get(int(unicode_ref.group(1)), b"")) if unicode_ref else {}
            fonts[name] = (2 if b"/Type0" in body else 1, table)
    token = re.compile(rb"\bBT\b|\bET\b|\bq\b|\bQ\b|/([^\s/\[<(]+)\s+[-\d.]+\s+Tf|(\d)\s+Tr"
                       rb"|<([0-9A-Fa-f\s]*)>\s*Tj|\(((?:\\.|[^\\()])*)\)\s*Tj|\[((?:\\.|[^\]])*)\]\s*TJ", re.S)
    found = []
    for raw in streams.values():
        if b"BT" not in raw:
            continue
        font, mode, saved, current = (1, {}), 0, [], None
        for match in token.finditer(raw):
            word = match.group(0)
            if word == b"q":
                saved.append(mode)
            elif word == b"Q":
                mode = saved.pop() if saved else 0
            elif word == b"BT":
                current = []
            elif word == b"ET":
                if current:
                    found.append("".join(current))
                current = None
            elif match.group(1) is not None:
                font = fonts.get(match.group(1), (1, {}))
            elif match.group(2) is not None:
                mode = int(match.group(2))
            elif current is not None and mode != 3:
                pieces = []
                if match.group(3) is not None:
                    pieces.append(bytes.fromhex(re.sub(rb"\s", b"", match.group(3)).decode("ascii")))
                elif match.group(4) is not None:
                    pieces.append(re.sub(rb"\\(.)", rb"\1", match.group(4)))
                else:
                    for hexa, literal in re.findall(rb"<([0-9A-Fa-f\s]*)>|\(((?:\\.|[^\\()])*)\)", match.group(5)):
                        pieces.append(bytes.fromhex(re.sub(rb"\s", b"", hexa).decode("ascii")) if hexa
                                      else re.sub(rb"\\(.)", rb"\1", literal))
                width, table = font
                for piece in pieces:
                    for at in range(0, len(piece) - width + 1, width):
                        code = int.from_bytes(piece[at:at + width], "big")
                        current.append(table.get(code, bytes([code]).decode("cp1252", "replace") if width == 1 else ""))
    return found


def inspect_pdf(data):
    """Structure facts of a PDF, read without any PDF library.

    Returns ``{"header", "bytes", "eof", "startxref_ok", "page_count", "pages_declared", "media_boxes",
    "compressed_objects"}``.  ``page_count`` counts leaf ``/Type /Page`` objects; ``pages_declared`` is the
    ``/Count`` of the page tree root; both are None when the file hides its page objects in compressed
    object streams (then the count cannot be verified here).
    """
    if not isinstance(data, (bytes, bytearray)):  # a path
        with open(data, "rb") as handle:
            data = handle.read()
    data = bytes(data)
    head = data[:8]
    info = {"header": head.decode("latin-1", "replace").strip(), "bytes": len(data),
            "eof": data.rstrip().endswith(b"%%EOF"), "startxref_ok": False, "page_count": None,
            "pages_declared": None, "media_boxes": [], "compressed_objects": b"/ObjStm" in data}
    match = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", data.rstrip() + b"\n")
    if match:
        position = int(match.group(1))
        info["startxref_ok"] = data[position:position + 4] == b"xref" or bool(
            re.match(rb"\d+\s+\d+\s+obj", data[position:position + 24]))
    if info["compressed_objects"]:
        return info
    # W7-X22: an incremental update (add_text_layer) writes the page object again under its own number, so page
    # objects are counted once per object number, not once per revision
    page = rb"/Type\s*/Page(?![a-zA-Z])"
    numbered = {(m.group(1), m.group(2)) for m in re.finditer(rb"(\d+)\s+(\d+)\s+obj\b(.*?)endobj", data, re.S)
                if re.search(page, m.group(3))}
    info["page_count"] = len(numbered) if numbered else len(re.findall(page, data))
    counts = [int(c) for kids, c in re.findall(rb"/Type\s*/Pages\b(.*?)/Count\s+(\d+)", data, re.S)]
    if not counts:
        counts = [int(c) for c in re.findall(rb"/Count\s+(\d+)", data)]
    if counts:
        info["pages_declared"] = max(counts)
    info["media_boxes"] = [[float(v) for v in box.split()] for box in
                           (m.decode("latin-1") for m in re.findall(rb"/MediaBox\s*\[([^\]]*)\]", data))]
    return info
