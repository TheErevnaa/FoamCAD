# SPDX-License-Identifier: LGPL-2.1-or-later
"""Document-level properties for a worker-written save (PLAN-019 P6-SAVE, design 2.2).

A change set carries objects, not the properties of the document itself (`Label`, `TipName`, `LastModifiedDate`,
the FoamCAD workflow / metadata strings, ...). The worker that writes the file must hold the master's values, or
the saved file would carry its own. `collect(doc)` describes the carried properties by sha256; the master sends
the value only for those the replica does not hold yet (`Sent`), and `apply(doc, header, cache)` sets what it is
given and names the hashes it cannot match (`need`), so a replica that was re-opened simply asks again.

Duck-typed on the document (`PropertiesList`, `getTypeIdOfProperty`, `getGroupOfProperty`, `getPropertyByName`,
`addProperty`, `setPropertyStatus`): no FoamApp import.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from typing import Any

#: Never carried: the replica's own file / scratch locations, its identity, and links.
SKIP = frozenset({"FileName", "TransientDir", "Uid", "Tip", "UseHasher", "Id"})
#: Property types a header can describe as JSON. Anything else is left to the replica's own value.
TYPES = frozenset({
    "App::PropertyString", "App::PropertyBool", "App::PropertyInteger", "App::PropertyFloat",
    "App::PropertyMap", "App::PropertyEnumeration",
})


def _sha(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


#: BUG-2665: the `attr` flags of `addProperty`, by the names `getTypeOfProperty` reports.
_ATTR = {"ReadOnly": 1, "Transient": 2, "Hidden": 4, "Output": 8, "NoRecompute": 16, "NoPersist": 32}


def _normal(value: Any) -> Any:
    return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else value


def _hidden(doc: Any, name: str) -> bool:
    try:
        return "Hidden" in doc.getPropertyStatus(name)
    except Exception:  # noqa: BLE001
        return False


def collect(doc: Any) -> dict:
    """name -> {sha, type, group, hidden, value} for every carried property of `doc`."""
    out: dict = {}
    for name in doc.PropertiesList:
        if name in SKIP:
            continue
        try:
            type_id = doc.getTypeIdOfProperty(name)
            if type_id not in TYPES:
                continue
            value = _normal(doc.getPropertyByName(name))
            if not isinstance(value, (str, bool, int, float, dict)):
                continue
            out[name] = {"sha": _sha(value), "type": type_id, "group": doc.getGroupOfProperty(name) or "",
                         "hidden": _hidden(doc, name), "value": value, **_describe(doc, name)}
        except Exception:  # noqa: BLE001 - an unreadable property is simply not carried
            continue
    return out


class Sent:
    """What the master has already sent to one replica incarnation (name -> sha)."""

    def __init__(self) -> None:
        self.hashes: dict = {}

    def message(self, collected: dict, force: tuple = ()) -> dict:
        """The `SaveRequest.header` for `collected`: values only for what the replica lacks (or `force`d)."""
        header: dict = {}
        for name, entry in collected.items():
            item = {k: entry[k] for k in ("sha", "type", "group", "hidden", "doc", "attr", "status") if k in entry}
            if self.hashes.get(name) != entry["sha"] or name in force:
                item["value"] = entry["value"]
            header[name] = item
        return header

    def delivered(self, header: dict) -> None:
        for name, item in header.items():
            if "value" in item:
                self.hashes[name] = item["sha"]

    def forget(self) -> None:
        self.hashes.clear()


def apply(doc: Any, header: dict, cache: dict) -> list:
    """Set the values in `header` on `doc`; return the names whose hash the replica cannot match.

    `cache` maps name -> sha of the value the replica was last given (or already held).
    """
    need: list = []
    for name, item in header.items():
        if "status" in item and name in doc.PropertiesList:
            _set_status(doc, name, item["status"])    # BUG-2665: status is not in the hash; reconciled every time
        if "value" in item:
            _set(doc, name, item)
            cache[name] = item["sha"]
        elif cache.get(name) != item["sha"]:
            if _current_sha(doc, name) == item["sha"]:
                cache[name] = item["sha"]       # the replica already holds exactly this (opened from the same file)
            else:
                need.append(name)
    return need


def _describe(doc: Any, name: str) -> dict:
    """BUG-2665: what a saved property element holds besides its value: documentation, attr flags, status bits.
    A replica primed from a copy without the property (sliced_snapshot.REPLICA_OMIT) re-creates it from these."""
    out: dict = {}
    try:
        out["doc"] = doc.getDocumentationOfProperty(name) or ""
    except Exception:  # noqa: BLE001
        pass
    try:
        out["attr"] = sum(_ATTR.get(flag, 0) for flag in doc.getTypeOfProperty(name))
    except Exception:  # noqa: BLE001
        pass
    try:
        out["status"] = sorted(map(str, doc.getPropertyStatus(name)))
    except Exception:  # noqa: BLE001
        pass
    return out


def _set_status(doc: Any, name: str, status: list) -> None:
    """Make the status bits of `name` on `doc` the master's (bits the core keeps fixed, e.g. Dynamic, stay)."""
    want = set(map(str, status))
    have = set(map(str, doc.getPropertyStatus(name)))
    if want == have:
        return
    change = [_bit(s) for s in sorted(want - have)] + [_neg(_bit(s)) for s in sorted(have - want)]
    try:
        doc.setPropertyStatus(name, change)
    except Exception:  # noqa: BLE001 - one bit this build cannot set leaves the others as they were
        for bit in change:
            try:
                doc.setPropertyStatus(name, bit)
            except Exception:  # noqa: BLE001
                pass


