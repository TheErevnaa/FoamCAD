# SPDX-License-Identifier: LGPL-2.1-or-later
"""IO-5 / CR-18 / Q15: Pack and Go and the missing-reference resolver.

A FoamCAD document points at another document through an ``XLink`` record in its Document.xml::

    <XLink file="parts/A.foamcad" stamp="..." name="Box"/>

``file`` is relative to the owning document (absolute when the two live on different drives) and ``name``
is the linked object. Everything here reads and rewrites those records at the archive level, so it needs
only the standard library: no FoamCAD, no document open, and the source files are never written.

* ``scan_document``       every XLink of one document (owner object, property, expected path, last-known name)
* ``missing_references``  the links whose file or object cannot be found, with the reason
* ``pack``                copy the top document and every document it links, recursively, into a target
                          folder (optionally flattened, optionally renamed) and rewrite the copied links
                          so the folder is self-contained and can be moved anywhere
* the ``DOC.*`` handlers  the facade face of the three (``DOC.PACK_AND_GO``, ``DOC.REFERENCES.QUERY``,
                          ``DOC.REFERENCES.LOCATE``); they are the only part that touches FoamCAD

A missing file does not stop a pack: it is named in the manifest (and the result) with every object that
referenced it, the link in the copy points at the place the file would have had, and the rest is packed.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from xml.sax.saxutils import escape, unescape

from ..facade.envelope import OperationArtifact
from ..support import file_stamps, open_files

MANIFEST_NAME = "pack_and_go_manifest.json"
DOCUMENT_XML = "Document.xml"
#: A Document.xml larger than this is not parsed (it would be a hostile or corrupt archive).
MAX_DOCUMENT_XML = 1 << 30

_XLINK_ATTR = re.compile(r'(<XLink\w*\b[^>]*?\sfile=")([^"]*)(")')
#: N9-17: the hidden string property that holds a document's layout links (layout_model.LINKS_PROPERTY)
_LAYOUT_LINKS = re.compile(r'(<Property name="FoamCADLayoutLinks"[^>]*>\s*<String value=")([^"]*)(")')
_DRIVE = re.compile(r"^[A-Za-z]:")


class PackError(Exception):
    """A refusal with an actionable message; nothing has been written."""


@dataclass
class LinkRecord:
    owner: str
    prop: str
    name: str
    file: str
    resolved: str


@dataclass
class DocScan:
    path: str
    readable: bool = False
    error: str = ""
    links: list[LinkRecord] = field(default_factory=list)
    objects: set[str] = field(default_factory=set)
    #: N9-17: published-interface (layout) links this document consumes: (local name, absolute source file)
    layout: list[tuple[str, str]] = field(default_factory=list)


# ------------------------------------------------------------------ configurations (BUG-720)

#: The document-level property FoamCAD keeps its metadata (and the parameter registry with the part
#: configurations) in; see foamcad.revision.persistence.DOCUMENT_PROPERTY.
_METADATA_PROPERTY = "FoamCADMetadata"


def _metadata(path) -> dict | None:
    """The FoamCAD metadata of a saved document, or None (no metadata, unreadable, not JSON)."""
    try:
        data = _read_document_xml(str(path))
        head = data[:4096].upper()
        if b"<!DOCTYPE" in head or b"<!ENTITY" in data.upper()[:65536]:
            return None
        root = ET.fromstring(data)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, ET.ParseError):
        return None
    props = root.find("Properties")
    if props is None:
        return None
    for prop in props.findall("Property"):
        if prop.get("name") == _METADATA_PROPERTY:
            node = prop.find("String")
            try:
                return json.loads(node.get("value") or "") if node is not None else None
            except ValueError:
                return None
    return None


def scan_configurations(path, objects=None) -> dict:
    """The part configurations stored in a saved document, each checked against the document itself.

    ``objects`` (names of the document's objects) enables the suppressed-feature check. A configuration
    problem is a statement about a file that would not switch cleanly once opened: a value for a
    parameter the document does not register, a value outside its range, a suppressed feature that is
    not in the document, or an active configuration that does not exist.
    """
    meta = _metadata(path) or {}
    registry = meta.get("parameters") or {}
    params = {p.get("export_name"): p for p in registry.get("parameters", ())}
    rows = []
    problems: list[str] = []
    names = [c.get("name", "") for c in registry.get("configurations", ())]
    for config in registry.get("configurations", ()):
        found: list[str] = []
        label = config.get("name", "")
        for key, value in sorted((config.get("values") or {}).items()):
            param = params.get(key)
            if param is None:
                found.append("configuration %r sets %r, which is not a registered parameter" % (label, key))
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if param.get("minimum") is not None and value < param["minimum"]:
                    found.append("configuration %r: %s = %g is below its minimum %g"
                                 % (label, key, value, param["minimum"]))
                if param.get("maximum") is not None and value > param["maximum"]:
                    found.append("configuration %r: %s = %g is above its maximum %g"
                                 % (label, key, value, param["maximum"]))
        if objects is not None:
            for feature in config.get("suppressed", ()):
                if feature not in objects:
                    found.append("configuration %r suppresses %r, which is not in the document"
                                 % (label, feature))
        rows.append({"name": label, "values": len(config.get("values") or {}),
                     "suppressed": list(config.get("suppressed", ())), "problems": found})
        problems.extend(found)
    active = str(registry.get("active_configuration", ""))
    if active and active not in names:
        problems.append("the active configuration %r does not exist" % active)
    return {"present": bool(registry), "parameters": len(params), "active": active,
            "configurations": rows, "problems": problems}


def _config_signature(scan: dict) -> list:
    return [(c["name"], c["values"], c["suppressed"]) for c in scan["configurations"]] + [scan["active"]]


# ------------------------------------------------------------------ reading


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _resolve(owner_path: str, file_attr: str) -> str:
    text = file_attr.replace("\\", "/")
    if text.startswith("/") or _DRIVE.match(text):
        return os.path.normpath(text)
    return os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(owner_path)), text))


def _document_archive(path: str) -> zipfile.ZipFile:
    """The document's archive: an encrypted .foamcad or a plain zip (F10)."""
    from ..publish.foammesh_container import FoamCadFileError, open_document_zip  # noqa: PLC0415

    try:
        return open_document_zip(path)
    except FoamCadFileError as exc:   # refused or not a document: unreadable, as a bad zip was
        raise zipfile.BadZipFile(str(exc)) from exc


def _read_document_xml(path: str) -> bytes:
    with _document_archive(path) as archive:
        info = archive.getinfo(DOCUMENT_XML)
        if info.file_size > MAX_DOCUMENT_XML:
            raise ValueError("Document.xml is implausibly large (%d bytes)" % info.file_size)
        return archive.read(DOCUMENT_XML)


#: BUG-4495: Document.xml is read this many bytes at a time by the stepped scans (the open's after-open hook)
STEP_BYTES = 1 << 16
_READ_BYTES = 1 << 20
#: an XLink element with a non-empty file attribute, in the raw bytes of Document.xml (see _XLINK_ATTR)
_XLINK_FILE = re.compile(rb'<XLink\w*\b[^>]*?\sfile="[^"]')


#: BUG-4508: an attribute value longer than this is dropped before the parser sees it (see _LargeValueFilter)
VALUE_LIMIT = STEP_BYTES
_TAG_STOP = re.compile(rb"[\"'>]")
_SPECIAL = ((b"<!--", "comment", b"-->"), (b"<![CDATA[", "cdata", b"]]>"))


class _LargeValueFilter:
    """BUG-4508: passes Document.xml through, chunk by chunk, with every attribute value longer than *limit* bytes
    replaced by an empty one. Expat buffers a whole attribute token and re-scans it as it grows, so an older file
    that holds a multi-MB value inline (the workflow string, before BUG-4487) made single parse steps of up to a
    second. The scan needs only XLink file/name attributes and the FoamCADLayoutLinks value, which is passed
    through whole."""

    def __init__(self, limit: int = VALUE_LIMIT):
        self.limit = limit
        self.state = "text"
        self.end = b""
        self.held: list = []
        self.held_len = 0
        self.mode = ""  # "" holding, "keep" passing through, "drop" dropping
        self.carry = b""
        self.recent = b""

    def feed(self, data: bytes) -> bytes:
        data = self.carry + data
        self.carry = b""
        out: list = []
        i, n = 0, len(data)
        while i < n:
            if self.state == "text":
                j = data.find(b"<", i)
                if j < 0:
                    out.append(data[i:])
                    break
                if n - j < 9:
                    out.append(data[i:j])
                    self.carry = data[j:]
                    break
                self.state = "tag"
                for start, state, end in _SPECIAL:
                    if data.startswith(start, j):
                        self.state, self.end = state, end
                        break
                out.append(data[i:j + 1])
                i = j + 1
            elif self.state == "tag":
                m = _TAG_STOP.search(data, i)
                if m is None:
                    out.append(data[i:])
                    break
                out.append(data[i:m.end()])
                i = m.end()
                if m.group() == b">":
                    self.state = "text"
                else:
                    self.state, self.end = "value", m.group()
                    self.held, self.held_len, self.mode = [], 0, ""
            elif self.state == "value":
                j = data.find(self.end, i)
                stop = n if j < 0 else j
                if self.mode == "keep":
                    out.append(data[i:stop])
                elif not self.mode:
                    self.held.append(data[i:stop])
                    self.held_len += stop - i
                    if self.held_len > self.limit:
                        tail = (self.recent + b"".join(out))[-512:]
                        at = tail.rfind(b"<Property ")
                        self.mode = "keep" if at >= 0 and b'name="FoamCADLayoutLinks"' in tail[at:] else "drop"
                        if self.mode == "keep":
                            out.extend(self.held)
                        self.held, self.held_len = [], 0
                if j < 0:
                    break
                out.extend(self.held)
                self.held, self.held_len = [], 0
                out.append(self.end)
                self.state = "tag"
                i = j + 1
            else:  # comment or CDATA: copied through to its end marker
                j = data.find(self.end, i)
                if j < 0:
                    keep = max(i, n - len(self.end) + 1)
                    out.append(data[i:keep])
                    self.carry = data[keep:]
                    break
                out.append(data[i:j + len(self.end)])
                self.state = "text"
                i = j + len(self.end)
        result = b"".join(out)
        self.recent = (self.recent + result)[-512:]
        return result

    def close(self) -> bytes:
        rest = self.carry + b"".join(self.held)
        self.carry, self.held, self.held_len = b"", [], 0
        return rest


def _drain(steps):
    """Run a stepped scan to its end in one go and return its result."""
    while True:
        try:
            next(steps)
        except StopIteration as stop:
            return stop.value


def _document_xml_chunks(path: str, chunk: int):
    with _document_archive(path) as archive:
        info = archive.getinfo(DOCUMENT_XML)
        if info.file_size > MAX_DOCUMENT_XML:
            raise ValueError("Document.xml is implausibly large (%d bytes)" % info.file_size)
        with archive.open(info) as stream:
            while True:
                data = stream.read(chunk)
                if not data:
                    return
                yield data


def iter_scan_document(path, chunk: int = STEP_BYTES):
    """`scan_document` in steps (BUG-4495): a generator that yields after each *chunk* bytes of Document.xml and
    each 64 objects, and returns the DocScan. Oversized attribute values never reach the parser (BUG-4508)."""
    path = str(path)
    scan = DocScan(path=path)
    try:
        parser = ET.XMLParser()
        values = _LargeValueFilter()
        head = b""
        for data in _document_xml_chunks(path, chunk):
            if len(head) < 65536:
                head += data[:65536 - len(head)]
                if b"<!DOCTYPE" in head[:4096].upper() or b"<!ENTITY" in head.upper():
                    raise ValueError("Document.xml declares entities; refusing to parse it")
            parser.feed(values.feed(data))
            yield
        parser.feed(values.close())
        root = parser.close()
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, ET.ParseError) as exc:
        scan.error = "%s: %s" % (type(exc).__name__, exc)
        return scan
    scan.readable = True
    for count, obj in enumerate(root.iter("Object"), 1):
        if count % 64 == 0:
            yield
        name = obj.get("name")
        if not name or obj.find("Properties") is None:
            continue
        scan.objects.add(name)
        for prop in obj.find("Properties").findall("Property"):
            if prop.get("name") == "FoamCADLayoutLinks":
                from . import layout_model  # noqa: PLC0415
                node = prop.find("String")
                rows = layout_model.loads_store(node.get("value", "") if node is not None else "")
                scan.layout.extend((local, row["source"]) for local, row in sorted(rows.items())
                                   if row.get("source"))
            for element in prop.iter():
                if not element.tag.startswith("XLink"):
                    continue
                file_attr = element.get("file") or ""
                if not file_attr:
                    continue
                scan.links.append(LinkRecord(owner=name, prop=prop.get("name") or "", name=element.get("name") or "",
                                             file=file_attr, resolved=_resolve(path, file_attr)))
    return scan


