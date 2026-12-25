# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q12 / DR-5: a minimal ASCII DXF (R12, AC1009) writer for a drawing sheet and an independent reader.

``build_dxf`` draws the same ``(lines, texts)`` the PDF rendition draws (``handlers.sheet_content``): visible,
hidden and thin lines as LINE entities on layers VISIBLE / HIDDEN / THIN, text as TEXT entities on layer TEXT.
``inspect_dxf`` reads a file back through ``foamcad.cad.dxf_parse``'s tag reader, with no knowledge of how it
was written: entity counts by type, layers in use and every TEXT string.
"""

from __future__ import annotations

import re

#: style -> (layer, DXF colour number)
LAYERS = {"solid": ("VISIBLE", 7), "hidden": ("HIDDEN", 8), "thin": ("THIN", 3)}
TEXT_LAYER = ("TEXT", 2)
_CODES = (("⌀", "%%c"), ("±", "%%p"), ("°", "%%d"))


def _encode(text):
    for char, code in _CODES:
        text = text.replace(char, code)
    text = text.replace("\r", " ").replace("\n", " ")
    return "".join(c if c.encode("cp1252", "ignore") else  # F-8-8: DXF's own way to write what the code page has not
                   "".join("\\U+%s" % pair.upper() for pair in re.findall("....", c.encode("utf-16-be", "replace").hex()))
                   for c in text)


def _decode(text):
    for char, code in _CODES:
        text = text.replace(code, char).replace(code.upper(), char)
    return re.sub(r"(?:\\U\+[0-9A-Fa-f]{4})+", lambda m: bytes.fromhex(m.group(0).replace("\\U+", "")).decode("utf-16-be", "replace"),
                  text)


CAPITAL = 0.716  # a DXF text's height is its capitals', ``size`` is the font's: Helvetica's capitals to its size


def _num(value):
    return ("%.4f" % value).rstrip("0").rstrip(".") or "0"


def build_dxf(lines, texts, width=420.0, height=297.0):
    """Bytes of an R12 DXF; coordinates are sheet millimetres, origin lower left."""
    out = []

    def tag(code, value):
        out.append("%3d\n%s" % (code, value))

    tag(0, "SECTION"), tag(2, "HEADER")
    tag(9, "$ACADVER"), tag(1, "AC1009")
    tag(9, "$INSUNITS"), tag(70, 4)
    tag(9, "$DWGCODEPAGE"), tag(3, "ANSI_1252")
    tag(9, "$EXTMIN"), tag(10, 0), tag(20, 0), tag(30, 0)
    tag(9, "$EXTMAX"), tag(10, _num(width)), tag(20, _num(height)), tag(30, 0)
    tag(0, "ENDSEC")
    tag(0, "SECTION"), tag(2, "TABLES")
    tag(0, "TABLE"), tag(2, "LTYPE"), tag(70, 2)
    tag(0, "LTYPE"), tag(2, "CONTINUOUS"), tag(70, 0), tag(3, "Solid line"), tag(72, 65), tag(73, 0), tag(40, 0)
    tag(0, "LTYPE"), tag(2, "DASHED"), tag(70, 0), tag(3, "Dashed"), tag(72, 65), tag(73, 2), tag(40, 6)
    tag(49, 4), tag(49, -2)
    tag(0, "ENDTAB")
    layers = [(name, colour, "DASHED" if name == "HIDDEN" else "CONTINUOUS")
              for name, colour in (LAYERS["solid"], LAYERS["hidden"], LAYERS["thin"], TEXT_LAYER)]
    tag(0, "TABLE"), tag(2, "LAYER"), tag(70, len(layers))
    for name, colour, ltype in layers:
        tag(0, "LAYER"), tag(2, name), tag(70, 0), tag(62, colour), tag(6, ltype)
    tag(0, "ENDTAB")
    tag(0, "ENDSEC")
    tag(0, "SECTION"), tag(2, "ENTITIES")
    for points, style in lines:
        layer = LAYERS.get(style, LAYERS["solid"])[0]
        pts = list(points)
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            tag(0, "LINE"), tag(8, layer)
            tag(10, _num(x0)), tag(20, _num(y0)), tag(30, 0)
            tag(11, _num(x1)), tag(21, _num(y1)), tag(31, 0)
    for x, y, string, size, *turn in texts:
        tag(0, "TEXT"), tag(8, TEXT_LAYER[0])
        tag(10, _num(x)), tag(20, _num(y)), tag(30, 0)
        tag(40, _num(size * CAPITAL)), tag(1, _encode(str(string)))
        if turn and turn[0]:
            tag(50, _num(turn[0]))
    tag(0, "ENDSEC")
    tag(0, "EOF")
    return ("\n".join(out) + "\n").encode("cp1252", "replace")


def inspect_dxf(data):
    """{'version', 'entities': {type: n}, 'layers': {layer: n}, 'texts': [str]} of a DXF, read independently."""
    from ..cad import dxf_parse  # noqa: PLC0415 - the cad package imports this one at load

    if not isinstance(data, (bytes, bytearray)) and not (isinstance(data, str) and "\n" in data):  # a path
        with open(data, "rb") as handle:
            data = handle.read()
    text = data if isinstance(data, str) else dxf_parse._decode(bytes(data))
    sections = dxf_parse._sections(dxf_parse._tags(text))
    entities, layers, texts = {}, {}, []
    for record in dxf_parse._records(sections.get("ENTITIES", [])):
        entities[record.type] = entities.get(record.type, 0) + 1
        layer = record.get(8)
        if layer is not None:
            layers[layer] = layers.get(layer, 0) + 1
        if record.type in ("TEXT", "MTEXT"):
            texts.append(_decode(record.get(1, "")))
    version = None
    header = sections.get("HEADER", [])
    for i, (code, value) in enumerate(header):
        if code == 9 and value == "$ACADVER" and i + 1 < len(header):
            version = header[i + 1][1]
    return {"version": version, "entities": entities, "layers": layers, "texts": texts}
