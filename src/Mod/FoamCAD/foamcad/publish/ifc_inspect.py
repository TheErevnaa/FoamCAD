# SPDX-License-Identifier: LGPL-2.1-or-later
"""An independent reader for the IFC subset that ``ifc_writer`` produces.

It shares no code with the writer: its own STEP tokenizer, its own placement and
unit arithmetic. ``inspect_ifc(text)`` returns a plain dict describing what the
*file* says -- hierarchy, units, global placements in millimetres, GlobalIds,
property sets, classifications, triangle counts, volumes and bounding boxes -- so
a caller can compare it with the model it meant to write.

Anything it cannot read (an unknown unit, a dangling reference, an entity it does
not understand inside the subset) is listed in ``problems``, never skipped.
"""

from __future__ import annotations

import math
import re
from typing import Any

# --------------------------------------------------------------------- tokenizer


class IfcParseError(ValueError):
    """The text is not a STEP physical file this reader understands."""


class _Ref:
    __slots__ = ("n",)

    def __init__(self, n: int):
        self.n = n

    def __repr__(self) -> str:
        return f"#{self.n}"


class _Enum(str):
    pass


class _Typed:
    __slots__ = ("kind", "args")

    def __init__(self, kind: str, args: list):
        self.kind = kind
        self.args = args


_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _decode_string(raw: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(raw):
        if raw.startswith("\\X2\\", i):
            end = raw.index("\\X0\\", i)
            hexes = raw[i + 4:end]
            data = bytes.fromhex(hexes)
            out.append(data.decode("utf-16-be"))
            i = end + 4
        elif raw.startswith("\\\\", i):
            out.append("\\")
            i += 2
        else:
            out.append(raw[i])
            i += 1
    return "".join(out)


class _Parser:
    def __init__(self, text: str):
        self.t = text
        self.i = 0

    def ws(self) -> None:
        t, n = self.t, len(self.t)
        while self.i < n and t[self.i] in " \t\r\n":
            self.i += 1

    def value(self) -> Any:
        self.ws()
        t = self.t
        c = t[self.i]
        if c == "$":
            self.i += 1
            return None
        if c == "*":
            self.i += 1
            return "*"
        if c == "#":
            m = re.compile(r"#(\d+)").match(t, self.i)
            self.i = m.end()
            return _Ref(int(m.group(1)))
        if c == "'":
            j = self.i + 1
            buf = []
            while True:
                k = t.index("'", j)
                buf.append(t[j:k])
                if t.startswith("''", k):
                    buf.append("'")
                    j = k + 2
                else:
                    self.i = k + 1
                    break
            return _decode_string("".join(buf))
        if c == ".":
            m = re.compile(r"\.([A-Za-z0-9_]+)\.").match(t, self.i)
            if m:
                self.i = m.end()
                return _Enum(m.group(1))
        if c == "(":
            self.i += 1
            items = []
            self.ws()
            if t[self.i] == ")":
                self.i += 1
                return items
            while True:
                items.append(self.value())
                self.ws()
                if t[self.i] == ",":
                    self.i += 1
                    continue
                if t[self.i] == ")":
                    self.i += 1
                    return items
                raise IfcParseError(f"expected , or ) at offset {self.i}")
        m = _NUMBER.match(t, self.i)
        if m and (c.isdigit() or c in "+-."):
            self.i = m.end()
            text = m.group(0)
            return float(text) if any(ch in text for ch in ".eE") else int(text)
        m = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(").match(t, self.i)
        if m:
            self.i = m.end() - 1
            args = self.value()
            return _Typed(m.group(1).upper(), args)
        raise IfcParseError(f"unexpected character {c!r} at offset {self.i}")


def parse_step(text: str) -> tuple[dict[str, str], dict[int, tuple[str, list]]]:
    """Return (header statements by name, {instance number: (ENTITY, attribute list)})."""
    if not text.lstrip().startswith("ISO-10303-21;"):
        raise IfcParseError("not an ISO-10303-21 file")
    upper = text.upper()
    d0 = upper.index("DATA;")
    d1 = upper.rindex("ENDSEC;")
    header = {}
    for m in re.finditer(r"(FILE_[A-Z]+)\s*\((.*?)\)\s*;", text[:d0], re.S):
        header[m.group(1)] = m.group(2)
    body = text[d0 + 5:d1]
    entities: dict[int, tuple[str, list]] = {}
    p = _Parser(body)
    n = len(body)
    while True:
        p.ws()
        if p.i >= n:
            break
        m = re.compile(r"#(\d+)\s*=\s*([A-Za-z0-9_]+)\s*\(").match(body, p.i)
        if not m:
            raise IfcParseError(f"cannot read an instance at offset {p.i}: {body[p.i:p.i + 40]!r}")
        p.i = m.end() - 1
        args = p.value()
        p.ws()
        if body[p.i] != ";":
            raise IfcParseError(f"instance #{m.group(1)} is not closed by ';'")
        p.i += 1
        entities[int(m.group(1))] = (m.group(2).upper(), args)
    return header, entities


# --------------------------------------------------------------------- linear algebra

_I = ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0))


