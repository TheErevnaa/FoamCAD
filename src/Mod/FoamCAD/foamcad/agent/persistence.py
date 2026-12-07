# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native-file session history, with explicit schema and no executable payloads."""
import copy
import json
import re
import uuid
import weakref
from .codec import encode, decode, decode_mapping_rows, decode_rows
from ..revision.model import RevisionGraph, Revision, RevisionStatus, ArtifactStatus, SoftwareStamp, SourceAsset
from ..revision.journal import OperationJournal, JournalEntry
from ..semantic.ids import SemanticId
from ..capability.modes import MutationClass

PROPERTY = "FoamCADWorkflow"

#: The only workflow-history schema this build reads and writes (no migration path exists yet).
SUPPORTED_SCHEMA = 1


class SchemaVersionError(ValueError):
    """The stored workflow history has a schema this build cannot use (BUG-430/431).

    ``newer`` is True for a well-formed higher version (made by a newer FoamCAD); False when the
    version is missing or not a positive integer (a malformed or damaged record).
    """

    def __init__(self, found, supported=SUPPORTED_SCHEMA):
        self.found, self.supported = found, supported
        self.newer = isinstance(found, int) and not isinstance(found, bool) and found > supported
        if self.newer:
            message = (f"Unsupported FoamCAD workflow history schema {found}: this document was made by a "
                       f"newer FoamCAD (this build reads schema {supported}). Update FoamCAD to edit its "
                       f"history; the stored history was left unchanged and is not overwritten.")
        else:
            message = (f"Unsupported FoamCAD workflow history schema: malformed version {found!r} "
                       f"(expected {supported}). The stored history looks damaged; it was left unchanged.")
        super().__init__(message)


def check_schema(payload):
    version = payload.get("schema_version") if isinstance(payload, dict) else None
    if version != SUPPORTED_SCHEMA:
        raise SchemaVersionError(version)


def newer_schema_reason(doc):
    """The refusal text when *doc* holds a history from a newer FoamCAD, else None."""
    text = getattr(doc, PROPERTY, "") if doc is not None else ""
    if not text:
        return None
    try:
        check_schema(json.loads(text))
    except SchemaVersionError as exc:
        return str(exc) if exc.newer else None
    except ValueError:
        return None
    return None

# BUG-039: the property is rewritten on every recorded step, so each journal
# entry (frozen) and revision row keeps its encoding instead of being
# encoded again with the whole history each time. BUG-074: it keeps its JSON
# text too -- dumping the whole history each step cost ~16 ms per MB.
_ENCODED = weakref.WeakKeyDictionary()


class _Encoded(list):
    """Encoded rows, with each row's JSON text for `_dumps`."""

    def __init__(self, cached):
        super().__init__(encoded for _key, encoded, _text in cached)
        self.texts = [text for _key, _encoded, text in cached]


def _cached(key, value):
    encoded = encode(value)
    return key, encoded, json.dumps(encoded, sort_keys=True, allow_nan=False)


def _encoded_journal(journal):
    entries = list(journal)
    cache = _ENCODED.get(journal, [])
    keep = 0
    while keep < min(len(cache), len(entries)) and cache[keep][0] is entries[keep]:
        keep += 1
    cache = [hit if hit[2] is not None else (hit[0], hit[1], json.dumps(hit[1], sort_keys=True, allow_nan=False))
             for hit in cache[:keep]]  # rows seeded by `restore` get their text on first use
    cache += [_cached(entry, entry.to_dict()) for entry in entries[keep:]]
    _ENCODED[journal] = cache
    return _Encoded(cache)


def _inventory_delta(inventory, parent):
    return {"set": {name: entry for name, entry in inventory.items() if parent.get(name, _MISSING) != entry},
            "removed": sorted(name for name in parent if name not in inventory)}


_MISSING = object()


