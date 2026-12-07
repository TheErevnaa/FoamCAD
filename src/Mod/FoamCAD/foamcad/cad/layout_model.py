# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-07 / Q06: the pure half of the master-layout foundation (no FoamCAD import).

A master document publishes named interfaces (a datum plane, a datum point, a
set of sketch curves, a parameter value). A part in another document consumes
one by name: it keeps its own copy of the geometry and a link record (source
file, source document uid, interface, the version it holds, the update mode).
The version of an interface is a digest of its content, so "the master changed"
is a comparison, not a timestamp.

Everything here is plain data: digests, the cycle search over document files,
the update-mode decision table, the record store, a reader for the two string
properties inside a ``.foamcad`` (so a document's links and interfaces can be
read without opening it), the where-used scan and the repair locate.
``layout.py`` is the facade adapter that applies it to documents.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

SCHEMA = 1
KINDS = ("datum_plane", "datum_point", "curve_set", "parameter")
MODES = ("automatic", "manual", "frozen")
REPAIR_ACTIONS = ("locate", "repoint", "break")
STATES = ("current", "stale", "frozen", "missing", "cycle")

MASTER_OBJECT = "MasterLayout"
MASTER_PROPERTY = "FoamCADLayoutInterfaces"
LINKS_OBJECT = "LayoutReferences"
LINKS_PROPERTY = "FoamCADLayoutLinks"
SHEET_OBJECT = "LayoutParameters"
MAX_NAME = 80
_ROUND = 9


class LayoutRefusal(ValueError):
    """A layout operation was refused; the message says what to change."""


# ------------------------------------------------------------------ digests


def rounded(value, digits: int = _ROUND):
    """Floats rounded (and -0.0 folded to 0.0) through nested lists / tuples."""
    if isinstance(value, float):
        out = round(value, digits)
        return 0.0 if out == 0 else out
    if isinstance(value, (list, tuple)):
        return [rounded(v, digits) for v in value]
    if isinstance(value, dict):
        return {k: rounded(v, digits) for k, v in value.items()}
    return value


def digest(payload) -> str:
    text = json.dumps(rounded(payload), sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def canonical_quaternion(q) -> list:
    """A unit quaternion with a stable sign (q and -q are the same rotation)."""
    q = [float(x) for x in q]
    for x in q:
        if abs(x) > 1e-9:
            if x < 0:
                q = [-v for v in q]
            break
    return rounded(q)


# ------------------------------------------------------------------ names, kinds, modes


def check_interface_name(value) -> str:
    text = str(value).strip()
    if not text:
        raise LayoutRefusal("an interface needs a name")
    if len(text) > MAX_NAME:
        raise LayoutRefusal(f"interface name {text[:30]!r}... is longer than {MAX_NAME} characters")
    if "." in text:
        raise LayoutRefusal(f"interface name {text!r} must not contain '.'")
    return text


def check_kind(value) -> str:
    text = str(value).strip().lower()
    if text not in KINDS:
        raise LayoutRefusal(f"interface kind {value!r} is not supported; use one of {', '.join(KINDS)}")
    return text


def check_mode(value) -> str:
    text = str(value).strip().lower()
    if text not in MODES:
        raise LayoutRefusal(f"update mode {value!r} is not one of {', '.join(MODES)}")
    return text


def split_parameter_source(text) -> tuple[str, str]:
    """'Sheet.alias' or 'Object.Property' -> (object, property)."""
    name, _, prop = str(text).partition(".")
    if not name or not prop:
        raise LayoutRefusal(f"a parameter source is 'Object.Property' (a spreadsheet alias or a numeric "
                            f"property), got {text!r}")
    return name, prop


# ------------------------------------------------------------------ record store


def dumps_store(rows: dict) -> str:
    return json.dumps({"schema": SCHEMA, "rows": rows}, sort_keys=True)


def loads_store(text) -> dict:
    try:
        data = json.loads(text) if text else {}
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("rows"), dict):
        return {}
    return dict(data["rows"])


# ------------------------------------------------------------------ paths and the cycle search


def norm_path(path) -> str:
    return os.path.normcase(os.path.abspath(str(path))) if path else ""


def find_cycle(start, target, edges_of, key=lambda node: node):
    """The chain [start, ..., target] following ``edges_of``, or None. Nodes match by ``key(node)``.

    A document D that would consume from S closes a cycle exactly when S
    already depends (through its own consumed interfaces) on D, or S is D.
    """
    seen = set()
    stack = [(start, [start])]
    while stack:
        node, path = stack.pop()
        if key(node) == key(target):
            return path
        if key(node) in seen:
            continue
        seen.add(key(node))
        for nxt in reversed(list(edges_of(node) or ())):
            stack.append((nxt, path + [nxt]))
    return None


