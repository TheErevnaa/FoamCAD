# SPDX-License-Identifier: LGPL-2.1-or-later
"""User properties in a STEP file (BUG-1881).

OCCT's STEP writer carries no custom property. FoamCAD writes them itself, after the XCAF write, as the property
set every AP214/AP242 reader understands::

    #n1 = PROPERTY_DEFINITION('Material', 'FoamCAD user property', #<PRODUCT_DEFINITION of the part>);
    #n2 = PROPERTY_DEFINITION_REPRESENTATION(#n1, #n3);
    #n3 = REPRESENTATION('FoamCAD user properties', (#n4), #n5);
    #n4 = DESCRIPTIVE_REPRESENTATION_ITEM('Material', 'Steel');
    #n5 = REPRESENTATION_CONTEXT('FoamCAD user properties', 'text');

Every value is written as text; the receipt keeps the property's FoamCAD type. A property that cannot be written
(a link, a placement, a shape...) or whose part cannot be found in the file by name is **listed as a loss with its
reason**; nothing is dropped silently.

What is "user data" is an explicit rule, not a guess (`user_properties`):

1. the FoamCAD user namespace: every property of the group ``FoamCAD BOM`` (part number, revision, material,
   density... as `CAD.PART.METADATA.SET` and `CAD.PART.PROPERTIES.SET` store them) and each entry of the custom
   property table ``FoamCADCustomProperties`` (name -> text);
2. any other property the user added to an object (FoamCAD's Add property: a *dynamic* property) that FoamCAD did
   not create itself. FoamCAD's own are recognised by (a) a name starting ``FoamCAD``, (b) a group that starts
   ``FoamCAD`` or is one of `INTERNAL_GROUPS` (every literal group the product's ``addProperty`` calls use; a unit test
   scans the source and fails when a new one is missing here), (c) the exchange-owned names `EXCHANGE_OWNED`, (d) a
   transient property, (e) any property of an object whose Python proxy is a FoamCAD class (a FoamCAD feature's
   parameters are never user data).

The limit of that rule: a user property filed under the *name* of a FoamCAD internal group (for example ``Result``)
is treated as internal. Pure of FoamCAD imports: objects are used through their property API only.
"""

from __future__ import annotations

import re

#: Every literal group name the product passes to ``addProperty`` (foamcad/ and Gui/), minus the user namespace
#: "FoamCAD BOM". `Test/test_w4_h11_exchange.py` fails when the source uses a group that is not here.
INTERNAL_GROUPS = frozenset({
    "Boolean", "Boundary", "Chamfer", "Curve", "CurveTool", "DeleteFace", "DirectEdit", "Display", "Draft", "Driver", "Extend", "File",
    "Fill",
    "Fillet", "FoamCAD", "FoamCAD Configurations", "FoamCAD Scale", "Hole", "IFC", "Import", "Intersection", "Law", "Layer", "Loft",
    "Motion", "Network", "Nurbs", "NurbsReplace", "Offset", "Orient", "Output", "Pattern", "Planar", "Profile",
    "Projection", "Pull", "RG7Evidence", "Rebuild", "Refinement", "Relation", "Result", "Ruled", "Section", "Sew",
    "SharedTopology", "Shell", "Simulation", "Sketch3D", "SketchText", "Stations", "Sweep", "Thicken", "Thin", "Trim",
    "Underlay", "Untrim",
})
#: Properties the exchange layer itself owns (colours, names, layer): carried by the STEP writer, not user data.
EXCHANGE_OWNED = frozenset({"FileColours", "FileFaceNames", "FileEdgeColours", "Layer", "Label", "Label2"})
#: FoamCAD's own hidden dynamic caches (a Part feature adds ``_Part_ShapeCache``): never user data.
INTERNAL_TYPES = frozenset({"Part::PropertyShapeCache"})
USER_GROUP = "FoamCAD BOM"
CUSTOM_TABLE = "FoamCADCustomProperties"
DESCRIPTION = "FoamCAD user property"
_DYNAMIC = 21     # FoamCAD's Property::PropDynamic status bit, as getPropertyStatus() reports it

