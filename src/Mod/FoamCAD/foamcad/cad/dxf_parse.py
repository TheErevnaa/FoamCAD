# SPDX-License-Identifier: LGPL-2.1-or-later
"""P2.1 / IO-1 / CR-15: a small self-contained DXF reader (pure Python, no FoamCAD, no ezdxf).

Why not the stock reader: ``Draft/importDXF.py`` needs the C++ ``ImportGui`` DXF reader, a document and
the Draft workbench, and returns Draft objects, not plain geometry; ``ezdxf`` is not in the build. A
reader for the declared subset below is a few hundred lines and testable without FoamCAD.

Published subset (tested on the corpus in ``Test/dxf_corpus.py``):

- format: ASCII or binary DXF, R12 (AC1009) through 2018 (AC1032). Binary DXF is read (R12 8-bit and R13+ 16-bit codes); DWG is refused with advice.
  Text is decoded as UTF-8, falling back to cp1252 (pre-2007 files).
- geometry: LINE, ARC, CIRCLE, LWPOLYLINE and old-style POLYLINE with bulges, ELLIPSE (full and arcs),
  SPLINE (clamped B-splines with optional weights, or fit points only), INSERT with the block exploded
  (insertion point, rotation, x/y/z scale incl. non-uniform and mirrored, column/row arrays, nested
  blocks to depth 16, ``layer 0`` inheriting the INSERT's layer, block base point).
- OCS: the Arbitrary Axis Algorithm for entities with an extrusion direction; the result must lie in a
  plane parallel to XY after every transform (elevation is dropped, a tilted entity is reported).
- units: ``$INSUNITS`` (code table below); unitless needs an explicit choice (see ``dxf_import``).
- everything else is counted by entity type in ``Drawing.unsupported`` and reported, never dropped
  silently: TEXT, MTEXT, DIMENSION, HATCH, 3DSOLID, REGION, BODY, IMAGE, LEADER, ATTRIB, proxy entities,
  paper-space entities, mesh polylines, periodic / unclamped splines, tilted entities.
"""

from __future__ import annotations

import math

from .dxf_geom import (IDENTITY, TAU, Prim, apply_point, apply_vector, mat_mul, ocs_matrix, rotation_z,
                       scaling, translation)


class DxfRefusal(Exception):
    """The import cannot proceed; the message says what to do."""


class DxfError(DxfRefusal):
    """The file is not a DXF this reader can use."""


class DwgError(DxfRefusal):
    """The file is a DWG: it needs a converter."""


#: $INSUNITS code -> (names, millimetres per unit)
_UNITS = {
    1: (("in", "inch", "inches"), 25.4),
    2: (("ft", "foot", "feet"), 304.8),
    3: (("mi", "mile", "miles"), 1609344.0),
    4: (("mm", "millimeter", "millimetre", "millimeters", "millimetres"), 1.0),
    5: (("cm", "centimeter", "centimetre"), 10.0),
    6: (("m", "meter", "metre", "meters", "metres"), 1000.0),
    7: (("km", "kilometer", "kilometre"), 1000000.0),
    8: (("uin", "microinch", "microinches"), 25.4e-6),
    9: (("mil", "thou"), 0.0254),
    10: (("yd", "yard", "yards"), 914.4),
    11: (("angstrom",), 1e-7),
    12: (("nm", "nanometer", "nanometre"), 1e-6),
    13: (("um", "micron", "micrometer", "micrometre"), 1e-3),
    14: (("dm", "decimeter", "decimetre"), 100.0),
    15: (("dam", "decameter", "decametre"), 10000.0),
    16: (("hm", "hectometer", "hectometre"), 100000.0),
}
UNIT_NAMES = tuple(names[0] for code, (names, _f) in sorted(_UNITS.items()))
_BY_NAME = {name: factor for names, factor in _UNITS.values() for name in names}
_BY_CODE = {code: factor for code, (_n, factor) in _UNITS.items()}
UNITS_FOR_UI = ("mm", "cm", "m", "in", "ft")

