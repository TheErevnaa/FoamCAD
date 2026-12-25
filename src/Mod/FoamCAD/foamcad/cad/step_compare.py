# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP round-trip comparison (G1, IO-3/IO-4, CR-14, qualification Q13).

Compares what a document holds with what a STEP file written from it reads
back as, attribute by attribute, and says what was lost instead of passing it.

Two readers, deliberately different from the writer's path:

- the **XDE reader** (`Import.insert`, OCAF): occurrences, placements, names,
  face names, face colours -- the same path File > Import STEP takes;
- the **independent reader**: `Part.read` (OCCT STEPControl, no XCAF) for solid
  validity, volume, area and bounding box, plus a text parse of the Part 21
  file for the length unit, product names, assembly-usage count, colour and
  layer entities.

Limitation, stated rather than hidden: both readers are OCCT. A bug OCCT shares
between its writer and its readers cannot be seen here; no non-OCCT STEP reader
is installed in this build. The text parse is the only reader that does not go
through OCCT's topology code. It also measures geometry itself (BUG-442): the
length of every straight edge (EDGE_CURVE on a LINE, from its two VERTEX_POINT
coordinates) and the radius of every circular edge (EDGE_CURVE on a CIRCLE) times the declared unit,
compared with the source's straight and circular edges.
A length is the same in any placement, so this catches a wrong unit scale or a
moved vertex that a shared OCCT reader would hide.

Supported subset (a difference is a *mismatch*, a failure): occurrences and
their nesting, global placements, product names, per-face colours, per-face
names, length unit, validity, volume, area, bounding box, presentation layers,
edge colours, and App::Link labels (the label travels as the assembly-usage
name).

User properties (BUG-1881) are carried by FoamCAD itself as STEP property sets
(`publish.step_properties`): a property written must be in the file with its value
(a difference is a *mismatch*); one that cannot be written is a *loss* with its reason.

Not supported (a difference is a *loss*, reported but not a failure):
PMI/GD&T, a FoamCAD material card, user properties that are not text, and a
per-occurrence (App::Link) colour override -- OCCT's STEP writer emits no override
for it (BUG-441).