def _encoded_graph(graph):
    # BUG-077: a revision's body inventory lists every object, so saving it
    # whole per revision grew the property quadratically (376 MB for 3,279
    # revisions of a 1,000-object assembly). Rows carry the change against the
    # parent instead; committed rows are immutable and keep their encoding.
    data = graph.to_dict()
    revisions = {str(key): revision for key, revision in graph._revisions.items()}
    old, new = _ENCODED.get(graph, {}), {}
    for row in data["revisions"]:
        revision = revisions[row["rev_id"]]
        inventory = row.pop("body_inventory")
        hit = old.get(row["rev_id"])
        if hit is not None and hit[0] == row and revision.status is not RevisionStatus.DRAFT:
            if hit[2] is None:  # seeded by `restore`; its text is made on first use
                hit = hit[0], hit[1], json.dumps(hit[1], sort_keys=True, allow_nan=False)
            new[row["rev_id"]] = hit
            continue
        parent = graph._revisions.get(revision.parent) if revision.parent else None
        stored = dict(row, body_inventory_delta=_inventory_delta(
            inventory, parent.body_inventory if parent is not None else {}))
        new[row["rev_id"]] = _cached(row, stored)
    _ENCODED[graph] = new
    encoded = encode({key: value for key, value in data.items() if key != "revisions"})
    encoded["items"]["revisions"] = _Encoded([new[row["rev_id"]] for row in data["revisions"]])
    return encoded


def _dumps(payload):
    """``json.dumps(payload, sort_keys=True, allow_nan=False)``, splicing in the
    cached text of the revision rows and journal entries."""
    shell, texts = dict(payload), {}
    graph = shell.get("graph")
    for owner, key in ((shell, "journal"), (graph.get("items") if isinstance(graph, dict) else None, "revisions")):
        rows = owner.get(key) if isinstance(owner, dict) else None
        if isinstance(rows, _Encoded) and len(rows.texts) == len(rows):
            marker = uuid.uuid4().hex
            texts[marker] = "[" + ", ".join(rows.texts) + "]"
            if owner is not shell:  # copy the path down to it; the payload stays as it is
                shell["graph"] = graph = dict(graph)
                graph["items"] = owner = dict(owner)
            owner[key] = marker
    text = json.dumps(shell, sort_keys=True, allow_nan=False)
    for marker, rows in texts.items():
        text = text.replace('"%s"' % marker, rows, 1)
    return text


def snapshot(facade, recipes=None, workflow_version=None, previous=None):
    if previous is None:
        existing = getattr(facade.document, PROPERTY, "")
        previous = json.loads(existing) if existing else {}
    payload = {"schema_version": 1, "document_id": previous.get("document_id") or str(uuid.uuid4()),
               "graph": _encoded_graph(facade._graph),
               "journal": _encoded_journal(facade.journal),
               "recipes": recipes or {},
               "execution": previous.get("execution", {})}
    # The recipe store's version and the checkpoint folder in use outlive
    # every rewrite of the graph and journal.
    version = previous.get("workflow_version") if workflow_version is None else workflow_version
    if version:
        payload["workflow_version"] = version
    if previous.get("checkpoint_folder"):
        payload["checkpoint_folder"] = previous["checkpoint_folder"]
    return payload


def run_steps(steps):
    """Drive a step generator (`restore_steps`, `load_steps`) to its end and return what it returns."""
    while True:
        try:
            next(steps)
        except StopIteration as stop:
            return stop.value


def restore(payload):
    return run_steps(restore_steps(payload))