def scan_document(path) -> DocScan:
    """Every external link of one saved document; a file that is not a readable FoamCAD document is flagged, not raised."""
    return _drain(iter_scan_document(path, _READ_BYTES))


def _iter_link_rows(path: str, scan: DocScan, chunk: int):
    cache: dict[str, DocScan] = {}
    rows = []
    for link in scan.links:
        status = "ok"
        if not os.path.isfile(link.resolved):
            status = "file_missing"
        else:
            target = cache.get(_key(link.resolved))
            if target is None:
                target = cache[_key(link.resolved)] = yield from iter_scan_document(link.resolved, chunk)
            if not target.readable:
                status = "unreadable"
            elif link.name and link.name not in target.objects:
                status = "object_missing"
        rows.append({"document": path, "owner": link.owner, "property": link.prop, "name": link.name,
                     "file": link.file, "expected_path": link.resolved, "reason": status})
        yield
    return rows


def reference_rows(path) -> list[dict]:
    """Every external link of ``path`` with its status: ``ok`` or why it cannot be followed."""
    path = str(path)
    scan = scan_document(path)
    if not scan.readable:
        raise PackError("%s cannot be read as a FoamCAD document (%s)" % (path, scan.error))
    return _drain(_iter_link_rows(path, scan, _READ_BYTES))