The pure comparison (`parse_step_text`, `compare_snapshots`,
`compare_independent`) needs no FoamCAD, so it is unit-tested in plain CPython.
"""

from __future__ import annotations

from .tolerance_health import valid_in_own_frame  # noqa: E402 - BUG-2497: the one validity rule

import re

#: Tolerances. Never loosened to make a check pass.
VOLUME_REL = 1e-5
AREA_REL = 1e-4
BBOX_ABS = 1e-4         # mm
PLACEMENT_ABS = 1e-5    # mm
QUATERNION_DOT = 1e-10  # 1 - |q1 . q2|

SUPPORTED = ("occurrences", "placement", "name", "colours", "face_names", "units",
             "valid", "volume", "area", "bbox", "layer", "edge_colours",
             "instance_name", "topology", "geometry", "custom_property")
UNSUPPORTED = ("pmi", "material")

_UNIT_PREFIX = {".MILLI.": "mm", ".CENTI.": "cm", ".KILO.": "km", ".MICRO.": "um", "$": "m"}
#: millimetres per declared length unit (the text reader's own scale, not OCCT's)
_UNIT_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "km": 1.0e6, "um": 1.0e-3, "inch": 25.4, "foot": 304.8, "ft": 304.8}
_ENTITY = re.compile(r"\s*#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*)\)\s*$", re.S)


def _base(name: str) -> str:
    """A name without the 3-digit suffix FoamCAD adds to a repeated label."""
    return re.sub(r"\d{3}$", "", str(name))


def _unquote(text: str) -> str:
    return text.replace("''", "'")


def parse_step_text(text: str) -> dict:
    """Unit, products, assembly usages, colours, curve styles, layers and user properties of a Part 21 file."""
    from ..publish import step_properties  # noqa: PLC0415

    data = text.split("DATA;", 1)[-1]
    units = None
    si_unit = None
    for statement in data.split(";"):
        if "LENGTH_UNIT" not in statement:
            continue
        based = re.search(r"CONVERSION_BASED_UNIT\(\s*'([^']*)'", statement)
        if based:
            units = based.group(1).lower()
            break
        if si_unit is None:
            match = re.search(r"SI_UNIT\(\s*(\.[A-Z]+\.|\$)\s*,\s*\.METRE\.\s*\)", statement)
            if match:
                si_unit = _UNIT_PREFIX.get(match.group(1))
    units = units or si_unit
    return {
        "units": units,
        "line_edge_lengths": line_edge_lengths(data, _UNIT_MM.get(units or "")),
        "circle_edge_radii": circle_edge_radii(data, _UNIT_MM.get(units or "")),
        "products": [_unquote(m) for m in re.findall(r"\bPRODUCT\(\s*'((?:[^']|'')*)'", data)],
        "assembly_usages": len(re.findall(r"\bNEXT_ASSEMBLY_USAGE_OCCURRENCE\(", data)),
        "colour_count": len(re.findall(r"\b(?:COLOUR_RGB|DRAUGHTING_PRE_DEFINED_COLOUR)\(", data)),
        "curve_style_count": len(re.findall(r"\bCURVE_STYLE\(", data)),
        "layers": [_unquote(m) for m in
                   re.findall(r"\bPRESENTATION_LAYER_ASSIGNMENT\(\s*'((?:[^']|'')*)'", data)],
        # Counted from the file's own entities, not from any reader's topology.
        "face_count": len(re.findall(r"\bADVANCED_FACE\(", data)),
        "solid_count": len(re.findall(r"\b(?:MANIFOLD_SOLID_BREP|BREP_WITH_VOIDS)\(", data)),
        "assembly": assembly_graph(data),
        "user_properties": step_properties.read_properties(text),
    }


def _scan_edges(data: str):
    """(points, vertices, curves, edges) of a Part 21 DATA section: CARTESIAN_POINT coordinates, VERTEX_POINT ->
    point, LINE / CIRCLE number -> (kind, radius or None), and each EDGE_CURVE's (start, end, curve) references."""
    points, vertices, curves, edges = {}, {}, {}, []
    for statement in data.split(";"):
        match = _ENTITY.match(statement)
        if not match:
            continue
        number, kind, args = match.groups()
        if kind == "CARTESIAN_POINT":
            coords = re.search(r"\(([^()]*)\)\s*$", args)
            if coords:
                try:
                    points[number] = [float(v) for v in coords.group(1).split(",")]
                except ValueError:
                    pass
        elif kind == "VERTEX_POINT":
            refs = re.findall(r"#(\d+)", args)
            if refs:
                vertices[number] = refs[0]
        elif kind == "LINE":
            curves[number] = ("LINE", None)
        elif kind == "CIRCLE":
            radius = re.search(r",\s*([-+0-9.eE]+)\s*$", args)
            if radius:
                curves[number] = ("CIRCLE", float(radius.group(1)))
        elif kind == "EDGE_CURVE":
            refs = re.findall(r"#(\d+)", args)
            if len(refs) >= 3:
                edges.append(refs[:3])
    return points, vertices, curves, edges


def line_edge_lengths(data: str, mm_per_unit) -> list | None:
    """Sorted lengths in mm of the file's straight edges, read from its own entities (BUG-442): each EDGE_CURVE
    whose curve is a LINE measures between its two VERTEX_POINT coordinates.  None when the unit is unknown."""
    if not mm_per_unit:
        return None
    points, vertices, curves, edges = _scan_edges(data)
    out = []
    for start, end, curve in edges:
        if curves.get(curve, ("",))[0] != "LINE":
            continue
        a, b = points.get(vertices.get(start)), points.get(vertices.get(end))
        if a is None or b is None or len(a) != len(b):
            continue
        out.append(mm_per_unit * sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5)
    return sorted(out)


def circle_edge_radii(data: str, mm_per_unit) -> list | None:
    """Sorted radii in mm of the file's circular edges (BUG-442): the radius argument of the CIRCLE under each
    EDGE_CURVE, times the declared unit.  None when the unit is unknown."""
    if not mm_per_unit:
        return None
    _points, _vertices, curves, edges = _scan_edges(data)
    return sorted(mm_per_unit * curves[curve][1] for _s, _e, curve in edges
                  if curves.get(curve, ("",))[0] == "CIRCLE")