def restore_steps(payload):
    """`restore` as a generator that yields between revision rows and journal entries (BUG-4523), so the GUI can
    restore a long history in slices between event-loop turns. `restore` drives it to the end in one go: both make
    the same graph, journal and encoding seeds."""
    check_schema(payload)
    data = yield from decode_mapping_rows(payload["graph"], "revisions")
    graph = RevisionGraph()
    graph._revisions.clear()
    graph._children.clear()
    deltas = {}
    for row in data["revisions"]:
        row = dict(row)
        delta = row.pop("body_inventory_delta", None)
        for key in ("rev_id", "parent", "publication"):
            row[key] = SemanticId.parse(row[key]) if row.get(key) else None
        row["status"] = RevisionStatus(row["status"])
        row["validation_status"] = ArtifactStatus(row["validation_status"])
        row["software"] = SoftwareStamp.from_dict(row["software"]) if row["software"] else None
        row["source_assets"] = [SourceAsset(**a) for a in row["source_assets"]]
        row["operations"] = [SemanticId.parse(v) for v in row["operations"]]
        revision = Revision(**row)
        if delta is not None:
            deltas[revision.rev_id] = delta
        graph._revisions[revision.rev_id] = revision
        graph._children.setdefault(revision.rev_id, [])
        if revision.parent:
            graph._children.setdefault(revision.parent, []).append(revision.rev_id)
        yield
    graph._root, graph._head = SemanticId.parse(data["root"]), SemanticId.parse(data["head"])
    if graph._root not in graph or graph._head not in graph:
        raise ValueError("Workflow root or head is missing")
    for revision in graph._revisions.values():
        if revision.parent and revision.parent not in graph:
            raise ValueError("Workflow revision has a missing parent")
    # A walk stops at a revision already shown to reach the root, so the check
    # is linear in the history, not quadratic (BUG-115).
    rooted = set()
    for revision in graph._revisions.values():
        seen, cursor = set(), revision
        while cursor.parent and cursor.rev_id not in rooted:
            if cursor.rev_id in seen:
                raise ValueError("Workflow revision cycle")
            seen.add(cursor.rev_id)
            cursor = graph.get(cursor.parent)
        rooted |= seen
        yield
    yield from _apply_inventory_deltas(graph, deltas)
    yield from _seed_encoded_graph(graph, data["revisions"], payload["graph"])
    journal = OperationJournal()
    rows = yield from decode_rows(payload["journal"])
    for row in rows:
        row = dict(row)
        for key in ("entry_id", "revision", "expected_revision"):
            row[key] = SemanticId.parse(row[key]) if row.get(key) else None
        row["mutation_class"] = MutationClass(row["mutation_class"])
        journal.append(JournalEntry(**row))
        yield
    yield from _seed_encoded_journal(journal, rows, payload["journal"])
    return graph, journal


def _seed_encoded_journal(journal, rows, encoded_rows):
    """BUG-113: as `_seed_encoded_graph`, for the journal. Entries are frozen,
    so an entry whose `to_dict` equals the row it was read from encodes to the
    stored row; seeding stops at the first one that does not (the cache is a
    prefix)."""
    if not isinstance(encoded_rows, list) or len(encoded_rows) != len(rows):
        return
    seeded = []
    for entry, row, encoded in zip(journal, rows, encoded_rows):
        if entry.to_dict() != row:
            break
        seeded.append((entry, encoded, None))
        yield
    _ENCODED[journal] = seeded


def _seed_encoded_graph(graph, rows, encoded_graph):
    """BUG-113: a loaded committed row is the row the next write would make --
    its inventory was rebuilt from that very delta against an immutable parent
    -- so the encoded rows read from the property seed `_encoded_graph`'s
    cache. The first write after opening then no longer diffs every revision's
    inventory against its parent's and encodes every row again (2.4-3.6 s on
    5,128 revisions). A seeded row is only used where `_encoded_graph`'s own
    check passes: still committed, and equal to the revision's `to_dict` row."""
    items = encoded_graph.get("items") if isinstance(encoded_graph, dict) else None
    encoded_rows = items.get("revisions") if isinstance(items, dict) else None
    if not isinstance(encoded_rows, list) or len(encoded_rows) != len(rows):
        return
    seeded = {}
    for row, encoded in zip(rows, encoded_rows):
        if "body_inventory_delta" not in row or "body_inventory" in row:
            continue  # pre-BUG-077 full-inventory row: the next write converts it
        revision = graph._revisions.get(SemanticId.parse(row["rev_id"]))
        if revision is None or revision.status is RevisionStatus.DRAFT:
            continue
        key = {name: value for name, value in row.items() if name != "body_inventory_delta"}
        seeded[row["rev_id"]] = (key, encoded, None)
        yield
    # A stored delta is against the parent's stored inventory; when the parent
    # row is not seeded (a converted full-inventory row) the next write diffs
    # against the parent as loaded, so the child is encoded again (BUG-157).
    parents = {str(key): revision.parent for key, revision in graph._revisions.items()}
    kept = {}
    for rev in seeded:
        chain = []
        while rev not in kept:
            parent = parents[rev]
            if parent is None:
                kept[rev] = True
                break
            if str(parent) not in seeded:
                kept[rev] = False
                break
            chain.append(rev)
            rev = str(parent)
        for link in chain:
            kept[link] = kept[rev]
    _ENCODED[graph] = {rev: hit for rev, hit in seeded.items() if kept[rev]}