def _mul(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)) for i in range(4))


def _apply(m, p):
    return tuple(m[i][0] * p[0] + m[i][1] * p[1] + m[i][2] * p[2] + m[i][3] for i in range(3))


def _invert_rigid(m):
    """Inverse of a rotation (columns orthonormal, uniform scale s) plus translation."""
    s2 = sum(m[i][0] ** 2 for i in range(3))
    r = [[m[j][i] / s2 for j in range(3)] for i in range(3)]
    t = [-(r[i][0] * m[0][3] + r[i][1] * m[1][3] + r[i][2] * m[2][3]) for i in range(3)]
    return ((r[0][0], r[0][1], r[0][2], t[0]), (r[1][0], r[1][1], r[1][2], t[1]),
            (r[2][0], r[2][1], r[2][2], t[2]), (0.0, 0.0, 0.0, 1.0))


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    if n == 0.0:
        raise IfcParseError("zero-length direction")
    return tuple(c / n for c in v)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


_PREFIX = {None: 1.0, "MILLI": 1e-3, "CENTI": 1e-2, "DECI": 1e-1, "KILO": 1e3}
_NAMES = {1.0: "m", 1e-3: "mm", 1e-2: "cm", 1e-1: "dm", 1e3: "km"}

# --------------------------------------------------------------------- inspection