_MAX_DEPTH = 16
_PLANAR = 1e-9


def unit_factor(units, insunits):
    """Millimetres per drawing unit for ``units`` ('auto' or a name) and the file's $INSUNITS code.

    Raises DxfRefusal for an unknown name and for 'auto' on a unitless file (never guesses).
    """
    name = str(units or "auto").strip().lower()
    if name == "auto":
        if insunits in _BY_CODE:
            return _BY_CODE[insunits]
        raise DxfRefusal(
            "This DXF declares no drawing units ($INSUNITS is %s). Choose the units explicitly (for "
            "example units='mm' or units='in'); FoamCAD does not guess a scale."
            % ("missing" if insunits is None else "0 = unitless"))
    if name in _BY_NAME:
        return _BY_NAME[name]
    raise DxfRefusal("Unknown units %r; use one of: auto, %s." % (units, ", ".join(UNIT_NAMES)))


class Drawing:
    """What the reader found: 2D primitives (drawing units) plus the report of what it could not use."""

    def __init__(self):
        self.version = None
        self.insunits = None
        self.prims = []
        self.unsupported = {}
        self.layers = {}          # layer -> primitive count
        self.layer_state = {}     # layer -> {"frozen": bool, "off": bool}
        self.notes = []
        self.sketch_constraints = None   # BUG-802: FoamCAD's own constraint record (XDATA), when the file has one

    def count_unsupported(self, key, n=1):
        self.unsupported[key] = self.unsupported.get(key, 0) + n


# ------------------------------------------------------------------ tag level


class _Entity:
    __slots__ = ("type", "tags", "children")

    def __init__(self, kind, tags):
        self.type = kind
        self.tags = tags
        self.children = []

    def get(self, code, default=None):
        for c, v in self.tags:
            if c == code:
                return v
        return default

    def num(self, code, default=0.0):
        value = self.get(code)
        if value is None:
            return default
        try:
            return float(value)
        except ValueError:
            return default

    def integer(self, code, default=0):
        value = self.get(code)
        if value is None:
            return default
        try:
            return int(float(value))
        except ValueError:
            return default

    def all(self, code):
        return [v for c, v in self.tags if c == code]

    def floats(self, code):
        return [float(v) for v in self.all(code)]

    def point(self, x_code, default=(0.0, 0.0, 0.0)):
        return (self.num(x_code, default[0]), self.num(x_code + 10, default[1]), self.num(x_code + 20, default[2]))


_BINARY_SENTINEL = b"AutoCAD Binary DXF" + bytes([13, 10, 26, 0])

#: (first code, last code, struct format or marker) of binary DXF values; anything else is a string.
_BINARY_TYPES = (
    (10, 59, "<d"), (60, 79, "<h"), (90, 99, "<i"), (110, 149, "<d"), (160, 169, "<q"), (170, 179, "<h"),
    (210, 239, "<d"), (270, 289, "<h"), (290, 299, "byte"), (310, 319, "chunk"), (370, 389, "<h"),
    (400, 409, "<h"), (420, 429, "<i"), (440, 459, "<i"), (460, 469, "<d"), (1010, 1059, "<d"),
    (1060, 1070, "<h"), (1071, 1071, "<i"),
)