def assembly_graph(data: str) -> dict:
    """The product graph of a Part 21 DATA section.

    {"children": {product: [(usage name, child product), ...]}, "top": [products that
    are nobody's child]}, usages in file order. A product definition is traced to its
    product through its formation; an assembly-usage occurrence gives one child entry
    under its relating product.
    """
    if "NEXT_ASSEMBLY_USAGE_OCCURRENCE" not in data:
        return {"children": {}, "top": []}
    entity = {int(m.group(1)): (m.group(2), m.group(3)) for m in re.finditer(
        r"#(\d+)\s*=\s*(PRODUCT|PRODUCT_DEFINITION|PRODUCT_DEFINITION_FORMATION"
        r"|PRODUCT_DEFINITION_FORMATION_WITH_SPECIFIED_SOURCE|NEXT_ASSEMBLY_USAGE_OCCURRENCE)"
        r"\s*\(([^;]*?)\)\s*;", data)}
    name_of = {}
    for key, (kind, args) in entity.items():
        if kind == "PRODUCT":
            match = re.match(r"\s*'((?:[^']|'')*)'", args)
            name_of[key] = _unquote(match.group(1)) if match else ""
    lead = r"\s*'(?:[^']|'')*'\s*,\s*'(?:[^']|'')*'\s*,\s*#(\d+)"

    def product(definition):
        formation = re.match(lead, entity.get(definition, ("", ""))[1])
        first = entity.get(int(formation.group(1)), ("", "")) if formation else ("", "")
        owner = re.match(lead, first[1])
        return name_of.get(int(owner.group(1)), "") if owner else ""

    children: dict = {}
    is_child = set()
    for _key, (kind, args) in entity.items():
        if kind != "NEXT_ASSEMBLY_USAGE_OCCURRENCE":
            continue
        found = re.match(r"\s*'(?:[^']|'')*'\s*,\s*'((?:[^']|'')*)'\s*,\s*(?:'(?:[^']|'')*'|\$)\s*,"
                         r"\s*#(\d+)\s*,\s*#(\d+)", args)
        if not found:
            continue
        parent, child = product(int(found.group(2))), product(int(found.group(3)))
        children.setdefault(parent, []).append((_unquote(found.group(1)), child))
        is_child.add(child)
    return {"children": children, "top": sorted(set(children) - is_child)}


#: Usage names a writer fills in when the occurrence has no name of its own.
_PLACEHOLDER_USAGE = re.compile(r"^(|\d+|none|unnamed|nauo\d*)$", re.I)


def match_usage_names(entries: list, labels: list) -> list:
    """For each reader child *label*, the assembly-usage entry (name, product) it came from.

    *entries* are the usages under one product, in file order. A label matches the
    first unused entry whose child product has that name (the 3-digit suffix a reader
    adds to a repeat is ignored). None where nothing matches.
    """
    free = list(entries)
    found: list = []
    for label in labels:
        hit = next((e for e in free if e[1] == label), None) or \
            next((e for e in free if _base(e[1]) == _base(label)), None)
        if hit is not None:
            free.remove(hit)
        found.append(hit)
    return found


def usage_label(entry, product_label: str) -> str:
    """The name an occurrence reads back with: its assembly-usage name when the file gave
    it a real one, else its product's."""
    name = entry[0] if entry else ""
    return product_label if _PLACEHOLDER_USAGE.match(name) else name


def instance_labels(roots, graph: dict) -> dict:
    """{reader object name: label} for each occurrence whose assembly-usage name differs from
    its product's: the labels of App::Link instances, which `Import.insert` would otherwise
    name after the product (`Fastener001`).

    *roots* are the objects `Import.insert` made in a scratch document; *graph* is
    `parse_step_text(...)["assembly"]`.
    """
    labels: dict = {}

    def members(obj):
        return [c for c in getattr(obj, "Group", ())
                if c.isDerivedFrom("Part::Feature") or _grouping(c)]

    def walk(obj, product):
        kids = members(obj)
        entries = match_usage_names(graph["children"].get(product, []), [c.Label for c in kids])
        for kid, entry in zip(kids, entries):
            if entry is None:
                continue
            name = usage_label(entry, kid.Label)
            if _base(name) != _base(entry[1]):
                labels[kid.Name] = name
            if _grouping(kid):
                walk(kid, entry[1])

    tops = graph["top"]
    for root in roots:
        if _grouping(root):
            product = next((t for t in tops if t == root.Label), None) or \
                next((t for t in tops if _base(t) == _base(root.Label)), None)
            if product is not None:
                walk(root, product)
    return labels