class _Model:
    def __init__(self, entities):
        self.e = entities
        self.problems: list[str] = []

    def get(self, ref, *classes):
        if not isinstance(ref, _Ref):
            return None
        item = self.e.get(ref.n)
        if item is None:
            self.problems.append(f"dangling reference {ref!r}")
            return None
        if classes and item[0] not in classes:
            self.problems.append(f"{ref!r} is {item[0]}, expected {'/'.join(classes)}")
            return None
        return item

    def point(self, ref, k):
        item = self.get(ref, "IFCCARTESIANPOINT")
        if item is None:
            return (0.0, 0.0, 0.0)
        c = [float(x) * k for x in item[1][0]]
        return tuple(c + [0.0] * (3 - len(c)))

    def direction(self, ref):
        item = self.get(ref, "IFCDIRECTION")
        if item is None:
            return None
        c = [float(x) for x in item[1][0]]
        return tuple(c + [0.0] * (3 - len(c)))

    def axis_matrix(self, ref, k):
        item = self.get(ref, "IFCAXIS2PLACEMENT3D")
        if item is None:
            return _I
        origin = self.point(item[1][0], k)
        z = self.direction(item[1][1]) if item[1][1] is not None else (0.0, 0.0, 1.0)
        x = self.direction(item[1][2]) if item[1][2] is not None else (1.0, 0.0, 0.0)
        z = _unit(z)
        x = _unit(tuple(x[i] - _dot(x, z) * z[i] for i in range(3)))
        y = _cross(z, x)
        return ((x[0], y[0], z[0], origin[0]), (x[1], y[1], z[1], origin[1]),
                (x[2], y[2], z[2], origin[2]), (0.0, 0.0, 0.0, 1.0))

    def placement_matrix(self, ref, k, _depth=0):
        if ref is None:
            return _I
        if _depth > 64:
            self.problems.append("placement chain is too deep (cycle?)")
            return _I
        item = self.get(ref, "IFCLOCALPLACEMENT")
        if item is None:
            return _I
        parent = self.placement_matrix(item[1][0], k, _depth + 1)
        return _mul(parent, self.axis_matrix(item[1][1], k))

    def operator_matrix(self, ref, k):
        item = self.get(ref, "IFCCARTESIANTRANSFORMATIONOPERATOR3D")
        if item is None:
            return _I
        a = item[1]
        origin = self.point(a[2], k)
        scale = float(a[3]) if a[3] is not None else 1.0
        x = _unit(self.direction(a[0])) if a[0] is not None else (1.0, 0.0, 0.0)
        y0 = self.direction(a[1]) if a[1] is not None else None
        z = _unit(self.direction(a[4])) if len(a) > 4 and a[4] is not None else None
        if z is None:
            y = _unit(y0) if y0 is not None else (0.0, 1.0, 0.0)
            z = _cross(x, y)
        y = _cross(z, x)
        return ((x[0] * scale, y[0] * scale, z[0] * scale, origin[0]),
                (x[1] * scale, y[1] * scale, z[1] * scale, origin[1]),
                (x[2] * scale, y[2] * scale, z[2] * scale, origin[2]), (0.0, 0.0, 0.0, 1.0))


def _units(model: _Model) -> dict[str, Any]:
    out: dict[str, Any] = {"length": None, "mm_per_unit": None, "angle": None}
    for number, (name, a) in model.e.items():
        if name == "IFCUNITASSIGNMENT":
            for u in a[0]:
                item = model.get(u)
                if item is None:
                    continue
                if item[0] == "IFCSIUNIT" and str(item[1][1]) == "LENGTHUNIT":
                    factor = _PREFIX.get(str(item[1][2]) if item[1][2] is not None else None)
                    if factor is None:
                        model.problems.append(f"unknown SI prefix {item[1][2]!r}")
                        continue
                    out["length"] = _NAMES.get(factor, f"{factor} m")
                    out["mm_per_unit"] = factor * 1000.0
                elif item[0] == "IFCSIUNIT" and str(item[1][1]) == "PLANEANGLEUNIT":
                    out["angle"] = str(item[1][3]).lower()
                elif item[0] == "IFCCONVERSIONBASEDUNIT" and str(item[1][1]) == "LENGTHUNIT":
                    model.problems.append("length unit is conversion based; not in the declared subset")
    return out


def _nominal(value) -> Any:
    if isinstance(value, _Typed):
        return value.args[0] if value.args else None
    return value


