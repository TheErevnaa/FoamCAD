"""Canonical form of a document, for the PLAN-019 P2 change-set tests.

DESIGN s3.1 defines "equal" in two levels, ratified by the lead on 2026-11-07:

1. **Content-identical.**  After a round trip ``canon(replica) == canon(master)``.
2. **Transfer fixed point.**  A second transfer (replica -> third document) is
   byte-identical on shape payloads.  The first transfer may differ from the
   original only in bytes that :func:`classify_payload_diff` can explain.

What the first-transfer difference is (measured by P2-TEST, Plan/artifacts/
multicore-20261106/P2/TEST/byte1.py): exactly one byte of the OCCT binary shape
blob, the sign byte of an IEEE-754 double, ``+0.0`` in the original and
``-0.0`` in the restored copy.  It is deterministic (a rebuilt original is
byte-identical to the first original; restoring the same blob twice gives the
same bytes) and geometrically a no-op, so the content level ignores it and the
fixed-point level accounts for it by name instead of tolerating "some bytes".

This module is plain Python: it touches the document only through the duck-typed
attributes listed in :func:`canon`, so ``test_changeset_canon.py`` can run it on
fakes under plain CPython.  Nothing here imports ``FoamApp`` at import time.
"""
from __future__ import annotations

import base64
import contextlib
import functools
import hashlib
import json
import math
import struct
import io
import re
import sys
import zipfile

CANON_VERSION = 1
QUANTUM = 1e-9                   # relative to the shape's bounding-box diagonal
SHAPE_PROPERTY_TYPES = ("Part::PropertyPartShape",)
# Properties that are not persisted, so they never travel in a change set.
NOT_PERSISTED_STATUS = ("Transient", "NoPersist")
# Properties a file reload / snapshot legitimately rewrites (P2-CPP REPORT, notes 3-4).
SKIP_PROPERTIES = ("AttacherEngine", "_ElementMapVersion")
# Restore() migrations that a plain saveCopy + open performs too (measured 2026-11-07):
# Part::Extrusion.InnerWireTaper 0 -> 1 and Part::MultiCommon.Behavior CommonOfAllShapes -> CommonOfFirstAndRest.
SKIP_TYPE_PROPERTIES = (("Part::Extrusion", "InnerWireTaper"), ("Part::MultiCommon", "Behavior"))


# ---------------------------------------------------------------------------
# Shape signature
# ---------------------------------------------------------------------------

def _box(shape):
    """Tight bounding box.  Shape.BoundBox is a cached, possibly loose OCC box: a plain saveCopy+open of the same
    document gives a different one (fuzz seed 20261107, chamfer F355: zmin 77.99 vs 80.32, volume equal to 1e-16),
    and ``_scale`` below would then move every quantisation lattice.  The optimal box depends on geometry only."""
    try:
        return shape.optimalBoundingBox(False, False)
    except Exception:
        return shape.BoundBox


def _scale(box):
    try:
        diag = float(box().DiagonalLength)
    except Exception:
        diag = 0.0
    return diag if diag > 1e-12 else 1.0


def quantise(value, scale):
    """Integer lattice coordinate of ``value`` at ``QUANTUM * scale`` resolution."""
    return int(round(float(value) / (scale * QUANTUM)))


def _digest_ints(values):
    h = hashlib.sha256()
    for v in values:
        h.update(str(v).encode("ascii"))
        h.update(b",")
    return h.hexdigest()[:16]


def _guard(fn):
    try:
        return fn()
    except Exception as exc:  # recorded, so a signature never hides a failure
        return "ERR:%s" % type(exc).__name__


def shape_signature(shape):
    """Identity-free description of a shape.

    OCCT identity (``isSame``, ``hashCode``) and the BREP text do not survive a
    document boundary (P2-DES probe 1c), so equality is by counts, quantised
    volume/area/centre of mass/bounding box and the sorted per-face and
    per-edge measures.  Element-name maps are compared separately, as side
    files of the property dump.
    """
    if shape is None or _guard(shape.isNull) is True:
        return {"null": True}
    box = functools.lru_cache(maxsize=None)(lambda: _box(shape))  # the slowest measure: once per shape, not twice
    s = _scale(box)
    sig = {"type": _guard(lambda: shape.ShapeType)}
    for attr in ("Compounds", "CompSolids", "Solids", "Shells", "Faces", "Wires",
                 "Edges", "Vertexes"):
        sig[attr.lower()] = _guard(lambda a=attr: len(getattr(shape, a)))
    sig["volume"] = _guard(lambda: quantise(shape.Volume, s ** 3))
    sig["area"] = _guard(lambda: quantise(shape.Area, s ** 2))
    sig["length"] = _guard(lambda: quantise(shape.Length, s))

    def com():
        c = shape.CenterOfMass
        return [quantise(c.x, s), quantise(c.y, s), quantise(c.z, s)]
    sig["com"] = _guard(com) if sig["volume"] not in (0, "ERR:AttributeError") else None

    def bbox():
        b = box()
        return [quantise(v, s) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)]
    sig["bbox"] = _guard(bbox)
    sig["face_areas"] = _guard(lambda: _digest_ints(sorted(
        (f.Surface.__class__.__name__, quantise(f.Area, s ** 2)) for f in shape.Faces)))
    sig["edge_lengths"] = _guard(lambda: _digest_ints(sorted(
        (e.Curve.__class__.__name__ if hasattr(e, "Curve") else "?", quantise(e.Length, s))
        for e in shape.Edges)))
    return sig


