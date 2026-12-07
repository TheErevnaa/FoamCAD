# SPDX-License-Identifier: LGPL-2.1-or-later
"""Content digests for replica verification (P2-DES section 2, "Hashes").

* Fast path: compare `ChangeSeq` only.
* Verify path: a sha256 per object, then one root digest over `(id, digest)` pairs sorted by id.
  - non-shape properties: `(name, type, sha256 of every entry of dumpPropertyContent(Compression=0))`;
  - shape properties: a canonical signature (OCCT identity, hash and BREP text do not survive a transfer,
    probe 1c): sub-shape counts, volume / area / centre of mass to 9 significant digits, bounding box,
    and the sha256 of the element-map text.

`FoamApp` objects are only touched by `object_digest` / `document_digests`; everything else is pure.
"""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from typing import Any, Iterable, Mapping

SHAPE_PROPERTY_TYPES = frozenset({"Part::PropertyPartShape"})
#: Properties whose value legitimately differs between a document and its transferred copy (P2-CPP notes 3, 4).
IGNORED_PROPERTIES = frozenset({"AttacherEngine", "_ElementMapVersion"})
_SIG = "%.9g"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _q(value: float) -> str:
    """9 significant digits: equal for two copies of one shape, blind to float noise below 1e-9 relative."""
    return _SIG % (0.0 if abs(value) < 1e-12 else value)


def shape_signature(shape: Any) -> str:
    """Canonical signature of a Part shape, as text."""
    if shape.isNull():
        return "null"
    parts = [shape.ShapeType]
    for kind in ("Solids", "Shells", "Faces", "Wires", "Edges", "Vertexes"):
        parts.append(str(len(getattr(shape, kind))))
    for kind in ("Volume", "Area"):
        parts.append(_q(float(getattr(shape, kind, 0.0))))
    try:
        c = shape.CenterOfMass
        parts.extend(_q(v) for v in (c.x, c.y, c.z))
    except Exception:  # a compound of vertices / empty compound has no centre of mass
        parts.append("nocom")
    b = shape.BoundBox
    parts.extend(_q(v) for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax))
    return "|".join(parts)


_POSTFIX = re.compile(rb"^\d+ PostfixCount", re.M)
_ELEMENT_MAP = re.compile(rb"^ElementMap (\d+) \d+ (\d+)", re.M)


def normalise_map_text(data: bytes) -> bytes:
    """Blank the two numbers of an element-map header that depend on how the file was written
    (hasher table position: `1 PostfixCount` vs `0 PostfixCount`, `ElementMap 1 1 2` vs `ElementMap 1 0 2`
    for the same sketch before and after a saveCopy / open, probe digest_sketch_probe). The names are kept.

    BUG-3757: a name entry's string-hasher bookkeeping is dropped too. ElementMap::save writes a name as
    `$name` when its own string id is marked and `;name` when not, then `.sid` for each further marked id; which
    ids are marked depends on the save that marked them, not on the shape. On the pavilion (a file of an older
    topology version) every OuterSolid entry read `$#2:1.6` in the master and `;#2:1.6` in its snapshot copy, so
    the copy never verified and the warmer re-made it every turn on four workers."""
    data = _ELEMENT_MAP.sub(lambda m: b"ElementMap " + m.group(1) + b" * " + m.group(2), _POSTFIX.sub(b"PostfixCount", data))
    return b"\n".join(_names_without_ids(line) for line in data.split(b"\n"))


def _names_without_ids(line: bytes) -> bytes:
    """A line of element names (`:a.b.p[.sid]* ;n.p[.sid]* $n.p[.sid]* 0`) with `$` read as `;` and no sids."""
    if line[:1] not in (b":", b";", b"$") or not line.endswith(b" 0"):  # not the postfix table
        return line
    out = []
    for token in line.split(b" "):
        if token[:1] in (b";", b"$"):
            parts = token[1:].split(b".")
            token = b";" + b".".join(parts[:2])
        elif token[:1] == b":":
            token = b".".join(token.split(b".")[:3])
        out.append(token)
    return b" ".join(out)


def _zip_entries(blob: bytes) -> list[tuple[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        return [(info.filename, z.read(info.filename)) for info in sorted(z.infolist(), key=lambda i: i.filename)]


def _strip_owner(entry: str, owner: str) -> str:
    prefix = owner + "."
    return entry[len(prefix):] if entry.startswith(prefix) else entry


def property_digest(obj: Any, prop: str) -> str:
    """sha256 over (name, type, content) of one property; shapes use the canonical signature."""
    type_id = obj.getTypeIdOfProperty(prop)
    h = hashlib.sha256()
    h.update(f"{prop}\0{type_id}\0".encode())
    blob = bytes(obj.dumpPropertyContent(prop, Compression=0))
    entries = _zip_entries(blob)
    if type_id in SHAPE_PROPERTY_TYPES:
        h.update(shape_signature(getattr(obj, prop)).encode())
        for name, data in entries:
            if name.endswith(".Map.txt"):
                h.update(b"\0map\0" + sha256(normalise_map_text(data)).encode())
    else:
        for name, data in entries:
            h.update(b"\0" + _strip_owner(name, obj.Name).encode() + b"\0" + sha256(data).encode())
    return h.hexdigest()


def object_digest(obj: Any) -> str:
    """Identity (id, name, type) plus every property, in name order."""
    h = hashlib.sha256()
    h.update(f"{obj.ID}\0{obj.Name}\0{obj.TypeId}\0".encode())
    for prop in sorted(p for p in obj.PropertiesList if p not in IGNORED_PROPERTIES):
        h.update(prop.encode() + b"=" + property_digest(obj, prop).encode() + b"\n")
    return h.hexdigest()


def document_digests(doc: Any) -> dict[int, str]:
    return {int(obj.ID): object_digest(obj) for obj in doc.Objects}


def root_digest(digests: Mapping[int, str]) -> str:
    """sha256 over `(id, digest)` pairs sorted by id."""
    h = hashlib.sha256()
    for key in sorted(digests):
        h.update(f"{key}:{digests[key]}\n".encode())
    return h.hexdigest()


def differing(a: Mapping[int, str], b: Mapping[int, str]) -> list[int]:
    """Object ids whose digest differs, or that exist on one side only, sorted."""
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def document_root_digest(doc: Any) -> str:
    return root_digest(document_digests(doc))


def combine(items: Iterable[tuple[int, str]]) -> str:
    return root_digest(dict(items))