def inspect_ifc(text: str) -> dict[str, Any]:
    """Read *text* and describe it. Raises IfcParseError on text that is not STEP at all."""
    header, entities = parse_step(text)
    model = _Model(entities)
    schema_m = re.search(r"'([A-Za-z0-9_]+)'", header.get("FILE_SCHEMA", ""))
    out: dict[str, Any] = {
        "schema": schema_m.group(1) if schema_m else None,
        "entity_count": len(entities),
        "class_counts": {},
        "problems": model.problems,
    }
    for name, _a in entities.values():
        out["class_counts"][name] = out["class_counts"].get(name, 0) + 1
    units = _units(model)
    out["units"] = units
    if not units["mm_per_unit"]:
        model.problems.append("no length unit found")
        return out
    k = units["mm_per_unit"]

    def only(*names):
        return [(n, e[1]) for n, e in entities.items() if e[0] in names]

    # --- spatial structure
    projects = only("IFCPROJECT")
    sites, buildings, storeys = only("IFCSITE"), only("IFCBUILDING"), only("IFCBUILDINGSTOREY")
    if len(projects) != 1:
        model.problems.append(f"expected one IfcProject, found {len(projects)}")
    out["project"] = {"guid": projects[0][1][0], "name": projects[0][1][2]} if projects else None
    guid_of = {n: a[0] for n, a in only("IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY")}
    out["site"] = {"guid": sites[0][1][0], "name": sites[0][1][2]} if sites else None
    out["building"] = {"guid": buildings[0][1][0], "name": buildings[0][1][2]} if buildings else None
    placement_of: dict[int, tuple] = {}

    def matrix_of(number, attrs, slot=5):
        if number not in placement_of:
            placement_of[number] = model.placement_matrix(attrs[slot], k)
        return placement_of[number]

    for n, a in sites + buildings + storeys:
        matrix_of(n, a)
    out["site_origin_mm"] = tuple(matrix_of(*sites[0])[i][3] for i in range(3)) if sites else None
    out["storeys"] = {}
    for n, a in storeys:
        m = matrix_of(n, a)
        out["storeys"][a[0]] = {"name": a[2], "origin_mm": tuple(m[i][3] for i in range(3)), "number": n}

    aggregates: dict[str, list[str]] = {}
    for _n, a in only("IFCRELAGGREGATES"):
        parent = model.get(a[4])
        if parent is None:
            continue
        children = [model.get(c) for c in a[5]]
        aggregates.setdefault(parent[1][0], []).extend(c[1][0] for c in children if c)
    out["aggregates"] = aggregates

    container_of: dict[int, str] = {}
    for _n, a in only("IFCRELCONTAINEDINSPATIALSTRUCTURE"):
        owner = model.get(a[5])
        for r in a[4]:
            if isinstance(r, _Ref):
                if r.n in container_of:
                    model.problems.append(f"{r!r} is contained in two spatial structures")
                container_of[r.n] = owner[1][0] if owner else None

    for _n, a in only("IFCRELAGGREGATES"):  # BUG-743: an IfcSpace sits in its storey by aggregation
        parent = model.get(a[4], "IFCBUILDINGSTOREY") if isinstance(a[4], _Ref) and             entities.get(a[4].n, ("",))[0] == "IFCBUILDINGSTOREY" else None
        for r in (a[5] if parent else []):
            if isinstance(r, _Ref) and entities.get(r.n, ("",))[0] == "IFCSPACE":
                container_of.setdefault(r.n, parent[1][0])

    # --- types, representation maps
    type_names = {n for n, e in entities.items() if e[0].endswith("TYPE") and e[0].startswith("IFC")
                  and e[0] not in ("IFCRELDEFINESBYTYPE",)}
    type_of: dict[int, int] = {}
    for _n, a in only("IFCRELDEFINESBYTYPE"):
        if isinstance(a[5], _Ref):
            for r in a[4]:
                type_of[r.n] = a[5].n
    out["types"] = {entities[n][1][0]: {"class": entities[n][0], "name": entities[n][1][2],
                                       "members": []} for n in type_names}
    mesh_cache: dict[int, tuple] = {}
    touched: list[int] = []   # the face sets the element being read uses (for its colour)

    def face_set(ref):
        touched.append(ref.n)
        if ref.n in mesh_cache:
            return mesh_cache[ref.n]
        item = model.get(ref, "IFCTRIANGULATEDFACESET")
        if item is None:
            return ([], [], False)
        pts = model.get(item[1][0], "IFCCARTESIANPOINTLIST3D")
        verts = [tuple(float(c) * k for c in v) for v in pts[1][0]] if pts else []
        tris = []
        for tri in item[1][3]:
            idx = [int(i) - 1 for i in tri]
            if any(i < 0 or i >= len(verts) for i in idx):
                model.problems.append(f"{ref!r}: triangle index out of range")
                continue
            tris.append(tuple(idx))
        mesh_cache[ref.n] = (verts, tris, str(item[1][2]) == "T")
        return mesh_cache[ref.n]

    def shape_geometry(product_ref, base):
        """[(vertices in mm global, triangles, via_map)] for a product's Body representation."""
        pds = model.get(product_ref, "IFCPRODUCTDEFINITIONSHAPE")
        found = []
        if pds is None:
            return found
        for rep_ref in pds[1][2]:
            rep = model.get(rep_ref, "IFCSHAPEREPRESENTATION")
            if rep is None:
                continue
            for item_ref in rep[1][3]:
                item = model.get(item_ref)
                if item is None:
                    continue
                if item[0] == "IFCTRIANGULATEDFACESET":
                    verts, tris, closed = face_set(item_ref)
                    found.append(([_apply(base, v) for v in verts], tris, False, closed))
                elif item[0] == "IFCMAPPEDITEM":
                    rmap = model.get(item[1][0], "IFCREPRESENTATIONMAP")
                    if rmap is None:
                        continue
                    origin = model.axis_matrix(rmap[1][0], k)
                    full = _mul(_mul(base, model.operator_matrix(item[1][1], k)), _invert_rigid(origin))
                    inner = model.get(rmap[1][1], "IFCSHAPEREPRESENTATION")
                    for sub_ref in (inner[1][3] if inner else []):
                        sub = model.get(sub_ref, "IFCTRIANGULATEDFACESET")
                        if sub is not None:
                            verts, tris, closed = face_set(sub_ref)
                            found.append(([_apply(full, v) for v in verts], tris, True, closed))
                else:
                    model.problems.append(f"representation item {item[0]} is outside the declared subset")
        return found

    # --- property sets and classifications
    psets_of: dict[int, dict[str, dict[str, Any]]] = {}
    quantities_of: dict[int, dict[str, float]] = {}
    to_mm = {"IFCQUANTITYVOLUME": 1e9, "IFCQUANTITYAREA": 1e6, "IFCQUANTITYLENGTH": k}
    for _n, a in only("IFCRELDEFINESBYPROPERTIES"):
        if isinstance(a[5], _Ref) and entities.get(a[5].n, ("",))[0] == "IFCELEMENTQUANTITY":
            qto = model.get(a[5])
            values = {}
            for q_ref in qto[1][5]:
                q = model.get(q_ref, *to_mm)
                if q is not None:
                    values[q[1][0]] = float(q[1][3]) * to_mm[q[0]]
            for r in a[4]:
                quantities_of.setdefault(r.n, {}).update(values)
            continue
        definition = model.get(a[5], "IFCPROPERTYSET")
        if definition is None:
            continue
        props = {}
        for p_ref in definition[1][4]:
            p = model.get(p_ref, "IFCPROPERTYSINGLEVALUE")
            if p is None:
                continue
            nominal = p[1][2]
            unit = nominal.kind if isinstance(nominal, _Typed) else None
            props[p[1][0]] = {"value": _nominal(nominal), "type": unit}
        for r in a[4]:
            psets_of.setdefault(r.n, {})[definition[1][2]] = props
    classes_of: dict[int, list[tuple[str, str]]] = {}
    for _n, a in only("IFCRELASSOCIATESCLASSIFICATION"):
        ref = model.get(a[5], "IFCCLASSIFICATIONREFERENCE")
        if ref is None:
            continue
        source = model.get(ref[1][3], "IFCCLASSIFICATION")
        label = (source[1][3] if source else None, ref[1][1])
        for r in a[4]:
            classes_of.setdefault(r.n, []).append(label)

    # --- BUG-743: surface colours (styled face sets) and materials
    colour_of: dict[int, tuple] = {}
    texture_of: dict[int, str] = {}
    for _n, a in only("IFCSTYLEDITEM"):
        for style_ref in (a[1] if isinstance(a[0], _Ref) else []):
            style = model.get(style_ref, "IFCSURFACESTYLE")
            for sub_ref in (style[1][2] if style else []):
                sub = model.e.get(sub_ref.n) if isinstance(sub_ref, _Ref) else None
                if sub is not None and sub[0] == "IFCSURFACESTYLEWITHTEXTURES":
                    for tex_ref in sub[1][0]:
                        tex = model.get(tex_ref, "IFCIMAGETEXTURE")
                        if tex is not None:
                            texture_of[a[0].n] = tex[1][5]
                    continue
                shading = model.get(sub_ref, "IFCSURFACESTYLESHADING", "IFCSURFACESTYLERENDERING")
                rgb = model.get(shading[1][0], "IFCCOLOURRGB") if shading else None
                if rgb is not None:
                    colour_of[a[0].n] = tuple(float(v) for v in rgb[1][1:4])
    material_of: dict[int, str] = {}
    layers_of: dict[int, list] = {}
    profile_of: dict[int, tuple] = {}
    for _n, a in only("IFCRELASSOCIATESMATERIAL"):
        found = model.e.get(a[5].n) if isinstance(a[5], _Ref) else None
        if found is None:
            continue
        if found[0] == "IFCMATERIAL":
            for r in a[4]:
                material_of[r.n] = found[1][0]
        elif found[0] == "IFCMATERIALLAYERSETUSAGE":
            layer_set = model.get(found[1][0], "IFCMATERIALLAYERSET")
            layers = []
            for layer_ref in (layer_set[1][0] if layer_set else []):
                layer = model.get(layer_ref, "IFCMATERIALLAYER")
                material = model.get(layer[1][0], "IFCMATERIAL") if layer else None
                if material:
                    layers.append((material[1][0], float(layer[1][1]) * k))
            for r in a[4]:
                layers_of[r.n] = layers
        elif found[0] == "IFCMATERIALPROFILESET":
            for mp_ref in found[1][2]:
                mp = model.get(mp_ref, "IFCMATERIALPROFILE")
                material = model.get(mp[1][2], "IFCMATERIAL") if mp else None
                rect = model.get(mp[1][3], "IFCRECTANGLEPROFILEDEF") if mp else None
                if material and rect:
                    for r in a[4]:
                        profile_of[r.n] = (material[1][0], float(rect[1][3]) * k, float(rect[1][4]) * k)
        else:
            model.problems.append(f"{a[5]!r} is {found[0]}, an unsupported material association")

    # --- elements: everything contained in a storey, plus anything with a Representation
    elements: dict[str, dict[str, Any]] = {}
    skip = {"IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY", "IFCOPENINGELEMENT"}
    for number, (name, a) in sorted(entities.items()):
        if name in skip or not name.startswith("IFC") or len(a) < 9 or not isinstance(a[0], str):
            continue
        if not (isinstance(a[5], _Ref) and (isinstance(a[6], _Ref) or a[6] is None)):
            continue
        if entities.get(a[5].n, ("",))[0] != "IFCLOCALPLACEMENT":
            continue
        base = model.placement_matrix(a[5], k)
        touched.clear()
        geometry = shape_geometry(a[6], base)
        colours = sorted({colour_of[n] for n in touched if n in colour_of})
        triangles = sum(len(g[1]) for g in geometry)
        volume = 0.0
        xs, ys, zs = [], [], []
        for verts, tris, _mapped, _closed in geometry:
            # Triple products about the mesh's own centre: about the global origin, a body 500 km
            # away loses every digit of its volume to cancellation.
            if verts:
                c = tuple(sum(v[a] for v in verts) / len(verts) for a in range(3))
            for i, j, l in tris:
                v0, v1, v2 = (tuple(verts[n][a] - c[a] for a in range(3)) for n in (i, j, l))
                volume += _dot(v0, _cross(v1, v2)) / 6.0
            for v in verts:
                xs.append(v[0])
                ys.append(v[1])
                zs.append(v[2])
        type_number = type_of.get(number)
        storey_guid = container_of.get(number)
        elements[a[0]] = {
            "class": name,
            "name": a[2],
            "number": number,
            "storey": storey_guid,
            "storey_name": out["storeys"].get(storey_guid, {}).get("name"),
            "origin_mm": tuple(base[i][3] for i in range(3)),
            "x_axis": tuple(base[i][0] for i in range(3)),
            "z_axis": tuple(base[i][2] for i in range(3)),
            "triangles": triangles,
            "shared_geometry": any(g[2] for g in geometry),
            "closed": all(g[3] for g in geometry) if geometry else False,
            "volume_mm3": abs(volume),
            "bbox_min_mm": (min(xs), min(ys), min(zs)) if xs else None,
            "bbox_max_mm": (max(xs), max(ys), max(zs)) if xs else None,
            "type": entities[type_of[number]][1][0] if type_number in entities else None,
            "psets": psets_of.get(number, {}),
            "classifications": classes_of.get(number, []),
            "colour": colours[0] if len(colours) == 1 else (colours or None),
            "material": material_of.get(number),
            "layers": layers_of.get(number, []),
            "profile": profile_of.get(number),
            "texture": next((texture_of[n] for n in touched if n in texture_of), None),
            "quantities": quantities_of.get(number, {}),
        }
        if type_number in entities:
            out["types"][entities[type_number][1][0]]["members"].append(a[0])
    out["elements"] = elements
    # BUG-743: voids, as (host element guid, opening guid, opening name)
    out["voids"] = []
    for _n, a in only("IFCRELVOIDSELEMENT"):
        host = entities.get(a[4].n) if isinstance(a[4], _Ref) else None
        opening = model.get(a[5], "IFCOPENINGELEMENT") if isinstance(a[5], _Ref) else None
        if host is not None and opening is not None:
            out["voids"].append((host[1][0], opening[1][0], opening[1][2]))

    # --- coordinate operation (large coordinates carried by the CRS)
    conversions = only("IFCMAPCONVERSION")
    out["map_conversion"] = None
    if conversions:
        _n, a = conversions[0]
        crs = model.get(a[1], "IFCPROJECTEDCRS")
        out["map_conversion"] = {
            "eastings_m": a[2], "northings_m": a[3], "height_m": a[4], "scale": a[7],
            "x_axis": (a[5], a[6]), "crs": crs[1][0] if crs else None,
        }

    # global position: a map conversion carries the shift the local coordinates left out
    shift = (0.0, 0.0, 0.0)
    if out["map_conversion"]:
        mc = out["map_conversion"]
        if (mc["scale"] or 1.0) != 1.0 or tuple(mc["x_axis"]) != (1.0, 0.0):
            model.problems.append("map conversion with scale or rotation is outside the declared subset")
        shift = tuple(float(v) * 1000.0 for v in (mc["eastings_m"], mc["northings_m"], mc["height_m"]))
    out["shift_mm"] = shift
    for info in elements.values():
        info["origin_global_mm"] = tuple(info["origin_mm"][i] + shift[i] for i in range(3))
        if info["bbox_min_mm"] is not None:
            info["bbox_min_global_mm"] = tuple(info["bbox_min_mm"][i] + shift[i] for i in range(3))
            info["bbox_max_global_mm"] = tuple(info["bbox_max_mm"][i] + shift[i] for i in range(3))
    for info in out["storeys"].values():
        info["origin_global_mm"] = tuple(info["origin_mm"][i] + shift[i] for i in range(3))

    # --- structural findings
    seen: dict[str, str] = {}
    for n, e in entities.items():
        if e[0].startswith("IFC") and e[1] and isinstance(e[1][0], str) and len(e[1][0]) == 22 \
                and e[0] not in ("IFCCLASSIFICATION",):
            guid = e[1][0]
            if guid in seen:
                model.problems.append(f"GlobalId {guid} is used twice ({seen[guid]} and {e[0]})")
            seen[guid] = e[0]
    for guid, info in elements.items():
        if info["storey"] is None:
            model.problems.append(f"element {info['name']!r} ({guid}) is in no storey")
    out["guids"] = sorted(seen)
    return out


__all__ = ["IfcParseError", "inspect_ifc", "parse_step"]
