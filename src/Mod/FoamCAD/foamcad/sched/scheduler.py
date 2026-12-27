# SPDX-License-Identifier: LGPL-2.1-or-later
"""The scheduler (PLAN-019 P3, design 4).

Everything here runs on the owner (GUI) thread: `submit`, `cancel`, `on_report`. Nothing waits: workers are driven
through an `Executor`, whose threads deliver finished reports back with `post(fn)` (a queued Qt signal in the GUI,
a direct call in tests).

Classes of command
  instant   measured under 5 ms (`Resources/instant-ops.json`) and mode EXECUTE: runs inline at once. Correctness
            against a running task comes from the property-level merge (a conflict re-queues the task).
  pinned    `history.FACADE_LEVEL` (undo, redo, save, revert): runs inline on this thread when nothing else is in
            flight (a whole-document write conflicts with everything). A temporary T2 exception until P6.
  routed    everything else: queued, run by a worker on a replica, adopted here.

Admission: a queued task starts when a worker slot is free, its footprint does not conflict with a running task,
and no task ahead of it in the queue conflicts with it. So a conflicting chain commits in submission order and
disjoint tasks commit in completion order (lead decision on P3 Q1). Each adopt is one transaction, one undo step.
A repeated edit of one parameter does not replace the waiting one: every edit runs, in order (BUG-4814).
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from ..facade.envelope import ExecutionMode
from ..facade.result_codec import decode_result
from ..replica.errors import ChangeSetConflict
from ..replica.linked_files import linked_documents
from ..support import file_stamps, open_files
from . import tasks as T
from .adopt import Cancelled, StaleState, rename_document
from .tasks import Priority, Receipt, Task

#: Commands whose worker changeset is known to drop part of what they write, so they stay pinned (in-process)
#: until the replica carries it (2D.2: listed exceptions, each with its evidence). Not a place for slow commands.
#: 2D.4: empty since Test/changeset_gaps_check.py matched PREP.AUTO, CAD.ANALYZE.CONTINUITY and CFD.PERIODIC_SECTOR on
#: a worker with the in-process model (build 1, 6 pass / 0 fail; state_mirror.region_history, read-only doc_props).
#: BUG-2458: CAD.ASSEMBLY.FLEXIBLE was pinned here (3D/flexible-worker-gap.txt) because AssemblyLink::onChanged returns
#: without its base, so Rigid never reached the change journal; Document::onBeforeChangeProperty now journals every
#: write (build 3), and Test/changeset_gaps_check.py gates that no facade op changes a property the journal misses.
#: BUG-3218: the camera store's first save carries an older file's Meta named views into it, and a worker replica
#: does not hold the document's Meta: routed, the save dropped them (live bug3217 check, 4-FQ). Store writes are tiny.
#: PLAN-028: the scene objects carry a Python proxy and group membership that no worker changeset has been shown to
#: carry (not measured: pinned until Test/changeset_gaps_check.py covers them); scene writes are tiny.
#: M7 D-B091-6: a merged changeset that adds a dynamic property to an existing object is undone to the property's
#: default, not removed; after "Show the library colour" and undo, FoamCADColor stayed as black (0, 0, 0), which the
#: next open would paint. In process the undo removes the property (as CAD.APPEARANCE.SET's does).
CHANGESET_GAPS = frozenset({"CAD.CAMERA.SET", "CAD.CAMERA.DELETE", "CAD.SCENE.ENSURE", "CAD.SCENE.SET",
                            "CAD.SCENE.RESET", "CAD.SCENE.LIGHT.ADD", "CAD.SCENE.LIGHT.SET", "CAD.SCENE.LIGHT.DELETE",
                            "CAD.SCENE.RIG", "CAD.SCENE.GRID.SET", "CAD.MATERIAL.SET", "CAD.PART.PROPERTIES.SET"})
#: Commands that need the GUI process itself, so they stay pinned (in-process): BUG-2445, TechDraw's own page export
#: is TechDrawGui, which a headless worker does not have; routed, these wrote the FoamCAD vector fallback instead.
#: Their result names the engine that wrote the file (`engine`: techdraw_gui / foamcad_vector).
#: P24-W4I-001: CAD.DISPLAY.SET sets view-provider properties, which a headless worker does not have (routed, it
#: failed with "no view provider" over MCP and from the ribbon).
#: mcp-live-fix1 (r49): PUB.FOAMMESH_HANDOVER starts FoamMesh through the GUI's Qt launcher
#: (`publish.foammesh_handover.LAUNCHER`), which a headless worker does not have; routed, it answered launched:false
#: from the ribbon and over MCP and FoamMesh never started.
#: D-B076-2: DRAWING.PRINT's "send to printer" hands the sheet to the GUI's print form (`export_ext.PRINTER`), which a
#: worker does not have; routed, it wrote the PDF and said the session had no GUI.
#: M7 OD-5: DRAFT.ANNOTATION_STYLE writes the document's Meta (not on a replica, BUG-3218) and gives the style to the
#: annotations' view providers; routed, apply was refused with "the GUI module is not loaded".
#: D-B087-1/-2: CAD.BIM.SECTION_PLANE's size and symbol live on its view provider (Arch reads DisplayLength /
#: DisplayHeight there); routed, the replica had none, so the plane was 1 mm by 1 mm and the GUI copy drew nothing.
#: BUG-5161: an axis draws its bubbles from its view provider, which only Arch gives it, in the GUI process as it is
#: made; routed, the grid arrived as plain lines with no letters or numbers.
#: DOC.REFERENCES.LOCATE opens the file it links to. Routed (since BUG-4773), only the worker opened it: the link of
#: the user's document led to a file that was not open and stayed on the list of missing references.
GUI_PROCESS = frozenset({"DRAWING.EXPORT.SVG", "DRAWING.EXPORT.PDF", "DRAWING.PRINT", "CAD.DISPLAY.SET",
                         "PUB.FOAMMESH_HANDOVER", "DRAFT.ANNOTATION_STYLE", "CAD.BIM.SECTION_PLANE",
                         "DOC.REFERENCES.LOCATE", "CAD.BIM.GRID", "CAD.BIM.AXIS"})
#: BUG-4779, BUG-4812: `instant-ops.json` was measured on small fixtures, so every instant op states here how large
#: the shapes it works on may be: (which shapes, most faces of them together), or in words why size does not matter.
#: Above the limit it is routed. `Test/test_instant_rules.py` fails for an instant op without an entry.
#:   named       the objects its parameters name; none found: routed
#:   dependents  those and everything built from them, which the edit rebuilds
#:   members     the assembly it names and everything in it
#:   model       every object of the document
#: The limits keep an inline run near 100 ms or less (FoamCADCmd on ERE-3, a shared machine, 2026-12-23: Clearance of
#: two 300-face bodies 1.2 s, Edge Tolerances of 300 faces 8.7 s, a dimension driving 300 faces 0.3 s and one driving
#: 30 pockets 1.0 s, mass of an assembly of two 2000-face parts 2.1 s). BUG-2599: SEM.SELECT_ADJACENT's edge map
#: costs 0.10-0.15 ms a face.
_RECORDS = "writes names, values or settings; no geometry is computed or rebuilt"
_TREE = "reads or writes the tree and the joints, not the shapes (two 2000-face parts: under 60 ms)"
_DISPLAY = "display properties of whole objects (2000 faces: about 10 ms)"
_PAGE = "works on one drawing page; views are drawn by TechDraw's own threads"
INSTANT_RULES = {
    "CAD.APPEARANCE.SET": _DISPLAY,
    "CAD.ASSEMBLY.BOM": _TREE,
    "CAD.ASSEMBLY.CONFIG.DELETE": _RECORDS,
    "CAD.ASSEMBLY.CONFIG.LIST": _RECORDS,
    "CAD.ASSEMBLY.CONFIG.SAVE": ("members", 1000),
    "CAD.ASSEMBLY.DOF": _TREE,
    "CAD.ASSEMBLY.EXPLODE": ("members", 1000),
    "CAD.ASSEMBLY.EXPLODE.LINES": ("members", 400),
    "CAD.ASSEMBLY.EXPLODE.STEP": ("members", 400),
    "CAD.ASSEMBLY.JOINT.QUERY": _TREE,
    "CAD.ASSEMBLY.JOINT.REMOVE": ("members", 400),
    "CAD.ASSEMBLY.MASS": ("members", 300),
    "CAD.ASSEMBLY.MATE.INFER": ("members", 2500),
    "CAD.ASSEMBLY.MOTION.CREATE": _RECORDS,          # run=True is never small (BUG-3464, `_small`)
    "CAD.ASSEMBLY.RENAME": ("members", 400),
    "CAD.CLEARANCE": ("named", 100),
    "CAD.CONTEXT.REFERENCE": ("dependents", 150),
    "CAD.CONTEXT.REPAIR": ("dependents", 150),
    "CAD.CONTEXT.SKETCH": ("dependents", 150),
    "CAD.CONTEXT.UPDATE_MODE": ("dependents", 150),
    "CAD.CURVE.BLEND": ("dependents", 150),
    "CAD.CURVE.COMPOSITE": ("dependents", 150),
    "CAD.CURVE.CREATE": ("dependents", 150),
    "CAD.CURVE.EDIT": ("dependents", 150),
    "CAD.CURVE.FROM_FILE": ("dependents", 150),
    "CAD.CURVE.STYLE": ("dependents", 150),
    "CAD.CURVE.TRIM": ("dependents", 150),
    "CAD.DATUM.CREATE": ("dependents", 150),
    "CAD.GROUP.ASSIGN": ("named", 100),
    "CAD.LAYOUT.CONSUME": ("dependents", 150),
    "CAD.LAYOUT.PUBLISH": ("dependents", 150),
    "CAD.LAYOUT.UNPUBLISH": ("dependents", 150),
    "CAD.LAYOUT.UPDATE_MODE": ("dependents", 150),
    "CAD.OBJECT.RENAME": _RECORDS,
    "CAD.PART.METADATA.SET": _RECORDS,
    "CAD.PART.PROPERTIES.SET": _RECORDS,
    "CAD.REFERENCE.IMAGE": "places one picture; no shape is read",
    "CAD.SKETCH.CHAMFER": ("dependents", 150),
    "CAD.SKETCH.CONSTRAINT.ADD": ("dependents", 150),
    "CAD.SKETCH.CONSTRAINT.REMOVE": ("dependents", 150),
    "CAD.SKETCH.CONSTRAINT.SET": ("dependents", 150),
    "CAD.SKETCH.CORNER_TRIM": ("dependents", 150),
    "CAD.SKETCH.EXTEND": ("dependents", 150),
    "CAD.SKETCH.GEOMETRY.CREATE": ("dependents", 150),
    "CAD.SKETCH.GEOMETRY.DELETE": ("dependents", 150),
    "CAD.SKETCH.MOVE": ("dependents", 150),
    "CAD.SKETCH.OFFSET": ("dependents", 150),
    "CAD.SKETCH.PATTERN.CIRCULAR": ("dependents", 150),
    "CAD.SKETCH.PATTERN.LINEAR": ("dependents", 150),
    "CAD.SKETCH.RECTANGLE": ("dependents", 150),
    "CAD.SKETCH.REGION.SYNC": ("dependents", 150),
    "CAD.SKETCH.ROTATE": ("dependents", 150),
    "CAD.SKETCH.SCALE": ("dependents", 150),
    "CAD.SKETCH.STATUS": "reads one sketch",
    "CAD.SKETCH.TRIM": ("dependents", 150),
    "CAD.SKETCH3D.CREATE": ("dependents", 150),
    "CAD.SURFACE.PLANAR": ("dependents", 60),
    "CAD.SURFACE.RULED": ("dependents", 60),
    "CAD.SURFACE.TOLERANCE": ("named", 30),
    "CAD.VISIBILITY.FACES": ("named", 200),
    "CAD.VISIBILITY.SET": _DISPLAY,
    "CFD.ENCLOSURE.CYLINDER": ("named", 1000),       # subtract_obstacles is never small (a Boolean, `_small`)
    "CFD.ENCLOSURE.SPHERE": ("named", 1000),
    "CFD.FAN_SURFACE": _RECORDS,
    "CFD.POROUS_JUMP": _RECORDS,
    "CFD.SIZE_HINT": _RECORDS,
    "DOC.CREATE": "makes an empty document",
    "DOC.REVISION.COMPARE": _RECORDS,
    "DOC.REVISION.CREATE": _RECORDS,
    "DRAFT.LAYER": _RECORDS,
    "DRAWING.DELETE": _PAGE,
    "DRAWING.NEW_SHEET": _PAGE,
    "DRAWING.SHEET.RENAME": _PAGE,
    "DRAWING.VIEW.CROP": _PAGE,
    "PARAM.BIND.PROPERTY": _RECORDS,
    "PARAM.BIND.SKETCH": _RECORDS,
    "PARAM.CONFIG.ADD": _RECORDS,
    "PARAM.CONFIG.UPDATE": _RECORDS,
    "PARAM.REGISTER": _RECORDS,
    "PARAM.STUDY_CONTRACT": _RECORDS,
    "PREP.PROTECT": ("named", 300),
    "SEM.BULK_RENAME": _RECORDS,
    "SEM.DETECT_OVERLAP": _RECORDS,
    "SEM.FIND_UNASSIGNED": ("model", 1500),
    "SEM.RENAME.DISPLAY": _RECORDS,
    "SEM.RENAME.EXPORT": _RECORDS,
    "SEM.REVIEW.LIST": _RECORDS,
    "SEM.REVIEW.RESOLVE": _RECORDS,
    "SEM.SELECT_ADJACENT": ("named", 300),
    "SEM.VALIDATE": ("model", 1500),
    "SEMANTIC.REFERENCES.REPAIR": _RECORDS,
}
#: BUG-4133: OCCT's blend can run without end on some edges (ShellSmall Edge8: r0.1 takes 0.07 s, r0.08 and r0.05 never
#: return). A routed or preview blend still running after `run_limit_s` is stopped (its worker killed, nothing changed)
#: and answered with a plain refusal. The limit grows with the body: the 2353-face pavilion's fillet took 107 s.
BLEND_COMMANDS = frozenset({"CAD.FILLET", "CAD.CHAMFER", "CAD.FILLET.VARIABLE", "DIRECT.PULL.EDGE_ROUND"})
BLEND_LIMIT_BASE_S = 10.0
BLEND_LIMIT_PER_FACE_S = 0.1


def blend_limit_text(command, limit: float) -> str:
    """The refusal of a blend stopped at its run limit (BUG-4133): what ran, for how long, and what to try."""
    params = getattr(command, "params", None) or {}
    what = {"CAD.CHAMFER": "chamfer", "DIRECT.PULL.EDGE_ROUND": "round"}.get(command.command_id, "fillet")
    size = params.get("radius", params.get("distance"))
    edges = params.get("edges")
    count = len(edges) if isinstance(edges, (list, tuple)) else 0
    if hasattr(size, "value") and hasattr(size, "unit"):
        at = " at %g %s" % (size.value, size.unit)
    elif isinstance(size, (int, float)):
        at = " at %g mm" % size
    else:
        at = " at %s" % size if isinstance(size, str) and size.strip() else ""
    on = " on %d edge%s" % (count, "" if count == 1 else "s") if count else ""
    return ("The %s%s%s did not finish within %.0f s: the geometry kernel found no answer for these edges, so it was "
            "stopped and nothing was changed. Try a larger size, or blend fewer edges at once." % (what, on, at, limit))


def _measured(command) -> bool:
    """Whether the facade runs a PREVIEW_ONLY command on a copy to measure it (`Facade.execute`)."""
    from ..facade.preview import METRIC_COMMANDS  # noqa: PLC0415

    return command.command_id in METRIC_COMMANDS or command.command_id == "CAD.BATCH"


def _open_documents():
    """The documents open in this process (none headless); the kernel call stays in the cad adapter (3.2)."""
    try:
        from foamcad.cad.assembly_operations import _open_documents as open_documents  # noqa: PLC0415
        return open_documents()
    except Exception:  # noqa: BLE001 - no application, or a document being closed
        return ()


def _words(value) -> list:
    """Every text and face reference inside a command's parameters, where its objects are named."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple, set)):
        return [word for item in value for word in _words(item)]
    return [value] if isinstance(value, str) or hasattr(value, "object_name") else []