def step_length_unit(path) -> str | None:
    """The length unit a STEP file declares ("mm", "inch", "m", ...), or None."""
    try:
        with open(path, encoding="latin-1") as handle:
            return parse_step_text(handle.read())["units"]
    except OSError:
        return None


# ---------------------------------------------------------------- comparison

def _same_unit(a, b) -> bool:
    """BUG-4609: one length unit under two spellings ("ft" / "foot") is the same unit."""
    return a == b or (_UNIT_MM.get(a or "") is not None and _UNIT_MM.get(a or "") == _UNIT_MM.get(b or ""))


def _close(a: float, b: float, rel: float) -> bool:
    return abs(a - b) <= max(rel * max(abs(a), abs(b)), 1e-9)


def _bbox_close(a, b) -> bool:
    return all(abs(x - y) <= BBOX_ABS for x, y in zip(a, b))


def _placement_close(a, b) -> bool:
    if any(abs(x - y) > PLACEMENT_ABS for x, y in zip(a[:3], b[:3])):
        return False
    dot = sum(x * y for x, y in zip(a[3:], b[3:]))
    return 1.0 - abs(dot) <= QUATERNION_DOT


def _solid_list(occ: dict) -> list:
    return occ.get("solids") or [{k: occ.get(k) for k in ("volume", "area", "bbox", "valid")}]


def _result(matched: int, mismatches: list, losses: list, **extra) -> dict:
    return {"ok": not mismatches, "lossless": not mismatches and not losses, "matched": matched,
            "mismatches": mismatches, "losses": losses, "supported": list(SUPPORTED),
            "unsupported": list(UNSUPPORTED), **extra}


def _match(source: list, reread: list) -> tuple:
    """Pair each source occurrence with a reread one: same solid first, then same name."""
    free = list(range(len(reread)))
    pairs: dict = {}
    for strict in (True, False):
        for i, occ in enumerate(source):
            if i in pairs:
                continue
            for j in free:
                other = reread[j]
                if not _close(occ["volume"], other["volume"], VOLUME_REL * 10):
                    continue
                if strict and not _bbox_close(occ["bbox"], other["bbox"]):
                    continue
                if not strict and _base(occ["name"]) != _base(other["name"]):
                    continue
                pairs[i] = j
                free.remove(j)
                break
    return pairs, free


