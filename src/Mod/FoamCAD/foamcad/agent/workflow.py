# SPDX-License-Identifier: LGPL-2.1-or-later
"""Editable recipes; execution always uses the governed Facade."""
import contextlib
import copy
import json
import re
import uuid
import shutil
import hashlib
import threading
import time
import os
from pathlib import Path
from .job import JobManager, JobStep, append_run, finished
from .codec import encode, decode, OutputRef, FaceQuery, batch_children
from .errors import StaleRevision
from .persistence import PROPERTY, _dumps, loaded_fields, save_to_document, unwritten_fields
from ..facade.dispatch import NO_UNDO_OPERATIONS, READ_ONLY_OPERATIONS, refuse_if_restoring
from ..facade.history import outside_undo, write_view_state
from ..facade.params import InvalidParameter, bare_number_allowed, check as check_params


def _name_step(exc, alias, index, step):
    """PLAN-022 R4: the recipe step a refusal is about, for the MCP ``error`` block."""
    from .step_errors import object_of  # noqa: PLC0415

    exc.step_id, exc.step_index, exc.kind = alias, index, step.command_id
    params = step.params if isinstance(step.params, dict) else {}
    exc.object = object_of(step.command_id, params)


def journal_effect(entry):
    """D6 (BUG-2901): what a journal entry did to the model.

    ``committed`` made a revision; ``read_only`` analysed and left the head where it was (the entry stays as
    the audit record of the read); ``planned`` was a dry run; ``refused`` covers failures and rollbacks.
    """
    if entry.status in ("COMMITTED", "REQUIRES_REVIEW"):
        changed = entry.created or entry.modified or entry.deleted or entry.semantic_impacts
        read = entry.command_id in NO_UNDO_OPERATIONS or (entry.command_id in READ_ONLY_OPERATIONS and not changed)
        return "read_only" if read else "committed"
    return "planned" if entry.status == "PLANNED" else "refused"


def bodies_present(steps, held) -> list:
    """OD-8 (D-B093-1): the result names the recipe *steps* give (a step's ``name`` parameter) that the model
    already holds (*held*: object names and labels), in step order. A run would add a second set beside them. Pure."""
    found = []
    for row in steps:
        params = (row.get("params") if isinstance(row, dict) else getattr(row, "params", None)) or {}
        if isinstance(params, dict) and params.get("$type") == "mapping":  # a stored step's encoded parameters
            params = params.get("items") or {}
        value = params.get("name") if isinstance(params, dict) else None
        if isinstance(value, str) and value in held and value not in found:
            found.append(value)
    return found


def second_set_warning(present) -> str:
    """OD-8: the warning a run on a model that already holds the recipe's bodies gives (plain text)."""
    return ("This model already holds %s, which this recipe builds; running it adds a second set of bodies beside "
            "them. Run it on an empty model, or restore a checkpoint, to rebuild instead." % ", ".join(present))


class WorkflowConflict(ValueError):
    """A recipe write held a workflow_version that is no longer current."""


#: The keys of a JobStep v1 dict (JobStep.to_dict); BUG-2821: any other key is refused, not dropped.
STEP_KEYS = frozenset({"command_id", "schema_version", "params", "confirmed", "note", "step_id", "group",
                       "fixed_reference"})


def unknown_recipe(name, saved):
    """BUG-2820: the refusal of a recipe name that is not saved, naming it and the saved ones (not a bare KeyError)."""
    listed = ", ".join(repr(item) for item in sorted(saved)) if saved else ""
    return ValueError(f"Unknown recipe name {name!r}: "
                      + (f"the saved recipes are {listed}" if listed else "this document has no saved recipes")
                      + "; workflow_state lists them and workflow_put saves one")


def _words(value):
    """Every text inside a step's parameter value; a face reference gives the object it names."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple, set)):
        return [word for item in value for word in _words(item)]
    if isinstance(value, FaceQuery):
        return _words(value.body)
    word = getattr(value, "object_name", value)
    return [word] if isinstance(word, str) else []


def _made_by(row, alias, runs=()):
    """The names a step's object goes by: the one its parameters give, and those its last run made."""
    names = {JobStep.from_dict(row).params.get("name")}
    for step in (runs[-1].get("steps") or ()) if runs else ():
        if step.get("step_id") == alias:
            names |= {getattr(ref, "identifier", None) for ref in decode(step.get("created") or ())}
    names = {name for name in names if isinstance(name, str) and name}
    return names | {re.sub(r"\W", "_", name) for name in names}  # a label and the document's name for it


def later_step_using(rows, alias, runs=()):
    """F-15-6: (step, object) of the first step after *alias* that names the object *alias* makes, or None. Such a
    step is no OutputRef, so `validate_steps` does not see it."""
    from ..facade.param_spec import NAME, NEW_NAME, SPEC, Enum  # noqa: PLC0415
    aliases = [row.get("step_id") or str(index) for index, row in enumerate(rows, 1)]
    at = aliases.index(alias)
    names = _made_by(rows[at], alias, runs)
    for other, row in zip(aliases[:at], rows[:at]):
        names -= _made_by(row, other, runs)
    for other, row in zip(aliases[at + 1:], rows[at + 1:]):
        step = JobStep.from_dict(row)
        spec = SPEC.get(step.command_id, {})
        for key, value in step.params.items():
            kind = getattr(spec.get(key), "type", None)
            if key == "name" or kind is NAME or kind is NEW_NAME or isinstance(kind, Enum):
                continue  # what the step makes, or a choice: no reference
            for word in _words(value):
                found = next((n for n in names if word == n or word.startswith((n + ".", n + "#"))), None)
                if found:
                    return other, found
        names -= _made_by(row, other, runs)
    return None