def seed_objects(refs) -> set:
    """Object names of `['Doc#Object.FaceN', ...]` (or refs with `object_name`), parsed as `naming._refs` does."""
    names = set()
    for ref in refs:
        name = getattr(ref, "object_name", None)
        if name is None:
            name = str(ref).split("#", 1)[-1].rsplit(".", 1)[0]
        names.add(name)
    return names

_INSTANT_FILE = Path(__file__).resolve().parents[2] / "Resources" / "instant-ops.json"
_INSTANT = [None]


def instant_ops() -> frozenset:
    """Op ids measured instant (generated by `Distribution/op_census.py`); unmeasured ops are not instant."""
    if _INSTANT[0] is None:
        try:
            data = json.loads(_INSTANT_FILE.read_text(encoding="utf-8"))
            _INSTANT[0] = frozenset(k for k, v in data["ops"].items() if v.get("instant"))
        except (OSError, ValueError, KeyError):
            _INSTANT[0] = frozenset()
    return _INSTANT[0]


def warm_first_submit() -> float:
    """BUG-2648: read now what the first submit would read from disk, so no user action does that file I/O on the GUI
    thread: the instant-ops table (`classify`), the capability matrix behind footprint classification
    (`footprint._capabilities`, cached; a cold load sat 15.4 s in `Path.resolve` on b8 behind a filesystem stall) and
    the modules the submit path imports on first use (b8 audit: the facade's legacy_ops and shapes_before for an
    inline run, the macro recorder for every command; r11: compute.budget for the first dispatch). The GUI calls it
    from an idle timer at start; returns the seconds it took."""
    started = time.perf_counter()
    from ..agent import macro  # noqa: F401, PLC0415 - every command asks the recorder
    from ..cad import shapes_before  # noqa: F401, PLC0415 - Facade.execute
    from ..compute import budget  # noqa: F401, PLC0415 - Scheduler._threads, when the first routed task starts
    from ..facade import footprint, history, legacy_ops  # noqa: F401, PLC0415 - classify / footprint / execute
    instant_ops()
    footprint.classify("SEM.SELECT_ADJACENT")  # any matrix-classified op loads `_capabilities()`
    return time.perf_counter() - started