def _layout_rows(path: str, scan: DocScan) -> list[dict]:
    rows = []
    for local, source in scan.layout:
        if not os.path.isfile(source):
            rows.append({"document": path, "owner": "LayoutReferences", "property": "layout link", "name": local,
                         "file": source, "expected_path": source, "reason": "file_missing", "kind": "layout_master"})
    return rows


def layout_rows(path) -> list[dict]:
    """BUG-1622: the layout-master links of ``path`` (owner ``LayoutReferences``) that do not resolve.

    Same row shape as ``reference_rows`` plus ``kind == "layout_master"``; they are not LinkedObject links, so
    DOC.REFERENCES.LOCATE does not take them (re-point the master from the Layout panel)."""
    path = str(path)
    return _layout_rows(path, scan_document(path))


def _iter_names_other_files(path: str, chunk: int):
    """Whether Document.xml has an XLink with a file or layout links, read a chunk per step (BUG-4495); a file that
    cannot be read says yes, so the scan reports it."""
    tail = b""
    try:
        for data in _document_xml_chunks(path, chunk):
            window = tail + data
            if b"FoamCADLayoutLinks" in window or _XLINK_FILE.search(window):
                return True
            tail = window[-8192:]
            yield
    except Exception:  # noqa: BLE001 - the scan says what is wrong with the file
        return True
    return False


def iter_missing_references(path, chunk: int = STEP_BYTES):
    """`missing_references` in steps (BUG-4495): a generator whose return value is the rows. A document that names
    no other file is only searched, not parsed (the airliner's 74 MB Document.xml: 2.5 s of ElementTree)."""
    path = str(path)
    if not (yield from _iter_names_other_files(path, chunk)):
        return []
    scan = yield from iter_scan_document(path, chunk)
    if not scan.readable:
        raise PackError("%s cannot be read as a FoamCAD document (%s)" % (path, scan.error))
    rows = yield from _iter_link_rows(path, scan, chunk)
    return [row for row in rows if row["reason"] != "ok"] + _layout_rows(path, scan)


def missing_references(path) -> list[dict]:
    """The links of ``path`` that do not resolve: reason ``file_missing``, ``object_missing`` or ``unreadable``."""
    return _drain(iter_missing_references(path, _READ_BYTES))


# ------------------------------------------------------------------ planning


@dataclass
class _Node:
    source: str
    key: str
    role: str
    exists: bool
    scan: DocScan | None = None
    target: str = ""
    rel: str = ""
    renamed: bool = False
    status: str = "copied"
    referenced_by: list[dict] = field(default_factory=list)