def cycle_message(consumer, chain, interface="") -> str:
    base = [Path(str(consumer)).name] + [Path(str(c)).name for c in chain]
    which = f" (interface {interface!r})" if interface else ""
    return (f"consuming{which} would make a reference cycle: {' -> '.join(base)}. "
            f"A document cannot depend on itself through its master layouts; publish from a document that "
            f"does not consume from this one, or break one of the links in the chain")


# ------------------------------------------------------------------ the update-mode decision


def decide(mode, held_version, source_version, *, explicit: bool = False, force: bool = False):
    """(action, state) for one link. action is "apply" or "keep".

    source_version None means the source is gone (file, interface or object):
    the consumer keeps its last good geometry in every mode.
    automatic follows the source; manual follows it only when the user names
    the link; frozen follows it only when the user names it and forces.
    """
    if source_version is None:
        return "keep", "missing"
    same = source_version == held_version
    if mode == "frozen":
        if explicit and force and not same:
            return "apply", "current"
        return "keep", "frozen"
    if same:
        return "keep", "current"
    if mode == "automatic" or explicit:
        return "apply", "current"
    return "keep", "stale"


# ------------------------------------------------------------------ reading a .foamcad without opening it


def read_fcstd(path):
    """{"uid", "interfaces", "links"} from a .foamcad's Document.xml, or None when unreadable."""
    from ..publish.foammesh_container import FoamCadFileError, open_document_zip  # noqa: PLC0415

    try:
        with open_document_zip(str(path)) as z:  # an encrypted .foamcad or a plain zip (F10)
            root = ElementTree.fromstring(z.read("Document.xml"))
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError, FoamCadFileError):
        return None
    out = {"uid": "", "interfaces": {}, "links": {}}
    for prop in root.iter("Property"):
        name = prop.get("name")
        if name == "Uid" and not out["uid"]:
            node = prop.find("Uuid")
            out["uid"] = node.get("value", "") if node is not None else ""
        elif name in (MASTER_PROPERTY, LINKS_PROPERTY):
            node = prop.find("String")
            rows = loads_store(node.get("value", "") if node is not None else "")
            key = "interfaces" if name == MASTER_PROPERTY else "links"
            out[key].update(rows)
    return out


def links_of_path(path) -> dict:
    info = read_fcstd(path)
    return info["links"] if info else {}


def edges_of_path(path, links_of=links_of_path) -> list:
    """Absolute source paths a document's links point at."""
    return [os.path.abspath(str(row["source"])) for row in links_of(path).values() if row.get("source")]


def consumers_of(master_path, master_uid, candidates, links_of=links_of_path) -> list:
    """Every link in *candidates* (document files) that points at the master, by path or by uid."""
    master = norm_path(master_path)
    found = []
    for candidate in candidates:
        if norm_path(candidate) == master:
            continue
        for local, row in sorted(links_of(str(candidate)).items()):
            by_path = norm_path(row.get("source")) == master
            by_uid = bool(master_uid) and row.get("source_uid") == master_uid
            if by_path or by_uid:
                found.append({"document": str(candidate), "local": local, "interface": row.get("interface", ""),
                              "mode": row.get("mode", ""), "state": row.get("state", ""),
                              "version": row.get("version", ""), "matched_by": "path" if by_path else "uid"})
    return found


def locate_candidates(old_path, uid, directories) -> list:
    """FoamCAD document files that could be the moved or renamed source: uid matches first, then the same file name."""
    wanted = Path(str(old_path)).name.lower()
    seen, found = set(), []
    for directory in directories:
        directory = Path(str(directory))
        if not directory.is_dir():
            continue
        for path in sorted([*directory.glob("*.foamcad"), *directory.glob("*.FCStd")]):
            key = norm_path(path)
            if key in seen:
                continue
            seen.add(key)
            info = read_fcstd(path)
            uid_match = bool(uid) and info is not None and info["uid"] == uid
            name_match = path.name.lower() == wanted
            if uid_match or name_match:
                found.append({"path": str(path), "uid_match": uid_match, "name_match": name_match})
    found.sort(key=lambda c: (not c["uid_match"], not c["name_match"], c["path"]))
    return found


def safe_object_name(text) -> str:
    """A FoamCAD object name from free text (letters, digits, underscore)."""
    out = re.sub(r"[^0-9A-Za-z_]", "_", str(text).strip())
    return ("L_" + out if out[:1].isdigit() else out) or "Layout"