def _apply_inventory_deltas(graph, deltas):
    """Rebuild delta-stored inventories parent first. Committed revisions share
    the unchanged entries (they are immutable); a draft gets its own copy."""
    for rev_id in list(deltas):
        chain = []
        while rev_id in deltas:
            chain.append(rev_id)
            rev_id = graph.get(rev_id).parent
        inventory = graph.get(rev_id).body_inventory if rev_id is not None else {}
        for rev_id in reversed(chain):
            delta = deltas.pop(rev_id)
            revision = graph.get(rev_id)
            removed = set(delta["removed"])
            inventory = {name: entry for name, entry in inventory.items() if name not in removed}
            inventory.update(delta["set"])
            revision.body_inventory = (copy.deepcopy(inventory) if revision.status is RevisionStatus.DRAFT
                                       else inventory)
            yield


def save_to_document(facade, recipes=None, workflow_version=None, previous=None, current=None):
    """Write the workflow property; returns (text, payload) as written. *previous*
    is the property already parsed, when the caller has it; *current* is its text,
    so an unchanged rewrite is skipped without reading the property again (BUG-2208)."""
    doc = facade.document
    if doc is None:
        return None, None
    if previous is None and getattr(doc, PROPERTY, ""):
        previous = json.loads(getattr(doc, PROPERTY))  # BUG-106: parsed once, here
    if previous is not None and previous.get("schema_version", SUPPORTED_SCHEMA) != SUPPORTED_SCHEMA:
        # BUG-430: a history from a newer FoamCAD is never overwritten by this build's v1 shape.
        return None, None
    if recipes is None and getattr(doc, PROPERTY, ""):
        recipes = previous.get("recipes", {})
    names = getattr(doc, "PropertiesList", None)  # BUG-4494: hasattr reads the value (45 ms for 47 MB)
    if not (PROPERTY in names if isinstance(names, list) else hasattr(doc, PROPERTY)):
        doc.addProperty("App::PropertyString", PROPERTY, "FoamCAD", "Editable workflow history")
        try:
            doc.setPropertyStatus(PROPERTY, "Hidden")
        except Exception:
            pass
    payload = snapshot(facade, recipes, workflow_version, previous)
    text = _dumps(payload)
    if text != current:  # BUG-2208: a 47 MB rewrite of identical text only fragments the heap
        setattr(doc, PROPERTY, text)
    # The region table must travel with the workflow: reopening a document
    # restores the workflow's revisions, and names keyed to them.
    regions = getattr(facade, "_regions", None)
    if regions is not None:
        from ..revision.persistence import save_to_document as save_regions
        save_regions(doc, regions)
    return text, payload


def load_from_document(doc):
    text = getattr(doc, PROPERTY, "")
    if not text:
        return None, None
    payload = json.loads(text)
    graph, journal = restore(payload)
    _remember(graph, text, payload, doc, _WRITES.get(id(doc), 0))
    return graph, journal


def _remember(graph, text, payload, doc, writes):
    # BUG-4494: what a save keeps from the property (all but graph and journal), so the first save after the open
    # does not parse the whole property again (585 ms on the airliner's 47 MB, all of it on the GUI thread)
    _LOADED[graph] = (len(text), hash(text), {key: value for key, value in payload.items()
                                              if key not in ("graph", "journal")},
                      (id(doc), writes) if _watch_writes() else None)