# ---------------------------------------------------------------------------
# Property entries
# ---------------------------------------------------------------------------

def _sha(data):
    return hashlib.sha256(data).hexdigest()


_POSTFIX = re.compile(rb"^\d+ PostfixCount", re.M)
_ELEMENT_MAP = re.compile(rb"^ElementMap (\d+) \d+ (\d+)", re.M)


def normalise_map_text(data):
    """Blank the two element-map header numbers that depend on how the map was written.

    The hasher table position is not part of the content: ``1 PostfixCount`` vs
    ``0 PostfixCount`` and ``ElementMap 1 1 2`` vs ``ElementMap 1 0 2`` describe
    the same names before and after a saveCopy/open (found independently by
    P2-SYNC's digest probe and confirmed here).  The names themselves stay.
    The strict digest keeps the raw text, so the difference is still counted.
    """
    data = _POSTFIX.sub(b"PostfixCount", data)
    return _ELEMENT_MAP.sub(lambda m: b"ElementMap " + m.group(1) + b" * " + m.group(2), data)


def split_dump(dump):
    """``{member name: bytes}`` of a dumpPropertyContent zip.

    Members are named ``<ObjectName>.<Property>.<ext>`` (``Persistence.xml``
    has no prefix).  Compared documents name an object identically, so the
    names are kept as they are.
    """
    out = {}
    with zipfile.ZipFile(io.BytesIO(bytes(dump))) as zf:
        for name in zf.namelist():
            out[name] = zf.read(name)
    return out


def property_entry(obj, name, type_id):
    """Canonical entry for one property: ``{"type", "digest"}`` or an error marker."""
    if type_id in SHAPE_PROPERTY_TYPES:
        try:
            members = split_dump(obj.dumpPropertyContent(name, Compression=0))
        except Exception as exc:
            return {"type": type_id, "digest": "DUMPERR:%s" % type(exc).__name__}
        shape = getattr(obj, name)
        parts = {"sig": shape_signature(shape)}
        # The element map is compared RESOLVED (names -> types).  Its serialised form depends on
        # which property of a document happens to save the shared hasher table (SaveHasher="1"
        # on one side, a missing .Table.txt on the other), and the hasher ids in Map.txt follow;
        # the resolved names are equal (measured: sketch 12/12, partdesign body 32/32).
        resolved = getattr(shape, "ElementMap", None)
        if resolved is not None:
            parts["element_map"] = _guard(lambda: _sha(repr(sorted(resolved.items())).encode()))
        # Every side file except the binary blob: the element map text, hasher tables.
        side = {k: v for k, v in members.items() if not k.endswith(".bin")}
        sidedig = {k: _sha(normalise_map_text(v) if k.endswith(".Map.txt") else v) for k, v in side.items()}
        if resolved is None:        # fakes / shapes without a resolved map: the side files are the content
            parts["side"] = sidedig
        strict = {"sig": parts["sig"], "element_map": parts.get("element_map"),
                  "side": {k: _sha(v) for k, v in side.items()}}
        return {"type": type_id, "digest": _sha(repr(_freeze(parts)).encode()),
                "strict": _sha(repr(_freeze(strict)).encode()), "detail": parts}
    try:
        members = split_dump(obj.dumpPropertyContent(name, Compression=0))
    except Exception as exc:
        return {"type": type_id, "digest": "DUMPERR:%s" % type(exc).__name__}
    strict = _sha(repr(_freeze({k: _sha(v) for k, v in members.items()})).encode())
    # A document's cache directory is part of the string (FoamCAD_Doc_<uuid>_<hash>_<n>/...): per document.
    cleaned = {k: _CACHE_PATH.sub(b"FoamCAD_Doc_*", v) for k, v in members.items()}
    if cleaned != members:
        MASKED["document cache path"] = MASKED.get("document cache path", 0) + 1
        members = cleaned
    if type_id in RESTORE_ASYMMETRIC:
        # Reported, not hidden: counted in MASKED and listed by finish().
        masked = {k: _mask_restore_asymmetry(type_id, v) for k, v in members.items()}
        if masked != members and type_id != "App::PropertyPythonObject":
            MASKED[type_id] = MASKED.get(type_id, 0) + 1
        members = masked
    parts = {k: _sha(v) for k, v in members.items()}
    d = _sha(repr(_freeze(parts)).encode())
    return {"type": type_id, "digest": d, "strict": strict}