def _affixed(rel: str, prefix: str, suffix: str) -> str:
    directory, name = os.path.split(rel)
    stem, ext = os.path.splitext(name)
    return os.path.join(directory, prefix + stem + suffix + ext)


def _collect(top: str) -> list[_Node]:
    nodes: dict[str, _Node] = {}
    order: list[_Node] = []

    def add(path: str, role: str) -> _Node:
        key = _key(path)
        node = nodes.get(key)
        if node is None:
            node = nodes[key] = _Node(source=os.path.abspath(path), key=key, role=role, exists=os.path.isfile(path))
            order.append(node)
        return node

    add(top, "top")
    index = 0
    while index < len(order):
        node = order[index]
        index += 1
        if not node.exists:
            node.status = "missing"
            continue
        node.scan = scan_document(node.source)
        if not node.scan.readable:
            node.status = "unreadable"
            continue
        for link in node.scan.links:
            child = add(link.resolved, "linked")
            child.referenced_by.append({"document": node.source, "owner": link.owner, "property": link.prop,
                                        "name": link.name, "original": link.file})
        for local, source in node.scan.layout:
            child = add(source, "linked")
            child.referenced_by.append({"document": node.source, "owner": "LayoutReferences",
                                        "property": "layout link", "name": local, "original": source})
    return order


def _assign_targets(nodes: list[_Node], out: str, flatten: bool, prefix: str, suffix: str, warnings: list[str]) -> None:
    layout_flat = flatten
    if not layout_flat:
        try:
            root = os.path.commonpath([os.path.dirname(n.source) for n in nodes])
        except ValueError:
            warnings.append("The documents live on different drives, so the folder structure cannot be kept; "
                            "the pack is flattened.")
            layout_flat = True
    used: dict[str, str] = {}
    for node in nodes:
        rel = os.path.basename(node.source) if layout_flat else os.path.relpath(node.source, root)
        rel = _affixed(rel, prefix, suffix)
        candidate, counter = rel, 1
        while os.path.normcase(candidate) in used and used[os.path.normcase(candidate)] != node.key:
            counter += 1
            stem, ext = os.path.splitext(rel)
            candidate = "%s_%d%s" % (stem, counter, ext)
        used[os.path.normcase(candidate)] = node.key
        node.rel = candidate
        node.target = os.path.normpath(os.path.join(out, candidate))
        node.renamed = os.path.basename(candidate) != os.path.basename(node.source)


def _rewrite_xml(data: bytes, mapping: Callable[[str], str]) -> bytes:
    text = data.decode("utf-8")

    def sub(match):
        old = unescape(match.group(2), {"&quot;": '"', "&apos;": "'"})
        new = mapping(old)
        return match.group(1) + escape(new, {'"': "&quot;"}) + match.group(3)

    return _XLINK_ATTR.sub(sub, text).encode("utf-8")


def _rewrite_layout(data: bytes, node: "_Node", by_key: "dict[str, _Node]") -> bytes:
    """N9-17: point each layout link at the packed master, absolutely (as stored) and relative to the packed
    document, so the pack can be moved and the link still finds its master by the relative hint and the uid."""
    from . import layout_model  # noqa: PLC0415
    text = data.decode("utf-8")

    def sub(match):
        rows = layout_model.loads_store(unescape(match.group(2), {"&quot;": '"', "&apos;": "'"}))
        for row in rows.values():
            child = by_key.get(_key(row.get("source", "")))
            if child is not None and child.exists:
                row["source"] = child.target
                row["source_rel"] = os.path.relpath(child.target, os.path.dirname(node.target)).replace("\\", "/")
        return match.group(1) + escape(layout_model.dumps_store(rows), {'"': "&quot;"}) + match.group(3)

    return _LAYOUT_LINKS.sub(sub, text).encode("utf-8")