def compare_snapshots(source: dict, reread: dict) -> dict:
    """Source document snapshot against the XDE re-read of its exported file."""
    mismatches: list = []
    losses: list = []

    def miss(attribute, where, was, now):
        mismatches.append({"attribute": attribute, "occurrence": where, "source": was, "reread": now})

    if not _same_unit(source.get("units"), reread.get("units")):
        miss("units", "", source.get("units"), reread.get("units"))
    s_occ, r_occ = source["occurrences"], reread["occurrences"]
    pairs, extra = _match(s_occ, r_occ)
    for i, occ in enumerate(s_occ):
        if i not in pairs:
            miss("occurrence", occ["path"], "present", "missing")
            continue
        other = r_occ[pairs[i]]
        where = occ["path"]
        if _base(occ["name"]) != _base(other["name"]):
            miss("name", where, occ["name"], other["name"])
        mine, theirs = occ["path"].split("/")[:-1], other["path"].split("/")[:-1]
        instances = set(occ.get("link_components") or ())
        if len(mine) != len(theirs) or any(
                _base(a) != _base(b) for i, (a, b) in enumerate(zip(mine, theirs)) if i not in instances):
            miss("nesting", where, occ["path"], other["path"])
        elif any(_base(mine[i]) != _base(theirs[i]) for i in instances if i < len(mine)):
            # The label of the App::Link that instanced it travels as the usage name.
            miss("instance_name", where, occ["path"], other["path"])
        # A lone body is a root product: STEP gives it no placement, so its placement is in the geometry and
        # the global bounding box below checks where it is (BUG-1180).
        lone = len(s_occ) == 1 and len(r_occ) == 1 and "/" not in occ["path"] and "/" not in other["path"]
        if not lone and not _placement_close(occ["placement"], other["placement"]):
            miss("placement", where, occ["placement"], other["placement"])
        if not _close(occ["volume"], other["volume"], VOLUME_REL):
            miss("volume", where, occ["volume"], other["volume"])
        if not _close(occ["area"], other["area"], AREA_REL):
            miss("area", where, occ["area"], other["area"])
        if not _bbox_close(occ["bbox"], other["bbox"]):
            miss("bbox", where, occ["bbox"], other["bbox"])
        if bool(occ["valid"]) != bool(other["valid"]):
            miss("valid", where, occ["valid"], other["valid"])
        if occ.get("colours") and occ["colours"] != other.get("colours"):
            miss("colours", where, occ["colours"], other.get("colours"))
        if any(occ.get("face_names") or []) and list(occ["face_names"]) != list(other.get("face_names") or []):
            miss("face_names", where, occ["face_names"], other.get("face_names"))
        if occ.get("edge_colours") and occ["edge_colours"] != other.get("edge_colours"):
            miss("edge_colours", where, occ["edge_colours"], other.get("edge_colours"))
        if occ.get("layer") and occ["layer"] not in (other.get("layers") or ()):
            miss("layer", where, occ["layer"], sorted(other.get("layers") or ()))
        for attribute in occ.get("unsupported") or ():
            losses.append({"attribute": attribute, "occurrence": where,
                           "detail": "%s is not written to STEP" % attribute})
    for lost in source.get("user_properties_lost") or ():
        losses.append({"attribute": "custom_property", "occurrence": lost["product"],
                       "detail": "%s: %s" % (lost["name"], lost["reason"])})
    for j in extra:
        miss("occurrence", r_occ[j]["path"], "absent", "present")
    return _result(len(pairs), mismatches, losses, reader="xde")


def compare_independent(source: dict, indep: dict) -> dict:
    """Source snapshot against the independent reader (Part.read + file text)."""
    mismatches: list = []
    losses: list = []

    def miss(attribute, where, was, now):
        mismatches.append({"attribute": attribute, "occurrence": where, "source": was, "reread": now})

    if not _same_unit(source.get("units"), indep.get("units")):
        miss("units", "", source.get("units"), indep.get("units"))
    wanted = [(s, occ["path"]) for occ in source["occurrences"] for s in _solid_list(occ)]
    found = list(indep["solids"])
    if len(wanted) != len(found):
        miss("occurrence", "", "%d solids" % len(wanted), "%d solids" % len(found))
    free = list(range(len(found)))
    matched = 0
    for solid, where in sorted(wanted, key=lambda w: -(w[0]["volume"] or 0.0)):
        hit = next((j for j in free if _close(solid["volume"], found[j]["volume"], VOLUME_REL)
                    and _bbox_close(solid["bbox"], found[j]["bbox"])), None)
        if hit is None:
            miss("solid", where, {k: solid[k] for k in ("volume", "area", "bbox")}, "no matching solid")
            continue
        free.remove(hit)
        matched += 1
        if not _close(solid["area"], found[hit]["area"], AREA_REL):
            miss("area", where, solid["area"], found[hit]["area"])
        if bool(found[hit]["valid"]) != bool(solid["valid"]):
            miss("valid", where, solid["valid"], found[hit]["valid"])
    products = {_base(p) for p in indep.get("products", [])}
    names = {_base(occ["name"]) for occ in source["occurrences"]} | {_base(g) for g in source.get("groups", [])}
    for name in sorted(names - products):
        if name.isascii():
            miss("name", name, "present", "no PRODUCT in the file")
    if "usages" in source and source["usages"] != indep.get("assembly_usages"):
        miss("occurrence", "assembly", "%s usages" % source["usages"],
             "%s usages" % indep.get("assembly_usages"))
    for layer in source.get("layers", []):
        if layer not in indep.get("layers", []):
            miss("layer", "", layer, "not in the file")
    # BUG-1881: every user property the writer reported as carried is read from the file's own property sets.
    in_file = indep.get("user_properties") or {}
    for product, props in sorted((source.get("user_properties") or {}).items()):
        for name, value in sorted(props.items()):
            have = (in_file.get(product) or {}).get(name)
            if have != value:
                miss("custom_property", "%s.%s" % (product, name), value, have if have is not None else "not in the file")
    # The file's own entity counts, which no reader's topology sits behind: every distinct
    # face and solid of the source is one ADVANCED_FACE / solid entity (instances share them).
    for key, entity in (("distinct_faces", "face_count"), ("distinct_solids", "solid_count")):
        if key in source and indep.get(entity) is not None and source[key] != indep[entity]:
            miss("topology", "", "%d %s" % (source[key], entity.replace("_count", "s")),
                 "%d in the file" % indep[entity])
    # BUG-442: straight-edge lengths measured from the file's own coordinates and unit, not by OCCT.
    for key, noun, what in (("line_edge_lengths", "straight edges", "straight-edge lengths"),
                            ("circle_edge_radii", "circular edges", "circular-edge radii")):
        want, got = source.get(key), indep.get(key)
        if want is None or got is None:
            continue
        if len(want) != len(got):
            miss("geometry", "", "%d %s" % (len(want), noun), "%d in the file" % len(got))
        else:
            worst = max((abs(a - b) for a, b in zip(want, got)), default=0.0)
            if worst > max(BBOX_ABS, 1e-9 * max(want, default=0.0)):
                miss("geometry", "", what, "differ by up to %.6g mm" % worst)
    return _result(matched, mismatches, losses, reader="independent")


