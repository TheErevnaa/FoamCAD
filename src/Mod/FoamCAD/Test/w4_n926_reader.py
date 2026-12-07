# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 N9-26: independent STEP and DXF readers, standard library only.

Written for the exchange journey. It shares no code with FoamCAD or OCCT, so a file the product wrote is judged
by something that did not write it. Run it as a separate process:

    python -I Test/w4_n926_reader.py step <file>     -> JSON on stdout
    python -I Test/w4_n926_reader.py dxf  <file>     -> JSON on stdout

STEP (ISO 10303-21): file schema, length unit (millimetres per unit), PRODUCT names, assembly usage count,
MANIFOLD_SOLID_BREP count, COLOUR_RGB triples, every entity name string, and per-solid LOCAL vertex extents
(in mm; a solid's own frame, not placed). DXF: $ACADVER, $INSUNITS, entity counts by type (ENTITIES section only),
layers and the extents of LINE / CIRCLE / ARC / LWPOLYLINE / POLYLINE vertices.
"""

from __future__ import annotations

import json
import math
import re
import sys

_MM_PER = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inch": 25.4, "foot": 304.8}


# ------------------------------------------------------------------------------------------------ STEP
def _split_args(text):
    """Top-level arguments of an entity's parameter list (parentheses and quotes respected)."""
    args, depth, cur, quote = [], 0, [], False
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            cur.append(ch)
            if ch == "'":
                if i + 1 < len(text) and text[i + 1] == "'":
                    cur.append("'")
                    i += 1
                else:
                    quote = False
        elif ch == "'":
            quote = True
            cur.append(ch)
        elif ch == "(":
            depth += 1
            cur.append(ch)
        elif ch == ")":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        i += 1
    if cur:
        args.append("".join(cur).strip())
    return args


def _entities(text):
    data = text.split("DATA;", 1)[-1]
    out = {}
    for stmt in re.split(r";\s*\n", data):
        m = re.match(r"\s*#(\d+)\s*=\s*(.*)$", stmt, re.S)
        if not m:
            continue
        body = m.group(2).strip()
        if body.startswith("("):  # complex entity, keep the raw text under a synthetic type
            out[int(m.group(1))] = ("COMPLEX", body)
            continue
        mm = re.match(r"([A-Z0-9_]+)\s*\((.*)\)\s*$", body, re.S)
        if mm:
            out[int(m.group(1))] = (mm.group(1), mm.group(2))
    return out


def _unq(s):
    s = s.strip()
    if s.startswith("'") and s.endswith("'"):
        return s[1:-1].replace("''", "'")
    return s


def _refs(raw):
    return [int(x) for x in re.findall(r"#(\d+)", raw)]


def _length_unit_mm(ents, text):
    """Millimetres per file length unit from the first LENGTH_UNIT context, read from the Part 21 text."""
    for _id, (kind, raw) in ents.items():
        if kind == "COMPLEX" and "LENGTH_UNIT" in raw:
            if "CONVERSION_BASED_UNIT" in raw:
                m = re.search(r"CONVERSION_BASED_UNIT\s*\(\s*'([^']*)'", raw)
                return _MM_PER.get((m.group(1) if m else "").lower(), None), (m.group(1) if m else "?")
            m = re.search(r"SI_UNIT\s*\(\s*(\.\w+\.|\$)\s*,\s*\.METRE\.", raw)
            if m:
                prefix = {".MILLI.": 1.0, ".CENTI.": 10.0, "$": 1000.0, ".KILO.": 1e6, ".MICRO.": 1e-3}.get(m.group(1))
                return prefix, {".MILLI.": "mm", ".CENTI.": "cm", "$": "m"}.get(m.group(1), m.group(1))
    return None, "?"


def _raw(a):
    """An argument's quoted string without its quotes, escapes untouched."""
    a = a.strip()
    return a[1:-1] if a.startswith("'") and a.endswith("'") else a


def _p21_decode(s):
    """Part 21 string body -> text: doubled apostrophes and backslashes, \\X2\\ and \\X4\\ extended characters."""
    s = re.sub(r"\\X2\\((?:[0-9A-Fa-f]{4})+)\\X0\\",
               lambda m: "".join(chr(int(m.group(1)[k:k + 4], 16)) for k in range(0, len(m.group(1)), 4)), s)
    s = re.sub(r"\\X4\\((?:[0-9A-Fa-f]{8})+)\\X0\\",
               lambda m: "".join(chr(int(m.group(1)[k:k + 8], 16)) for k in range(0, len(m.group(1)), 8)), s)
    return s.replace("\\\\", "\x00").replace("''", "'").replace("\x00", "\\")


def user_properties(ents):
    """BUG-1881: {product name: {property: value}} from the file's PROPERTY_DEFINITION sets whose description is
    'FoamCAD user property', followed through PROPERTY_DEFINITION_REPRESENTATION -> REPRESENTATION ->
    DESCRIPTIVE_REPRESENTATION_ITEM and PRODUCT_DEFINITION -> FORMATION -> PRODUCT. Own code, not the product's."""
    product = {i: _p21_decode(_raw(_split_args(raw)[0])) for i, (k, raw) in ents.items() if k == "PRODUCT"}
    formation = {i: _refs(_split_args(raw)[2])[0] for i, (k, raw) in ents.items()
                 if k.startswith("PRODUCT_DEFINITION_FORMATION") and len(_split_args(raw)) > 2}
    definition = {i: _refs(_split_args(raw)[2])[0] for i, (k, raw) in ents.items()
                  if k == "PRODUCT_DEFINITION" and len(_split_args(raw)) > 2}
    item = {i: tuple(_p21_decode(_raw(a)) for a in _split_args(raw)[:2])
            for i, (k, raw) in ents.items() if k == "DESCRIPTIVE_REPRESENTATION_ITEM"}
    rep = {i: _refs(_split_args(raw)[1]) for i, (k, raw) in ents.items() if k == "REPRESENTATION"}
    prop_rep = {}
    for k, raw in ents.values():
        if k == "PROPERTY_DEFINITION_REPRESENTATION":
            a, b = _refs(raw)[:2]
            prop_rep.setdefault(a, []).append(b)
    out = {}
    for i, (k, raw) in ents.items():
        if k != "PROPERTY_DEFINITION":
            continue
        args = _split_args(raw)
        if len(args) < 3 or _unq(args[1]) != "FoamCAD user property":
            continue
        name = product.get(formation.get(definition.get(_refs(args[2])[0], -1), -1))
        if name is None:
            continue
        for r in prop_rep.get(i, ()):
            for it in rep.get(r, ()):
                if it in item:
                    out.setdefault(name, {})[item[it][0]] = item[it][1]
    return out


def read_step(path):
    text = open(path, "rb").read().decode("latin-1")
    ok_header = text.lstrip().startswith("ISO-10303-21") and "END-ISO-10303-21" in text
    ents = _entities(text)
    schema = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']*)'", text)
    unit_mm, unit_name = _length_unit_mm(ents, text)
    kinds = {}
    for _id, (kind, _raw) in ents.items():
        kinds[kind] = kinds.get(kind, 0) + 1
    products = sorted(_unq(_split_args(raw)[0]) for k, raw in ents.values() if k == "PRODUCT")
    nauo = sum(1 for k, _ in ents.values() if k == "NEXT_ASSEMBLY_USAGE_OCCURRENCE")
    colours = {tuple(round(float(x), 4) for x in _split_args(raw)[1:4])
               for k, raw in ents.values() if k == "COLOUR_RGB"}
    # OCCT writes a named colour for the pure primaries instead of a COLOUR_RGB
    named = {"red": (1.0, 0.0, 0.0), "green": (0.0, 1.0, 0.0), "blue": (0.0, 0.0, 1.0), "yellow": (1.0, 1.0, 0.0),
             "cyan": (0.0, 1.0, 1.0), "magenta": (1.0, 0.0, 1.0), "black": (0.0, 0.0, 0.0), "white": (1.0, 1.0, 1.0)}
    for k, raw in ents.values():
        if k == "DRAUGHTING_PRE_DEFINED_COLOUR" and _unq(_split_args(raw)[0]).lower() in named:
            colours.add(named[_unq(_split_args(raw)[0]).lower()])
    colours = sorted(colours)
    names = sorted({_unq(_split_args(raw)[0]) for k, raw in ents.values()
                    if k in ("ADVANCED_FACE", "PRODUCT", "NEXT_ASSEMBLY_USAGE_OCCURRENCE")
                    and _split_args(raw) and _unq(_split_args(raw)[0])})
    layers = sorted({_unq(_split_args(raw)[0]) for k, raw in ents.values() if k == "PRESENTATION_LAYER_ASSIGNMENT"})
    # local vertex extents per MANIFOLD_SOLID_BREP: follow references, collect VERTEX_POINT coordinates
    points = {}
    for i, (k, raw) in ents.items():
        if k == "CARTESIAN_POINT":
            nums = re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][-+]?\d+)?", _split_args(raw)[1])
            points[i] = tuple(float(x) for x in nums)
    solids = []
    for i, (k, raw) in ents.items():
        if k != "MANIFOLD_SOLID_BREP":
            continue
        seen, stack, verts = set(), [i], []
        while stack:
            cur = stack.pop()
            if cur in seen or cur not in ents:
                continue
            seen.add(cur)
            kind, body = ents[cur]
            if kind == "VERTEX_POINT":
                ref = _refs(body)
                if ref and ref[0] in points:
                    verts.append(points[ref[0]])
                continue
            if kind in ("CARTESIAN_POINT", "DIRECTION", "AXIS2_PLACEMENT_3D", "PRODUCT", "COLOUR_RGB"):
                continue
            stack.extend(_refs(body))
        if verts and unit_mm:
            ext = sorted(round((max(v[a] for v in verts) - min(v[a] for v in verts)) * unit_mm, 4) for a in range(3))
            solids.append({"id": i, "vertices": len(verts), "sorted_extents_mm": ext})
    return {"readable": ok_header, "schema": schema.group(1) if schema else None, "unit": unit_name, "unit_mm": unit_mm,
            "products": products, "assembly_usages": nauo, "manifold_solids": len(solids), "solids": solids,
            "colours": [list(c) for c in colours], "names": names, "layers": layers,
            "has_text": lambda_text_flags(text), "entity_kinds": kinds, "user_properties": user_properties(ents)}