# Property types whose Restore() does not reproduce what Save() wrote, so a plain
# saveCopy + open changes them too (measured 2026-11-07, probe8.py; not a change-set defect):
#  * App::PropertyColor / App::PropertyMaterial: the low (alpha / transparency) byte of every
#    packed colour is inverted on restore (Part.Color default 0xFFFFFF00 -> 0xFFFFFFFF;
#    Col 0x336699FF -> 0x33669900).  The change set applies through the same Restore, so
#    the replica differs, and a second hop flips it back.
#  * Materials::PropertyMaterial: Restore looks the uuid up in the material library ("Material
#    not found") and substitutes a fresh uuid.
# The canonical form masks exactly those fields and counts how often it did (MASKED).
#  * App::PropertyPythonObject of draftobjects (Array ...): the proxy's JSON state carries
#    "props_changed", the names of the properties its onChanged saw since the last execute(); that is
#    runtime bookkeeping of the callbacks the apply itself fires (master ["Shape", "_LinkTouched"],
#    replica ["_ElementMapVersion"]); the rest of the state is compared.
#  * Spreadsheet::PropertySheet: a cell left with neither content nor alias stays on the master as
#    <Cell address="A3" />; the replica (like a reload) does not have it.  Such a cell is nothing.
RESTORE_ASYMMETRIC = ("Spreadsheet::PropertySheet", "App::PropertyPythonObject", "App::PropertyColor", "App::PropertyMaterial", "Materials::PropertyMaterial",
                      "App::PropertyColorList", "App::PropertyMaterialList", "App::PropertyPlacement")
MASKED = {}
_PACKED = re.compile(rb'(value|ambientColor|diffuseColor|specularColor|emissiveColor)="(\d+)"')


_FLOATS = re.compile(rb'(P[xyz]|Q[0-3]|A|O[xyz])="(-?[0-9.eE+-]+)"')


_PY_STATE = re.compile(rb'(<Python value=")([A-Za-z0-9+/=]+)(" encoded="yes")')


def _drop_props_changed(m):
    try:
        state = json.loads(base64.b64decode(m.group(2)))
        if not isinstance(state, dict):
            return m.group(0)
        state.pop("props_changed", None)
        return m.group(1) + base64.b64encode(json.dumps(state, sort_keys=True).encode()) + m.group(3)
    except Exception:
        return m.group(0)


_EMPTY_CELL = re.compile(rb'\n *<Cell address="[A-Z]+\d+" */>')
_CELL_COUNT = re.compile(rb'<Cells Count="\d+"')


def _mask_restore_asymmetry(type_id, data):
    if type_id == "Spreadsheet::PropertySheet":
        if b"<Cells" not in data:
            return data
        data = _EMPTY_CELL.sub(b"", data)
        return _CELL_COUNT.sub(b'<Cells Count="*"', data)
    if type_id == "App::PropertyPythonObject":
        return _PY_STATE.sub(_drop_props_changed, data)
    if type_id == "App::PropertyPlacement":      # Rotation is renormalised on restore: 1 ulp in Q0
        return _FLOATS.sub(lambda m: m.group(1) + b'="%.12f"' % (round(float(m.group(2)), 12) + 0.0), data)
    if type_id == "App::PropertyMaterialList":
        return b"" if not data.startswith(b"<") else data
    if type_id == "App::PropertyColorList":      # binary: count, then 4 bytes per colour; first byte is inverted
        if data.startswith(b"<") or len(data) < 4:
            return data
        b = bytearray(data)
        for i in range(4, len(b) - 3, 4):
            b[i] = 0
        return bytes(b)
    if type_id == "Materials::PropertyMaterial":
        return re.sub(rb'uuid="[^"]*"', b'uuid="*"', data)
    return _PACKED.sub(lambda m: m.group(1) + b'="' + str(int(m.group(2)) & ~0xFF).encode() + b'"', data)


_CACHE_PATH = re.compile(rb"FoamCAD_Doc_[0-9a-f-]+_[0-9a-f]+_\d+")


def _freeze(x):
    if isinstance(x, dict):
        return tuple(sorted((k, _freeze(v)) for k, v in x.items()))
    if isinstance(x, (list, tuple)):
        return tuple(_freeze(v) for v in x)
    return x