# ---------------------------------------------------------- FoamCAD readers

def _quantise(colours, faces: int) -> list:
    out = [[int(round(float(c[i]) * 255)) for i in range(3)] for c in colours or ()]
    return out * faces if len(out) == 1 and faces > 1 else out


def _solid_stats(solid) -> dict:
    box = solid.BoundBox
    return {"volume": solid.Volume, "area": solid.Area, "valid": valid_in_own_frame(solid),
            "bbox": [box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax]}


def _stats(shape) -> dict:
    solids = list(shape.Solids)
    box = shape.BoundBox
    return {
        "volume": sum(s.Volume for s in solids) if solids else 0.0,
        "area": shape.Area,
        "bbox": [box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax],
        "valid": valid_in_own_frame(shape),
        "solids": [_solid_stats(s) for s in solids],
    }


def _pl(placement) -> list:
    q = placement.Rotation.Q
    return [placement.Base.x, placement.Base.y, placement.Base.z, q[0], q[1], q[2], q[3]]


def _grouping(obj) -> bool:
    # a PartDesign Body holds its features, but it is one product
    return obj.hasExtension("App::GroupExtension") and not obj.isDerivedFrom("Part::Feature")


_DEFAULT_MATERIAL_UUID = "7f9fd73b-50c9-41d8-b7b2-575a030c1eeb"


def unsupported_attributes(obj) -> list:
    """The `UNSUPPORTED` attributes *obj* carries that a STEP file cannot hold (BUG-1881).

    ``material``: a FoamCAD ``ShapeMaterial`` card that is set (the stock "Default" card is no assignment). User
    properties, including a user ``Material`` string, are not listed here: `publish.step_properties` writes them
    into the file, and the ones it cannot write are listed one by one with their reason.
    """
    value = getattr(obj, "ShapeMaterial", None) if "ShapeMaterial" in obj.PropertiesList else None
    if value is not None and getattr(value, "UUID", "") not in ("", _DEFAULT_MATERIAL_UUID):
        return ["material"]
    return []