def lambda_text_flags(text):
    return {"shank": "shank" in text, "Steel": "Steel" in text, "Material": "MATERIAL" in text.upper()}


# ------------------------------------------------------------------------------------------------ DXF
def read_dxf(path):
    raw = open(path, "rb").read()
    if raw[:18] == b"AutoCAD Binary DXF":
        return {"readable": False, "binary": True}
    lines = raw.decode("latin-1").replace("\r", "").split("\n")
    pairs = []
    for i in range(0, len(lines) - 1, 2):
        try:
            pairs.append((int(lines[i].strip()), lines[i + 1].strip()))
        except ValueError:
            return {"readable": False, "error": "tag pair parse failed at line %d" % (i + 1)}
    version = insunits = None
    section = None
    entities, layers_used, layer_table = {}, {}, []
    xs, ys = [], []
    cur = None
    in_table_layer = False
    i = 0
    n = len(pairs)

    def flush(ent):
        nonlocal xs, ys
        if ent is None:
            return
        kind, data = ent["type"], ent["pts"]
        entities[kind] = entities.get(kind, 0) + 1
        layers_used[ent["layer"]] = layers_used.get(ent["layer"], 0) + 1
        if kind == "LINE" and len(data) >= 2:
            xs.extend([data[0][0], data[1][0]]), ys.extend([data[0][1], data[1][1]])
        elif kind in ("CIRCLE", "ARC") and data and ent["r"] is not None:
            cx, cy = data[0][0], data[0][1]
            r = ent["r"]
            if kind == "CIRCLE":
                xs.extend([cx - r, cx + r]), ys.extend([cy - r, cy + r])
            else:  # arc: endpoints and the quadrant points the sweep covers
                a0, a1 = math.radians(ent["a0"]), math.radians(ent["a1"])
                if a1 < a0:
                    a1 += 2 * math.pi
                angles = [a0, a1] + [k * math.pi / 2 for k in range(-4, 9) if a0 < k * math.pi / 2 < a1]
                for a in angles:
                    xs.append(cx + r * math.cos(a)), ys.append(cy + r * math.sin(a))
        elif kind in ("LWPOLYLINE", "VERTEX"):
            for p in data:
                xs.append(p[0]), ys.append(p[1])

    while i < n:
        code, val = pairs[i]
        if code == 0 and val == "SECTION":
            section = pairs[i + 1][1] if i + 1 < n else None
            i += 2
            continue
        if code == 0 and val == "ENDSEC":
            if section == "ENTITIES":
                flush(cur)
                cur = None
            section = None
            i += 1
            continue
        if section == "HEADER" and code == 9:
            if val == "$ACADVER" and i + 1 < n:
                version = pairs[i + 1][1]
            if val == "$INSUNITS" and i + 1 < n:
                insunits = int(pairs[i + 1][1])
        elif section == "TABLES" and code == 0 and val == "LAYER":
            in_table_layer = True
        elif section == "TABLES" and in_table_layer and code == 2:
            layer_table.append(val)
            in_table_layer = False
        elif section == "ENTITIES":
            if code == 0:
                flush(cur)
                cur = {"type": val, "layer": "0", "pts": [], "r": None, "a0": 0.0, "a1": 360.0}
                if val in ("SEQEND",):
                    cur = None
            elif cur is not None:
                if code == 8:
                    cur["layer"] = val
                elif code == 10:
                    cur["pts"].append([float(val), 0.0, 0.0])
                elif code == 20 and cur["pts"]:
                    cur["pts"][-1][1] = float(val)
                elif code == 11 and cur["type"] == "LINE":
                    cur["pts"].append([float(val), 0.0, 0.0])
                elif code == 21 and cur["type"] == "LINE" and len(cur["pts"]) > 1:
                    cur["pts"][-1][1] = float(val)
                elif code == 40 and cur["type"] in ("CIRCLE", "ARC"):
                    cur["r"] = float(val)
                elif code == 50 and cur["type"] == "ARC":
                    cur["a0"] = float(val)
                elif code == 51 and cur["type"] == "ARC":
                    cur["a1"] = float(val)
        i += 1
    flush(cur)
    ext = [min(xs), min(ys), max(xs), max(ys)] if xs and ys else None
    return {"readable": version is not None, "version": version, "insunits": insunits,
            "entities": entities, "total_entities": sum(entities.values()), "layers_used": layers_used,
            "layer_table": layer_table, "extents": ext}


def main(argv):
    kind, path = argv[1], argv[2]
    result = read_step(path) if kind == "step" else read_dxf(path)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv)