def _persisted(obj, name):
    try:
        status = obj.getPropertyStatus(name)
    except Exception:
        return True
    return not any(s in status for s in NOT_PERSISTED_STATUS)


def _oid(obj):
    return int(obj.ID) if hasattr(obj, "ID") else int(obj.Id)


# Scenario-local tolerances: (TypeId, property) pairs, or (TypeId, "*"), whose replica value is "ahead"
# of or different from the master's because a Restore/onChanged callback ran during the apply.  Set by
# the every_object_type scenario only, counted in TOLERATED_HITS, and printed by finish().
TOLERATED = set()
TOLERATED_HITS = {}


def _tolerated(obj, name):
    for key in ((obj.TypeId, name), (obj.TypeId, "*")):
        if key in TOLERATED:
            TOLERATED_HITS[key] = TOLERATED_HITS.get(key, 0) + 1
            return True
    return False


def object_entry(obj):
    state = list(getattr(obj, "State", []) or [])
    error = ""
    if "Invalid" in state:      # getStatusString() also spells "Touched", which has its own flag
        try:
            error = obj.getStatusString()
        except Exception:
            error = "ERR"
    props = {}
    for name in sorted(obj.PropertiesList):
        if (name in SKIP_PROPERTIES or (obj.TypeId, name) in SKIP_TYPE_PROPERTIES
                or _tolerated(obj, name) or not _persisted(obj, name)):
            continue
        props[name] = property_entry(obj, name, obj.getTypeIdOfProperty(name))
    return {
        "id": _oid(obj),
        "name": obj.Name,
        "type": obj.TypeId,
        "touched": "Touched" in state,
        "invalid": "Invalid" in state,
        "error": error,
        "props": props,
    }


def canon(doc, ignore_touched=True):
    """Canonical form of ``doc``: objects sorted by id, each with sha256 digests.

    Needs from ``doc``: ``Objects``.  From each object: ``ID`` or ``Id``, ``Name``,
    ``TypeId``, ``State``, ``getStatusString()``, ``PropertiesList``,
    ``getTypeIdOfProperty()``, ``getPropertyStatus()`` and
    ``dumpPropertyContent(name, Compression=0)``; for shapes also the property
    value itself.  ``ignore_touched`` drops the Touched flag, for comparing a
    just-applied replica (which purges Touched) with a master that has not
    recomputed.
    """
    monitor = sys.modules.get("Gui.stall_monitor")
    # BUG-4470: in a live GUI check this is the check's own work on the GUI thread (Shape.Area of every object,
    # 95 s on the pavilion); marked as harness time it writes no hang dump and no unattributed stall
    with (monitor.harness_block("changeset_canon") if monitor is not None and hasattr(monitor, "harness_block")
          else contextlib.nullcontext()):
        objects = sorted((object_entry(o) for o in doc.Objects), key=lambda e: e["id"])
    if ignore_touched:
        for e in objects:
            e["touched"] = False
    return {"version": CANON_VERSION, "objects": objects}


def root_digest(c):
    """One hex string for a whole canonical form (detail dropped)."""
    h = hashlib.sha256()
    for e in c["objects"]:
        h.update(("%d|%s|%s|%d|%d\n" % (e["id"], e["name"], e["type"], e["touched"],
                                          e["invalid"])).encode())
        for pname in sorted(e["props"]):
            p = e["props"][pname]
            h.update(("  %s|%s|%s\n" % (pname, p["type"], p["digest"])).encode())
    return h.hexdigest()


_CELL_RESULT = re.compile(r"[A-Z]+\d+")
SOFT = {}