def source_snapshot(objects, *, face_names=None, colours=None, user_properties=None) -> dict:
    """What *objects* (document roots to export) hold, flattened to occurrences.

    *face_names* and *colours* are the surface-region tables an export passed to
    `write_xcaf` ({body: {"Face1": region}} and {region: colour}); a body they name is
    snapshotted with the region colours and names the file was given.

    An App::Link replaces its target's placement with its own and shows the
    target's children again, so each link expands to its own occurrences. The
    usage count follows the file's definition graph instead: a link is one
    usage and its target's children are counted where the target lives.

    *user_properties* are the records `step_properties.embed` returned (``carried`` set); without them every text
    property is expected in the file and the others are losses.
    """
    import FoamApp  # noqa: PLC0415
    from ..publish import step_properties  # noqa: PLC0415
    from .assembly_scale import is_suppressed  # noqa: PLC0415

    occurrences: list = []
    groups: set = set()
    layers: set = set()
    usages = [0]
    distinct: dict = {}     # a body is one set of faces and solids, however often it is instanced

    from ..publish.model_bodies import is_container, left_out, moves_members, source_key  # noqa: PLC0415
    from .partdesign import container_frame  # noqa: PLC0415

    home = source_key(objects[0])[0] if objects else ""

    def walk(obj, parent, path, *, root=False, placement=None, label=None, override=None, count=True,
             instances=()):
        if placement is None and is_container(obj) and not moves_members(obj):
            placement = FoamApp.Placement()     # a BIM level: its members do not move with it
        here = parent.multiply(placement if placement is not None else obj.Placement)
        label = label or obj.Label
        if obj.isDerivedFrom("App::Link"):
            if obj.LinkedObject is not None:
                usages[0] += 1 if count and not root else 0
                tint = (list(obj.FileColours) if "FileColours" in obj.PropertiesList else []) or override
                # an overridden instance is written as a recoloured product copy of its target's subtree (BUG-441),
                # whose own usages and solids the file holds in addition to the original's
                walk(obj.LinkedObject, parent, path, placement=obj.Placement, label=obj.Label,
                     override=tint, count=bool(tint), root=bool(tint),
                     instances=instances + (len(path),))
            return
        if _grouping(obj):
            usages[0] += 1 if count and not root else 0
            if count:
                groups.add(obj.Label)
            for child in obj.Group:
                if left_out(child, linked=bool(instances)) is not None:
                    continue
                if child.isDerivedFrom("App::Link") or child.isDerivedFrom("Part::Feature") or _grouping(child):
                    walk(child, here, path + [label], override=override, count=count,
                         instances=instances)
            return
        if obj.isDerivedFrom("Part::Feature") and not obj.Shape.isNull():
            usages[0] += 1 if count and not root else 0
            shape = obj.Shape.copy()
            shape.Placement = here
            cols = list(getattr(obj, "FileColours", ()) or ())
            names = list(getattr(obj, "FileFaceNames", ()) or ())
            own = (face_names or {}).get(obj.Name) if source_key(obj)[0] == home else None    # F-31-4
            if own:
                from ..publish.handlers import _UNNAMED_COLOUR  # noqa: PLC0415

                regions = [own.get("Face%d" % i, "") for i in range(1, len(shape.Faces) + 1)]
                cols = [(colours or {}).get(r, _UNNAMED_COLOUR) if r else _UNNAMED_COLOUR for r in regions]
                names = regions
            cols = override or cols
            layer = obj.Layer if "Layer" in obj.PropertiesList else ""
            if layer:
                layers.add(layer)
            edge_colours = [list(c[:3]) for c in getattr(obj, "FileEdgeColours", ()) or ()]
            distinct.setdefault((source_key(obj), tuple(tuple(c) for c in override or ())), (len(shape.Faces), len(shape.Solids),
                                           [e.Length for e in shape.Edges if type(e.Curve).__name__ == "Line"],
                                           [e.Curve.Radius for e in shape.Edges if type(e.Curve).__name__ == "Circle"]))
            occurrences.append({
                "path": "/".join(path + [label]), "name": obj.Label, "placement": _pl(here),
                "colours": _quantise(cols, len(shape.Faces)), "colour_override": bool(override),
                "link_components": [i for i in instances if i < len(path)],
                "face_names": names, "layer": layer, "unsupported": unsupported_attributes(obj),
                "edge_colours": _quantise(edge_colours, 1) if len(edge_colours) == len(shape.Edges) else [],
                **_stats(shape)})

    for obj in objects:
        if not is_suppressed(obj):
            walk(obj, container_frame(obj), [], root=True)
    records = step_properties.collect(objects) if user_properties is None else user_properties
    expected: dict = {}
    for record in records:
        if record.get("carried", record.get("value") is not None):
            expected.setdefault(record["product"], {})[record["name"]] = record["value"]
    return {"units": "mm", "occurrences": occurrences, "groups": sorted(groups),
            "user_properties": expected,
            "user_properties_lost": [
                {"product": r["product"], "name": r["name"], "reason": r.get("reason") or "not written"}
                for r in records if not r.get("carried", r.get("value") is not None)],
            "layers": sorted(layers), "usages": usages[0],
            "distinct_faces": sum(d[0] for d in distinct.values()),
            "distinct_solids": sum(d[1] for d in distinct.values()),
            "line_edge_lengths": sorted(length for d in distinct.values() for length in d[2]),
            "circle_edge_radii": sorted(r for d in distinct.values() for r in d[3])}