def _write_rewritten(source: str, dest: str, mapping: Callable[[str], str] | None,
                     layout_node: "_Node | None" = None, by_key: "dict[str, _Node] | None" = None) -> None:
    """Copy the archive member by member; only Document.xml's XLink file attributes change."""
    with _document_archive(source) as zin, zipfile.ZipFile(dest, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if mapping is not None and item.filename == DOCUMENT_XML:
                data = _rewrite_xml(data, mapping)
                if layout_node is not None and layout_node.scan is not None and layout_node.scan.layout:
                    data = _rewrite_layout(data, layout_node, by_key or {})
            zout.writestr(item, data, compress_type=item.compress_type)
    from ..publish.foammesh_container import seal_like  # noqa: PLC0415

    seal_like(dest, source)  # the copy of an encrypted document stays encrypted (F10)


def copy_for_folder(source, dest, owner, new_owner) -> bool:
    """F-22-15: write to *dest* the document *source*, a stand-in for the file *owner* (a checkpoint), as the file
    *new_owner* of another folder: its links still lead to the files that those of *owner* lead to. False, with
    nothing written, when no path has to change."""
    folder = os.path.dirname(os.path.abspath(str(new_owner)))
    if _key(folder) == _key(os.path.dirname(os.path.abspath(str(owner)))) or not _drain(
            _iter_names_other_files(str(source), _READ_BYTES)):
        return False

    def mapping(old: str) -> str:
        if not old or old.startswith("https://"):  # an object of the document itself; not a file
            return old
        path = _resolve(str(owner), old)
        try:
            return os.path.relpath(path, folder).replace("\\", "/")
        except ValueError:  # on another drive
            return path.replace("\\", "/")

    try:
        _write_rewritten(str(source), str(dest), mapping)
    except zipfile.BadZipFile:  # no document: the reader says what it is
        return False
    return True


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _mapping_for(node: _Node, by_key: dict[str, _Node]) -> Callable[[str], str]:
    def mapping(old: str) -> str:
        child = by_key.get(_key(_resolve(node.source, old)))
        if child is None:
            return old
        return os.path.relpath(child.target, os.path.dirname(node.target)).replace("\\", "/")

    return mapping


def pack(top, target, *, flatten: bool = False, prefix: str = "", suffix: str = "", overwrite: bool = False,
         dry_run: bool = False) -> dict:
    """Pack ``top`` and everything it links into ``target``; returns the manifest dict (also written to disk)."""
    top = os.path.abspath(str(top))
    out = os.path.abspath(str(target))
    for label, value in (("prefix", prefix), ("suffix", suffix)):
        if re.search(r'[\\/:*?"<>|]', value or ""):
            raise PackError("%s %r contains a character that cannot be in a file name" % (label, value))
    if not os.path.isfile(top):
        raise PackError("The top document %s does not exist." % top)
    if os.path.isfile(out):
        raise PackError("The target %s is a file, not a folder." % out)
    warnings: list[str] = []
    nodes = _collect(top)
    if not nodes[0].scan or not nodes[0].scan.readable:
        raise PackError("%s is not a readable FoamCAD document (%s)" % (top, nodes[0].scan.error if nodes[0].scan else "?"))
    _assign_targets(nodes, out, flatten, prefix or "", suffix or "", warnings)
    source_keys = {n.key for n in nodes}
    for node in nodes:
        if _key(node.target) in source_keys:
            raise PackError("Packing there would overwrite the source %s with %s; choose another target folder."
                            % (node.source, node.target))
    existing = [n.target for n in nodes if n.exists and os.path.exists(n.target)]
    manifest_path = os.path.join(out, MANIFEST_NAME)
    if os.path.exists(manifest_path):
        existing.append(manifest_path)
    if existing and not overwrite:
        raise PackError("%d file(s) already exist in the target (%s ...); pass overwrite=true or choose an empty "
                        "folder." % (len(existing), existing[0]))
    for path in existing:
        refused = open_files.refusal(path)
        if refused:
            raise PackError(refused)
    by_key = {n.key: n for n in nodes}
    for node in nodes:
        if node.status == "unreadable":
            warnings.append("%s could not be read as a FoamCAD document (%s); it is copied unchanged and its own "
                            "links are not followed." % (node.source, node.scan.error if node.scan else "?"))

    result = _manifest(top, out, nodes, by_key, flatten, prefix or "", suffix or "", warnings, dry_run)
    if dry_run:
        return result

    created_dirs: list[str] = []
    moved: list[str] = []
    set_aside: list[tuple[str, str]] = []
    stage = ""

    def put(temp: str, path: str) -> None:
        if os.path.isfile(path):  # F-25-1: kept in the stage folder until the whole pack is written
            aside = os.path.join(stage, "%d.old" % len(set_aside))
            os.replace(path, aside)
            set_aside.append((aside, path))
        os.replace(temp, path)
        moved.append(path)

    try:
        for directory in {os.path.dirname(n.target) for n in nodes if n.exists} | {out}:
            _makedirs(directory, created_dirs)
        stage = tempfile.mkdtemp(prefix=".pack_and_go_", dir=out)
        staged: list[tuple[str, _Node]] = []
        for number, node in enumerate(n for n in nodes if n.exists):
            temp = os.path.join(stage, "%d.tmp" % number)
            if node.status == "unreadable":
                shutil.copyfile(node.source, temp)
            else:
                _write_rewritten(node.source, temp, _mapping_for(node, by_key), node, by_key)
            staged.append((temp, node))
        entries = {e["source"]: e for e in result["files"]}
        for temp, node in staged:
            entries[node.source]["sha256"] = _sha256(temp)
            if node.status == "unreadable":
                continue
            # BUG-720: the copy must carry exactly the configurations the source holds.
            before = entries[node.source]["configurations"]
            after = scan_configurations(temp, node.scan.objects if node.scan else None)
            same = _config_signature(before) == _config_signature(after)
            entries[node.source]["configurations_verified"] = same
            if not same:
                raise ValueError("the packed copy of %s does not carry the same part configurations as the "
                                 "source" % os.path.basename(node.source))
        manifest_temp = os.path.join(stage, "manifest.tmp")
        Path(manifest_temp).write_text(json.dumps(result, indent=2), encoding="utf-8")
        for temp, node in staged:
            put(temp, node.target)
        put(manifest_temp, manifest_path)
    except (OSError, zipfile.BadZipFile, ValueError, UnicodeError) as exc:
        for path in moved:
            try:
                os.remove(path)
            except OSError:
                pass
        lost = []
        for aside, path in set_aside:
            try:
                os.replace(aside, path)
            except OSError:
                lost.append(os.path.basename(path))
        if lost:  # the stage folder holds the only copies
            raise PackError("Pack and Go failed: %s. The earlier files %s could not be put back; they are in %s"
                            % (exc, ", ".join(lost), stage)) from exc
        _cleanup(stage, created_dirs)
        raise PackError("Pack and Go failed and removed what it had written: %s" % exc) from exc
    shutil.rmtree(stage, ignore_errors=True)
    return result


def _makedirs(directory: str, created: list[str]) -> None:
    missing = []
    probe = directory
    while probe and not os.path.isdir(probe):
        missing.append(probe)
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    for path in reversed(missing):
        os.mkdir(path)
        created.append(path)


def _cleanup(stage: str, created: list[str]) -> None:
    if stage:
        shutil.rmtree(stage, ignore_errors=True)
    for path in reversed(created):
        try:
            os.rmdir(path)
        except OSError:
            pass


def _manifest(top: str, out: str, nodes: list[_Node], by_key: dict[str, _Node], flatten: bool, prefix: str,
              suffix: str, warnings: list[str], dry_run: bool) -> dict:
    files = []
    missing = []
    rewritten = 0
    for node in nodes:
        links = []
        if node.scan is not None and node.scan.readable:
            mapping = _mapping_for(node, by_key)
            for link in node.scan.links:
                new = mapping(link.file)
                child = by_key[_key(link.resolved)]
                links.append({"owner": link.owner, "property": link.prop, "name": link.name, "original": link.file,
                              "rewritten": new, "status": "missing" if not child.exists else "ok"})
                rewritten += new != link.file
            for local, source in node.scan.layout:
                child = by_key[_key(source)]
                links.append({"owner": "LayoutReferences", "property": "layout link", "name": local,
                              "original": source, "rewritten": child.target if child.exists else source,
                              "status": "missing" if not child.exists else "ok"})
                rewritten += child.exists
        configs = (scan_configurations(node.source, node.scan.objects)
                   if node.scan is not None and node.scan.readable and node.exists else
                   {"present": False, "parameters": 0, "active": "", "configurations": [], "problems": []})
        for text in configs["problems"]:
            warnings.append("%s: %s" % (os.path.basename(node.source), text))
        entry = {"role": node.role, "source": node.source, "target": node.target, "configurations": configs,
                 "relative_target": node.rel.replace("\\", "/"), "target_name": os.path.basename(node.target),
                 "renamed": node.renamed, "status": node.status,
                 "source_sha256": _sha256(node.source) if node.exists else None, "links": links}
        files.append(entry)
        if not node.exists:
            missing.append({"source": node.source, "expected_target": node.target, "referenced_by": node.referenced_by})
    summary = {"files": len(files),
               "copied": sum(1 for f in files if f["status"] in ("copied", "unreadable")),
               "missing": len(missing),
               "unreadable": sum(1 for f in files if f["status"] == "unreadable"),
               "renamed": sum(1 for f in files if f["renamed"]),
               "links_rewritten": rewritten,
               "configurations": sum(len(f["configurations"]["configurations"]) for f in files),
               "configuration_problems": sum(len(f["configurations"]["problems"]) for f in files)}
    return {"schema": 1, "tool": "FoamCAD DOC.PACK_AND_GO", "dry_run": dry_run,
            "created": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "top": top, "target_dir": out,
            "options": {"flatten": bool(flatten), "prefix": prefix, "suffix": suffix},
            "summary": summary, "files": files, "missing": missing, "warnings": warnings}


# ------------------------------------------------------------------ facade handlers


def _helpers():
    from .handlers import GeometryError, _doc, _object, _record, _recompute  # noqa: PLC0415

    return GeometryError, _doc, _object, _record, _recompute


def _saved_path(ctx, op: str, given=None) -> str:
    GeometryError, _doc, *_ = _helpers()
    from ..replica.header import document_file  # noqa: PLC0415

    # BUG-2970: in a worker task the replica's own file is a scratch copy; the default is the user's saved file
    path = str(given) if given else document_file(_doc(ctx))
    if not path:
        raise GeometryError("%s: the document has no file yet; save it first (DOC.SAVE_AS) or pass source=<.foamcad>" % op)
    if not os.path.isfile(path):
        raise GeometryError("%s: %s does not exist" % (op, path))
    return path


def unsaved_open_documents(paths: list[str]) -> list:
    """The open documents of the given files that have edits their file does not hold (F-1-5)."""
    try:
        import FoamApp  # noqa: PLC0415
        opened = list(FoamApp.listDocuments().values())
    except Exception:  # noqa: BLE001 - headless without FoamCAD: nothing is open
        return []
    wanted = {_key(p) for p in paths}
    return sorted((d for d in opened if getattr(d, "FileName", "") and _key(d.FileName) in wanted
                   and file_stamps.unsaved(d)), key=lambda d: os.path.basename(d.FileName))


def pack_and_go(ctx) -> None:
    """DOC.PACK_AND_GO: copy a document and everything it links into a self-contained folder."""
    GeometryError, _doc, *_ = _helpers()
    op = "DOC.PACK_AND_GO"
    params = ctx.command.params
    source = _saved_path(ctx, op, params.get("source"))
    if not params.get("source"):
        document = _doc(ctx)
        if file_stamps.unsaved(document):
            ctx.warnings.append("%s: the document has unsaved changes; the pack copies the saved file." % op)
    try:
        result = pack(source, params.get("target"), flatten=bool(params.get("flatten", False)),
                      prefix=str(params.get("prefix") or ""), suffix=str(params.get("suffix") or ""),
                      overwrite=bool(params.get("overwrite", False)), dry_run=bool(params.get("dry_run", False)))
    except PackError as exc:
        raise GeometryError("%s: %s" % (op, exc)) from exc
    for gone in result["missing"]:
        who = gone["referenced_by"][0] if gone["referenced_by"] else {}
        if who.get("owner") == "LayoutReferences":  # BUG-1622: say it is a layout master and which link needs it
            ctx.warnings.append("%s: missing layout master %s (needed by layout link %r in %s); not copied."
                                % (op, gone["source"], who.get("name", "?"), os.path.basename(who.get("document", ""))))
            continue
        ctx.warnings.append("%s: missing %s (referenced by %s.%s in %s); not copied."
                            % (op, gone["source"], who.get("owner", "?"), who.get("property", "?"),
                               os.path.basename(who.get("document", ""))))
    for text in result["warnings"]:
        ctx.warnings.append("%s: %s" % (op, text))
    result["unsaved_documents"] = [
        os.path.basename(d.FileName) for d in unsaved_open_documents([f["source"] for f in result["files"]])]
    for name in result["unsaved_documents"]:  # BUG-720: linked documents edited in this session
        if not params.get("source") and name == os.path.basename(source):
            continue  # the top document is already warned about above
        ctx.warnings.append("%s: %s is open with unsaved changes; the pack copies its saved file." % (op, name))
    ctx.artifacts.append(OperationArtifact(kind="pack_and_go", path="" if result["dry_run"] else
                                           os.path.join(result["target_dir"], MANIFEST_NAME), payload=result))


def _live_resolved(document: Any, row: dict) -> bool:
    """True when the open document already holds a resolved link there (re-pointed in this session)."""
    obj = document.getObject(row["owner"]) if document is not None else None
    if obj is None:
        return False
    if row["property"] in ("ExpressionEngine", "cells"):
        formulas = _formulas(obj, row["property"])
        return bool(formulas) and not _missing_words(formulas, row["expected_path"])
    if row["property"] != "LinkedObject":
        return False
    try:
        return getattr(obj, "LinkedObject", None) is not None
    except Exception:  # noqa: BLE001 - a property that cannot be read is not resolved
        return False


def query_references(ctx) -> None:
    """DOC.REFERENCES.QUERY: the unresolved external links of the open document (read-only)."""
    GeometryError, _doc, *_ = _helpers()
    op = "DOC.REFERENCES.QUERY"
    params = ctx.command.params
    path = _saved_path(ctx, op, params.get("source"))
    document = None if params.get("source") else _doc(ctx)
    try:
        rows = reference_rows(path)
    except PackError as exc:
        raise GeometryError("%s: %s" % (op, exc)) from exc
    if document is not None:
        rows += _lost_formula_rows(document, rows)
    for row in rows:
        if row["reason"] != "ok" and _live_resolved(document, row):
            row["reason"] = "ok"
    rows = rows + layout_rows(path)  # BUG-1622: missing layout masters are references too
    unresolved = [r for r in rows if r["reason"] != "ok"]
    shown = rows if params.get("include_resolved") else unresolved
    ctx.artifacts.append(OperationArtifact(kind="document_references", payload={
        "document": path, "count": len(rows), "unresolved": len(unresolved), "references": shown,
        "note": "Read from the saved file; links re-pointed in this session and not yet saved count as resolved."}))
    for row in unresolved:
        ctx.warnings.append("%s: %s.%s -> %s (%s) is %s" % (op, row["owner"], row["property"], row["expected_path"],
                                                           row["name"] or "?", row["reason"].replace("_", " ")))


def _find_by_name(folder: str, basename: str) -> str | None:
    wanted = basename.lower()
    for directory, _dirs, names in os.walk(folder):
        for name in sorted(names):
            if name.lower() == wanted:
                return os.path.join(directory, name)
    return None


def _open_document(path: str):
    """The open document for ``path``, opening it when needed without taking over as the active document."""
    import FoamApp  # noqa: PLC0415

    for candidate in FoamApp.listDocuments().values():
        if getattr(candidate, "FileName", "") and _key(candidate.FileName) == _key(path):
            return candidate
    active = FoamApp.ActiveDocument
    opened = FoamApp.openDocument(path)
    if active is not None and FoamApp.ActiveDocument is not active:
        FoamApp.setActiveDocument(active.Name)  # opening a document makes it the active one in the GUI
    return opened


_DOCUMENT_WORD = re.compile(r"(?:<<([^<>]+)>>|(\w+))#")


def _formulas(owner: Any, prop: str) -> list:
    """(place, text, function that enters a text there) of the formulas of *owner*: its properties' or its cells'."""
    if prop == "ExpressionEngine":
        def enter(path, text):
            owner.setExpression(path, None)      # the same text again would change nothing
            owner.setExpression(path, text)
        return [(path, text, enter) for path, text in list(owner.ExpressionEngine)]
    if prop == "cells":
        return [(cell, text, owner.set) for cell in owner.getNonEmptyCells()
                for text in [owner.getContents(cell)] if text.startswith("=")]
    return []


def _unknown_words(formulas: list, skip: Any = None) -> set:
    """What the formulas call documents that are not open (*skip* counts as not open)."""
    import FoamApp  # noqa: PLC0415

    known = {word for d in FoamApp.listDocuments().values() if d is not skip for word in (d.Name, d.Label)}
    return {a or b for _place, text, _enter in formulas for a, b in _DOCUMENT_WORD.findall(text)} - known


def _missing_words(formulas: list, was: str, skip: Any = None) -> list:
    """What the formulas may call the document of the missing file *was*; [] when they name open documents only."""
    unknown = _unknown_words(formulas, skip)
    old = os.path.splitext(os.path.basename(was))[0]
    if old in unknown:  # a model FoamCAD up to 1.1.6 saved
        return [old]
    # App::PropertyLinks calls the document of a missing file by its name with "_missing"
    called = re.compile(r"(?:%s|%s)\d*_missing\d*" % (re.escape(old), re.escape(re.sub(r"\W", "_", old))))
    return sorted(filter(called.fullmatch, unknown)) or (list(unknown) if len(unknown) == 1 else [])


def _lost_formula_rows(document: Any, rows: list) -> list:
    """Rows for the formulas that name a document neither open nor linked in the file: a FoamCAD up to 1.1.6 dropped
    the path when the model was saved while the file was missing (F-1-6), so Locate is the way to connect them again."""
    listed = {(r["owner"], r["property"]) for r in rows}
    lost = []
    for obj in document.Objects:
        for prop in ("ExpressionEngine", "cells"):
            if prop not in obj.PropertiesList or (obj.Name, prop) in listed:
                continue
            formulas = _formulas(obj, prop)
            for word in sorted(_unknown_words(formulas)):
                target = re.compile(r"(?:<<%s>>|\b%s)#(?:<<([^<>]+)>>|(\w+))" % (re.escape(word), re.escape(word)))
                named = next(filter(None, (target.search(text) for _place, text, _enter in formulas)), None)
                if named:
                    lost.append({"document": document.FileName, "owner": obj.Name, "property": prop,
                                 "name": named.group(1) or named.group(2), "file": "", "expected_path": word + ".foamcad",
                                 "reason": "file_missing"})
    return lost


def _relink_formulas(owner: Any, prop: str, was: str, other: Any) -> int:
    """F-1-7: enter the formulas that name the missing file *was* again, now that its document *other* is open; under
    that document's label, or its name when another open document has the label too. The number of formulas entered."""
    import FoamApp  # noqa: PLC0415

    formulas = _formulas(owner, prop)
    words = _missing_words(formulas, was, skip=other)
    word = words[0] if len(words) == 1 else None  # two missing files of one name: which one is not known
    found = 0
    shared = sum(d.Label == other.Label for d in FoamApp.listDocuments().values()) > 1
    called = other.Name + "#" if shared else "<<%s>>#" % other.Label
    for place, text, enter in formulas if word else ():
        new = _DOCUMENT_WORD.sub(lambda m: called if word in m.groups() else m.group(), text)
        if new != text or word == other.Label:
            enter(place, new)
            found += 1
    return found


def locate_references(ctx) -> None:
    """DOC.REFERENCES.LOCATE: re-point a missing external link at a chosen file (or search a folder for them)."""
    GeometryError, _doc, _object, _record, _recompute = _helpers()
    op = "DOC.REFERENCES.LOCATE"
    import FoamApp  # noqa: PLC0415

    params = ctx.command.params
    chosen = str(params.get("path") or "")
    if not chosen or not os.path.exists(chosen):
        raise GeometryError("%s: %s does not exist" % (op, chosen or "path"))
    document = _doc(ctx)
    saved = _saved_path(ctx, op)
    rows = reference_rows(saved)
    rows = [r for r in rows + _lost_formula_rows(document, rows)
            if r["reason"] != "ok" and not _live_resolved(document, r)]
    missing = {r["owner"] for r in rows}
    wanted_owner = params.get("object")
    if wanted_owner:
        rows = [r for r in rows if r["owner"] == str(wanted_owner)]
        if not rows:
            raise GeometryError("%s: %s has no unresolved external link" % (op, wanted_owner))
    elif not rows:
        raise GeometryError("%s: the document has no unresolved external links" % op)
    changed, unresolved = [], []
    for row in rows:
        if os.path.isdir(chosen):
            found = _find_by_name(chosen, os.path.basename(row["expected_path"]))
        else:
            found = chosen if wanted_owner or os.path.basename(chosen).lower() == os.path.basename(
                row["expected_path"]).lower() else None
        if not found:
            unresolved.append(row)
            continue
        scan = scan_document(found)
        if not scan.readable:
            raise GeometryError("%s: %s is not a readable FoamCAD document (%s)" % (op, found, scan.error))
        name = str(params.get("name") or row["name"] or "")
        before = set(FoamApp.listDocuments())

        def refuse(why):
            for opened in set(FoamApp.listDocuments()) - before:  # F-1-8: the wrong file does not stay open
                FoamApp.closeDocument(opened)
            raise GeometryError("%s: %s" % (op, why))
        try:
            other = _open_document(found)
        except Exception as exc:  # noqa: BLE001 - FoamCAD raises plain RuntimeError/OSError
            raise GeometryError("%s: %s cannot be opened (%s)" % (op, found, exc)) from exc
        target = other.getObject(name) if name else None
        if target is None and name:
            hits = other.getObjectsByLabel(name)
            target = hits[0] if hits else None
        if target is None:
            refuse("%s has no object %r (last known name of the link target)" % (found, name or "?"))
        owner = document.getObject(row["owner"])
        if owner is not None and row["property"] in ("ExpressionEngine", "cells"):
            if not _relink_formulas(owner, row["property"], row["expected_path"], other):
                refuse("no formula of %s names %s" % (row["owner"], os.path.basename(row["expected_path"])))
        elif owner is None or row["property"] != "LinkedObject" or not hasattr(owner, "LinkedObject"):
            refuse("only a LinkedObject link or a formula can be re-pointed here (%s.%s)"
                   % (row["owner"], row["property"]))
        else:
            owner.LinkedObject = target
        changed.append({"owner": owner.Name, "property": row["property"], "was": row["expected_path"],
                        "now": found, "object": target.Name})
        _record(ctx, owner, created=False)
    if not changed:
        raise GeometryError("%s: nothing named %s was found under %s" % (
            op, ", ".join(sorted({os.path.basename(r["expected_path"]) for r in unresolved})), chosen))
    broken = set()  # what still misses its file fails in this recompute too, and what depends on it
    for name in missing - {row["owner"] for row in changed}:
        left = document.getObject(name)
        if left is not None:
            broken.update(o.Name for o in [left, *left.InListRecursive])
    _recompute(ctx, document.getObject(changed[0]["owner"]), known_broken=broken)
    ctx.artifacts.append(OperationArtifact(kind="document_references_located", payload={
        "changed": changed, "still_unresolved": unresolved}))
    for row in unresolved:
        ctx.warnings.append("%s: %s.%s still points at %s" % (op, row["owner"], row["property"], row["expected_path"]))


PACK_HANDLERS = {
    "DOC.PACK_AND_GO": pack_and_go,
    "DOC.REFERENCES.QUERY": query_references,
    "DOC.REFERENCES.LOCATE": locate_references,
}