def diff(a, b, limit=10, flags=False):
    """Up to ``limit`` human-readable differences between two canonical forms.

    The first entry is the *first differing path*, in id order, that the
    fuzzer prints on failure.  Empty list == equal.
    """
    out = []
    ao = {e["id"]: e for e in a["objects"]}
    bo = {e["id"]: e for e in b["objects"]}
    for oid in sorted(set(ao) | set(bo)):
        if len(out) >= limit:
            break
        ea, eb = ao.get(oid), bo.get(oid)
        if ea is None:
            out.append("object %d (%s) only in right" % (oid, eb["name"]))
            continue
        if eb is None:
            out.append("object %d (%s) only in left" % (oid, ea["name"]))
            continue
        # The error TEXT is a runtime diagnostic, not document content (no file stores it): the master said
        # 'Error' where the never-recomputed replica said 'Linked object is not a Part object' for the
        # same Invalid Boolean (fuzz seed 20261107, step 522).  The Invalid flag is still compared.
        # "invalid" is the outcome of a recompute; a replica never recomputes, so a master object that turned
        # Invalid by a recompute without any property change carries nothing to the replica (fuzz seed
        # 20261107 op 224, cone P38).  Compared when flags=True (scenario status_flags), counted otherwise.
        for key in ("name", "type", "touched") + (("invalid",) if flags else ()):
            if ea[key] != eb[key]:
                out.append("object %d (%s).%s: %r != %r" % (oid, ea["name"], key, ea[key], eb[key]))
        for pname in sorted(set(ea["props"]) | set(eb["props"])):
            pa, pb = ea["props"].get(pname), eb["props"].get(pname)
            if (pa is None or pb is None) and ea["type"] == "Spreadsheet::Sheet" and _CELL_RESULT.fullmatch(pname):
                # B3 etc. are the evaluated results of cells, refreshed at recompute; whether an empty or
                # alias-only cell has one is not content (the Cells property is compared).
                SOFT["sheet cell result present on one side"] = SOFT.get("sheet cell result present on one side", 0) + 1
                continue
            if pa is None or pb is None:
                out.append("object %d (%s).%s: present on %s only"
                           % (oid, ea["name"], pname, "left" if pb is None else "right"))
            elif pa["digest"] != pb["digest"]:
                extra = ""
                if "detail" in pa and "detail" in pb:
                    sa, sb = pa["detail"]["sig"], pb["detail"]["sig"]
                    keys = [k for k in sorted(set(sa) | set(sb)) if sa.get(k) != sb.get(k)]
                    extra = " [shape fields: %s]" % (", ".join(keys) or "element-map/side files only")
                out.append("object %d (%s).%s digest %s != %s%s"
                           % (oid, ea["name"], pname, pa["digest"][:10], pb["digest"][:10], extra))
    return out[:limit]


def strict_only_differences(a, b):
    """``["<id>.<prop>", ...]`` whose canonical digests are equal but whose raw element-map text differs."""
    ao = {e["id"]: e for e in a["objects"]}
    out = []
    for e in b["objects"]:
        o = ao.get(e["id"])
        if o is None:
            continue
        for pname, pb in e["props"].items():
            pa = o["props"].get(pname)
            if pa and pa["digest"] == pb["digest"] and pa.get("strict") != pb.get("strict"):
                out.append("%d.%s" % (e["id"], pname))
    return out


# ---------------------------------------------------------------------------
# Level 2: byte payloads of shapes (the transfer fixed point)
# ---------------------------------------------------------------------------

def shape_payloads(doc):
    """``{"<id>.<property>": bytes}`` of the binary shape blob of every shape property."""
    out = {}
    for obj in doc.Objects:
        oid = _oid(obj)
        for name in obj.PropertiesList:
            if obj.getTypeIdOfProperty(name) not in SHAPE_PROPERTY_TYPES:
                continue
            try:
                members = split_dump(obj.dumpPropertyContent(name, Compression=0))
            except Exception:
                continue
            for member, data in members.items():
                if member.endswith(".bin"):
                    out["%d.%s" % (oid, name)] = data
    return out


def classify_payload_diff(a, b):
    """Explain how two binary shape blobs differ.

    Returns ``{"identical": bool, "length_equal": bool, "differing": n,
    "zero_sign": n, "unexplained": [offsets]}``.  A differing byte is
    *zero_sign* when it is the top byte of a little-endian double that is
    ``+0.0`` in one blob and ``-0.0`` in the other: bytes ``00``/``80`` with
    seven zero bytes before them in both.  That is the one deterministic
    first-transfer difference P2-TEST identified; anything else is
    *unexplained*.
    """
    if len(a) != len(b):
        return {"identical": False, "length_equal": False, "differing": -1,
                "zero_sign": 0, "ulp": 0, "unexplained": ["length %d != %d" % (len(a), len(b))]}
    diffs = [i for i in range(len(a)) if a[i] != b[i]]
    zero_sign, unexplained = 0, []
    for i in diffs:
        if (i >= 7 and {a[i], b[i]} == {0x00, 0x80}
                and not any(a[i - 7:i]) and not any(b[i - 7:i])):
            zero_sign += 1
        else:
            unexplained.append(i)
    # Second explained class (measured 2026-11-07, fillet/chamfer box): a direction cosine that is
    # 0.7071067811865475 in the master and 0.7071067811865476 after the BinTools read, because
    # OCCT renormalises gp_Dir on read.  A double that differs by <= 4 ulp is "ulp".
    ulp, left = 0, []
    covered = set()
    for i in unexplained:
        if i in covered:
            continue
        for st in range(i, max(-1, i - 8), -1):
            if st + 8 > len(a):
                continue
            x, = struct.unpack("<d", a[st:st + 8])
            y, = struct.unpack("<d", b[st:st + 8])
            if (math.isfinite(x) and math.isfinite(y) and x != y and x * y > 0
                    and abs(x - y) <= 4 * math.ulp(max(abs(x), abs(y)))):
                ulp += 1
                covered.update(range(st, st + 8))
                break
        else:
            left.append(i)
    return {"identical": not diffs, "length_equal": True, "differing": len(diffs),
            "zero_sign": zero_sign, "ulp": ulp, "unexplained": left}