def read_xde(path: str) -> dict:
    """The file read back through XDE (`Import.insert`, as File > Import STEP does)."""
    import FoamApp  # noqa: PLC0415
    import Import  # noqa: PLC0415

    with open(path, encoding="latin-1") as handle:
        text = parse_step_text(handle.read())
    scratch = FoamApp.newDocument("FoamCADStepCompare", hidden=True, temp=True)
    occurrences: list = []
    try:
        items = Import.insert(path, scratch.Name, merge=False, useLinkGroup=False, mode=0,
                              faceNames=True) or []
        info = {item[0].Name: item for item in items}
        scratch.recompute()
        names = instance_labels(scratch.RootObjects, text["assembly"])

        def label(obj):
            return names.get(obj.Name, obj.Label)

        def walk(obj, trail):
            if _grouping(obj):
                for child in obj.Group:
                    if child.isDerivedFrom("Part::Feature") or _grouping(child):
                        walk(child, trail + [label(obj)])
            elif obj.isDerivedFrom("Part::Feature") and not obj.Shape.isNull():
                shape = obj.Shape.copy()
                placement = obj.getGlobalPlacement()
                shape.Placement = placement
                item = info.get(obj.Name)
                edge_colours = [list(c[:3]) for c in item[3]] if item and len(item) > 3 else []
                occurrences.append({
                    "path": "/".join(trail + [label(obj)]), "name": obj.Label, "placement": _pl(placement),
                    "colours": _quantise(item[1], len(shape.Faces)) if item else [],
                    "face_names": list(item[2]) if item and len(item) > 2 else [],
                    "edge_colours": _quantise(edge_colours, 1) if len(edge_colours) == len(shape.Edges) else [],
                    "layers": text["layers"], **_stats(shape)})

        for root in scratch.RootObjects:
            walk(root, [])
    finally:
        FoamApp.closeDocument(scratch.Name)
    return {"units": text["units"], "occurrences": occurrences, "layers": text["layers"],
            "curve_style_count": text["curve_style_count"]}


def read_independent(path: str) -> dict:
    """Part.read (OCCT STEPControl, no XCAF) plus the file's own text."""
    import Part  # noqa: PLC0415

    with open(path, encoding="latin-1") as handle:
        text = parse_step_text(handle.read())
    shape = Part.read(path)
    return {**text, "solids": [_solid_stats(s) for s in shape.Solids]}


def compare_roundtrip(objects, path: str, *, write: bool = True, schema: str = "AP242",
                      face_names=None, colours=None, user_properties=None, units: str = "mm") -> dict:
    """Export *objects* to *path* (unless write=False) and compare both re-reads.

    With write=False, *path* is a file already written from *objects* (DOC.EXPORT.STEP
    verifies its own staged file this way); pass the same *face_names* and *colours* the
    writer was given, and the length unit the file was written in (*units*, "mm", "m",
    "inch", ...; BUG-4609). Both readers return millimetres, so only the header unit
    depends on it.
    """
    if write:
        from foamcad.publish.handlers import write_xcaf  # noqa: PLC0415

        write_xcaf(list(objects), path, schema=schema, face_names=face_names, colours=colours)
        if user_properties is None:
            from foamcad.publish import step_properties  # noqa: PLC0415

            user_properties = step_properties.embed(path, step_properties.collect(objects))
    source = {**source_snapshot(objects, face_names=face_names, colours=colours, user_properties=user_properties),
              "units": units}
    xde =compare_snapshots(source, read_xde(path))
    independent = compare_independent(source, read_independent(path))
    return {"ok": xde["ok"] and independent["ok"],
            "lossless": xde["lossless"] and independent["lossless"],
            "xde": xde, "independent": independent, "path": path,
            "limitation": "both readers are OCCT; no non-OCCT STEP reader is installed"}