#: Property types whose value is written as text; any other user property is a listed loss.
TEXT_TYPES = ("App::PropertyString", "App::PropertyInteger", "App::PropertyFloat", "App::PropertyBool",
              "App::PropertyEnumeration", "App::PropertyLength", "App::PropertyDistance", "App::PropertyAngle",
              "App::PropertyArea", "App::PropertyVolume", "App::PropertyPercent", "App::PropertyQuantity",
              "App::PropertyStringList", "App::PropertyIntegerList", "App::PropertyFloatList",
              "App::PropertyPrecision", "App::PropertySpeed", "App::PropertyAcceleration", "App::PropertyPressure",
              "App::PropertyMass", "App::PropertyDensity", "App::PropertyTime", "App::PropertyMap")


def _status(obj, name) -> list:
    try:
        return list(obj.getPropertyStatus(name))
    except Exception:  # noqa: BLE001 - a stand-in without status: treated as not dynamic
        return []


def _foamcad_feature(obj) -> bool:
    proxy = getattr(obj, "Proxy", None)
    module = getattr(type(proxy), "__module__", "") or ""
    return module.split(".")[0] in ("foamcad", "Gui", "FoamCAD")


def is_user_property(obj, name: str) -> bool:
    """True for a property the user added (rule 2 of the module docstring)."""
    if name in EXCHANGE_OWNED or name.startswith("FoamCAD"):
        return False
    status = _status(obj, name)
    if _DYNAMIC not in status and "Dynamic" not in status:
        return False
    if "Transient" in status:
        return False
    group = ""
    try:
        group = obj.getGroupOfProperty(name) or ""
    except Exception:  # noqa: BLE001
        pass
    if group.startswith("FoamCAD") or group in INTERNAL_GROUPS:
        return False
    try:
        if obj.getTypeIdOfProperty(name) in INTERNAL_TYPES:
            return False
    except Exception:  # noqa: BLE001
        pass
    return not _foamcad_feature(obj)