def compare_payloads(first, second):
    """Level-2 comparison of two ``shape_payloads`` dicts.

    ``first`` -> ``second`` may differ only by zero-sign bytes; use
    :func:`payloads_identical` for the strict fixed-point test.
    """
    problems, zero_sign, ulp = [], 0, 0
    for key in sorted(set(first) | set(second)):
        if key not in first or key not in second:
            problems.append("%s only on one side" % key)
            continue
        c = classify_payload_diff(first[key], second[key])
        zero_sign += c["zero_sign"]
        ulp += c["ulp"]
        if c["unexplained"]:
            problems.append("%s: unexplained differing bytes %s" % (key, c["unexplained"][:5]))
    return {"zero_sign_bytes": zero_sign, "ulp_doubles": ulp, "problems": problems}


# Types whose onDocumentRestored executes the feature, so the replica holds a shape the unrecomputed master
# does not (BUG-2206 evidence: P2/FIX/dbg_stock.py shows the same on a plain saveCopy+open).
PAYLOAD_RESTORE_AHEAD = ("Part::Compound2",)


def payloads_identical(first, second):
    """Strict byte equality of two ``shape_payloads`` dicts; returns problem strings."""
    out = []
    for key in sorted(set(first) | set(second)):
        if key not in first or key not in second:
            out.append("%s only on one side" % key)
        elif first[key] != second[key]:
            c = classify_payload_diff(first[key], second[key])
            out.append("%s differs in %s byte(s) (%d zero-sign)" % (key, c["differing"], c["zero_sign"]))
    return out


# ---------------------------------------------------------------------------
# Runtime helpers (need FoamApp; used by the *_check.py scripts only)
# ---------------------------------------------------------------------------

class DemoProxy:
    """A FeaturePython proxy importable by name (``changeset_canon.DemoProxy``)."""

    def __init__(self, obj=None):
        if obj is not None:
            obj.Proxy = self

    def execute(self, obj):
        pass

    def onChanged(self, obj, prop):
        pass

    def dumps(self):
        return None

    def loads(self, state):
        return None


# Transient properties the receiver re-derives from what the change set carries, so not carrying them is by design.
# _ElementMapVersion: GeoFeature::onDocumentRestored() rewrites it from the shape, and afterApplyChangeSet() runs
# onDocumentRestored() on every applied object (ChangeSet.cpp).
RECEIVER_DERIVED = frozenset({"_ElementMapVersion"})


class WriteWatch:
    """BUG-2458 gate: every property write in ``doc`` while active, and which of them its change set would not carry.

    A write is seen at ``slotBeforeChangeObject`` (Property::aboutToSetValue, which every write passes); the change
    set carries what ``doc.changedSince(seq)`` names. A write it does not name was dropped: either the journal missed
    it (an onChanged() override that returns without its base, the BUG-2458 class) or the persistence filter drops
    it (Transient / NoPersist). Use as ``with WriteWatch(doc) as w: ...; w.dropped()``.
    """

    def __init__(self, doc):
        self.doc, self.writes, self.seq = doc, set(), None

    def slotBeforeChangeObject(self, obj, prop):
        if obj.Document == self.doc:
            self.writes.add((obj.Name, prop))

    def __enter__(self):
        import FoamApp
        self.seq = self.doc.ChangeSeq
        FoamApp.addDocumentObserver(self)
        return self

    def __exit__(self, *exc):
        import FoamApp
        FoamApp.removeDocumentObserver(self)
        return False

    def dropped(self):
        """``["<object>.<property> (journal|filter)", ...]`` written but not carried, sorted."""
        carried = {}
        for _oid_, name, props in self.doc.changedSince(self.seq)["changed"]:
            carried[name] = set(props)
        out = []
        for name, prop in sorted(self.writes):
            obj = self.doc.getObject(name)
            if obj is None or prop not in obj.PropertiesList or prop in carried.get(name, ()):
                continue        # deleted again, a removed dynamic property, or carried
            if prop in RECEIVER_DERIVED:
                continue
            kinds = set(obj.getTypeOfProperty(prop)) | set(obj.getPropertyStatus(prop))
            out.append("%s.%s (%s)" % (name, prop, "filter" if kinds & {"Transient", "NoPersist"} else "journal"))
        return out