def _binary_text(data):
    """BUG-470: re-express a binary DXF as the ASCII tag text the rest of the reader consumes.

    Group codes are 16-bit for R13 and later, one byte (255 escapes a 16-bit code) for R12; the first
    tag (0 SECTION) tells them apart. Values are NUL-terminated strings, little-endian numbers, one-byte
    booleans and length-prefixed binary chunks.
    """
    import struct

    def refuse(why):
        return DxfError("This binary DXF could not be read (%s). Re-save it from your CAD program as ASCII "
                        "DXF (Save As -> DXF, ASCII, R12 to 2018) or convert it with ODA File Converter." % why)

    pos = len(_BINARY_SENTINEL)
    if len(data) < pos + 2:
        raise refuse("the file ends after the header")
    wide = data[pos + 1] == 0
    out = []
    size = len(data)
    while pos < size:
        try:
            if wide:
                code = struct.unpack_from("<H", data, pos)[0]
                pos += 2
            else:
                code = data[pos]
                pos += 1
                if code == 255:
                    code = struct.unpack_from("<H", data, pos)[0]
                    pos += 2
            kind = "str"
            for lo, hi, fmt in _BINARY_TYPES:
                if lo <= code <= hi:
                    kind = fmt
                    break
            if kind == "str":
                end = data.index(b"\x00", pos)
                value = data[pos:end].decode("utf-8", "replace")
                pos = end + 1
            elif kind == "byte":
                value = str(data[pos])
                pos += 1
            elif kind == "chunk":
                length = data[pos]
                value = data[pos + 1:pos + 1 + length].hex()
                if len(value) != 2 * length:
                    raise ValueError("chunk")
                pos += 1 + length
            else:
                number = struct.unpack_from(kind, data, pos)[0]
                pos += struct.calcsize(kind)
                value = repr(number)
        except (struct.error, ValueError, IndexError):
            raise refuse("it is truncated or damaged near byte %d" % pos) from None
        out.append("%d" % code)
        out.append(value)
    return "\n".join(out) + "\n"


def _decode(data):
    if data[:18] == b"AutoCAD Binary DXF":
        if data[:len(_BINARY_SENTINEL)] != _BINARY_SENTINEL:
            raise DxfError("This is a binary DXF with a damaged header. Re-save it from your CAD program as "
                           "ASCII DXF (any release from R12 to 2018), or convert with ODA File Converter.")
        return _binary_text(data)
    head = data[:6]
    if head[:2] == b"AC" and head[2:6].isdigit():
        raise DwgError(
            "This is a DWG file. FoamCAD reads DXF; DWG needs an external converter (ODA File Converter "
            "or LibreDWG dwg2dxf). Set the FOAMCAD_DWG_CONVERTER environment variable to the converter, "
            "or save the drawing as DXF from your CAD program.")
    if data[:3] == b"\xef\xbb\xbf":
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _tags(text):
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    tags = []
    for i in range(0, len(lines) - 1, 2):
        try:
            code = int(lines[i].strip())
        except ValueError:
            raise DxfError("Not a readable ASCII DXF: expected a group code number at line %d, found %r."
                           % (i + 1, lines[i][:30])) from None
        tags.append((code, lines[i + 1].strip()))
    return tags


def _sections(tags):
    sections = {}
    i = 0
    while i < len(tags):
        if tags[i] == (0, "SECTION") and i + 1 < len(tags) and tags[i + 1][0] == 2:
            name = tags[i + 1][1].upper()
            j = i + 2
            while j < len(tags) and tags[j] not in ((0, "ENDSEC"), (0, "EOF")):
                j += 1
            if j == len(tags) and "ENTITIES" not in sections:  # F-9-14: later sections are not read
                raise DxfError("This DXF is cut off: the end of the drawing is missing; save or copy the file again")
            sections[name] = tags[i + 2:j]
            i = j
        i += 1
    return sections


def _records(tags):
    """Split a flat tag list on group code 0 into _Entity records."""
    records = []
    current = None
    for code, value in tags:
        if code == 0:
            current = _Entity(value.upper(), [])
            records.append(current)
        elif current is not None:
            current.tags.append((code, value))
    return records