class RecipeStore:
    """A document's recipes and their ``workflow_version``, kept in its
    workflow property. Every read and write goes back to the property, so the
    panel, the session recorder and the MCP tools never overwrite each other."""

    def __init__(self, facade):
        self.facade = facade
        self.document = facade.document
        self._memory = ({}, 0)  # a documentless (metadata-only) host
        self._raw, self._payload = None, {}

    def _parsed(self):
        """The workflow property, parsed. Parsed again only when another writer
        changed it (BUG-039: parsing it per recorded step made a session quadratic)."""
        raw = getattr(self.document, PROPERTY, "")
        if raw != self._raw:
            self._raw, self._payload = raw, (json.loads(raw) if raw else {})
        return self._payload

    def snapshot(self):
        if self.document is None:
            return copy.deepcopy(self._memory[0]), self._memory[1]
        raw = getattr(self.document, PROPERTY, "")
        payload = json.loads(raw) if raw else {}
        return payload.get("recipes", {}), int(payload.get("workflow_version", 0))

    @property
    def version(self):
        if self.document is None:
            return self._memory[1]
        return int(self._parsed().get("workflow_version", 0))

    def names(self):
        """The recipe names, without parsing or copying the recipes again."""
        return set(self._memory[0] if self.document is None else self._parsed().get("recipes", {}))

    def steps(self, name):
        """How many steps recipe *name* holds, without copying the recipes."""
        recipes = self._memory[0] if self.document is None else self._parsed().get("recipes", {})
        return len(recipes[name]["steps"])

    def put(self, name, recipe, expected_version=None):
        return self.update(name, lambda _previous: copy.deepcopy(recipe), expected_version)

    def update(self, name, fn, expected_version=None):
        """Apply ``fn(recipe_or_None) -> recipe`` to the latest recipes.

        With a document, ``fn`` gets the stored recipe itself, not a copy, and
        must not keep a reference it later changes."""
        if self.document is None:
            recipes, version = self.snapshot()
            fresh = copy.deepcopy(recipes.get(name))
        else:
            payload = self._parsed()
            recipes, version = dict(payload.get("recipes", {})), int(payload.get("workflow_version", 0))
            fresh = recipes.get(name)
        if expected_version is not None and expected_version != version:
            raise WorkflowConflict(f"Recipes changed (workflow version {version}, expected {expected_version}); reload them")
        version += 1
        if self.document is None:
            recipes[name] = fn(fresh)
            self._memory = (copy.deepcopy(recipes), version)
            return version
        try:
            recipes[name] = fn(fresh)
            self._raw, self._payload = save_to_document(self.facade, recipes, workflow_version=version,
                                                        previous=payload, current=self._raw)
        except BaseException:
            self._raw = None  # fn may have changed the parsed copy; the property is the truth
            raise
        return version


_STORES = {}
_CLOSE_OBSERVER = [None]


def document_observers():
    """(add, remove) for FoamCAD document observers, or None without the kernel (PLAN-022 R3, agent/rebuild.py)."""
    try:
        import FoamApp  # noqa: PLC0415 - deferred kernel import (adapter file)
    except ImportError:
        return None
    return FoamApp.addDocumentObserver, FoamApp.removeDocumentObserver


class _StoreEviction:
    """Drop a closed document's RecipeStore at once (BUG-1481).

    The store holds its Facade, and with it the document's RevisionGraph and
    OperationJournal. Purging only when the next new store was made kept every
    closed document's history alive until then.
    """

    def slotDeletedDocument(self, document):  # noqa: N802 - FoamCAD observer slot name
        store = _STORES.get(id(document))
        if store is not None and store.document is document:
            del _STORES[id(document)]


def _observe_closes():
    if _CLOSE_OBSERVER[0] is not None:
        return
    try:
        import FoamApp  # noqa: PLC0415 - deferred kernel import (adapter file)
        observer = _StoreEviction()
        FoamApp.addDocumentObserver(observer)
        _CLOSE_OBSERVER[0] = observer
    except Exception:  # noqa: BLE001 - no kernel: the lazy purge below still runs
        pass


def recipe_store(facade):
    """The one RecipeStore of *facade*'s document."""
    document = facade.document
    if document is None:
        if getattr(facade, "_recipe_store", None) is None:
            facade._recipe_store = RecipeStore(facade)
        return facade._recipe_store
    store = _STORES.get(id(document))
    if store is None or store.document is not document:
        for key, old in list(_STORES.items()):
            try:
                old.document.Name
            except Exception:  # a closed FoamCAD document
                del _STORES[key]
        _observe_closes()
        store = _STORES[id(document)] = RecipeStore(facade)
    store.facade = facade  # the graph saved with the recipes is the latest facade's
    return store


_SKIPPED_ON_SAVE = ("graph", "journal")


def _previous_fields(raw, until_graph=False):
    """The workflow property *raw* parsed without its graph and journal, which a save rewrites from the facade:
    the rest (document id, recipes, versions, execution, checkpoint folder) is all a save keeps from it.

    q19 native remainder: the first save after an open parsed the whole property (47 MB, 2,469 revisions on the
    airliner) only to drop the graph and journal, 1.2-1.7 s and some 220 pymalloc arenas of churn per save. The
    skipped values are still scanned by the C decoder, but each of their objects is dropped when it closes.
    Anything that is not a plain top-level object falls back to ``json.loads``.

    BUG-5107: with *until_graph* the reading stops at the graph or journal. The keys are written sorted, so the
    checkpoint folder and the document id come before them, and the many MB behind are not read.
    """
    if not raw:
        return {}
    from json.decoder import JSONDecoder, WHITESPACE, scanstring  # noqa: PLC0415
    keep, skip = JSONDecoder(), JSONDecoder(object_pairs_hook=lambda pairs: None)

    def blank(index):
        return WHITESPACE.match(raw, index).end()
    try:
        index = blank(0)
        if raw[index] != "{":
            raise ValueError
        fields, index = {}, blank(index + 1)
        while raw[index] != "}":
            if raw[index] != '"':
                raise ValueError
            key, index = scanstring(raw, index + 1)
            if until_graph and key in _SKIPPED_ON_SAVE:
                return fields
            index = blank(index)
            if raw[index] != ":":
                raise ValueError
            value, index = (skip if key in _SKIPPED_ON_SAVE else keep).raw_decode(raw, blank(index + 1))
            if key in _SKIPPED_ON_SAVE:
                fields.pop(key, None)
            else:
                fields[key] = value
            index = blank(index)
            if raw[index] == ",":
                index = blank(index + 1)
                if raw[index] == "}":
                    raise ValueError
            elif raw[index] != "}":
                raise ValueError
        if blank(index + 1) != len(raw):
            raise ValueError
        return fields
    except (ValueError, IndexError):
        return json.loads(raw)  # not a plain object: parsed (or refused) exactly as before