def _bit(text: str):
    return int(text) if text.isdigit() else text


def _neg(bit):
    return -bit if isinstance(bit, int) else "-" + bit


def _current_sha(doc: Any, name: str):
    try:
        return _sha(_normal(doc.getPropertyByName(name)))
    except Exception:  # noqa: BLE001
        return None


def _set(doc: Any, name: str, item: dict) -> None:
    if name not in doc.PropertiesList:
        # BUG-2665: the documentation and attr flags too (a message from an older peer has neither: "" and 0)
        args = [item["type"], name, item.get("group") or "Base"]
        if item.get("doc") or item.get("attr"):
            args.append(item.get("doc") or "")
        if item.get("attr"):
            args.append(int(item["attr"]))
        doc.addProperty(*args)
        if item.get("hidden"):
            doc.setPropertyStatus(name, "Hidden")
        if "status" in item:
            _set_status(doc, name, item["status"])
    elif _current_sha(doc, name) == item["sha"]:
        return                                   # equal already: setting it would only touch the document
    setattr(doc, name, item["value"])


def changed(before: dict, after: dict) -> dict:
    """BUG-2254: the entries of `after` (with values) that are new or differ from `before`: what a command wrote."""
    return {name: entry for name, entry in after.items()
            if name not in before or before[name]["sha"] != entry["sha"]}


def adopt_changed(doc: Any, changes: dict) -> list:
    """BUG-2254: set a worker command's document-property writes on the master document; names set."""
    done = []
    for name, entry in (changes or {}).items():
        _set(doc, name, entry)
        done.append(name)
    return done


# -- the master's identity on a replica (BUG-2804, BUG-2970) ---------------------------------------------------------
#: replica document Name -> {"name", "label", "file"} of the master document it stands in for, while a task runs.
_STAND_IN: dict = {}


@contextlib.contextmanager
def standing_in(doc: Any, name: str = "", label: str = "", file: str = ""):
    """While a worker task runs on replica ``doc``, `document_name` / `document_label` / `document_file` answer with
    the master's values: a file the task writes, and a default it reads (the saved file), name the user's document,
    not the replica's scratch copy (``prime-p0-<hex>``). An empty ``name`` (an old master) changes nothing."""
    key = str(getattr(doc, "Name", ""))
    if not name or not key:
        yield
        return
    _STAND_IN[key] = {"name": name, "label": label, "file": file}
    try:
        yield
    finally:
        _STAND_IN.pop(key, None)


def _identity(doc: Any, field: str, attribute: str) -> str:
    found = _STAND_IN.get(str(getattr(doc, "Name", "")))
    if found is not None:
        return str(found[field] or "")
    return str(getattr(doc, attribute, "") or "")


def document_name(doc: Any) -> str:
    """The Name of the user's document ``doc`` stands for (its own Name outside a worker task)."""
    return _identity(doc, "name", "Name")


def document_label(doc: Any) -> str:
    """The Label of the user's document ``doc`` stands for (its own Label outside a worker task)."""
    return _identity(doc, "label", "Label")


def document_file(doc: Any) -> str:
    """The saved file of the user's document ``doc`` stands for ("" when it was never saved)."""
    return _identity(doc, "file", "FileName")