def load_steps(doc):
    """`load_from_document(doc)` as a generator (BUG-4523): the property is parsed a revision row or journal entry at
    a time (`parse_steps`) and restored by `restore_steps`, yielding in between, so the GUI restores the airliner's
    47 MB history in slices instead of one 4-6 s turn. Same result as `load_from_document`."""
    text = getattr(doc, PROPERTY, "")
    if not text:
        return None, None
    writes = _WRITES.get(id(doc), 0)
    yield
    payload = yield from parse_steps(text)
    graph, journal = yield from restore_steps(payload)
    if _watch_writes() and _WRITES.get(id(doc), 0) != writes:
        return load_from_document(doc)  # the property was written meanwhile: restore it as it is now
    yield
    _remember(graph, text, payload, doc, writes)
    yield from drop_rows(payload)
    return graph, journal


def drop_rows(payload, chunk=64):
    """Free the parsed revision rows and journal entries a few at a time, yielding in between (BUG-4523): freed
    with the payload when `load_steps` returned, the airliner's millions of parsed objects took 44-106 ms in one
    GUI turn (ERE-3 r33)."""
    graph = payload.get("graph") if isinstance(payload, dict) else None
    items = graph.get("items") if isinstance(graph, dict) else None
    for rows in (items.get("revisions") if isinstance(items, dict) else None, payload.get("journal")
                 if isinstance(payload, dict) else None):
        while isinstance(rows, list) and rows:
            del rows[-chunk:]
            yield


_DECODER = json.JSONDecoder()
_SPACE = re.compile(r"[ \t\n\r]*")
_ROWS = "rows"
#: where the rows are in the property this module writes: graph.items.revisions and journal
_ROW_PATHS = {"graph": {"items": {"revisions": _ROWS}}, "journal": _ROWS}


def parse_steps(text):
    """``json.loads(text)`` as a generator that yields after each revision row and journal entry (BUG-4523). Each
    row is read by the same scanner `json.loads` uses; text of another shape is parsed at once."""
    try:
        value, end = yield from _parse_value(text, 0, _ROW_PATHS)
        if _SPACE.match(text, end).end() != len(text):
            raise ValueError("Extra data")
    except (ValueError, IndexError):
        return json.loads(text)  # not the shape written here (or not JSON): json.loads decides
    return value


def _parse_value(text, index, plan):
    index = _SPACE.match(text, index).end()
    opener = text[index]
    if plan is _ROWS and opener == "[":
        rows, index = [], _SPACE.match(text, index + 1).end()
        if text[index] == "]":
            return rows, index + 1
        while True:
            row, index = _DECODER.raw_decode(text, _SPACE.match(text, index).end())
            rows.append(row)
            yield
            index = _SPACE.match(text, index).end()
            if text[index] == "]":
                return rows, index + 1
            if text[index] != ",":
                raise ValueError("Expecting ',' delimiter")
            index += 1
    if isinstance(plan, dict) and opener == "{":
        value, index = {}, _SPACE.match(text, index + 1).end()
        if text[index] == "}":
            return value, index + 1
        while True:
            if text[index] != '"':
                raise ValueError("Expecting property name")
            key, index = _DECODER.raw_decode(text, index)
            index = _SPACE.match(text, index).end()
            if text[index] != ":":
                raise ValueError("Expecting ':' delimiter")
            value[key], index = yield from _parse_value(text, index + 1, plan.get(key))
            index = _SPACE.match(text, index).end()
            if text[index] == "}":
                return value, index + 1
            if text[index] != ",":
                raise ValueError("Expecting ',' delimiter")
            index = _SPACE.match(text, index + 1).end()
    return _DECODER.raw_decode(text, index)