def persist(facade):
    """Write *facade*'s workflow property for a native save, through its
    RecipeStore's parsed copy. BUG-106: the history observer persists on every
    save, including each checkpoint's ``saveCopy``; parsing the many-MB property
    afresh there (and the store then parsing the rewrite) cost seconds per part."""
    store = recipe_store(facade)
    if store.document is None:
        return save_to_document(facade)
    # BUG-4494 (R30 part B): the first save after the open, with the property untouched since it was loaded, keeps
    # the fields parsed then and does not read the property back (45 ms on the airliner's 47 MB)
    fields = unwritten_fields(getattr(facade, "_graph", None), store.document) if store._raw is None else None
    if fields is not None:
        try:
            store._raw, store._payload = save_to_document(facade, fields.get("recipes", {}), previous=fields)
        except BaseException:
            store._raw = None
            raise
        return store._raw, store._payload
    raw = getattr(store.document, PROPERTY, "")
    if raw == store._raw:
        previous = store._payload
    else:  # BUG-4494: the fields parsed at the open, while the property is still that text
        previous = loaded_fields(getattr(facade, "_graph", None), raw) if raw else None
        if previous is None:
            previous = _previous_fields(raw)
    try:
        store._raw, store._payload = save_to_document(facade, previous.get("recipes", {}), previous=previous,
                                                    current=raw)
    except BaseException:
        store._raw = None
        raise
    return store._raw, store._payload


def _payload(document):
    raw = getattr(document, PROPERTY, "") if document is not None else ""
    return json.loads(raw) if raw else {}


def _norm(path):
    return os.path.normcase(os.path.abspath(str(path))) if path else ""


def _app_data_checkpoints():
    import FoamApp
    return Path(FoamApp.getUserAppDataDir()) / "FoamCAD" / "checkpoints"


def default_checkpoint_root(document, payload=None):
    """Where a document's checkpoints belong for its current file name.
    *payload* is the workflow property already parsed, when the caller has it."""
    native_path = getattr(document, "FileName", "")
    if not native_path:
        identity = (_payload(document) if payload is None else payload).get("document_id")
        return _app_data_checkpoints() / identity if identity else None
    parent = Path(native_path).parent
    if (parent / "manifest.json").is_file() and (parent / "checkpoints").is_dir():
        return parent / "checkpoints"
    if parent.name == "checkpoints":
        return parent
    if parent.name == "branches":
        return parent.parent if parent.parent.name == "checkpoints" else parent.parent / "checkpoints"
    # A checkpoint restored from app data keeps its folder: nesting a
    # .workflow/checkpoints under it overran FoamCAD's save path limit (BUG-082).
    try:
        if _norm(parent.parent) == _norm(_app_data_checkpoints()):
            return parent
    except ImportError:
        pass
    return Path(native_path).with_suffix(".workflow") / "checkpoints"


def checkpoint_root(document, payload=None):
    """The checkpoint folder in use: the one recorded in the workflow property
    while the file name it was recorded for is unchanged, else the default."""
    payload = _payload(document) if payload is None else payload
    recorded = payload.get("checkpoint_folder") or {}
    if recorded.get("path") and _norm(recorded.get("file")) == _norm(getattr(document, "FileName", "")):
        return Path(recorded["path"])
    return default_checkpoint_root(document, payload)


def checkpoint_folders(document):
    """Restore search order: the recorded folder, beside the file, then app data by document ID."""
    payload, folders = _payload(document), []
    if (payload.get("checkpoint_folder") or {}).get("path"):
        folders.append(Path(payload["checkpoint_folder"]["path"]))
    if getattr(document, "FileName", ""):
        folders.append(default_checkpoint_root(document))
    if payload.get("document_id"):
        try:
            folders.append(_app_data_checkpoints() / payload["document_id"])
        except ImportError:
            pass
    return list({_norm(folder): folder for folder in folders}.values())


def branch_file(folder, label):
    """D-B093-5: the file a restored checkpoint or an opened bundle is copied to, named after its label ("Housing —
    restored", then "Housing — restored 2", ...): the document opens with that label and a name made from it,
    unchanged. A generated identifier named the document (a43627e5_233c_...), and setting the label afterwards marked
    it changed. Characters a file name cannot hold become "_"."""
    stem = "".join("_" if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in str(label))[:60].strip(" .") or "Branch"
    candidate, number = folder / (stem + ".foamcad"), 2
    while candidate.exists():
        candidate, number = folder / f"{stem} {number}.foamcad", number + 1
    return candidate


def _record_checkpoint_folder(document, directory, payload=None):
    """Record *directory* in the workflow property; returns the new text, or
    None when it was already recorded. A given *payload* is updated in place."""
    payload = _payload(document) if payload is None else payload
    entry = {"path": str(directory), "file": getattr(document, "FileName", "") or ""}
    if payload and payload.get("checkpoint_folder") != entry:
        payload["checkpoint_folder"] = entry
        text = _dumps(payload)
        setattr(document, PROPERTY, text)
        return text
    return None


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _document_revisions(payload):
    """The revision ids of the document whose workflow property is *payload*, or None when it has no readable graph."""
    try:
        return {str(row["rev_id"]) for row in decode(payload["graph"])["revisions"]}
    except (KeyError, TypeError, ValueError):
        return None