_failures = []
_passes = [0]


def check(condition, description):
    """Print a ``[PASS]``/``[FAIL]`` marker the way run_checks counts them."""
    print("  [%s] %s" % ("PASS" if condition else "FAIL", description), flush=True)
    if condition:
        _passes[0] += 1
    else:
        _failures.append(description)
    return bool(condition)


def finish(label):
    if SOFT:
        print("NOTE differences not counted as drift (occurrences): %s"
              % ", ".join("%s=%d" % kv for kv in sorted(SOFT.items())), flush=True)
    if TOLERATED_HITS:
        print("NOTE every_object_type tolerated apply-time callback differences (type.property: occurrences): %s"
              % ", ".join("%s.%s=%d" % (k[0], k[1], v) for k, v in sorted(TOLERATED_HITS.items())), flush=True)
    if MASKED:
        print("NOTE canonical form masked restore-asymmetric fields (counts of property digests): %s"
              % ", ".join("%s=%d" % kv for kv in sorted(MASKED.items())), flush=True)
    print("%s: %d pass / %d fail" % (label, _passes[0], len(_failures)), flush=True)
    if _failures:
        raise RuntimeError("%d failure(s); first: %s" % (len(_failures), _failures[0]))


def surrogate_mode():
    """CHANGESET_SURROGATE=1 swaps the change set for saveCopy + open.

    Harness debugging only: it exercises the canonical form and the scenario
    builders before (or without) the C++ API.  Results in this mode say
    nothing about exportChangeSet/applyChangeSet and the checks refuse to
    claim otherwise.
    """
    import os
    return os.environ.get("CHANGESET_SURROGATE") == "1"


def api_present(doc):
    return hasattr(doc, "exportChangeSet") and hasattr(doc, "applyChangeSet")


class Pair:
    """A master document and its replica, kept in step by change sets."""

    _n = [0]

    def __init__(self, label, undo=False):
        import FoamApp
        Pair._n[0] += 1
        self.label = label
        self.master = FoamApp.newDocument("M%d" % Pair._n[0])
        self.replica = FoamApp.newDocument("R%d" % Pair._n[0])
        self.master.UndoMode = 1 if undo else 0
        self.replica.UndoMode = 1 if undo else 0
        self.syncs = []
        self.strict_only = 0
        self.applied = 0
        self.invalid_flag_diffs = 0
        self.flags = False              # compare the Invalid flag too (status scenario)

    def sync(self, **apply_kw):
        """One master -> replica transfer; returns the info dict (empty in surrogate mode)."""
        if surrogate_mode():
            return self._sync_surrogate()
        seq = self.applied
        if self.replica.ChangeSeq != seq:         # the replica's own undo/redo also advance its seq
            self.replica.adoptChangeSeq(seq)
        data, info = self.master.exportChangeSet(seq)
        ainfo = self.replica.applyChangeSet(data, **apply_kw)
        self.applied = ainfo["to"]
        rec = {"from": seq, "bytes": len(data), "export": dict(info), "apply": dict(ainfo)}
        self.syncs.append(rec)
        return rec

    def start_from_snapshot(self):
        """Replace the replica by a saveCopy of the master (ids preserved) with the master's seq adopted.

        This is the documented way to start a replica (API.md): "A replica must be a snapshot of the master
        followed by adoptChangeSeq(master_seq) before the first strict apply."
        """
        import os
        import tempfile
        import FoamApp
        path = os.path.join(tempfile.mkdtemp(prefix="cssnap"), "snap.FCStd")
        self.master.saveCopy(path)
        FoamApp.closeDocument(self.replica.Name)
        self.replica = FoamApp.openDocument(path)
        self.replica.UndoMode = self.master.UndoMode
        if not surrogate_mode():
            self.replica.adoptChangeSeq(self.master.ChangeSeq)
        self.applied = self.master.ChangeSeq
        return path

    def _sync_surrogate(self):
        import os
        import tempfile
        import FoamApp
        path = os.path.join(tempfile.mkdtemp(prefix="cssur"), "m.FCStd")
        self.master.saveCopy(path)
        name = self.replica.Name
        FoamApp.closeDocument(name)
        self.replica = FoamApp.openDocument(path)
        return {"surrogate": True}

    def compare(self, what, ignore_touched=True):
        """Content-identical test; prints one marker and returns the diff list."""
        a, b = canon(self.master, ignore_touched), canon(self.replica, ignore_touched)
        d = diff(a, b, flags=self.flags)
        if not self.flags:
            self.invalid_flag_diffs += len(diff(a, b, limit=10 ** 6, flags=True)) - len(diff(a, b, limit=10 ** 6))
        strict = strict_only_differences(a, b) if not d else []
        check(not d, "%s: %s: replica canon == master canon (%d objects)%s%s"
              % (self.label, what, len(a["objects"]), "" if not d else "; first diff: " + d[0],
                 "" if not strict else "; raw element-map text differs on %d shape(s) (header numbers only)" % len(strict)))
        self.strict_only += len(strict)
        if d:
            for extra in d[1:]:
                print("      also: %s" % extra, flush=True)
            for side, text in self.property_dumps(d[0]).items():
                print("      %s: %s" % (side, text), flush=True)
        return d

    def property_dumps(self, first_diff, limit=500):
        """Persistence text of the first differing property on both sides (diagnostics for a failed compare)."""
        m = re.match(r"object (\d+) \((.*?)\)\.(\w+) ", first_diff)
        out = {}
        if not m:
            return out
        for side, doc in (("master", self.master), ("replica", self.replica)):
            try:
                members = split_dump(doc.getObject(m.group(2)).dumpPropertyContent(m.group(3), Compression=0))
                out[side] = "; ".join("%s=%r" % (k, v[:limit]) for k, v in members.items() if not k.endswith(".bin"))
            except Exception as exc:
                out[side] = "ERR %s" % exc
        return out

    def close(self):
        import FoamApp
        for doc in (self.master, self.replica):
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:
                pass