def _text(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ", ".join(_text(v) for v in value)
    if hasattr(value, "UserString"):
        return str(value.UserString)
    return str(value)


def user_properties(obj) -> list:
    """The user data of *obj*: ``[{"name", "value" (text or None), "type", "reason" (why not text, or "")}]``."""
    found: list = []
    names = list(getattr(obj, "PropertiesList", ()) or ())
    for name in names:
        try:
            group = obj.getGroupOfProperty(name) or ""
        except Exception:  # noqa: BLE001
            group = ""
        kind = ""
        try:
            kind = obj.getTypeIdOfProperty(name)
        except Exception:  # noqa: BLE001
            pass
        if name == CUSTOM_TABLE:
            for key, value in sorted(dict(getattr(obj, name, None) or {}).items()):
                found.append({"name": str(key), "value": str(value), "type": "FoamCAD custom property table",
                              "reason": ""})
            continue
        if group == USER_GROUP and name.startswith("FoamCAD") and not _status(obj, name).count("Transient"):
            found.append({"name": name, "value": _text(getattr(obj, name, "")), "type": kind or "App::PropertyString",
                          "reason": ""})
            continue
        if not is_user_property(obj, name):
            continue
        if kind not in TEXT_TYPES:
            found.append({"name": name, "value": None, "type": kind,
                          "reason": "a %s cannot be written as a STEP text property" % (kind or "property of unknown type")})
            continue
        try:
            value = getattr(obj, name)
        except Exception as exc:  # noqa: BLE001
            found.append({"name": name, "value": None, "type": kind, "reason": "its value cannot be read (%s)" % exc})
            continue
        found.append({"name": name, "value": _text(value), "type": kind, "reason": ""})
    return found


def collect(objects) -> list:
    """User properties of *objects*, their groups' members and what links point at (each object once).

    ``[{"object", "product", "name", "value", "type", "reason"}]``; ``product`` is the object's Label, which is
    the product name the STEP writer gives it."""
    from ..cad.assembly_scale import is_suppressed  # noqa: PLC0415
    from .model_bodies import left_out, source_key  # noqa: PLC0415 - an object that is not written has no product to put them on

    records: list = []
    seen: set = set()

    def walk(obj):
        if obj is None or source_key(obj) in seen:
            return
        seen.add(source_key(obj))
        derived = getattr(obj, "isDerivedFrom", lambda _kind: False)
        if derived("App::DatumElement") or derived("App::Origin") or derived("App::OriginFeature"):
            return
        if derived("App::Link"):
            walk(getattr(obj, "LinkedObject", None))
            return
        for entry in user_properties(obj):
            records.append({"object": obj.Name, "product": getattr(obj, "Label", obj.Name), **entry})
        if obj.hasExtension("App::GroupExtension"):
            members(child for child in obj.Group
                    if obj.isDerivedFrom("Part::Feature") or left_out(child, linked=True) is None)

    def members(found):
        for obj in found:
            if not is_suppressed(obj):  # F-7-11: not in the file
                walk(obj)

    members(objects)
    return records


# ------------------------------------------------------------------------------------------------- Part 21 text
def encode(text: str) -> str:
    """A Part 21 string body: apostrophes and backslashes doubled, non-ASCII as \\X2\\...\\X0\\ (\\X4\\ above U+FFFF)."""
    out, wide = [], []

    def flush():
        if wide:
            if all(ord(c) <= 0xFFFF for c in wide):
                out.append("\\X2\\" + "".join("%04X" % ord(c) for c in wide) + "\\X0\\")
            else:
                out.append("\\X4\\" + "".join("%08X" % ord(c) for c in wide) + "\\X0\\")
            wide.clear()

    for ch in text:
        if 0x20 <= ord(ch) < 0x7F:
            flush()
            out.append("''" if ch == "'" else "\\\\" if ch == "\\" else ch)
        else:
            if wide and (ord(ch) > 0xFFFF) != (ord(wide[0]) > 0xFFFF):
                flush()
            wide.append(ch)
    flush()
    return "".join(out)


def decode(body: str) -> str:
    """The inverse of `encode` (also reads \\S\\ and \\X\\ forms leniently)."""
    body = re.sub(r"\\X2\\((?:[0-9A-Fa-f]{4})+)\\X0\\",
                  lambda m: "".join(chr(int(m.group(1)[i:i + 4], 16)) for i in range(0, len(m.group(1)), 4)), body)
    body = re.sub(r"\\X4\\((?:[0-9A-Fa-f]{8})+)\\X0\\",
                  lambda m: "".join(chr(int(m.group(1)[i:i + 8], 16)) for i in range(0, len(m.group(1)), 8)), body)
    return body.replace("\\\\", "\x00").replace("''", "'").replace("\x00", "\\")


_PRODUCT = re.compile(r"#(\d+)\s*=\s*PRODUCT\(\s*'((?:[^']|'')*)'", re.S)
_FORMATION = re.compile(r"#(\d+)\s*=\s*PRODUCT_DEFINITION_FORMATION(?:_WITH_SPECIFIED_SOURCE)?\(\s*'[^']*'\s*,\s*'[^']*'\s*,\s*#(\d+)")
_DEFINITION = re.compile(r"#(\d+)\s*=\s*PRODUCT_DEFINITION\(\s*'[^']*'\s*,\s*'[^']*'\s*,\s*#(\d+)")


def product_definitions(text: str) -> dict:
    """``{product name: [PRODUCT_DEFINITION entity numbers]}`` read from the file's own entities."""
    products = {int(n): decode(name) for n, name in _PRODUCT.findall(text)}
    formation = {int(n): int(p) for n, p in _FORMATION.findall(text)}
    out: dict = {}
    for number, form in _DEFINITION.findall(text):
        name = products.get(formation.get(int(form), -1))
        if name is not None:
            out.setdefault(name, []).append(int(number))
    return out


def read_properties(text: str) -> dict:
    """``{product name: {property name: value}}`` of the FoamCAD user properties in a STEP file's text."""
    names = {number: name for name, numbers in product_definitions(text).items() for number in numbers}
    items = {}
    for number, name, value in re.findall(
            r"#(\d+)\s*=\s*DESCRIPTIVE_REPRESENTATION_ITEM\(\s*'((?:[^']|'')*)'\s*,\s*'((?:[^']|'')*)'\s*\)", text, re.S):
        items[int(number)] = (decode(name), decode(value))
    reps = {int(n): [int(i) for i in re.findall(r"#(\d+)", members)]
            for n, members in re.findall(r"#(\d+)\s*=\s*REPRESENTATION\(\s*'[^']*'\s*,\s*\(([^)]*)\)", text)}
    link = {int(rep): int(prop) for prop, rep in
            re.findall(r"PROPERTY_DEFINITION_REPRESENTATION\(\s*#(\d+)\s*,\s*#(\d+)\s*\)", text)}
    out: dict = {}
    for number, label, target in re.findall(
            r"#(\d+)\s*=\s*PROPERTY_DEFINITION\(\s*'((?:[^']|'')*)'\s*,\s*'%s'\s*,\s*#(\d+)\s*\)" % re.escape(DESCRIPTION), text):
        product = names.get(int(target))
        if product is None:
            continue
        for rep, prop in link.items():
            if prop == int(number):
                for item in reps.get(rep, ()):
                    if item in items:
                        out.setdefault(product, {})[items[item][0]] = items[item][1]
    return out


def embed(path: str, records: list) -> list:
    """Write the text-valued *records* into the STEP file at *path*; returns *records* with ``carried`` (bool) and,
    for a loss, ``reason`` set. The file is only rewritten when at least one property is carried."""
    with open(path, encoding="latin-1") as handle:
        text = handle.read()
    definitions = product_definitions(text)
    last = max([int(n) for n in re.findall(r"^#(\d+)\s*=", text, re.M)] or [0])
    context = None
    lines: list = []
    result: list = []
    for record in records:
        record = dict(record, carried=False)
        result.append(record)
        if record.get("value") is None:
            continue
        found = definitions.get(record["product"], [])
        if len(found) != 1:
            record["reason"] = ("the file has no product named %r" % record["product"] if not found else
                                "%d products in the file are named %r, so the property cannot be attached to one"
                                % (len(found), record["product"]))
            continue
        if context is None:
            last += 1
            context = last
            lines.append("#%d = REPRESENTATION_CONTEXT('FoamCAD user properties','text');" % context)
        a, b, c, d = last + 1, last + 2, last + 3, last + 4
        last = d
        name, value = encode(record["name"]), encode(record["value"])
        lines.append("#%d = PROPERTY_DEFINITION('%s','%s',#%d);" % (a, name, DESCRIPTION, found[0]))
        lines.append("#%d = PROPERTY_DEFINITION_REPRESENTATION(#%d,#%d);" % (b, a, c))
        lines.append("#%d = REPRESENTATION('FoamCAD user properties',(#%d),#%d);" % (c, d, context))
        lines.append("#%d = DESCRIPTIVE_REPRESENTATION_ITEM('%s','%s');" % (d, name, value))
        record["carried"] = True
    if lines:
        head, sep, tail = text.rpartition("ENDSEC;")
        if not sep:
            for record in result:
                if record["carried"]:
                    record["carried"], record["reason"] = False, "the file has no DATA section end to extend"
            return result
        with open(path, "w", encoding="latin-1", newline="") as handle:
            handle.write(head + "\n".join(lines) + "\n" + sep + tail)
    return result


def summary(records: list) -> dict:
    """The receipt block: ``{"carried": [...], "not_carried": [...]}`` (object, name, value / reason, type)."""
    carried = [{"object": r["object"], "product": r["product"], "name": r["name"], "value": r["value"],
                "type": r["type"]} for r in records if r.get("carried")]
    lost = [{"object": r["object"], "product": r["product"], "name": r["name"], "type": r["type"],
             "reason": r.get("reason") or "not written"} for r in records if not r.get("carried")]
    return {"carried": carried, "not_carried": lost}