def _group(records):
    """Attach VERTEX/ATTRIB..SEQEND children to their POLYLINE / INSERT."""
    out = []
    owner = None
    for rec in records:
        if rec.type in ("VERTEX", "ATTRIB") and owner is not None:
            owner.children.append(rec)
        elif rec.type == "SEQEND":
            owner = None
        else:
            out.append(rec)
            owner = rec if (rec.type == "POLYLINE" or (rec.type == "INSERT" and rec.integer(66) == 1)) else None
    return out


# ------------------------------------------------------------------ entity level


#: F-9-14: the group codes an entity cannot be drawn without; a missing one would read as 0.
_NEEDED = {"LINE": (10, 20, 11, 21), "CIRCLE": (10, 20, 40), "ARC": (10, 20, 40, 50, 51), "ELLIPSE": (10, 20, 11, 21, 40)}


class _Builder:
    def __init__(self, drawing, blocks):
        self.damaged = {}        # entity type -> how many were left out for a missing value
        self.drawing = drawing
        self.blocks = blocks
        self.tag = None          # (sketch geometry index, arc written reversed) of the entity being read
        self.chunks = {}         # BUG-802: constraint record pieces by sequence number

    def unsupported(self, key):
        self.drawing.count_unsupported(key)

    def emit(self, prim):
        prim.tag = self.tag
        self.drawing.prims.append(prim)

    def not_planar(self, kind):
        self.unsupported("%s (not parallel to the XY plane)" % kind)

    # -- helpers -------------------------------------------------------

    def _ellipse(self, kind, layer, center, u, v, t0, t1, M):
        c = apply_point(M, center)
        uu, vv = apply_vector(M, u), apply_vector(M, v)
        size = max(math.hypot(*uu), math.hypot(*vv), 1e-300)
        if abs(uu[2]) > _PLANAR * size or abs(vv[2]) > _PLANAR * size:
            return self.not_planar(kind)
        if math.hypot(*uu) == 0 or math.hypot(*vv) == 0:
            return self.unsupported("%s (zero scale)" % kind)
        if t1 <= t0:
            t1 += TAU
        self.emit(Prim("E", layer, c=(c[0], c[1]), u=(uu[0], uu[1]), v=(vv[0], vv[1]), t0=t0, t1=t1))

    def _ocs_arc(self, kind, layer, A, M, cx, cy, z, r, a0, a1):
        """Arc/circle given in an OCS: centre (cx, cy), elevation z, radius r, angles in radians (CCW)."""
        self._ellipse(kind, layer, (cx, cy, z), (r, 0.0, 0.0), (0.0, r, 0.0), a0, a1, mat_mul(M, A))

    def _segment(self, kind, layer, A, M, p0, p1, bulge):
        """A polyline segment p0 -> p1 in the OCS (2D points), straight or with a bulge."""
        if abs(bulge) < 1e-12:
            a, b = apply_point(mat_mul(M, A), (p0[0], p0[1], p0[2])), apply_point(mat_mul(M, A), (p1[0], p1[1], p1[2]))
            if abs(a[2] - b[2]) > _PLANAR * (1.0 + abs(a[0] - b[0]) + abs(a[1] - b[1])):
                return self.not_planar(kind)
            self.emit(Prim("L", layer, a=(a[0], a[1]), b=(b[0], b[1])))
            return None
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        d = math.hypot(dx, dy)
        if d == 0:
            return None
        mx, my = (p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0
        h = d / 2.0 * (1.0 - bulge * bulge) / (2.0 * bulge)
        cx, cy = mx - dy / d * h, my + dx / d * h
        r = d / 2.0 * (1.0 + bulge * bulge) / (2.0 * abs(bulge))
        a0, a1 = math.atan2(p0[1] - cy, p0[0] - cx), math.atan2(p1[1] - cy, p1[0] - cx)
        if bulge < 0:
            a0, a1 = a1, a0
        self._ocs_arc(kind, layer, A, M, cx, cy, p0[2], r, a0, a1)
        return None

    # -- entities ------------------------------------------------------

    def entity(self, ent, M, layer_override, depth, stack):
        kind = ent.type
        layer = ent.get(8, "0")
        if layer_override is not None and layer == "0":
            layer = layer_override
        if ent.integer(67) == 1:
            return self.unsupported("%s (paper space, not imported)" % kind)
        handler = getattr(self, "_e_" + kind.lower(), None)
        if handler is None:
            return self.unsupported(kind)
        if any(ent.num(code, None) is None for code in _NEEDED.get(kind, ())):
            self.damaged[kind] = self.damaged.get(kind, 0) + 1
            return None
        self.tag = self._foamcad_tag(ent) if depth == 0 else None
        handler(ent, layer, M, depth, stack)
        self.tag = None
        return None

    def _foamcad_tag(self, ent):
        """BUG-802: XDATA written by FoamCAD's sketch export: ``FCG:<geometry>:<reversed>`` and ``FCC<n>:<piece>``."""
        mine = False
        tag = None
        for code, value in ent.tags:
            if code == 1001:
                mine = value == "FOAMCAD"
            elif code == 1000 and mine:
                if value.startswith("FCG:"):
                    try:
                        _, g, r = value.split(":")
                        tag = (int(g), r == "1")
                    except ValueError:
                        pass
                elif value.startswith("FCC") and ":" in value:
                    head, _, piece = value.partition(":")
                    if head[3:].isdigit():
                        self.chunks[int(head[3:])] = piece
        return tag

    def _normal(self, ent):
        n = (ent.num(210, 0.0), ent.num(220, 0.0), ent.num(230, 1.0))
        return ocs_matrix(n) if n != (0.0, 0.0, 1.0) else IDENTITY

    def _e_line(self, ent, layer, M, depth, stack):
        a = apply_point(M, ent.point(10))
        b = apply_point(M, ent.point(11))
        if abs(a[2] - b[2]) > _PLANAR * (1.0 + abs(a[0] - b[0]) + abs(a[1] - b[1])):
            return self.not_planar("LINE")
        self.emit(Prim("L", layer, a=(a[0], a[1]), b=(b[0], b[1])))
        return None

    def _e_circle(self, ent, layer, M, depth, stack):
        cx, cy, cz = ent.point(10)
        self._ocs_arc("CIRCLE", layer, self._normal(ent), M, cx, cy, cz, ent.num(40), 0.0, TAU)

    def _e_arc(self, ent, layer, M, depth, stack):
        cx, cy, cz = ent.point(10)
        self._ocs_arc("ARC", layer, self._normal(ent), M, cx, cy, cz, ent.num(40),
                      math.radians(ent.num(50)), math.radians(ent.num(51)))

    def _e_ellipse(self, ent, layer, M, depth, stack):
        center = ent.point(10)
        major = ent.point(11)
        n = (ent.num(210, 0.0), ent.num(220, 0.0), ent.num(230, 1.0))
        ratio = ent.num(40, 1.0)
        minor = (n[1] * major[2] - n[2] * major[1], n[2] * major[0] - n[0] * major[2],
                 n[0] * major[1] - n[1] * major[0])
        minor_len = math.sqrt(sum(x * x for x in minor)) or 1.0
        major_len = math.sqrt(sum(x * x for x in major)) or 1.0
        minor = tuple(x / minor_len * major_len * ratio for x in minor)
        t0, t1 = ent.num(41, 0.0), ent.num(42, TAU)
        self._ellipse("ELLIPSE", layer, center, major, minor, t0, t1, M)

    def _e_lwpolyline(self, ent, layer, M, depth, stack):
        elevation = ent.num(38, 0.0)
        verts = []
        for code, value in ent.tags:
            if code == 10:
                verts.append([float(value), 0.0, 0.0])
            elif code == 20 and verts:
                verts[-1][1] = float(value)
            elif code == 42 and verts:
                verts[-1][2] = float(value)
        points = [((x, y, elevation), bulge) for x, y, bulge in verts]
        self._polyline("LWPOLYLINE", layer, M, self._normal(ent), points, bool(ent.integer(70) & 1))

    def _polyline(self, kind, layer, M, A, points, closed):
        count = len(points) if closed else len(points) - 1
        for i in range(max(count, 0)):
            p0, bulge = points[i]
            p1 = points[(i + 1) % len(points)][0]
            self._segment(kind, layer, A, M, p0, p1, bulge)

    def _e_polyline(self, ent, layer, M, depth, stack):
        flags = ent.integer(70)
        if flags & (16 | 64):
            return self.unsupported("POLYLINE (mesh)")
        elevation = ent.point(10)[2]
        points = []
        for vertex in ent.children:
            if vertex.type != "VERTEX" or vertex.integer(70) & 16:
                continue   # spline frame control point
            x, y, z = vertex.point(10)
            points.append(((x, y, z if flags & 8 else elevation), vertex.num(42, 0.0)))
        A = IDENTITY if flags & 8 else self._normal(ent)
        self._polyline("POLYLINE", layer, M, A, points, bool(flags & 1))
        return None

    def _e_spline(self, ent, layer, M, depth, stack):
        flags = ent.integer(70)
        degree = ent.integer(71, 3)
        knots = ent.floats(40)
        weights = ent.floats(41) or None
        poles = self._points(ent, 10)
        fit = self._points(ent, 11)
        if poles and knots and len(knots) == len(poles) + degree + 1:
            if flags & 2 or not (knots[:degree + 1] == [knots[0]] * (degree + 1)
                                 and knots[-degree - 1:] == [knots[-1]] * (degree + 1)):
                return self.unsupported("SPLINE (periodic or unclamped knot vector)")
            if weights is not None and len(weights) != len(poles):
                return self.unsupported("SPLINE (malformed weights)")
            mapped = [apply_point(M, p) for p in poles]
            if max(p[2] for p in mapped) - min(p[2] for p in mapped) > _PLANAR * (1.0 + max(abs(p[0]) + abs(p[1]) for p in mapped)):
                return self.not_planar("SPLINE")
            self.emit(Prim("S", layer, degree=degree, knots=knots, poles=[(p[0], p[1]) for p in mapped],
                           weights=weights))
            return None
        if len(fit) >= 2:
            mapped = [apply_point(M, p) for p in fit]
            if max(p[2] for p in mapped) - min(p[2] for p in mapped) > _PLANAR * (1.0 + max(abs(p[0]) + abs(p[1]) for p in mapped)):
                return self.not_planar("SPLINE")
            self.emit(Prim("S", layer, degree=min(degree, 3), fit=[(p[0], p[1]) for p in mapped]))
            return None
        return self.unsupported("SPLINE (no usable control or fit points)")

    @staticmethod
    def _points(ent, x_code):
        points = []
        for code, value in ent.tags:
            if code == x_code:
                points.append([float(value), 0.0, 0.0])
            elif code == x_code + 10 and points:
                points[-1][1] = float(value)
            elif code == x_code + 20 and points:
                points[-1][2] = float(value)
        return [tuple(p) for p in points]

    def _e_insert(self, ent, layer, M, depth, stack):
        name = ent.get(2, "")
        for attribute in ent.children:
            self.unsupported("ATTRIB")
        block = self.blocks.get(name.upper())
        if block is None:
            return self.unsupported("INSERT of undefined block %r" % name)
        if depth >= _MAX_DEPTH or name.upper() in stack:
            return self.unsupported("INSERT of block %r (recursive or deeper than %d levels)" % (name, _MAX_DEPTH))
        base, records = block
        A = self._normal(ent)
        ix, iy, iz = ent.point(10)
        sx, sy, sz = ent.num(41, 1.0), ent.num(42, 1.0), ent.num(43, 1.0)
        rot = ent.num(50, 0.0)
        columns, rows = max(ent.integer(70, 1), 1), max(ent.integer(71, 1), 1)
        dx, dy = ent.num(44, 0.0), ent.num(45, 0.0)
        local = mat_mul(mat_mul(mat_mul(translation(0, 0, 0), rotation_z(rot)), scaling(sx, sy, sz)),
                        translation(-base[0], -base[1], -base[2]))
        for row in range(rows):
            for col in range(columns):
                # array spacing is applied in the rotated frame of the insert
                offset = apply_vector(rotation_z(rot), (col * dx, row * dy, 0.0))
                placed = mat_mul(translation(ix + offset[0], iy + offset[1], iz + offset[2]), local)
                total = mat_mul(mat_mul(M, A), placed)
                for child in records:
                    self.entity(child, total, layer, depth + 1, stack | {name.upper()})
        return None


def parse_dxf(source):
    """Read an ASCII or binary DXF (``str`` text or ``bytes``) into a :class:`Drawing`. Raises DxfRefusal."""
    text = source if isinstance(source, str) else _decode(source)
    if isinstance(source, str) and source[:6].startswith("AC10") and "\n" not in source[:20]:
        raise DwgError("This is a DWG file; see read_any for the converter route.")
    tags = _tags(text)
    sections = _sections(tags)
    if "ENTITIES" not in sections and "HEADER" not in sections:
        if isinstance(source, (bytes, bytearray)) and source[:18] == b"AutoCAD Binary DXF":
            raise DxfError("This binary DXF has no HEADER or ENTITIES section, so it is damaged or not a "
                           "drawing. Re-save it as ASCII DXF (any release from R12 to 2018) and import that.")
        raise DxfError("This does not look like a DXF file: no HEADER or ENTITIES section was found.")
    drawing = Drawing()
    if (0, "EOF") not in tags:
        drawing.notes.append("the end mark (EOF) of the file is missing; check that the drawing is complete")
    elif tags.count((0, "ENDSEC")) < tags.count((0, "SECTION")):
        drawing.notes.append("the end of a section (ENDSEC) is missing in the file; check that the drawing is complete")
    header = sections.get("HEADER", [])
    for i, (code, value) in enumerate(header):
        if code == 9 and value == "$ACADVER" and i + 1 < len(header):
            drawing.version = header[i + 1][1]
        elif code == 9 and value == "$INSUNITS" and i + 1 < len(header):
            try:
                drawing.insunits = int(float(header[i + 1][1]))
            except ValueError:
                pass
    for record in _records(sections.get("TABLES", [])):
        if record.type == "LAYER":
            name = record.get(2)
            if name is not None:
                drawing.layer_state[name] = {"frozen": bool(record.integer(70) & 1), "off": record.integer(62) < 0}
    blocks = {}
    block_records = _group(_records(sections.get("BLOCKS", [])))
    current = None
    for record in block_records:
        if record.type == "BLOCK":
            current = (record.get(2, "").upper(), record.point(10), [])
        elif record.type == "ENDBLK":
            if current is not None:
                blocks[current[0]] = (current[1], current[2])
            current = None
        elif current is not None:
            current[2].append(record)
    builder = _Builder(drawing, blocks)
    for record in _group(_records(sections.get("ENTITIES", []))):
        builder.entity(record, IDENTITY, None, 0, frozenset())
    for kind, number in builder.damaged.items():
        drawing.notes.append(f"{number} damaged {kind} left out (values missing)")
    for prim in drawing.prims:
        drawing.layers[prim.layer] = drawing.layers.get(prim.layer, 0) + 1
    if builder.chunks:
        import json  # noqa: PLC0415

        try:
            drawing.sketch_constraints = json.loads("".join(builder.chunks[k] for k in sorted(builder.chunks)))
        except ValueError:
            drawing.notes.append("the file's FoamCAD constraint record is damaged; geometry only")
    return drawing