def _own_checkpoint(checkpoint, revisions):
    """BUG-3452: whether *checkpoint* belongs to the document with *revisions*.

    A server started with ``--checkpoints <folder>`` writes every document's checkpoints into that one folder, so the
    folder holds other documents' checkpoints too (32,000 files after an MCP sweep). Save As and the workflow bundle
    copied all of them, hashing each twice: minutes per save, and no reply within the client's timeout. A checkpoint
    whose record names a revision of this document is its own; one without a readable record is kept as before."""
    if revisions is None:
        return True
    try:
        record = json.loads(checkpoint.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return not isinstance(record, dict) or str(record.get("revision")) in revisions


def migrate_checkpoints(document, filename, run=None):
    """On Save and Save As, copy the checkpoints beside the newly named file.

    Runs as the save starts, so the saved file records its new folder. A
    ``saveCopy`` (checkpoints, previews) keeps the document's file name and is
    ignored. Each copy is published only after its SHA-256 matches. The old
    folder is kept: after Save As it still serves the old file, and branches
    restored from an unsaved document live inside it. An unsaved document's
    app-data folder is pruned once the save finishes
    (``prune_app_data_checkpoints``).

    BUG-4468: with ``run`` the copying is not done here but handed over as
    ``run(copy, previous)``: ``copy()`` copies as above and returns the count,
    ``previous`` is the folder record before this save. The new folder is
    recorded at once, so ``copied`` is None in the result.
    """
    current = getattr(document, "FileName", "") or ""
    if not current or _norm(filename) != _norm(current):
        return None  # BUG-106: before parsing the property, which every checkpoint copy paid
    recorded = _previous_fields(getattr(document, PROPERTY, ""), until_graph=True).get("checkpoint_folder") or {}
    if recorded.get("path") and _norm(recorded.get("file")) == _norm(current):
        return None  # BUG-5107: a later save under the same name, before parsing the whole property
    payload = _payload(document)
    if not payload:
        return None
    recorded = payload.get("checkpoint_folder") or {}
    target = default_checkpoint_root(document)
    source = Path(recorded["path"]) if recorded.get("path") else None
    if source is None and payload.get("document_id"):
        try:
            source = _app_data_checkpoints() / payload["document_id"]
        except ImportError:
            pass
    revisions = _document_revisions(payload)
    if source is not None and recorded.get("path") and _holds_own(target, revisions):
        # BUG-4122: the file was copied with its folder, whose checkpoints are its own; the folder its record names
        # (another drive's, a spun-down disk here) was read on the GUI thread as the save began: a 5 s hang.
        source = None

    def copy():
        copied = 0
        if source is not None and source.is_dir() and _norm(source) != _norm(target):
            for checkpoint in sorted([*source.glob("*.foamcad"), *source.glob("*.FCStd")]):
                if not _own_checkpoint(checkpoint, revisions):
                    continue
                for item in (checkpoint, checkpoint.with_suffix(".json")):
                    if not item.is_file():
                        continue
                    destination, digest = target / item.name, _sha256(item)
                    if destination.is_file() and _sha256(destination) == digest:
                        continue
                    if destination.exists():
                        raise ValueError("A different checkpoint already exists at " + str(destination))
                    target.mkdir(parents=True, exist_ok=True)
                    pending = destination.with_name(destination.name + ".copying")
                    shutil.copy2(item, pending)
                    if _sha256(pending) != digest:
                        pending.unlink()
                        raise ValueError("Checkpoint copy failed its SHA-256 check: " + item.name)
                    os.replace(pending, destination)
                    copied += 1
        return copied

    previous = recorded or None
    copied = copy() if run is None else None
    payload["checkpoint_folder"] = {"path": str(target), "file": current}
    setattr(document, PROPERTY, json.dumps(payload, sort_keys=True, allow_nan=False))
    if run is not None:
        run(copy, previous)
    return {"from": str(source) if source else None, "to": str(target), "copied": copied}


def _holds_own(folder, revisions) -> bool:
    """BUG-4122: whether *folder* already holds a checkpoint of the document with *revisions*."""
    if folder is None or not folder.is_dir():
        return False
    return any(_own_checkpoint(path, revisions) for path in (*folder.glob("*.foamcad"), *folder.glob("*.FCStd")))


def _prune_setting():
    """Preference "Remove app-data checkpoints after the first save" (default on)."""
    try:
        import FoamApp
        return FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").GetBool(
            "CheckpointPruneAppData", True)
    except (ImportError, AttributeError):
        return True


def prune_app_data_checkpoints(document):
    """ISSUE-28: after an unsaved document's first save, delete its app-data
    checkpoints whose SHA-256-verified copies now sit beside the file.

    Only the app-data folder of this document ID is pruned, never a folder
    beside a file (it still serves that file after Save As). Nothing is pruned
    while the folder holds restored branches, which may be open from it.
    """
    payload = _previous_fields(getattr(document, PROPERTY, ""), until_graph=True)  # BUG-5107
    recorded = payload.get("checkpoint_folder") or {}
    identity = payload.get("document_id")
    if not identity or not recorded.get("path") or not getattr(document, "FileName", ""):
        return 0
    try:
        source = _app_data_checkpoints() / identity
    except ImportError:
        return 0
    target = Path(recorded["path"])
    if not source.is_dir() or _norm(source) == _norm(target) or _norm(recorded.get("file")) != _norm(document.FileName):
        return 0
    if any(item.is_file() for item in source.rglob("*") if item.parent != source):
        return 0  # branches or execution data live here
    removed = 0
    for item in sorted(source.iterdir()):
        copy_ = target / item.name
        if item.is_file() and item.suffix.lower() in (".foamcad", ".fcstd", ".json") and copy_.is_file() \
                and _sha256(copy_) == _sha256(item):
            item.unlink()
            removed += 1
    try:
        source.rmdir()  # only when nothing else is left
    except OSError:
        pass
    return removed


class _CheckpointMigration:
    """BUG-4468: the checkpoints are copied on a thread. Hashing and copying them on the GUI thread as the first save
    began held it for up to a second (R29 item 6); the save's own finish (or the next save) waits for that copy."""

    def __init__(self):
        self._copies = {}   # document key -> (thread, outcome, folder record before the save)

    def slotStartSaveDocument(self, document, filename):
        from ..replica.sliced_snapshot import is_replica_copy  # noqa: PLC0415
        if is_replica_copy(filename):   # BUG-2663: no checkpoints beside a worker's replica copy
            return
        if _norm(filename) == _norm(getattr(document, "FileName", "")):
            self._settle(document)      # a copy still running from the save before finishes first
        try:
            migrate_checkpoints(document, filename, run=lambda copy, previous: self._copy_later(document, copy,
                                                                                                previous))
        except Exception as exc:  # the old folder still holds every checkpoint
            _warn_not_copied(exc)

    def _copy_later(self, document, copy, previous):
        outcome = {}

        def work():
            try:
                outcome["copied"] = copy()
            except Exception as exc:  # noqa: BLE001 - reported on the GUI thread by _settle
                outcome["error"] = exc

        thread = threading.Thread(target=work, name="FoamCAD checkpoint copy")
        self._copies[_document_key(document)] = (thread, outcome, previous)
        thread.start()

    def _settle(self, document):
        """Wait for *document*'s checkpoint copy (normally long finished). On a failure the record goes back to the
        old folder, which still holds every checkpoint, so they stay found and the next save copies them again."""
        pending = self._copies.pop(_document_key(document), None)
        if pending is None:
            return
        thread, outcome, previous = pending
        thread.join()
        if "error" not in outcome:
            return
        payload = _payload(document)
        if previous:
            payload["checkpoint_folder"] = previous
        else:
            payload.pop("checkpoint_folder", None)
        setattr(document, PROPERTY, json.dumps(payload, sort_keys=True, allow_nan=False))
        _warn_not_copied(outcome["error"])

    def slotFinishSaveDocument(self, document, filename):
        # After the save, so a failed save never loses the app-data copies.
        if _norm(filename) != _norm(getattr(document, "FileName", "")):
            return
        self._settle(document)
        if not _prune_setting():
            return
        try:
            prune_app_data_checkpoints(document)
        except Exception as exc:
            import FoamApp
            FoamApp.Console.PrintWarning(f"[FoamCAD] app-data checkpoints were not removed: {exc}\n")