#: graph -> (length, hash, fields, (id(document), its write count) or None) of the property text it was loaded from
#: (BUG-4494).
_LOADED = weakref.WeakKeyDictionary()
#: BUG-4494 (R30 part B): id(document) -> how often its workflow property was written, counted by a document observer
#: from the first `load_from_document` on, so the first save need not read the property back to know it is unchanged
#: (45 ms for the airliner's 47 MB, then 9 ms to hash it, in the turn that begins the checkpoint).
_WRITES = {}
#: the `_PropertyWrites` observer, once the GUI has registered it (Gui/commands.py, before the first load); None headless
_WATCH = [None]


class _PropertyWrites:
    def slotChangedDocument(self, document, prop):  # noqa: N802 - FoamCAD observer slot name
        if str(prop) == PROPERTY:
            _WRITES[id(document)] = _WRITES.get(id(document), 0) + 1

    def slotDeletedDocument(self, document):  # noqa: N802
        _WRITES.pop(id(document), None)


def _watch_writes():
    return _WATCH[0] is not None  # not registered: nothing is counted, the save reads the property


def unwritten_fields(graph, document):
    """BUG-4494 (R30 part B): the property's fields other than graph and journal, as parsed when *graph* was loaded
    from *document*, when nothing has written the property since (no read needed); else None. Given once."""
    entry = _LOADED.get(graph) if graph is not None else None
    if entry is None or entry[3] is None or entry[3] != (id(document), _WRITES.get(id(document), 0)):
        return None
    del _LOADED[graph]
    return entry[2]


def loaded_fields(graph, raw):
    """BUG-4494: the property's fields other than graph and journal, as parsed when *graph* was loaded from it, when
    *raw* is still that text; else None. Given once (the entry is dropped)."""
    entry = _LOADED.pop(graph, None) if graph is not None else None
    if entry is None or entry[0] != len(raw) or entry[1] != hash(raw):
        return None
    return entry[2]


def warm(graph, journal, budget_s):
    """BUG-4494: encode, for at most *budget_s*, the committed revision rows and journal entries the next save would
    otherwise encode on the GUI thread all at once (every row of a history from before BUG-077, 320 ms on the
    airliner, and the text of every row seeded by `restore`). Returns True when nothing is left to encode.

    Each entry is exactly what `_encoded_graph` / `_encoded_journal` would make now, under the checks they apply
    before reusing one (a committed row equal to the revision's current `to_dict`), so a save writes the same bytes."""
    import time  # noqa: PLC0415
    deadline = time.perf_counter() + budget_s
    if graph is not None:
        cache = _ENCODED.setdefault(graph, {})
        for key, revision in list(graph._revisions.items()):
            rev_id = str(key)
            hit = cache.get(rev_id)
            if hit is not None and hit[2] is not None:
                continue
            if revision.status is RevisionStatus.DRAFT:
                continue
            parent = graph._revisions.get(revision.parent) if revision.parent else None
            if parent is not None and parent.status is RevisionStatus.DRAFT:
                continue
            if time.perf_counter() >= deadline:
                return False
            if hit is not None:  # seeded by `restore`: only its text is missing
                cache[rev_id] = hit[0], hit[1], json.dumps(hit[1], sort_keys=True, allow_nan=False)
                continue
            row = revision.to_dict()
            inventory = row.pop("body_inventory")
            cache[rev_id] = _cached(row, dict(row, body_inventory_delta=_inventory_delta(
                inventory, parent.body_inventory if parent is not None else {})))
    if journal is not None:
        entries = list(journal)
        cache = _ENCODED.get(journal, [])
        keep = 0
        while keep < min(len(cache), len(entries)) and cache[keep][0] is entries[keep]:
            keep += 1
        cache = cache[:keep]
        _ENCODED[journal] = cache
        for index in range(len(entries)):
            if index < len(cache) and cache[index][2] is not None:
                continue
            if time.perf_counter() >= deadline:
                return False
            if index < len(cache):
                hit = cache[index]
                cache[index] = hit[0], hit[1], json.dumps(hit[1], sort_keys=True, allow_nan=False)
            else:
                cache.append(_cached(entries[index], entries[index].to_dict()))
    return True