@dataclass
class ExecutorReport:
    """What an executor hands back for one task. `kind`: done | resync | crashed | error | cancelled."""
    kind: str
    result: dict | None = None        # encoded CommandResult (kind == done)
    outcome: dict = field(default_factory=dict)
    committed: bool = False
    changeset: Any = None             # replica TaskResult, when committed
    timings: dict = field(default_factory=dict)
    detail: str = ""
    retriable: bool = False
    worker: Any = None


#: The detail of a task whose dispatch failed before its worker ran it (`_start`, `PoolExecutor._dispatch_done`).
START_FAILED = "could not start the worker task: "


def _busy_refusal(exc: Exception) -> bool:
    """BUG-2597: `Document::applyChangeSet` refused because the document was busy, not because the model changed."""
    return "the document is busy" in str(exc)



def _log_line(text: str) -> None:
    """A line in the session log (FoamCAD's Console log); nothing without the CAD runtime."""
    try:
        import FreeCAD  # noqa: PLC0415

        FreeCAD.Console.PrintLog(text)
    except Exception:  # noqa: BLE001 - headless tests run without it
        pass

class Scheduler:
    #: A preview cancelled after running this long is killed with its worker (the replica is re-snapshotted): waiting
    #: for a heavy one to finish would hold the preview worker for tens of seconds for an answer nobody will see.
    #: A shorter one is left to finish and its answer dropped.
    preview_kill_after_s = 1.0

    def __init__(self, facade, executor, *, capacity: int | None = None, post: Callable | None = None,
                 suspend: Callable | None = None, stage: Callable | None = None, max_rebases: int = 3,
                 max_attempts: int = 2, instant: Callable[[str], bool] | None = None,
                 defer: Callable[[float, Callable[[], None]], None] | None = None):
        self.facade = facade
        self.executor = executor
        self.capacity = capacity if capacity is not None else getattr(executor, "capacity", 1)
        self.post = post or (lambda fn: fn())
        #: `defer(seconds, fn)` runs fn on the owner's loop after a delay (job_host: a Qt single-shot timer). None:
        #: an abandoned preview is reaped only by the next `_admit` (a submit or a report), as before.
        self._defer = defer
        self._suspend = suspend or (lambda _doc: contextlib.nullcontext())
        self._stage = stage or (lambda _name, _detail="": contextlib.nullcontext())
        self.max_rebases = max_rebases
        self.max_attempts = max_attempts
        self._is_instant = instant or (lambda command_id: command_id in instant_ops())
        self._queue: list[Task] = []
        self._running: list[Task] = []
        self._seq = itertools.count(1)
        self._front = itertools.count(0, -1)
        self.listeners: list[Callable[[], None]] = []
        self._closing = False
        self._recheck_pending = False   # BUG-2541: a deferred re-admit while a save-copy session is open
        #: BUG-4262: `pinned_hold(task)` True keeps a queued pinned task waiting (re-admitted every `hold_poll_s`); the
        #: GUI holds a drawing operation while TechDraw is still drawing a view on its own thread. None: never held.
        self.pinned_hold: Callable | None = None
        self._hold_recheck = False
        #: PLAN-038 F-17-4: `edit_hold(again)` True while a dialog of the user holds an open transaction, which is one
        #: for the whole application: a result or a pinned command would commit it. It then calls `again` when the
        #: dialog has ended. None: never held.
        self.edit_hold: Callable | None = None
        self._edit_recheck = False
        #: PLAN-019 P5 evidence: one row per preview that ran (GUI-thread cost of starting it, worker timings,
        #: submit-to-answer latency); newest last, bounded.
        self.preview_log: list = []
        self.history: list = []         # receipts, newest last, for the job list and the evidence
        self.events: list[dict] = []
        facade.scheduler = self
        executor.bind(self)

    # -- classification ------------------------------------------------------------------------------------
    def classify(self, command) -> str:
        from ..facade import history  # noqa: PLC0415

        if command.mode is ExecutionMode.PREVIEW_ONLY and not _measured(command):
            return "instant"           # the facade answers it without a handler (a measured one runs: BUG-4778)
        if command.command_id in (history.FACADE_LEVEL | CHANGESET_GAPS | GUI_PROCESS):
            return "pinned"
        if command.command_id.startswith("PARAM.EDIT.") or getattr(getattr(self, "facade", None), "_group_open", False) is True:
            # PLAN-028 B2: an open undo group (a live parameter edit) is a transaction on the master document; a
            # command routed to a replica would commit beside it, not in it
            return "pinned"
        if self._other_document(command) or self._needs_window(command):
            return "pinned"
        if command.command_id == "DOC.PACK_AND_GO" and (
                open_files.open_below(command.params.get("target"))
                or file_stamps.unsaved(getattr(getattr(self, "facade", None), "document", None))):
            return "pinned"  # only this process knows which files are open (F-15-2) and what is not saved (F-1-5)
        if command.mode is ExecutionMode.EXECUTE and self._is_instant(command.command_id) and self._small(command):
            return "instant"
        return "routed"

    def _other_document(self, command) -> bool:
        """G-H7: whether the command takes objects from another open document (`source_document`, or a `source` /
        `sources` entry with `document`). A worker holds a replica of the bound document only, so it refused those
        with "source document ... is not open"; they run in the GUI process, where every open document is."""
        params = getattr(command, "params", None) or {}
        if getattr(command, "command_id", "") == "CAD.BATCH":
            # PLAN-035 A2: a batch's steps name their own sources (Insert part making its assembly: CREATE + INSERT)
            for step in params.get("steps") or ():
                if (isinstance(step, dict) and isinstance(step.get("params"), dict) and self._other_document(
                        SimpleNamespace(command_id=step.get("operation", ""), params=step["params"]))):
                    return True
        bound = getattr(getattr(getattr(self, "facade", None), "document", None), "Name", None)
        names = [params.get("source_document")]
        for entry in [params.get("source")] + list(params.get("sources") or ()):
            if isinstance(entry, dict):
                names.append(entry.get("document", entry.get("source_document")))
        if any(name and name != bound for name in names):
            return True
        # BUG-3458: a plain source name that another open document also holds is ambiguous; the GUI process, which
        # sees every open document, refuses it ("exists in several open documents"). Routed, the worker's replica
        # held the bound document only and committed it, so the same command answered differently by route.
        plain = [entry.get("object", entry.get("source")) if isinstance(entry, dict) else entry
                 for entry in [params.get("source")] + list(params.get("sources") or ())
                 if not isinstance(entry, dict) or not entry.get("document", entry.get("source_document"))]
        plain = [name for name in plain if isinstance(name, str) and name]
        assembly = str(getattr(command, "command_id", "")).startswith("CAD.ASSEMBLY.")
        if assembly and plain and not params.get("source_document"):
            try:
                if any(doc.Name != bound and doc.getObject(name) is not None
                       for doc in _open_documents() for name in plain):
                    return True
            except Exception:  # noqa: BLE001 - a document being closed: route as before
                pass
        return False

    def _needs_window(self, command) -> bool:
        """BUG-3917, BUG-4773: whether a command of a document that links to other files must run in this process. A
        replica resolves the links only beside copies of those files (`replica.linked_files`): not while one of them
        has changes that are not saved, say. A command that names one of those documents always runs here (G-H7)."""
        document = getattr(getattr(self, "facade", None), "document", None)
        try:
            names = {d.Name for d in linked_documents(document)}
        except ReferenceError:            # a document being closed: route as before
            return False
        except Exception:  # noqa: BLE001 - links that cannot be followed
            return True
        if not names:
            return False
        if self._link_state() == "refused":
            return True
        return any(isinstance(word, str) and (word in names or word.split("#", 1)[0] in names)
                   for word in _words(getattr(command, "params", None) or {}))

    def _link_state(self) -> str:
        """`PoolExecutor.link_state` ("refused" when the executor has none); the window is told why, once."""
        ask = getattr(getattr(self, "executor", None), "link_state", None)
        state, why = ask() if ask is not None else ("refused", "")
        if why and why != self._linked_why and self.notice is not None:
            self.notice(why)
        self._linked_why = why
        return state

    #: BUG-4773: `notice(why)` tells the user why commands of this document run on the window's thread
    notice: Callable | None = None
    _linked_why = ""

    def _linked_key(self) -> tuple:
        return self.executor.master.linked.key

    def _pin(self, task: Task, why: str) -> None:
        """BUG-4773: a routed task that no replica can run after all (its links) is run in this process instead."""
        from ..facade.footprint import Footprint  # noqa: PLC0415

        self.events.append({"event": "pinned", "task": task.task_id, "why": why[:200]})
        task.kind = "pinned"
        task.footprint = Footprint(whole_document=True, whole_write=True, source="whole")
        task.extra.pop("linked_key", None)
        self._requeue(task)

    def _small(self, command) -> bool:
        """Whether an instant op's shapes are within its limit (`INSTANT_RULES`), so it runs inline. What cannot be
        sized here (a region, an unknown object, no document) is routed: a worker never stalls the GUI."""
        if command.command_id == "CAD.ASSEMBLY.MOTION.CREATE" and command.params.get("run"):
            return False  # BUG-3464: run=True also solves every frame (MOTION.RUN, which is routed)
        if command.command_id.startswith("CFD.ENCLOSURE.") and command.params.get("subtract_obstacles"):
            return False  # BUG-4812: a Boolean of the obstacles (0.25 s around a 6-face body, 26 s around 2000 faces)
        rule = INSTANT_RULES.get(command.command_id)
        if rule is None or isinstance(rule, str):
            return True
        scope, limit = rule
        document = getattr(self.facade, "document", None)
        if document is None:
            return False
        try:
            if scope == "model":
                objects = list(document.Objects)
            else:
                objects = {name: document.getObject(name) for name in seed_objects(_words(command.params))}
                named = [obj for obj in objects.values() if obj is not None]
                if not named and scope != "dependents":   # a new datum or curve that names nothing builds on nothing
                    return False
                more = {"dependents": "InListRecursive", "members": "OutListRecursive"}.get(scope)
                if more:
                    objects.update((other.Name, other) for obj in named for other in getattr(obj, more))
                objects = objects.values()
            faces = 0
            for obj in objects:
                shape = getattr(obj, "Shape", None)
                if shape is not None:
                    faces += shape.countSubElements("Face")
                    if faces > limit:
                        return False
        except Exception:  # noqa: BLE001 - an unreadable shape is sized as large
            return False
        return True

    def _footprint(self, command):
        try:
            return self.facade.footprint(command)
        except Exception:  # noqa: BLE001 - an unreadable footprint is a whole-document write (serialises)
            from ..facade.footprint import Footprint  # noqa: PLC0415
            return Footprint(whole_document=True, whole_write=True, source="whole")

    # -- submit --------------------------------------------------------------------------------------------
    def submit(self, command, *, then=None, priority: int = Priority.USER, supersede: bool = False,
               rebase: bool = True) -> Receipt:
        """Queue `command` (or run it inline). `supersede`: drop a waiting task of the same command, objects and
        parameter names; no command of the application asks for it (BUG-4814)."""
        with self._stage("submit", command.command_id):
            kind = self.classify(command)
            replay = self.facade.journal.find_by_idempotency(command.idempotency_key, command.expected_revision)
            if kind == "instant" or replay is not None:
                return self._run_inline(command, then, "instant_inline")
            footprint = self._footprint(command)
            from ..facade.footprint import Footprint  # noqa: PLC0415
            if command.mode is ExecutionMode.PREVIEW_ONLY:
                # BUG-4778: it runs on a copy: it waits for edits submitted before it and holds up only later edits
                # of what it reads
                footprint = Footprint(reads=footprint.reads | footprint.writes, source="preview",
                                      whole_document=footprint.whole_document or footprint.whole_write)
            elif kind == "pinned":
                footprint = Footprint(whole_document=True, whole_write=True, source="whole")
            receipt = Receipt(command)
            task = Task(command=command, footprint=footprint, priority=priority, seq=next(self._seq), kind=kind,
                        receipt=receipt, then=then)
            task.extra["rebase"] = rebase
            receipt.cancel_hook = lambda _r, _t=task: self.cancel(_t.receipt)
            if supersede:
                task.key = (command.command_id, tuple(sorted(footprint.writes)), tuple(sorted(command.params)))
                self._supersede(task)
            self._queue.append(task)
            self._notify()
        self._admit()
        return receipt

    def submit_preview(self, command, then=None) -> Receipt:
        """PLAN-019 P5: queue the exact preview of `command` for a worker replica (`Priority.PREVIEW`, kind "preview").

        Never blocks and never touches the master document, the journal or the undo stack: the worker runs
        `facade.preview.geometry_preview` on its replica and `then(result, scope)` gets the `geometry-preview`
        artifacts (`scope`: object names the preview replaced, None for all). A cancelled task calls
        `then(None, None)`. A preview is not a job: no job bar, no busy overlay, no history entry.
        """
        from ..facade.footprint import Footprint  # noqa: PLC0415

        receipt = Receipt(command)
        task = Task(command=command, footprint=Footprint(source="preview"), priority=Priority.PREVIEW,
                    seq=next(self._seq), kind="preview", receipt=receipt, then=then)
        receipt.cancel_hook = lambda _r, _t=task: self.cancel(_t.receipt)
        self._queue.append(task)
        self._admit()
        return receipt

    def submit_step(self, command, start) -> Receipt:
        """PLAN-038 F-35-1: an undo or redo of the user while commands are in flight: `start(finish)` is called once
        every command submitted before it has landed or ended, and no later one starts until it called `finish()`.
        `command` names it in the job list."""
        from ..facade.footprint import Footprint  # noqa: PLC0415

        receipt = Receipt(command)
        task = Task(command=command, footprint=Footprint(whole_document=True, whole_write=True, source="whole"),
                    priority=Priority.USER, seq=next(self._seq), kind="pinned", receipt=receipt)
        task.extra["step"] = start
        receipt.cancel_hook = lambda _r, _t=task: self.cancel(_t.receipt)
        self._queue.append(task)
        self._notify()
        self._admit()
        return receipt

    def _run_step(self, task: Task) -> None:
        def finish():
            if task in self._running:
                self._running.remove(task)
                self._finish(task, T.COMMITTED, None)
                self._admit()
        task.extra["step"](finish)

    def _run_inline(self, command, then, stage_name) -> Receipt:
        with self._stage(stage_name, command.command_id), self._suspend(self.facade.document):
            result = self.facade.execute(command)
        receipt = Receipt.completed(command, result)
        self._remember(receipt)
        self._continue(then, result)
        return receipt

    def _supersede(self, new: Task) -> None:
        for old in list(self._queue):
            if old.key == new.key and old.state == "queued":
                self._queue.remove(old)
                old.receipt._finish(T.SUPERSEDED, None, "replaced by a newer edit of the same parameter")
                self._remember(old.receipt)

    def _continue(self, then, result) -> None:
        if then is not None and result is not None:
            with self._stage("receipt_continuation"):
                then(result)

    # -- admission -----------------------------------------------------------------------------------------
    def _reap_abandoned(self) -> None:
        """A cancelled preview that kept running holds the preview worker. When a newer preview is waiting and the
        old one has run past `preview_kill_after_s`, kill it: its answer is dropped anyway."""
        if not any(t.kind == "preview" for t in self._queue):
            return
        for task in list(self._running):
            if (task.kind == "preview" and task.extra.get("abandoned")
                    and time.monotonic() - task.started >= self.preview_kill_after_s):
                self._running.remove(task)
                self.executor.cancel(task)

    def _reap_at_deadline(self, task: Task) -> None:
        """The deferred kill of an abandoned preview at `preview_kill_after_s`: it leaves `_running` (its late report
        is then ignored by `on_report`), its worker is killed, and the freed slot admits what waits."""
        if self._closing or task not in self._running or not task.extra.get("abandoned"):
            return                          # it reported, was reaped already, or the document closed
        self._running.remove(task)
        try:
            self.executor.cancel(task)
        finally:
            self._admit()

    def _admit(self) -> None:
        self._reap_abandoned()
        started = True
        while started:
            started = False
            ahead: list[Task] = []
            routed_running = sum(1 for t in self._running if t.kind in ("routed", "preview")
                                 and not t.extra.get("edit_hold"))  # one worker each
            for task in sorted(self._queue, key=lambda t: (-t.priority, t.seq)):
                free = ((task.kind == "pinned" and not self._held(task))
                        or (task.kind != "pinned" and routed_running < self.capacity and self._can_start(task)))
                if (free and not any(task.footprint.conflicts_with(r.footprint) for r in self._running)
                        and not any(task.footprint.conflicts_with(a.footprint) for a in ahead)):
                    self._queue.remove(task)
                    self._start(task)
                    started = True
                    break
                ahead.append(task)

    #: BUG-4262: how often a pinned task held by `pinned_hold` looks again.
    hold_poll_s = 0.1

    def _held(self, task: Task) -> bool:
        """BUG-4262: whether `pinned_hold` keeps this pinned task in the queue for now; a re-admit is deferred."""
        from ..facade.history import FACADE_LEVEL  # noqa: PLC0415

        if task.command.command_id not in FACADE_LEVEL and self._dialog_open(task):
            return True
        hold = self.pinned_hold
        if hold is None:
            return False
        try:
            held = bool(hold(task))
        except Exception:  # noqa: BLE001 - a hold that cannot decide never blocks the command
            held = False
        if held and self._defer is not None and not self._hold_recheck:
            self._hold_recheck = True

            def recheck():
                self._hold_recheck = False
                if not self._closing:
                    self._admit()
            self._defer(self.hold_poll_s, recheck)
        return held

    def _dialog_open(self, task: Task, report: ExecutorReport | None = None) -> bool:
        """F-17-4: whether `task` (its result `report`, or a pinned task before it runs) waits for a dialog of the
        user. There is no time limit: the job list says why it waits, and Cancel drops it."""
        def again():
            if report is None:
                self._edit_recheck = False
                if not self._closing:
                    self._admit()
            elif task in self._running and not task.receipt.done:
                self.on_report(task.task_id, report)

        if report is None and self._edit_recheck:
            return True
        held = self.edit_hold is not None and bool(self.edit_hold(again))
        if held and report is None:
            self._edit_recheck = True
        if held:
            task.extra["edit_hold"] = True
        else:
            task.extra.pop("edit_hold", None)
        return held

    def _can_start(self, task: Task) -> bool:
        if task.extra.get("writing_hold"):
            return False                     # BUG-4512: its start found the document writing; it looks again later
        if self._saving_copy():
            hurry = getattr(self.executor, "hurry_priming", None)
            return False if hurry is None else hurry(task)      # it may be the warmer's copy, which gives way
        if self._links_out() and self._link_state() == "copying":
            return False                     # BUG-4773: admitted again when the linked files are copied
        can = getattr(self.executor, "can_start", None)
        return True if can is None else bool(can(task))

    #: BUG-2541: how often a task held back by an open save-copy session looks again.
    saving_copy_poll_s = 0.05

    def _saving_copy(self) -> bool:
        """BUG-2541: the document has a save-copy session open (a worker copy or a recovery checkpoint written in
        slices across event-loop turns). Starting a worker task now would export a change set, which the document
        refuses until the session ends ("exportChangeSet: the document is being saved or written"), so the task
        waits in the queue and is admitted again when the session has closed."""
        probe = getattr(self.facade.document, "isSavingCopy", None)
        try:
            saving = bool(probe()) if callable(probe) else False
        except Exception:  # noqa: BLE001 - a closed document: nothing to wait for
            saving = False
        if saving and self._defer is not None and not self._recheck_pending:
            self._recheck_pending = True

            def recheck():
                self._recheck_pending = False
                if not self._closing:
                    self._admit()
            self._defer(self.saving_copy_poll_s, recheck)
        return saving

    def _links_out(self) -> bool:
        try:
            return bool(linked_documents(self.facade.document))
        except Exception:  # noqa: BLE001 - links that cannot be followed, or a document being closed
            return False

    def _start(self, task: Task) -> None:
        if task.kind != "pinned" and self._links_out():      # BUG-4773: a linked file may have changed since `submit`
            if self._link_state() != "ready":
                if task.kind == "preview":
                    self._finish_preview(task, T.FAILED, None, None, self._linked_why)
                else:
                    self._pin(task, self._linked_why)
                return
            task.extra["linked_key"] = self._linked_key()
        task.state, task.started = "running", time.monotonic()
        task.receipt.state = "running"
        self._running.append(task)
        if task.kind != "preview":
            self._notify()
        if "step" in task.extra:
            self._run_step(task)
            return
        if task.kind == "pinned":
            try:
                with self._stage("pinned_inline", task.command.command_id), self._suspend(self.facade.document):
                    if task.extra.pop("settle_linked", False):
                        # BUG-5016: a part file waiting for a rebuild was rebuilt inside the command's transaction and
                        # got an undo step of its own; the live preview, now in a worker, no longer rebuilds it first
                        from ..facade.preview import settle_linked_documents  # noqa: PLC0415

                        settle_linked_documents(self.facade.document)
                    result = self.facade.execute(self._stamped(task))
            except Exception as exc:  # noqa: BLE001
                if task in self._running:   # BUG-2538: a lane closed under a pinned task must not raise
                    self._running.remove(task)
                self._finish(task, T.FAILED, None, f"{type(exc).__name__}: {exc}")
            else:
                if task in self._running:
                    self._running.remove(task)
                self._finish(task, result.status.value, result)
            return
        if task.kind != "preview":
            task.command = self._stamped(task)
        try:
            with self._stage("prepare_dispatch", task.command.command_id):
                began = time.perf_counter()
                self.executor.start(task, self._threads())
                task.extra["start_ms"] = (time.perf_counter() - began) * 1000.0
            self._arm_run_limit(task)            # BUG-4512: once it started; a start queued again arms it then
        except Exception as exc:  # noqa: BLE001 - a dispatch failure is a failed task, never an exception in the UI
            if task in self._running:
                self._running.remove(task)
            if self._wait_for_writing(task, exc):
                return
            self._finish(task, T.CRASHED, None, f"{START_FAILED}{type(exc).__name__}: {exc}")

    def _wait_for_writing(self, task: Task, exc: Exception) -> bool:
        """BUG-4512: a start that found the document writing (a save-copy session or a change set being applied:
        `exportChangeSet` refuses both) goes back to the queue instead of failing. Cut's CAD.DELETE was lost so on
        ERE-3 (3 of 20 reps): the admission check saw no session, and the export still found the document busy. The
        task did not start (the slot was not taken), so it is queued again at the front of its class and looks again
        after `saving_copy_poll_s`; after `busy_wait_s` the old CRASHED path runs."""
        if (self._defer is None or self._closing or not isinstance(exc, RuntimeError)
                or "the document is being saved or written" not in str(exc)):
            return False
        since = task.extra.setdefault("writing_since", time.monotonic())
        if time.monotonic() - since >= self.busy_wait_s:
            return False
        task.extra["writing_holds"] = task.extra.get("writing_holds", 0) + 1
        task.extra["writing_hold"] = True
        self._requeue(task)

        def again():
            task.extra.pop("writing_hold", None)
            if not self._closing:
                self._admit()
        self._defer(self.saving_copy_poll_s, again)
        return True

    def run_limit_s(self, command) -> float | None:
        """BUG-4133: how long a blend may run before it is stopped; None for every other command (no limit)."""
        if command.command_id not in BLEND_COMMANDS:
            return None
        faces = 0
        try:
            names = [command.params.get("base") or command.params.get("target")]
            for name in names:
                obj = self.facade.document.getObject(str(name).split(".", 1)[0]) if name else None
                if obj is not None:
                    faces += int(obj.Shape.countElement("Face"))
        except Exception:  # noqa: BLE001 - an unreadable base gets the base limit
            pass
        return BLEND_LIMIT_BASE_S + BLEND_LIMIT_PER_FACE_S * faces

    def _rolling_ball_s(self, command) -> float:
        """BUG-5050: the time to add for a fillet OCCT refuses and the rolling ball then makes (a propeller's root:
        about 40 s); 0 for every other blend. Asked only once a blend is at its limit, so it costs the others nothing."""
        if command.command_id != "CAD.FILLET":
            return 0.0
        try:
            from ..cad.rolling_fillet import time_limit_s  # noqa: PLC0415
            from ..cad.units import to_mm  # noqa: PLC0415

            base = self.facade.document.getObject(str(command.params["base"]).split(".", 1)[0])
            return time_limit_s(base.Shape, command.params["edges"], to_mm(command.params["radius"]))
        except Exception:  # noqa: BLE001 - unreadable parameters or base: the plain limit stands
            return 0.0

    def _arm_run_limit(self, task: Task) -> None:
        limit = self.run_limit_s(task.command) if self._defer is not None else None
        if limit is not None:
            task.extra["run_limit_s"] = limit
            run = task.extra["limited_run"] = object()   # BUG-4813: this run's own mark; `on_report` takes it away
            self._defer(limit, lambda: self._stop_at_limit(task, limit, run))

    def _stop_at_limit(self, task: Task, limit: float, run, longer: bool = False) -> None:
        """A blend still running at its limit: kill its worker and refuse it in plain words (BUG-4133)."""
        if self._closing or task not in self._running or task.receipt.done:
            return                          # it reported, was cancelled, or the document closed
        if task.extra.get("limited_run") is not run:
            return                          # BUG-4813: that run reported (its result waits, or a later run started)
        more = 0.0 if longer else self._rolling_ball_s(task.command)
        if more:
            task.extra["run_limit_s"] = limit + more
            self._defer(more, lambda: self._stop_at_limit(task, limit + more, run, longer=True))
            return
        self._running.remove(task)
        from ..facade.envelope import CommandResult, LifecycleState  # noqa: PLC0415

        text = blend_limit_text(task.command, limit)
        result = CommandResult(status=LifecycleState.FAILED, command_id=task.command.command_id, message=text)
        try:
            self.executor.cancel(task)
        finally:
            self.events.append({"event": "run_limit", "task": task.task_id, "op": task.command.command_id,
                                "kind": task.kind, "limit_s": round(limit, 1)})
            self._finish(task, T.FAILED, result, text)
            self._admit()

    def _stamped(self, task: Task):
        """Stamp `expected_revision` at dispatch (design 4.3) unless the caller opted out (agents)."""
        if task.extra.get("rebase", True):
            return replace(task.command, expected_revision=self.facade.head)
        return task.command

    def _threads(self) -> int:
        """The threads of the task that starts now: beside every task the pool runs, previews and other documents'
        included (BUG-4808)."""
        from ..compute.budget import share_beside  # noqa: PLC0415

        given = getattr(self.executor, "threads_given", None)
        return share_beside(given() if given is not None else 0)

    # -- completion ----------------------------------------------------------------------------------------
    def on_report(self, task_id: str, report: ExecutorReport) -> None:
        """A worker finished (or died). Owner thread. A report for a task already cancelled is ignored."""
        task = next((t for t in self._running if t.task_id == task_id), None)
        if task is None:
            return
        self._running.remove(task)
        task.extra.pop("limited_run", None)
        if self._closing:
            return      # BUG-2457: the document is closed (or closing); nothing may read or adopt into it
        report = self._named_for_master(report)           # BUG-2216: detail text names the master document
        if task.kind == "preview":
            self._preview_report(task, report)
            self._admit()
            return
        try:
            if report.kind == "done":
                if self._hold_for_dialog(task, report) or self._hold_for_busy(task, report):
                    return
                self._adopt(task, report)
            elif report.kind == "linked":
                task.extra["settle_linked"] = True
                self._pin(task, report.detail)
            elif report.kind == "resync":
                task.extra["resyncs"] = task.extra.get("resyncs", 0) + 1
                if report.detail.startswith("replica lacks"):  # BUG-4691: kept for the record, then re-snapshotted
                    self.events.append({"event": "resync", "task": task.task_id, "why": report.detail[:200]})
                    _log_line("[FoamCAD] %s: worker %s %s; it is copied again\n"
                              % (task.command.command_id, report.worker, report.detail[:200]))
                if task.extra["resyncs"] > 3:
                    if "linked_key" in task.extra:
                        self._pin(task, "its replica could not be brought in step")
                    else:
                        self._finish(task, T.FAILED, None, "the worker replica could not be brought in step")
                else:
                    self._requeue(task)
            elif report.kind == "crashed" and report.detail.startswith(START_FAILED) \
                    and self._wait_for_writing(task, RuntimeError(report.detail)):
                pass    # BUG-4512 (lane D run 7): the dispatch's own sync found the document writing; it waits
            elif report.kind == "crashed" and report.retriable and task.attempts + 1 < self.max_attempts:
                task.attempts += 1
                self._requeue(task)
            elif report.kind == "cancelled":
                self._finish(task, T.CANCELLED, None, report.detail)
            else:
                self._finish(task, T.CRASHED if report.kind == "crashed" else T.FAILED, None, report.detail)
        except Exception as exc:  # noqa: BLE001 - never leave a receipt pending
            self._finish(task, T.FAILED, None, f"{type(exc).__name__}: {exc}")
        self._admit()

    def _named_for_master(self, report: ExecutorReport) -> ExecutorReport:
        """A crash/failure `detail` may quote the worker replica's document name; give it the master's."""
        replica_name = (report.outcome or {}).get("doc_name", "")
        master_name = getattr(self.facade.document, "Name", "")
        if report.detail and replica_name and master_name and replica_name != master_name:
            return replace(report, detail=report.detail.replace(replica_name, master_name))
        return report

    def _adopt(self, task: Task, report: ExecutorReport) -> None:
        key = task.extra.get("linked_key")
        if key is not None and (self._link_state() != "ready" or self._linked_key() != key):
            self.executor.discard(task, report)
            self._pin(task, "a linked file changed while it ran")     # BUG-4773: worked out with the old one
            return
        result = decode_result(report.result)
        for here, name in (report.outcome.get("linked_names") or {}).items():
            result = rename_document(result, here + "#", name + "#")
        replica_name = report.outcome.get("doc_name", "")
        master_name = getattr(self.facade.document, "Name", "")
        if replica_name and master_name and replica_name != master_name:
            result = rename_document(result, replica_name, master_name)   # BUG-2216
        if task.command.mode is ExecutionMode.PREVIEW_ONLY:   # BUG-4778: nothing to adopt, as when it runs inline
            self.executor.settled(task, report)
            task.receipt.timings = dict(report.timings)
            self._finish(task, result.status.value, result)
            return
        merge = self.executor.merge_function(task, report) if report.committed else None
        # F-29-1: without a child revision (a read) nothing lands, and it does not wait for a dialog of the user either
        # (`_hold_for_dialog`): suspending would make a revision of what that dialog has changed so far.
        lands = (report.outcome or {}).get("child") is not None
        try:
            with self._stage("adopt", task.command.command_id), \
                    self._suspend(self.facade.document) if lands else contextlib.nullcontext():
                final = self.facade.adopt_remote(task.command, result, report.outcome, merge=merge)
        except Cancelled as exc:   # BUG-2540: cancelled while its worker result was adopted; nothing kept
            self.executor.discard(task, report)
            self._finish(task, T.CANCELLED, None, str(exc))
            return
        except ChangeSetConflict as exc:
            if _busy_refusal(exc) and self._hold_for_busy(task, report, refused=True):
                return
            self._rebase(task, report, exc)
            return
        except StaleState as exc:
            self._rebase(task, report, exc)
            return
        self.executor.settled(task, report)
        task.receipt.timings = {**dict(report.timings), **{k: v for k, v in final.timings.items() if k.endswith("_s")}}
        self._finish(task, final.status.value, final)

    #: BUG-2597: how often a finished task whose document is busy looks again, and how long it may wait in all.
    busy_poll_s = 0.05
    busy_wait_s = 120.0

    def _document_busy(self) -> bool:
        """The master document refuses a change set now (`Document::applyChangeSet` "the document is busy"): a
        save-copy session (a sliced recovery checkpoint or worker save), a recompute, an undo/redo, a restore or
        another change set being applied. Each of these ends by itself; none is a change of the model."""
        doc = self.facade.document
        try:
            probe = getattr(doc, "isSavingCopy", None)
            if callable(probe) and probe():
                return True
            return any(bool(getattr(doc, name, False)) for name in
                       ("ApplyingChangeSet", "Recomputing", "Transacting", "Restoring"))
        except Exception:  # noqa: BLE001 - a closed document: nothing to wait for
            return False

    def _hold_for_dialog(self, task: Task, report: ExecutorReport) -> bool:
        """F-17-4: a result that would open a transaction waits until the dialog of the user has ended. The task stays
        in `_running` (its footprint still holds) but gives its worker to the next command."""
        parked = task.extra.get("edit_hold")
        if (report.outcome or {}).get("child") is None or not self._dialog_open(task, report):
            return False
        self._running.append(task)
        if not parked:
            park = getattr(self.executor, "parked", None)
            if park is not None:
                park(task)
            self._notify()
        return True

    def _hold_for_busy(self, task: Task, report: ExecutorReport, refused: bool = False) -> bool:
        """BUG-2597: a worker result that arrives while the document is busy waits for it, keeping the result.

        It used to be adopted at once, refused as a ChangeSetConflict and counted as a rebase: the worker ran the
        command again, and a document that stayed busy (the job host warmer writing worker copies of the pavilion in
        slices, one after another: priming p1, p0, p1, p0 at the four adopts of the build-8 trace) ran out the rebases
        and failed the user's committed CAD.DELETE ("the model kept changing"). A copy in flight is ended first
        (`yield_priming`): the user's command goes before cache warming. Any other busy state is waited out: the task
        stays in `_running` (its footprint still holds) and the same report is offered again when the document is
        free. Without `defer` (no owner loop), or after `busy_wait_s`, the old path runs."""
        if self._defer is None or self._closing:
            return False
        if not refused and not self._document_busy():
            return False
        # a replica copy in flight (the warmer's priming) is a save-copy session of its own: the user's command goes
        # first, the copy is started again later
        yield_priming = getattr(self.executor, "yield_priming", None)
        if callable(yield_priming) and yield_priming("a worker result is waiting to be adopted"):
            task.extra["priming_yielded"] = task.extra.get("priming_yielded", 0) + 1
            if not refused and not self._document_busy():
                return False
        held = task.extra.setdefault("busy_since", time.monotonic())
        if time.monotonic() - held >= self.busy_wait_s:
            return False
        task.extra["busy_holds"] = task.extra.get("busy_holds", 0) + 1
        if task not in self._running:
            self._running.append(task)

        def again():
            if task in self._running and not task.receipt.done:
                self.on_report(task.task_id, report)
        self._defer(self.busy_poll_s, again)   # `defer` runs on the owner loop (job_host: a Qt single shot)
        return True

    def _rebase(self, task: Task, report: ExecutorReport, exc: Exception) -> None:
        self.executor.discard(task, report)
        task.rebases += 1
        task.receipt.rebases = task.rebases
        self.events.append({"event": "rebase", "task": task.task_id, "why": str(exc)[:200]})
        if task.rebases > self.max_rebases:
            self._finish(task, T.STALE, None, f"the model kept changing under {task.command.command_id}: {exc}")
        else:
            self._requeue(task)

    def _requeue(self, task: Task) -> None:
        task.state, task.receipt.state = "queued", "queued"
        task.seq = next(self._front)         # back to the front of its class, ahead of later submissions
        self._queue.append(task)
        if task.kind != "preview":
            self._notify()

    def _preview_report(self, task: Task, report: ExecutorReport) -> None:
        """A preview task's worker answered. Nothing is adopted: the replica was not changed."""
        if task.extra.get("abandoned"):
            return                                    # cancelled while it ran: the receipt is already done
        if report.kind == "done":
            began = time.perf_counter()
            result = decode_result(report.result)
            task.receipt.timings = dict(report.timings)
            self.preview_log.append({
                "task": task.task_id, "start_ms": round(task.extra.get("start_ms", 0.0), 2),
                "latency_ms": round((time.monotonic() - task.receipt.submitted) * 1000.0, 1),
                "decode_ms": round((time.perf_counter() - began) * 1000.0, 2),
                **{k: round(v * 1000.0, 1) for k, v in report.timings.items()}})
            del self.preview_log[:-200]
            self._finish_preview(task, result.status.value, result, report.outcome.get("scope"))
        elif report.kind == "resync" and task.extra.get("resyncs", 0) < 3:
            task.extra["resyncs"] = task.extra.get("resyncs", 0) + 1
            self._requeue(task)
        elif report.kind == "crashed" and report.retriable and task.attempts + 1 < self.max_attempts:
            task.attempts += 1
            self._requeue(task)
        elif report.kind == "cancelled":
            self._finish_preview(task, T.CANCELLED, None, None, report.detail)
        else:
            self._finish_preview(task, T.CRASHED if report.kind == "crashed" else T.FAILED, None, None,
                                 report.detail or "the worker replica could not be brought in step")

    def _finish_preview(self, task: Task, outcome: str, result, scope, detail: str = "") -> None:
        """Resolve a preview receipt and call `then(result, scope)`; `then(None, None)` when cancelled; a failed
        `CommandResult` (so the tool shows a refusal, not silence) when the worker could not produce one."""
        task.state = "done"
        task.receipt._finish(outcome, result, detail)
        if task.then is None or self._closing:
            return
        if outcome == T.CANCELLED:
            task.then(None, None)
            return
        if result is None:
            from ..facade.envelope import CommandResult, LifecycleState  # noqa: PLC0415

            result = CommandResult(status=LifecycleState.FAILED, command_id=task.command.command_id,
                                   message="Preview failed: %s" % (detail or outcome))
        task.then(result, scope)

    def _finish(self, task: Task, outcome: str, result, detail: str = "") -> None:
        if task.kind == "preview":
            self._finish_preview(task, outcome, result, None, detail)
            return
        task.state = "done"
        task.receipt._finish(outcome, result, detail)
        self._remember(task.receipt)
        self._notify()
        self._continue(task.then, result)

    def _remember(self, receipt: Receipt) -> None:
        self.history.append(receipt)
        del self.history[:-200]

    # -- cancel --------------------------------------------------------------------------------------------
    def cancel(self, receipt: Receipt) -> None:
        """Queued: removed. Running: the worker is killed (cooperative cancel cannot interrupt OCCT) and the
        receipt resolves `cancelled` at once; the master document was never touched."""
        if receipt.done:
            return
        for task in list(self._queue):
            if task.receipt is receipt:
                self._queue.remove(task)
                self._finish(task, T.CANCELLED, None, "cancelled before it started")
                if task.kind != "preview":
                    self._admit_after_queued_cancel(task)
                return
        for task in list(self._running):
            if (task.receipt is receipt and task.kind == "preview"
                    and time.monotonic() - task.started < self.preview_kill_after_s):
                # A short running preview is not killed (that would cost a replica re-snapshot): it finishes, its
                # answer is dropped, and it keeps its worker slot until it reports.
                task.extra["abandoned"] = True
                self._finish_preview(task, T.CANCELLED, None, None, "cancelled while running")
                if self._defer is not None:   # reap it at its kill deadline, without waiting for a submit or report
                    due = self.preview_kill_after_s - (time.monotonic() - task.started)
                    self._defer(max(0.0, due), lambda: self._reap_at_deadline(task))
                return
            if task.receipt is receipt:
                receipt.state = "cancelling"
                self._running.remove(task)
                try:
                    self.executor.cancel(task)
                finally:
                    self._finish(task, T.CANCELLED, None, "cancelled while running")
                    self._admit()
                return

    def _admit_after_queued_cancel(self, task) -> None:
        """Removing a queued task can unblock a task behind it (a footprint conflict), so it admits. BUG-2246: that admit
        dispatches (a whole-document replica sync on the GUI thread) a task the caller may cancel next, which then
        cancels as running; FOAMCAD_SCHED_TIMING=1 prints how many tasks each queued cancel started and what it cost."""
        started = time.perf_counter()
        before = len(self._running)
        self._admit()
        if os.environ.get("FOAMCAD_SCHED_TIMING"):
            print("[sched-timing] queued cancel admitted %d task(s) in %.1f ms" % (
                len(self._running) - before, (time.perf_counter() - started) * 1000.0), flush=True)

    def cancel_all(self, reason: str = "") -> None:
        for task in list(self._queue) + list(self._running):
            self.cancel(task.receipt)

    def document_closed(self) -> None:
        self._closing = True     # previews cancelled by a close do not call back into a lane that is going away
        self.cancel_all("document closed")
        # BUG-2457: cancel_all leaves an abandoned short preview in `_running` (its receipt is already done), and
        # its worker's late report then read the deleted document. A closed document keeps no running task.
        for task in list(self._running):
            self._running.remove(task)
            try:
                self.executor.cancel(task)
            except Exception:  # noqa: BLE001 - the lane is being shut down anyway
                pass

    # -- queries for the UI --------------------------------------------------------------------------------
    def counts(self) -> tuple[int, int]:
        return (sum(1 for t in self._running if t.kind != "preview"),
                sum(1 for t in self._queue if t.kind != "preview"))

    def jobs(self) -> list:
        """(receipt, task) for every running then queued task, in order."""
        return [(t.receipt, t) for t in self._running if t.kind != "preview"] + [
            (t.receipt, t) for t in sorted(self._queue, key=lambda t: (-t.priority, t.seq)) if t.kind != "preview"]

    def long_previews(self, after_s: float) -> list:
        """D2 (BUG-3756/3757): (receipt, task) of every preview not yet answered `after_s` after it was asked for."""
        now = time.monotonic()
        return [(t.receipt, t) for t in (*self._running, *self._queue)
                if t.kind == "preview" and not t.receipt.done and now - t.receipt.submitted >= after_s]

    def busy_objects(self) -> set:
        """Object names written by a running or queued task ("*" when one writes the whole document)."""
        names: set = set()
        for task in (*self._running, *self._queue):
            if task.footprint.whole_write:
                names.add("*")
            names |= set(task.footprint.writes)
        return names

    def idle(self) -> bool:
        return not any(t.kind != "preview" for t in (*self._running, *self._queue))

    def _notify(self) -> None:
        for listener in list(self.listeners):
            try:
                listener()
            except Exception:  # noqa: BLE001 - a UI listener never breaks scheduling
                pass

    def shutdown(self) -> None:
        self.cancel_all("shutdown")
        self.executor.shutdown()
        if self.facade.scheduler is self:
            self.facade.scheduler = None
        # BUG-5052: a worker's late answer, queued for the owner thread, holds this scheduler. With the Facade it held
        # the closed document's whole history past the one collection its close makes (Gui/commands.py `_refreeze`).
        self.facade = SimpleNamespace(document=self.facade.document, scheduler=None)