def _document_key(document):
    return getattr(document, "Name", None) or id(document)


def _warn_not_copied(exc):
    import FoamApp
    FoamApp.Console.PrintWarning(f"[FoamCAD] checkpoints were not copied beside the saved file: {exc}\n")


_MIGRATION = []


def install_checkpoint_migration():
    """Observe Save / Save As once per process (no-op without FoamCAD)."""
    if not _MIGRATION:
        try:
            import FoamApp
        except ImportError:
            return None
        if not hasattr(FoamApp, "addDocumentObserver"):
            return None
        _MIGRATION.append(_CheckpointMigration())
        FoamApp.addDocumentObserver(_MIGRATION[0])
    return _MIGRATION[0]


_DOCUMENT_PREFERENCES = "User parameter:BaseApp/Preferences/Document"


@contextlib.contextmanager
def _fast_native_copy():
    """While a checkpoint copy is written: binary BREP and zip level 1.

    The text BREP at FoamCAD's default level 7 made a checkpoint of a 57 MB
    model take 14 s; binary BREP at level 1 takes about 2 s and stock FoamCAD
    reads it back (every shape the same, an empty one included: BUG-3066 made it read cleanly, with no
    "Reading failed"). Only the copy changes: the user's two Document preferences
    are restored exactly afterwards (removed again when they were unset), so
    their own saves keep their settings. A no-op without FoamCAD."""
    try:
        import FoamApp
        group = FoamApp.ParamGet(_DOCUMENT_PREFERENCES)
        had_level, had_binary = "CompressionLevel" in group.GetInts(), "SaveBinaryBrep" in group.GetBools()
        level, binary = group.GetInt("CompressionLevel", 7), group.GetBool("SaveBinaryBrep", False)
    except Exception:  # no FoamCAD, or a test's stub of it: the copy is written as configured
        group = None
    if group is None:
        yield
        return
    group.SetInt("CompressionLevel", min(level, 1))
    group.SetBool("SaveBinaryBrep", True)
    try:
        yield
    finally:
        if had_level:
            group.SetInt("CompressionLevel", level)
        else:
            group.RemInt("CompressionLevel")
        if had_binary:
            group.SetBool("SaveBinaryBrep", binary)
        else:
            group.RemBool("SaveBinaryBrep")