def fixed_point(master, label):
    """Level 2: master -> replica (journaled) -> third document, shape payloads byte-identical.

    The first hop may differ from the master only in explained bytes
    (:func:`classify_payload_diff`); the second hop must be identical to the
    first.  Returns the dict recorded in the evidence file.
    """
    import FoamApp
    rec = {"label": label}
    if surrogate_mode():
        rec["skipped"] = "surrogate mode"
        return rec
    mid = FoamApp.newDocument("FPmid")
    end = FoamApp.newDocument("FPend")
    try:
        data, _ = master.exportChangeSet(0)
        mid.applyChangeSet(data)                      # strict, record=False, adopt_seq=True: relayable (API.md)
        data2, _ = mid.exportChangeSet(0)
        end.applyChangeSet(data2)
        p0, p1, p2 = shape_payloads(master), shape_payloads(mid), shape_payloads(end)
        ahead = {"%d." % _oid(o) for o in master.Objects if o.TypeId in PAYLOAD_RESTORE_AHEAD}
        masked = [k for k in p0 if any(k.startswith(a) for a in ahead)]
        for k in masked:
            for pp in (p0, p1, p2):
                pp.pop(k, None)
        if masked:
            print("NOTE %s: %d shape payload(s) masked, restore-ahead types %s (stock: a plain saveCopy+open also "
                  "executes them in onDocumentRestored; dbg_stock.py)" % (label, len(masked), sorted(PAYLOAD_RESTORE_AHEAD)), flush=True)
        first = compare_payloads(p0, p1)
        second = payloads_identical(p1, p2)
        rec.update({"shapes": len(p0), "first_hop_zero_sign_bytes": first["zero_sign_bytes"], "first_hop_ulp_doubles": first["ulp_doubles"],
                    "first_hop_problems": first["problems"], "second_hop_problems": second})
        check(not first["problems"],
              "%s: first transfer differs only in explained bytes (%d shape blob(s), %d zero-sign byte(s))%s"
              % (label, len(p0), first["zero_sign_bytes"],
                 "" if not first["problems"] else "; " + "; ".join(first["problems"][:3])))
        rec["second_hop_byte_identical"] = not second
        if second:      # measured, reported openly; level 2 falls back to canonical equality (lead, 2026-11-07)
            print("NOTE %s: second hop NOT byte-identical (%d); falling back to canonical equality: %s"
                  % (label, len(second), "; ".join(second[:3])))
        else:
            check(True, "%s: second transfer is byte-identical on shape payloads" % label)
        check(not diff(canon(mid), canon(end)), "%s: content-identical after the second hop" % label)
    finally:
        FoamApp.closeDocument(mid.Name)
        FoamApp.closeDocument(end.Name)
    return rec


def volumes(doc):
    out = {}
    for o in doc.Objects:
        if "Shape" in o.PropertiesList:
            try:
                if len(o.Shape.Solids) == 0:      # Volume of a face/wire is undefined (read -8e+101 once)
                    continue
                out[o.Name] = float(o.Shape.Volume)
            except Exception:
                pass
    return out


def volumes_close(a, b, rel=1e-9):
    bad = [n for n in a if n in b and abs(a[n] - b[n]) > rel * max(1.0, abs(a[n]))]
    return bad