class WorkflowService:
    def __init__(self, facade, checkpoint_directory=None, follow_document=False):
        """``follow_document`` resolves the checkpoint folder from the document
        on every use (``checkpoint_root``), so it follows Save and Save As."""
        self.facade = facade
        self.store = recipe_store(facade)
        self._checkpoint_directory = Path(checkpoint_directory).resolve() if checkpoint_directory else None
        self._follow = follow_document and not checkpoint_directory
        if self._follow:
            if facade.document is not None and not getattr(facade.document, PROPERTY, ""):
                save_to_document(facade)  # the document ID names its app-data folder
            install_checkpoint_migration()

    @property
    def recipes(self):
        return self.store.snapshot()[0]

    @property
    def checkpoint_directory(self):
        return self._directory()

    def _directory(self, payload=None):
        if self._follow and self.facade.document is not None:
            root = checkpoint_root(self.facade.document, payload)
            return root.resolve() if root else None
        return self._checkpoint_directory

    @checkpoint_directory.setter
    def checkpoint_directory(self, value):
        self._checkpoint_directory, self._follow = Path(value).resolve() if value else None, False

    def state(self):
        recipes, version = self.store.snapshot()
        return {"revision": str(self.facade.head), "workflow_version": version, "recipes": recipes,
                "history": [{**entry.to_dict(), "params": encode(entry.params), "effect": journal_effect(entry)}
                            for entry in self.facade.journal]}

    def execution(self):
        from .execution import Execution
        return Execution(self)

    def inspect(self):
        from .inspection import inspect_document
        return inspect_document(self.facade.document, self.facade)

    def rebuild(self, expected_revision, **options):
        """PLAN-022 R3 `model_rebuild`: set parameters, rebuild, check and export in one call (see agent/rebuild.py)."""
        from .rebuild import model_rebuild
        return model_rebuild(self, expected_revision, **options)

    def edit(self, name, steps, expected_revision, expected_version=None):
        """Edit executed recipes on their original base, never duplicate them."""
        if str(self.facade.head) != expected_revision:
            raise StaleRevision('Workflow revision conflict', expected_revision=expected_revision,
                                current_revision=str(self.facade.head))
        recipes, version = self.store.snapshot()
        if expected_version is not None and expected_version != version:
            raise WorkflowConflict(f"Recipes changed (workflow version {version}, expected {expected_version}); reload them")
        if name not in recipes:
            raise unknown_recipe(name, recipes)
        original = recipes[name]
        execution = self.execution().state()
        if execution.get('status') in ('ready', 'paused'):
            raise ValueError('Cancel the active execution before editing its recipe')
        self.validate_steps(steps, self.facade._handlers)
        if original.get('runs'):
            checkpoints = original.get('checkpoints', [])
            if not checkpoints:
                raise ValueError('This executed recipe needs a base checkpoint before it can be rebuilt')
            self.restore_checkpoint(checkpoints[0]['id'])
            self.store.put(name, original)
            expected_version = None  # the branch has its own recipe store
        return self.put(name, steps, str(self.facade.head), expected_version)

    def suppress(self, name, step_id, expected_revision, expected_version=None):
        recipe = self.recipe(name)
        rows = recipe['steps']
        remaining = [row for index, row in enumerate(rows, 1)
                     if (row.get('step_id') or str(index)) != step_id]
        if len(remaining) == len(rows):
            raise ValueError('Unknown workflow step')
        if not remaining:
            raise ValueError('Restore the base checkpoint to remove the entire workflow')
        # Dependent consumers must be explicitly retargeted, never guessed.
        used = later_step_using(rows, step_id, recipe.get('runs') or ())
        if used:
            raise ValueError(f"Step '{step_id}' cannot be suppressed: the later step '{used[0]}' uses its object "
                             f"'{used[1]}'. Change or suppress '{used[0]}' first.")
        return self.edit(name, remaining, expected_revision, expected_version)

    def recipe(self, name):
        """The saved recipe *name*; BUG-2820: an unknown name is refused naming it and the saved recipes."""
        recipes = self.recipes
        if name not in recipes:
            raise unknown_recipe(name, recipes)
        return recipes[name]

    @staticmethod
    def validate_steps(steps, registered=None):
        """Decode and check JobStep v1 dicts. With *registered* (the facade's operation ids), BUG-2821: a step or
        CAD.BATCH child whose operation is not registered is refused now, not at run time."""
        for index, step in enumerate(steps, 1):
            unknown = sorted(set(step) - STEP_KEYS) if isinstance(step, dict) else []
            if unknown:
                raise ValueError(f"Workflow step {step.get('step_id') or index} (steps[{index - 1}]): unknown key(s) "
                                 f"{unknown}; a step has {sorted(STEP_KEYS)}")
        decoded = [JobStep.from_dict(step) for step in steps]
        seen = set()
        def visit(value, local=frozenset()):
            if isinstance(value, OutputRef) and value.step not in seen and value.step not in local:
                raise ValueError('Missing or forward workflow output: ' + value.step)
            if isinstance(value, FaceQuery):
                visit(value.body, local)
            if isinstance(value, dict):
                for item in value.values():
                    visit(item, local)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    visit(item, local)
        def pending(value):
            if isinstance(value, (OutputRef, FaceQuery)):
                return True
            if isinstance(value, dict):
                return any(pending(item) for item in value.values())
            if isinstance(value, (list, tuple)):
                return any(pending(item) for item in value)
            return False
        for index, step in enumerate(decoded, 1):
            alias = step.step_id or str(index)
            if alias in seen:
                raise ValueError('Workflow step identifiers must be unique')
            if registered is not None:
                children = step.params.get("steps") if step.command_id == "CAD.BATCH" else None
                operations = [step.command_id] + [child.get("operation") for child in children or ()
                                                  if isinstance(child, dict)]
                missing = next((op for op in operations if isinstance(op, str) and op not in registered), None)
                if missing is not None:
                    exc = ValueError(
                        f"Workflow step {alias} (steps[{index - 1}]): no operation {missing!r} is registered in this "
                        f"session; check the spelling against capabilities (ids look like CAD.FILLET or "
                        f"DIRECT.PULL.PLANAR)")
                    _name_step(exc, alias, index, step)
                    raise exc
            # BUG-291: a bad parameter is refused now, typed, not at execution_step.
            try:
                visit(step.params, batch_children(step.command_id, step.params))  # BUG-150
                for key, value in step.params.items():  # the Facade's Contract A.3 rule
                    if isinstance(value, float) and not bare_number_allowed(step.command_id, key):
                        raise InvalidParameter(
                            f"{step.command_id}: parameter {key!r} is a bare number ({value}); dimensional "
                            f"parameters must be a Quantity with an explicit unit (Contract A.3)")
                check_params(step.command_id, step.params,
                             frozenset(key for key, value in step.params.items() if pending(value)),
                             draft=True)
            except InvalidParameter as exc:
                exc.args = (f"Workflow step {alias}: {exc}",)
                _name_step(exc, alias, index, step)
                raise
            except ValueError as exc:  # PLAN-022 R4: a forward or missing output names its step
                _name_step(exc, alias, index, step)
                raise
            seen.add(alias)
        return decoded

    def checkpoint(self, label):
        if not isinstance(label, str) or not label.strip():
            # BUG-3423 (W7-X7): label="" was accepted, leaving a checkpoint nobody can tell apart
            raise ValueError(f"workflow_checkpoint: label must name the checkpoint (a non-blank text); got {label!r}")
        if self.facade.document is None or (self._checkpoint_directory is None and not self._follow):
            raise ValueError("This host has no native checkpoint directory configured")
        # BUG-086: a copy saved mid-load stores empty shapes and no element maps.
        refuse_if_restoring(self.facade.document, "checkpoint")
        # BUG-4397: a checkpoint is bookkeeping, never an undo step. What it writes (the workflow property, and the
        # view state the GUI's save observers write during the copy) was recorded under whatever transaction name
        # was active: an armed tool's (the sketcher's Dimension) became a 'Dimension' step on the first agent request.
        with outside_undo():
            document, store = self.facade.document, self.store
            if store.document is document:
                # The property is parsed once (the store's cache), not four times:
                # it is many MB in a long session (live-session checkpoint cost).
                previous = store._parsed()
                text, payload = save_to_document(self.facade, previous.get("recipes", {}), previous=previous)
                store._raw, store._payload = text, payload
            else:
                text, payload = save_to_document(self.facade)  # also gives a new document its ID
            directory = self._directory(payload)
            directory.mkdir(parents=True, exist_ok=True)
            # Recorded before the copy, so a branch opened from it knows the folder.
            text = _record_checkpoint_folder(document, directory, payload)
            if text is not None and store.document is document:
                store._raw, store._payload = text, payload
            install_checkpoint_migration()
            identifier = str(uuid.uuid4())
            path = directory / (identifier + ".foamcad")
            with _fast_native_copy():
                document.saveCopy(str(path))
        record = {"id": identifier, "label": str(label), "revision": str(self.facade.head),
                  "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        temporary = path.with_suffix('.pending')
        temporary.write_text(json.dumps(record), encoding="utf-8")
        os.replace(temporary, path.with_suffix('.json'))
        return record

    def located(self, record):
        """*record* plus its absolute file and folder, for MCP replies (SM-05).
        Records kept in recipes stay path-free: a moved model keeps them valid."""
        folder = self.checkpoint_directory
        path = folder / (record["id"] + ".foamcad")
        if not path.is_file() and (folder / (record["id"] + ".FCStd")).is_file():
            path = folder / (record["id"] + ".FCStd")  # a checkpoint written before the rebrand
        return {**record, "folder": str(folder), "path": str(path)}

    def export_bundle(self, directory):
        if self.facade.document is None:
            raise ValueError("A native model is required")
        target = Path(directory).resolve()
        if target.exists() and any(target.iterdir()):
            raise ValueError("Choose an empty directory for the workflow bundle")
        refuse_if_restoring(self.facade.document, "workflow export")  # BUG-086
        target.mkdir(parents=True, exist_ok=True)
        save_to_document(self.facade)
        self.facade.document.saveCopy(str(target / "model.foamcad"), True)
        write_view_state(self.facade.document, str(target / "model.foamcad"))  # BUG-2740
        (target / "workflow.json").write_text(getattr(self.facade.document, PROPERTY), encoding="utf-8")
        if self.checkpoint_directory and self.checkpoint_directory.is_dir():
            checkpoint_target = target / "checkpoints"
            checkpoint_target.mkdir()
            revisions = _document_revisions(_payload(self.facade.document))  # BUG-3452: not other documents' files
            for source in self.checkpoint_directory.iterdir():
                if source.is_file() and source.suffix.lower() in (".foamcad", ".fcstd", ".json") \
                        and _own_checkpoint(source, revisions):
                    shutil.copy2(source, checkpoint_target / source.name)
            execution = self.checkpoint_directory / 'execution'
            if execution.is_dir():
                shutil.copytree(execution, checkpoint_target / 'execution',
                                ignore=shutil.ignore_patterns('branches'))
        files = {p.relative_to(target).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in target.rglob("*") if p.is_file()}
        manifest = {"schema_version": 1, "format": "foamcad.workflow-bundle", "sha256": files}
        (target / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return {"directory": str(target), "files": len(files), "revision": str(self.facade.head)}

    def restore_checkpoint(self, checkpoint_id):
        try:
            identifier = str(uuid.UUID(checkpoint_id))
        except (ValueError, TypeError, AttributeError):  # BUG-2904: not "badly formed hexadecimal UUID string"
            raise ValueError(f"checkpoint_id {checkpoint_id!r} is not a checkpoint id: give the id workflow_checkpoint "
                             f"returned (a UUID); workflow_state lists each recipe's checkpoints") from None
        folders = [self.checkpoint_directory] if self.checkpoint_directory else []
        if self.facade.document is not None:
            folders += checkpoint_folders(self.facade.document)
        if not folders:
            raise ValueError("No checkpoint directory configured")
        path = next((folder / (identifier + extension) for folder in folders
                     for extension in (".foamcad", ".FCStd")
                     if (folder / (identifier + extension)).is_file()), None)
        if path is None:
            # D-B093-2: plain words, no folders or ids: a model copied without its .workflow folder lands here
            raise ValueError("The saved checkpoint this needs (%s) is not with the model: the model was probably "
                             "copied without its .workflow folder. Copy that folder next to the model file, or make "
                             "a new recipe on the current model (workflow_put)" % identifier[:8])
        metadata = path.with_suffix('.json')
        if metadata.is_file():
            record = json.loads(metadata.read_text(encoding='utf-8'))
            if record.get('sha256') and hashlib.sha256(path.read_bytes()).hexdigest() != record['sha256']:
                raise ValueError('Checkpoint checksum mismatch')
        return self._open_native(path, label=self.facade.document.Label + ' — restored')

    def open_bundle(self, directory):
        root = Path(directory).resolve()
        # BUG-2904: a readable refusal, not INTERNAL_FAILURE "[Errno 2] No such file or directory"
        if not root.is_dir():
            raise ValueError(f"Workflow bundle directory '{root}' does not exist or is not a folder")
        if not (root / "manifest.json").is_file():
            raise ValueError(f"'{root}' is not a workflow bundle: it has no manifest.json (workflow_export "
                             f"writes one)")
        try:
            manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise ValueError(f"The manifest.json of workflow bundle '{root}' cannot be read: {exc}") from None
        if manifest.get("format") != "foamcad.workflow-bundle" or manifest.get("schema_version") != 1:
            raise ValueError("Unsupported workflow bundle")
        files = manifest.get("sha256", {})
        model = next((name for name in ("model.foamcad", "model.FCStd") if name in files), None)
        if model is None or "workflow.json" not in files:
            raise ValueError("Bundle is missing its model or workflow history")
        for relative, expected in files.items():
            path = (root / relative).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError("Bundle contains a missing or escaping file")
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError("Bundle checksum mismatch: " + relative)
        result = self._open_native(root / model)
        self.checkpoint_directory = root / "checkpoints"
        return result

    def _open_native(self, path, label='Imported model'):
        # Preserve the current document, including unsaved human work. Restoring
        # opens a separate native editable branch and rebinds this service.
        import FoamApp
        from .persistence import load_from_document
        from ..revision.persistence import load_from_document as load_regions
        from ..facade import Facade
        # Never open the immutable checkpoint itself for editing. Repeated
        # restores must also work when an earlier restored branch is open.
        branch_directory = path.parent / "branches"
        branch_directory.mkdir(exist_ok=True)
        branch_path = branch_file(branch_directory, label)
        shutil.copy2(path, branch_path)
        document = FoamApp.openDocument(str(branch_path))  # its label is the file's name
        graph, journal = load_from_document(document)
        if graph is None:
            raise ValueError("Checkpoint has no workflow history")
        facade = Facade(graph=graph, journal=journal, regions=load_regions(document),
                        capabilities=self.facade.capabilities(), policy=self.facade._policy, document=document)
        facade._handlers.update(self.facade._handlers)
        self.facade = facade
        self.store = recipe_store(facade)
        return {"document": document.Name, "revision": str(facade.head), "previous_document_preserved": True}

    def put(self, name, steps, expected_revision, expected_version=None):
        if str(self.facade.head) != expected_revision:
            raise StaleRevision("Model changed; read its current revision before editing a recipe",
                                expected_revision=expected_revision, current_revision=str(self.facade.head))
        if not isinstance(name, str) or not name.strip() or not steps:
            raise ValueError("A recipe needs a name and steps")
        decoded = self.validate_steps(steps, self.facade._handlers)
        def replace(previous):
            previous = previous or {}
            versions = previous.get("versions", [])
            if previous:
                versions.append({k: v for k, v in previous.items() if k != "versions"})
            return {"schema_version": 1, "base_revision": expected_revision,
                    "steps": [s.to_dict() for s in decoded], "runs": [], "versions": versions}
        self.store.update(name, replace, expected_version)
        return self.recipes[name]

    def _runnable(self, name, expected_revision):
        """The recipe *name*, refused when the model is not the one it was saved on."""
        recipe = self.recipe(name)
        if recipe["base_revision"] != expected_revision or str(self.facade.head) != expected_revision:
            # D-B093-2: say which side moved; the revision sent can equal the model's while the recipe is older
            why = ("This recipe was saved on an earlier state of the model and runs only on that state. Save it "
                   "again on the current model (Save changes, workflow_edit) or make a new recipe from it "
                   "(workflow_put), then run it" if str(self.facade.head) == expected_revision
                   else "Recipe base revision changed; explicitly update the recipe before running")
            raise StaleRevision(why,
                                expected_revision=expected_revision, current_revision=str(self.facade.head),
                                recipe_base_revision=recipe["base_revision"])
        return recipe

    def run(self, name, expected_revision, preview=False, undo_group=False, dry_run=False, values=None):
        recipe = self._runnable(name, expected_revision)
        if dry_run or values is not None:
            if not dry_run:
                raise ValueError("values applies to a dry run (dry_run=true); model_rebuild sets values for real")
            from .dry_run import dry_run as evaluate  # noqa: PLC0415 - PLAN-022 R1
            return evaluate(self, name, recipe, expected_revision, values)
        steps = [JobStep.from_dict(row) for row in recipe["steps"]]
        job_id = str(uuid.uuid4())
        if preview:
            from ..facade.preview import isolated_facade, METRIC_COMMANDS
            # BUG-175: CAD.BATCH admits only in-document children itself, so it
            # stages on the disposable copy like any geometry command.
            # BUG-1923: sketch commands are in-document and side-effect free too (METRIC_COMMANDS),
            # so a sketch recipe previews; a refusal names every command that cannot be staged.
            blocked = list(dict.fromkeys(s.command_id for s in steps
                                         if s.command_id not in METRIC_COMMANDS and s.command_id != "CAD.BATCH"))
            if blocked:
                raise ValueError(
                    f"Staged preview cannot stage {', '.join(blocked)}: they write outside the document, change the "
                    f"model's history or are not geometry commands, so a disposable copy cannot show their effect. "
                    f"Preview a recipe made of geometry and sketch commands, or run these steps with workflow_run "
                    f"(execution_begin gives a checkpoint to restore)")
            with isolated_facade(self.facade) as staged:
                result = JobManager(staged).run(steps, job_id=job_id, expected_revision=expected_revision)
            return {"preview": True, "parent_unchanged": True, "result": result.to_dict()}
        return finished(self._recorded_run(name, recipe, steps, job_id, expected_revision, undo_group))

    def run_stepwise(self, name, expected_revision, before_step=None):
        """`run` as a generator that stops before and after every step (`JobManager.stepwise`), for a caller that
        shows them (BUG-5244). *before_step* (operation id) may refuse a step; the run then ends there, recorded."""
        recipe = self._runnable(name, expected_revision)
        steps = [JobStep.from_dict(row) for row in recipe["steps"]]
        return (yield from self._recorded_run(name, recipe, steps, str(uuid.uuid4()), expected_revision, False,
                                              before_step))

    def _recorded_run(self, name, recipe, steps, job_id, expected_revision, undo_group, before_step=None):
        records = []
        called, checkpoint_s = time.perf_counter(), {}  # PLAN-022 R3: where a run's time goes
        def checkpoint_step(index, total, command):
            if self.checkpoint_directory is not None:
                started = time.perf_counter()
                records.append(self.checkpoint(f"Before step {index}/{total}: {command}"))
                checkpoint_s[index] = time.perf_counter() - started
        present = self.existing_bodies(name)  # OD-8 (D-B093-1): measured before the steps add theirs
        if undo_group:
            result = JobManager(self.facade).run(steps, job_id=job_id, expected_revision=expected_revision,
                                                 on_progress=checkpoint_step, undo_group=True)
        else:
            def execute(command):
                if before_step is not None:
                    before_step(command.command_id)
                return self.facade.execute(command)
            result = yield from JobManager(self.facade, step_runner=execute).stepwise(
                steps, job_id=job_id, expected_revision=expected_revision, on_progress=checkpoint_step)
        started = time.perf_counter()
        if self.checkpoint_directory is not None:
            records.append(self.checkpoint("Workflow completed" if result.ok else "Workflow stopped"))
        final_checkpoint_s = time.perf_counter() - started
        for outcome in result.steps:
            outcome.timing["checkpoint_s"] = round(checkpoint_s.get(outcome.index, 0.0), 4)
        def record_run(latest):
            latest = latest or recipe
            append_run(latest, result.to_dict())
            latest.setdefault("checkpoints", []).extend(records)
            return latest
        started = time.perf_counter()
        self.store.update(name, record_run)
        result.timing.update(checkpoint_s=round(sum(checkpoint_s.values()) + final_checkpoint_s, 4),
                             final_checkpoint_s=round(final_checkpoint_s, 4),
                             record_s=round(time.perf_counter() - started, 4),
                             call_s=round(time.perf_counter() - called, 4))
        out = result.to_dict()
        if present:
            out.setdefault("warnings", []).append(second_set_warning(present))
        return out

    def existing_bodies(self, name) -> list:
        """OD-8 (D-B093-1): the bodies recipe *name* builds that the model already holds (`bodies_present`)."""
        objects = getattr(self.facade.document, "Objects", None) or ()
        held = {str(getattr(o, attr, "")) for o in objects for attr in ("Name", "Label")}
        return bodies_present(self.recipe(name)["steps"], held)
