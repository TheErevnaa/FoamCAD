# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q16 qualification: interrupt, cancel, close, failed save, kill, restart (CR-02, CR-04).

Plan III.7, Q16: "Interrupt/cancel worker, edit operand mid-job, close doc, disk-full save and restart
->  last valid file retained; no stale/partial commit or extra undo entry; recovery restores semantic
data".

Everything is driven through the public facade / RecoveryStore / interrupted_save API. No worker or
offload code is touched; the real-worker cancel and mid-job operand edit are qualified by the
supporting checks the runner lists (worker_process_check, test_offload_*_native), not re-done here.

Sections
  A  cooperative cancel: a cancelled command commits nothing, adds no undo entry, leaves the
     revision head alone, and the next command (fresh token) still commits
  B  stale operand: a command built against an old head is refused and commits nothing
  C  closed document: executing against a closed document fails cleanly, no exception escapes
  D  failed save: (1) the target is locked by another handle, DOC.SAVE fails -> last valid file
     byte-identical, no partial temp offered as complete; (2) a recovery checkpoint whose saveCopy
     raises ENOSPC (injected) leaves the previous checkpoint verifiable and no orphan payload; both
     shapes: OSError(errno.ENOSPC, ...) and the message-only OSError (errno None) of builds before
     BUG-4520, which is what a real full disk raised
  E  real kill during save: a child FoamCADCmd saves in a loop and is terminated at 6 different
     moments; after each, a complete document is recoverable (project file or temp/backup) and the
     semantic data in it loads
  G  autosave injection matrix (N9-03b): real child processes killed at five stages of an autosave
     (torn temp, torn payload, before the record, during the record rename, before retention) on plain
     and Unicode-and-spaces paths, plus two documents (distinct and shared label) killed after autosave;
     each is restarted and the recovered file is judged by the shared oracle (foamcad.support.recovery_oracle)
  H  in-process autosave faults (ENOSPC at saveCopy and at the record, permission denied, a payload torn
     at rest, a damaged record), each followed by an oracle check of what a restart would offer
  F  real crash + restart: a child checkpoints unsaved work and dies via os._exit; this process then
     plays "restart" with a fresh RecoveryStore: the checkpoint is offered, restores, and carries
     geometry, units, names, region names and workflow head; the older saved file is untouched

LIMITS (stated, not hidden): a real full disk is NOT exercised (ENOSPC is injected at saveCopy);
section E kills at randomised-but-bounded moments, so it samples the save window rather than
proving every instant; there is no GUI close/reopen here (see the GUI checks listed by the runner).
"""

from __future__ import annotations

import errno
import hashlib
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.agent import persistence as workflow  # noqa: E402
from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, CancellationToken, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.release.recovery_store import RecoveryStore  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision import persistence as regions  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    NameTriple, PublishIntent, RegionTable, SemanticRegion, SemanticRole, new_surface_region_id)
from foamcad.support import interrupted_save  # noqa: E402

ROLE = os.environ.get("FOAMCAD_Q16_ROLE", "")
_failures: list = []


def check(name, ok, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, (" -- %s" % detail) if detail else ""), flush=True)
    if not ok:
        _failures.append(name)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# --------------------------------------------------------------------------------- shared document


def build_doc(name="Q16Doc", length="120 mm"):
    doc = FoamApp.newDocument(name)
    base = doc.addObject("Part::Box", "Base")
    base.Label = "Plenum Body"
    base.Length, base.Width, base.Height = length, "80 mm", "40 mm"
    tool = doc.addObject("Part::Cylinder", "Tool")
    tool.Label = "Inlet Bore"
    tool.Radius, tool.Height = "10 mm", "100 mm"
    tool.Placement = FoamApp.Placement(FoamApp.Vector(60, 40, -10), FoamApp.Rotation())
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Label = "Plenum With Inlet"
    cut.Base, cut.Tool = base, tool
    doc.recompute()
    table = RegionTable()
    table.add_region(SemanticRegion(
        sem_id=new_surface_region_id(), names=NameTriple.from_display("Main Inlet"),
        role=SemanticRole.INLET, intent=PublishIntent.PUBLISH_AS_SURFACE))
    facade = SimpleNamespace(document=doc, _graph=RevisionGraph(), journal=OperationJournal(), _regions=table)
    workflow.save_to_document(facade)
    return doc


def signature(doc):
    base, tool, cut = doc.getObject("Base"), doc.getObject("Tool"), doc.getObject("Cut")
    return {
        "volume": round(cut.Shape.Volume, 3),
        "labels": [o.Label for o in (base, tool, cut)],
        "length": (base.Length.UserString, base.Length.Unit.Type),
        "radius": tool.Radius.UserString,
        "refs": (cut.Base.Name if cut.Base else None, cut.Tool.Name if cut.Tool else None),
        "region_names": sorted(r.display_name for r in regions.load_from_document(doc).regions.values()),
        "head": str(workflow.load_from_document(doc)[0].head),
    }


def new_facade_doc():
    doc = FoamApp.newDocument("Q16F_%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def cmd(facade, op, head=None, token=None, mode=ExecutionMode.EXECUTE, **params):
    return Command(op, Actor.USER, Source.API, head if head is not None else facade.head, uuid4().hex, params,
                   mode=mode, cancellation_token=token)


DXF_TEXT = None


def dxf_file(folder):
    global DXF_TEXT
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import dxf_corpus as C  # noqa: PLC0415
    path = Path(folder) / "sq.dxf"
    path.write_text(C.dxf([C.rect("0", 0, 0, 20, 10)]), encoding="ascii")
    return str(path)


# --------------------------------------------------------------------------------- child roles


def tail_of(proc):
    text = (proc.stdout.read() or b"").decode("latin-1", "replace")
    keep = [ln for ln in text.splitlines() if any(w in ln for w in ("Error", "Exception", "Traceback", "No module"))]
    return " | ".join(keep[-4:]) if keep else text[-300:]


def foamcadcmd():
    override = os.environ.get("FOAMCAD_CMD_EXE")
    if override and os.path.exists(override):
        return override
    cand = os.path.join(FoamApp.getHomePath(), "bin", "FoamCADCmd.exe")
    return cand if os.path.exists(cand) else None


def spawn_child(role, folder):
    exe = foamcadcmd()
    if exe is None:
        return None
    # FoamCADCmd.exe cannot open a macro whose path has non-ASCII characters (code page), so the launcher
    # sits in an ASCII folder; the data folder (FOAMCAD_Q16_DIR) may still be Unicode, which is what is under test.
    holder = Path(folder) if str(folder).isascii() else Path(folder).parent
    wrapper = holder / ("child_%s_%d.FCMacro" % (role, time.time_ns()))
    wrapper.write_text("import os, runpy, sys\n"
                       "t = os.environ['FOAMCAD_Q16_TARGET']\n"
                       "for n in [n for n in sys.modules if n == 'foamcad' or n.startswith('foamcad.')]:\n"
                       "    sys.modules.pop(n)\n"
                       "sys.path.insert(0, os.environ['FOAMCAD_Q16_MODROOT'])\n"
                       "sys.path.insert(0, os.path.dirname(t))\n"
                       "try:\n    runpy.run_path(t, run_name='q16child')\n"
                       "finally:\n    sys.stdout.flush()\n", encoding="utf-8")
    env = dict(os.environ)
    env.update(FOAMCAD_Q16_ROLE=role, FOAMCAD_Q16_TARGET=str(Path(__file__).resolve()), FOAMCAD_Q16_DIR=str(folder),
               # the child must run the same foamcad as this process, wherever it came from
               FOAMCAD_Q16_MODROOT=str(Path(sys.modules[RecoveryStore.__module__].__file__).resolve().parents[2]))
    return subprocess.Popen([exe, str(wrapper)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def child_save_loop():
    folder = Path(os.environ["FOAMCAD_Q16_DIR"])
    doc = build_doc("Q16Kill")
    project = folder / "Model.FCStd"
    doc.saveAs(str(project))
    (folder / "ready").write_text("1")
    i = 0
    while True:  # killed by the parent
        i += 1
        doc.getObject("Base").Length = "%d mm" % (100 + i % 50)
        doc.recompute()
        doc.save()


def child_checkpoint_crash():
    folder = Path(os.environ["FOAMCAD_Q16_DIR"])
    doc = build_doc("Q16Crash")
    project = folder / "Model.FCStd"
    doc.saveAs(str(project))
    doc.getObject("Base").Length = "150 mm"  # unsaved edit
    doc.recompute()
    RecoveryStore(folder / "Recovery", keep=3).checkpoint(doc, reason="q16")
    (folder / "edited_signature.txt").write_text(repr(signature(doc)), encoding="utf-8")
    (folder / "ready").write_text("1")
    sys.stdout.flush()
    os._exit(7)  # no close, no save, no atexit: a crash


# --------------------------------------------------------------------------------- sections


def section_a_cancel(work):
    print("[A] cooperative cancel")
    doc, facade = new_facade_doc()
    path = dxf_file(work)
    before = sorted(o.Name for o in doc.Objects)
    head, undo = facade.head, doc.UndoCount
    token = CancellationToken()
    token.cancel()
    r = facade.execute(cmd(facade, "SKETCH.IMPORT.DXF", token=token, file=path, units="mm"))
    check("a cancelled command does not succeed", not r.succeeded, "status=%s" % r.status)
    check("a cancelled command is reported CANCELLED", str(getattr(r.status, "value", r.status)) == "CANCELLED", str(r.status))
    check("cancel committed no objects", sorted(o.Name for o in doc.Objects) == before)
    check("cancel added no undo entry", doc.UndoCount == undo, "%d -> %d" % (undo, doc.UndoCount))
    check("cancel left the revision head alone", facade.head == head)
    r = facade.execute(cmd(facade, "SKETCH.IMPORT.DXF", file=path, units="mm"))
    check("the next command with a fresh token commits normally", r.succeeded, r.message[:120])
    check("...and as exactly one undo step", doc.UndoCount == undo + 1, "%d -> %d" % (undo, doc.UndoCount))
    FoamApp.closeDocument(doc.Name)


def section_b_stale(work):
    print("[B] stale operand / revision")
    doc, facade = new_facade_doc()
    path = dxf_file(work)
    rev0 = facade.head
    r1 = facade.execute(cmd(facade, "SKETCH.IMPORT.DXF", file=path, units="mm"))
    check("first import commits", r1.succeeded, r1.message[:100])
    names, undo, head = sorted(o.Name for o in doc.Objects), doc.UndoCount, facade.head
    r2 = facade.execute(cmd(facade, "SKETCH.IMPORT.DXF", head=rev0, file=path, units="mm"))
    check("a command built against a superseded revision is refused", not r2.succeeded, r2.message[:160])
    check("the refusal says the revision is stale/changed (actionable)",
          any(w in r2.message.lower() for w in ("revision", "stale", "conflict", "head")), r2.message[:160])
    check("stale command committed nothing", sorted(o.Name for o in doc.Objects) == names)
    check("stale command added no undo entry", doc.UndoCount == undo)
    check("stale command left the head alone", facade.head == head)
    FoamApp.closeDocument(doc.Name)


def section_c_closed(work):
    print("[C] closed document")
    doc, facade = new_facade_doc()
    path = dxf_file(work)
    FoamApp.closeDocument(doc.Name)
    try:
        r = facade.execute(cmd(facade, "SKETCH.IMPORT.DXF", file=path, units="mm"))
        check("executing against a closed document does not succeed", not r.succeeded, "status=%s msg=%s" % (r.status, r.message[:100]))
        check("the failure is a message, not a silent success", bool(r.message))
    except Exception as exc:  # an escaping exception is a finding, recorded as a failure
        check("executing against a closed document returns a refusal instead of raising", False,
              "%s: %s" % (type(exc).__name__, str(exc)[:140]))


class _Doc:
    """A document whose saveCopy fails like a full disk."""

    def __init__(self, real, fail):
        self._real, self.fail = real, fail

    def __getattr__(self, item):
        return getattr(self._real, item)

    def saveCopy(self, path):
        if self.fail:
            Path(path).write_bytes(b"PK\x03\x04partial")  # a half-written payload, like a real ENOSPC
            if self.fail == "no-errno":  # BUG-4520: what a real full disk raised before the fix
                raise OSError(FULL_DISK_MESSAGE)
            raise OSError(errno.ENOSPC, "No space left on device")
        return self._real.saveCopy(path)


# BUG-4520: the core writer's text for a full disk; before the fix it reached Python with errno None
FULL_DISK_MESSAGE = "Failed to write all data to file No space left on device"


def section_d_failed_save(work):
    print("[D] failed save")
    folder = Path(work) / "d"
    folder.mkdir()
    doc = build_doc("Q16Lock")
    project = folder / "Model.FCStd"
    doc.saveAs(str(project))
    good = project.read_bytes()
    good_sha = sha(project)
    check("baseline project file is a complete document", interrupted_save.is_complete_document(str(project)))

    # D1: the target is held open by another handle without delete sharing -> the rename over it fails
    doc.getObject("Base").Length = "99 mm"
    doc.recompute()
    outcome = "saved"
    handle = open(project, "rb")
    try:
        try:
            doc.save()
        except Exception as exc:  # noqa: BLE001
            outcome = "raised %s" % type(exc).__name__
    finally:
        handle.close()
    after = project.read_bytes()
    print("  [INFO] save over a locked file: %s" % outcome, flush=True)
    check("locked target: file is the last valid one or a complete replacement",
          after == good or interrupted_save.is_complete_document(str(project)))
    if outcome != "saved":
        check("locked target: failed save left the last valid file byte-identical", sha(project) == good_sha)
    found = interrupted_save.scan(str(project))
    check("no half-written temp is offered as a complete save",
          found is None or all(interrupted_save.is_complete_document(t) for t in found.temps))

    # D2: facade DOC.SAVE with a locked target
    ddoc, facade = new_facade_doc()
    ddoc.addObject("Part::Box", "B")
    ddoc.recompute()
    p2 = folder / "Facade.FCStd"
    r = facade.execute(cmd(facade, "DOC.SAVE_AS", path=str(p2)))
    check("DOC.SAVE_AS to a new path commits", r.succeeded, r.message[:120])
    if r.succeeded:
        good2 = sha(p2)
        ddoc.addObject("Part::Box", "B2")
        ddoc.recompute()
        undo = ddoc.UndoCount
        handle = open(p2, "rb")
        try:
            r = facade.execute(cmd(facade, "DOC.SAVE"))
        except Exception as exc:  # noqa: BLE001
            r = SimpleNamespace(succeeded=False, message="raised %s: %s" % (type(exc).__name__, exc))
        finally:
            handle.close()
        print("  [INFO] DOC.SAVE over a locked file: succeeded=%s %s" % (r.succeeded, str(r.message)[:120]), flush=True)
        check("DOC.SAVE over a locked file: last valid file retained (identical or complete)",
              sha(p2) == good2 or interrupted_save.is_complete_document(str(p2)))
        if not r.succeeded:
            check("failed DOC.SAVE says why", len(str(r.message)) > 10, str(r.message)[:120])
            check("failed DOC.SAVE added no undo entry", ddoc.UndoCount == undo, "%d -> %d" % (undo, ddoc.UndoCount))
            check("failed DOC.SAVE kept the last valid file byte-identical", sha(p2) == good2)

    # D3: injected ENOSPC during a recovery checkpoint
    store = RecoveryStore(folder / "Recovery", keep=3)
    base_doc = build_doc("Q16Disk")
    ok_record = store.checkpoint(base_doc, reason="before-full")
    payloads = sorted(p.name for p in (folder / "Recovery").rglob("*") if p.is_file())
    raised = False
    try:
        store.checkpoint(_Doc(base_doc, True), reason="disk-full")
    except OSError as exc:
        raised = exc.errno == errno.ENOSPC
    check("a full disk surfaces as ENOSPC to the caller (not swallowed)", raised)
    shown = ""
    try:
        store.checkpoint(_Doc(base_doc, "no-errno"), reason="disk-full-no-errno")
    except OSError as exc:
        shown = "%s errno=%s" % (exc, exc.errno)
    check("a full disk without an errno (BUG-4520 shape) still surfaces to the caller", "No space left" in shown, shown)
    after_files = sorted(p.name for p in (folder / "Recovery").rglob("*") if p.is_file())
    check("no orphan payload or half-written file left by the failed checkpoint", after_files == payloads,
          "%s -> %s" % (payloads, after_files))
    try:
        store.verify(ok_record)
        verified = True
    except Exception as exc:  # noqa: BLE001
        verified = False
    check("the previous checkpoint still verifies", verified)
    restored = store.restore(ok_record, folder / "restored.FCStd")
    back = FoamApp.openDocument(str(restored))
    check("the previous checkpoint restores with its semantic data", signature(back) == signature(base_doc))
    for d in (back, base_doc, ddoc, doc):
        try:
            FoamApp.closeDocument(d.Name)
        except Exception:  # noqa: BLE001
            pass


def section_e_kill(work, trials=6):
    print("[E] real kill during save (%d trials)" % trials)
    if foamcadcmd() is None:
        check("child FoamCADCmd available to terminate", False, "FoamCADCmd not found")
        return
    rng = random.Random(1618)
    outcomes = []
    for t in range(trials):
        folder = Path(work) / ("e%d" % t)
        folder.mkdir()
        proc = spawn_child("save_loop", folder)
        deadline = time.time() + 90
        while time.time() < deadline and not (folder / "ready").exists() and proc.poll() is None:
            time.sleep(0.05)
        if not (folder / "ready").exists():
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            out = tail_of(proc)
            check("trial %d: child reached its save loop" % t, False, out)
            continue
        time.sleep(rng.uniform(0.0, 0.9))
        proc.kill()  # TerminateProcess: no cleanup, mid-write if the timing lands there
        proc.wait()
        project = folder / "Model.FCStd"
        found = interrupted_save.scan(str(project))
        exists = project.exists()
        complete = exists and interrupted_save.is_complete_document(str(project))
        state = "intact" if complete and found is None else ("newer_temp" if found and found.state == "newer_temp" else
                                                                ("missing" if not exists else "damaged"))
        outcomes.append(state)
        if state == "missing":
            recovered = interrupted_save.recover(found)
        elif state == "newer_temp":
            recovered = interrupted_save.recover(found)
        else:
            recovered = str(project)
        usable = interrupted_save.is_complete_document(recovered)
        sem_ok = False
        if usable:
            try:
                d = FoamApp.openDocument(recovered)
                sem_ok = signature(d)["region_names"] == ["Main Inlet"] and d.getObject("Cut").Shape.Volume > 0
                FoamApp.closeDocument(d.Name)
            except Exception as exc:  # noqa: BLE001
                sem_ok = False
        check("trial %d (%s): a complete document is recoverable and carries the semantic data" % (t, state),
              usable and sem_ok, "recovered=%s" % Path(recovered).name)
        check("trial %d: the project file is never left truncated" % t, state != "damaged")
    print("  [INFO] kill outcomes: %s" % outcomes, flush=True)


def section_f_crash_restart(work):
    print("[F] crash with unsaved work, then restart")
    if foamcadcmd() is None:
        check("child FoamCADCmd available to crash", False, "FoamCADCmd not found")
        return
    folder = Path(work) / "f"
    folder.mkdir()
    proc = spawn_child("checkpoint_crash", folder)
    try:
        proc.wait(timeout=180)
    except subprocess.TimeoutExpired:
        proc.kill()
    out = tail_of(proc)
    check("the child crashed hard (exit 7) after checkpointing", proc.returncode == 7 and (folder / "ready").exists(),
          "rc=%s %s" % (proc.returncode, out[-200:]))
    if not (folder / "edited_signature.txt").exists():
        return
    project = folder / "Model.FCStd"
    saved_sha = sha(project)
    edited = (folder / "edited_signature.txt").read_text(encoding="utf-8")
    # "restart": a new store object on the same root, nothing in memory
    fresh = RecoveryStore(folder / "Recovery", keep=3)
    pend = fresh.pending()
    check("restart: the unsaved work is offered as a pending checkpoint", len(pend.records) == 1,
          "%d pending, errors=%s" % (len(pend.records), pend.errors))
    if pend.records:
        restored = fresh.restore(pend.records[0], folder / "restored.FCStd")
        d = FoamApp.openDocument(str(restored))
        sig = signature(d)
        check("restored: the unsaved edit (150 mm) is back", sig["length"][0].startswith("150"), str(sig["length"]))
        check("restored: geometry, units, names, references, region names and workflow head match what the crashed session held",
              repr(sig) == edited, "" if repr(sig) == edited else "%s != %s" % (repr(sig)[:300], edited[:300]))
        FoamApp.closeDocument(d.Name)
    check("the older saved project file is untouched by the crash and the recovery", sha(project) == saved_sha)
    d = FoamApp.openDocument(str(project))
    check("the saved file still opens at its saved state (120 mm), no stale commit", signature(d)["length"][0].startswith("120"),
          str(signature(d)["length"]))
    FoamApp.closeDocument(d.Name)

# --------------------------------------------------------------------------------- autosave injections (N9-03b)
#
# PLAN-015 section 7 / 12.3 "Save interruption": every injection below is judged by CONTENT. The expected state
# is snapshotted with the shared oracle (foamcad.support.recovery_oracle) before the interruption; after a
# simulated restart (a fresh RecoveryStore on the same root, nothing in memory) the offered checkpoint is
# restored, re-opened and compared geometry + metadata. An injection whose hook never ran (the child did not
# reach its stage) is INVALID: it is counted separately and is never a pass.

_INJECTIONS = []  # (name, stage, valid, ok)
UNICODE_DIR = "café élan ☃ re cover"
UNICODE_LABEL = "Plénum Ünïcode"
AUTOSAVE_STAGES = ("during-write-temp", "payload-torn", "after-payload-before-record",
                   "during-record-replace", "after-record-before-retention")


def _oracle():
    from foamcad.support import recovery_oracle as oracle  # noqa: PLC0415
    return oracle


def record_injection(name, stage, valid, ok, detail=""):
    _INJECTIONS.append((name, stage, valid, ok))
    print("  INJECTION|%s|%s|%s|%s%s" % (name, stage, "valid" if valid else "INVALID",
                                         "pass" if ok else "FAIL", ("|" + detail) if detail else ""), flush=True)
    check("injection %s [%s] %s and recovered content equals the oracle" % (
        name, stage, "hit its stage" if valid else "MISSED ITS STAGE (invalid)"), valid and ok, detail)


class _DocProxy:
    """A live document whose saveCopy can be made to fail the way a dying disk or process does."""

    def __init__(self, doc, save_copy):
        self._doc = doc
        self.saveCopy = save_copy

    def __getattr__(self, name):
        return getattr(self._doc, name)


def _hit(folder, stage):
    (Path(folder) / "hit").write_text(stage, encoding="utf-8")


def child_autosave_inject():
    stage = os.environ["FOAMCAD_Q16_STAGE"]
    folder = Path(os.environ["FOAMCAD_Q16_DIR"])
    oracle = _oracle()
    from foamcad.release import recovery_store as rs  # noqa: PLC0415

    doc = build_doc("Q16Auto")
    project = folder / "Model.FCStd"
    doc.saveAs(str(project))  # saveAs renames the Label to the file stem, so label afterwards
    doc.Label = os.environ.get("FOAMCAD_Q16_LABEL", "Model")
    store = RecoveryStore(folder / "Recovery", keep=3)
    doc.getObject("Base").Length = "150 mm"
    doc.recompute()
    store.checkpoint(doc, reason="first")
    oracle.save_snapshot(oracle.snapshot(doc), folder / "expect_A.json")
    doc.getObject("Base").Length = "175 mm"
    doc.recompute()
    oracle.save_snapshot(oracle.snapshot(doc), folder / "expect_B.json")
    (folder / "ready").write_text("1")
    target = doc
    if stage == "during-write-temp":
        def torn_temp(path):
            doc.saveCopy(path)
            data = Path(path).read_bytes()
            os.replace(path, path + ".tmp1234")  # FoamCAD's own temporary name, half written
            Path(path + ".tmp1234").write_bytes(data[:len(data) // 2])
            _hit(folder, stage)
            os._exit(9)
        target = _DocProxy(doc, torn_temp)
    elif stage == "payload-torn":
        def torn_payload(path):
            doc.saveCopy(path)
            data = Path(path).read_bytes()
            Path(path).write_bytes(data[:len(data) // 2])  # a half-flushed file at its final name
            _hit(folder, stage)
            os._exit(9)
        target = _DocProxy(doc, torn_payload)
    elif stage == "after-payload-before-record":
        def die(*_a, **_k):
            _hit(folder, stage)
            os._exit(9)
        rs.atomic_json = die
    elif stage == "during-record-replace":
        real_replace = os.replace

        def die_replace(src, dst, *a, **k):
            if str(dst).endswith(".json") and "Recovery" in str(dst):
                _hit(folder, stage)  # the record's temp file is fully written, the rename never happens
                os._exit(9)
            return real_replace(src, dst, *a, **k)
        os.replace = die_replace
    elif stage == "after-record-before-retention":
        def die_retention(*_a, **_k):
            _hit(folder, stage)
            os._exit(9)
        store._enforce_retention = die_retention
    store.checkpoint(target, reason="second")
    sys.stdout.flush()
    os._exit(0)  # reaching here means the injection never fired


def child_two_docs():
    folder = Path(os.environ["FOAMCAD_Q16_DIR"])
    same = os.environ.get("FOAMCAD_Q16_SAME_LABEL") == "1"
    oracle = _oracle()
    store = RecoveryStore(folder / "Recovery", keep=1)  # keep=1: a shared label must not evict the other file
    docs = []
    for index, (label, length) in enumerate((("Part" if same else "Alpha", "140 mm"),
                                             ("Part" if same else "Beta", "160 mm"))):
        sub = folder / ("doc%d" % index)
        sub.mkdir()
        doc = build_doc("Q16Two%d" % index)
        doc.saveAs(str(sub / "Part.FCStd"))
        doc.getObject("Base").Length = length  # unsaved work
        doc.recompute()
        docs.append((doc, sub))
    for round_ in range(2):  # two rounds so retention runs on both documents
        for doc, sub in docs:
            if round_:
                doc.getObject("Tool").Radius = "%d mm" % (11 + len(sub.name))
                doc.recompute()
            store.checkpoint(doc, reason="round%d" % round_)
    for doc, sub in docs:
        oracle.save_snapshot(oracle.snapshot(doc), sub / "expect.json")
    _hit(folder, "crash-after-autosave")
    sys.stdout.flush()
    os._exit(9)


def _run_child(role, folder, **env):
    saved = {k: os.environ.get(k) for k in env}
    os.environ.update({k: str(v) for k, v in env.items()})
    try:
        proc = spawn_child(role, folder)
        try:
            proc.wait(timeout=240)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        return proc
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _restart_and_check(name, stage, folder, proc, expect_name):
    """Fresh store on the same root; the newest offered checkpoint must equal the expected state."""
    oracle = _oracle()
    hit = (folder / "hit").read_text(encoding="utf-8") if (folder / "hit").exists() else ""
    valid = proc.returncode == 9 and hit == stage
    if not valid:
        record_injection(name, stage, False, False, "rc=%s hit=%r %s" % (proc.returncode, hit, tail_of(proc)[-160:]))
        return
    project = folder / "Model.FCStd"
    project_sha = sha(project)
    fresh = RecoveryStore(folder / "Recovery", keep=3)
    pend = fresh.pending()
    ok, detail = False, ""
    try:
        if not pend.records:
            # BUG-2168: say WHY (record filtered by age, retired, unreadable or absent) so a rare miss is evidence
            allrecs = fresh.scan()
            retired = fresh._retired_identities()
            why = []
            for record in allrecs.records:
                try:
                    mtime = Path(record.source_path).stat().st_mtime_ns if record.source_path else 0
                except OSError:
                    mtime = -1
                why.append("%s created-mtime=%dns retired=%s" % (
                    record.file, record.created_ns - max(mtime, record.source_mtime_ns),
                    fresh._record_identity(record) in retired))
            raise AssertionError("nothing offered after the crash: scan=%d errors=%s records=%s files=%s" % (
                len(allrecs.records), list(allrecs.errors)[:2], why,
                sorted(p.name for p in (folder / "Recovery").rglob("*") if p.is_file())))
        for record in pend.records:
            fresh.verify(record)  # nothing offered may be a torn or unverifiable payload
        restored = fresh.restore(pend.records[0], folder / ("restored-%s.FCStd" % stage))
        expected = oracle.load_snapshot(folder / expect_name)
        oracle.assert_recovered(expected, str(restored))
        if sha(project) != project_sha:
            raise AssertionError("the saved project file changed")
        ok = True
        detail = "%d offered, newest=%s" % (len(pend.records), expect_name)
    except Exception as exc:  # noqa: BLE001 - the detail is the evidence
        detail = "%s: %s" % (type(exc).__name__, str(exc)[:300])
    record_injection(name, stage, True, ok, detail)


def section_g_autosave_injections(work):
    print("[G] autosave / replace injection matrix, judged by the recovery oracle")
    if foamcadcmd() is None:
        check("child FoamCADCmd available for the autosave kills", False, "FoamCADCmd not found")
        return
    for variant, dirname, label in (("plain", "g", ""), ("unicode", UNICODE_DIR, UNICODE_LABEL)):
        for stage in AUTOSAVE_STAGES:
            folder = Path(work) / ("%s-%s" % (dirname, stage))
            folder.mkdir()
            env = {"FOAMCAD_Q16_STAGE": stage}
            if label:
                env["FOAMCAD_Q16_LABEL"] = label
            proc = _run_child("autosave_inject", folder, **env)
            # Before the record is durable the previous checkpoint (A) is the newest; after it, the new one (B).
            expect = "expect_B.json" if stage == "after-record-before-retention" else "expect_A.json"
            _restart_and_check("kill-%s" % variant, stage, folder, proc, expect)
    for same in (False, True):
        folder = Path(work) / ("two-%s" % ("same" if same else "distinct"))
        folder.mkdir()
        proc = _run_child("two_docs", folder, FOAMCAD_Q16_SAME_LABEL="1" if same else "0")
        name, stage = "two-documents-%s-label" % ("same" if same else "distinct"), "crash-after-autosave"
        hit = (folder / "hit").read_text(encoding="utf-8") if (folder / "hit").exists() else ""
        if proc.returncode != 9 or hit != stage:
            record_injection(name, stage, False, False, "rc=%s hit=%r %s" % (proc.returncode, hit, tail_of(proc)[-160:]))
            continue
        fresh = RecoveryStore(folder / "Recovery", keep=1)
        pend = fresh.pending()
        ok, detail = False, ""
        try:
            by_source = {}
            for record in pend.records:
                by_source.setdefault(os.path.normcase(record.source_path), []).append(record)
            if len(by_source) != 2:
                raise AssertionError("expected one offer per document, got %s" % sorted(by_source))
            oracle = _oracle()
            for index in range(2):
                sub = folder / ("doc%d" % index)
                key = os.path.normcase(str(sub / "Part.FCStd"))
                restored = fresh.restore(by_source[key][0], folder / ("restored%d.FCStd" % index))
                oracle.assert_recovered(oracle.load_snapshot(sub / "expect.json"), str(restored))
            ok, detail = True, "both documents recovered to their own content"
        except Exception as exc:  # noqa: BLE001
            detail = "%s: %s" % (type(exc).__name__, str(exc)[:300])
        record_injection(name, stage, True, ok, detail)


def _inproc_state(folder, name, label):
    """A document, its first good checkpoint (A) and the oracle snapshot of it."""
    oracle = _oracle()
    doc = build_doc(name)
    doc.saveAs(str(Path(folder) / "Model.FCStd"))
    doc.Label = label  # after saveAs, which renames the Label to the file stem
    store = RecoveryStore(Path(folder) / "Recovery", keep=3)
    doc.getObject("Base").Length = "150 mm"
    doc.recompute()
    store.checkpoint(doc, reason="first")
    expected = oracle.snapshot(doc)
    doc.getObject("Base").Length = "175 mm"
    doc.recompute()
    return doc, store, expected


def _newest_equals(folder, expected, skip_unverifiable=False):
    oracle = _oracle()
    fresh = RecoveryStore(Path(folder) / "Recovery", keep=3)
    pend = fresh.pending()
    chosen = None
    for record in pend.records:
        try:
            fresh.verify(record)
        except Exception:  # noqa: BLE001
            if not skip_unverifiable:
                raise
            continue
        chosen = record
        break
    if chosen is None:
        raise AssertionError("no verifiable checkpoint offered")
    restored = fresh.restore(chosen, Path(folder) / ("restored-%d.FCStd" % time.time_ns()))
    oracle.assert_recovered(expected, str(restored))
    return pend


def section_h_inprocess_autosave_faults(work):
    print("[H] in-process autosave faults (ENOSPC, permission, torn payload, damaged record, Unicode paths)")
    folder = Path(work) / "h-control"
    folder.mkdir()
    doc, _store, expected = _inproc_state(folder, "Q16H_control", "Control")
    diffs = _oracle().compare(expected, _oracle().snapshot(doc))  # 150 mm snapshot vs the 175 mm document
    check("oracle negative control: a different state is reported as different", bool(diffs), "no differences found")
    FoamApp.closeDocument(doc.Name)
    doc = None
    cases = []

    def enospc_copy(real):
        def save(path):
            real.saveCopy(path)
            Path(path).write_bytes(Path(path).read_bytes()[:8])
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return save

    def enospc_no_errno_copy(real):
        def save(path):
            real.saveCopy(path)
            Path(path).write_bytes(Path(path).read_bytes()[:8])
            raise OSError(FULL_DISK_MESSAGE)  # BUG-4520: errno None
        return save

    def denied_copy(_real):
        def save(path):
            raise PermissionError(errno.EACCES, "Access is denied", path)
        return save

    def torn_at_rest(folder, doc, store):
        store.checkpoint(doc, reason="second")
        newest = store.list(doc.Label)[0]
        payload = Path(folder) / "Recovery" / newest.document / newest.file
        payload.write_bytes(payload.read_bytes()[:len(payload.read_bytes()) // 3])
        return True

    def damaged_record(folder, doc, store):
        store.checkpoint(doc, reason="second")
        newest = store.list(doc.Label)[0]
        (Path(folder) / "Recovery" / newest.document / ("%d.json" % newest.created_ns)).write_text("{not json", encoding="utf-8")
        return True

    for variant, dirname in (("plain", "h"), ("unicode", UNICODE_DIR + "-h")):
        label = UNICODE_LABEL if variant == "unicode" else "Q16Inproc"
        for stage, make in (("saveCopy-ENOSPC", enospc_copy), ("saveCopy-ENOSPC-no-errno", enospc_no_errno_copy),
                            ("saveCopy-permission-denied", denied_copy)):
            folder = Path(work) / ("%s-%s" % (dirname, stage))
            folder.mkdir()
            doc, store, expected = _inproc_state(folder, "Q16H_%s_%s" % (variant, stage[:6]), label)
            raised = False
            try:
                store.checkpoint(_DocProxy(doc, make(doc)), reason="second")
            except OSError:
                raised = True
            ok, detail = False, ""
            try:
                _newest_equals(folder, expected)
                orphan = [p.name for p in (folder / "Recovery").rglob("*") if p.is_file()
                          and p.suffix not in (".json", ".FCStd", ".foamcad") and p.name != ".retired"]
                ok, detail = not orphan, "orphans=%s" % orphan
            except Exception as exc:  # noqa: BLE001
                detail = "%s: %s" % (type(exc).__name__, str(exc)[:300])
            record_injection("inproc-%s" % variant, stage, raised, ok, detail)
            FoamApp.closeDocument(doc.Name)
        folder = Path(work) / ("%s-record-ENOSPC" % dirname)
        folder.mkdir()
        doc, store, expected = _inproc_state(folder, "Q16H_%s_rec" % variant, label)
        from foamcad.release import recovery_store as rs  # noqa: PLC0415
        real = rs.atomic_json
        raised = False

        def full(*_a, **_k):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        rs.atomic_json = full
        try:
            store.checkpoint(doc, reason="second")
        except OSError:
            raised = True
        finally:
            rs.atomic_json = real
        ok, detail = False, ""
        try:
            _newest_equals(folder, expected)
            orphan = [p.name for p in (folder / "Recovery").rglob("*.foamcad")]
            ok, detail = len(orphan) == 1, "payloads=%s" % orphan  # only A's: the unrecorded one was removed
        except Exception as exc:  # noqa: BLE001
            detail = "%s: %s" % (type(exc).__name__, str(exc)[:300])
        record_injection("inproc-%s" % variant, "record-write-ENOSPC", raised, ok, detail)
        FoamApp.closeDocument(doc.Name)
        for stage, mutate in (("payload-torn-at-rest", torn_at_rest), ("record-json-damaged", damaged_record)):
            folder = Path(work) / ("%s-%s" % (dirname, stage))
            folder.mkdir()
            doc, store, expected = _inproc_state(folder, "Q16H_%s_%s" % (variant, stage[:6]), label)
            # mutate() writes the second checkpoint, then damages it.
            applied = mutate(folder, doc, store)
            ok, detail = False, ""
            try:
                pend = _newest_equals(folder, expected, skip_unverifiable=True)
                ok, detail = True, "%d offered, %d reader error(s)" % (len(pend.records), len(pend.errors))
            except Exception as exc:  # noqa: BLE001
                detail = "%s: %s" % (type(exc).__name__, str(exc)[:300])
            record_injection("inproc-%s" % variant, stage, applied, ok, detail)
            FoamApp.closeDocument(doc.Name)
    valid = sum(1 for _n, _s, v, _o in _INJECTIONS if v)
    invalid = sum(1 for _n, _s, v, _o in _INJECTIONS if not v)
    passed = sum(1 for _n, _s, v, o in _INJECTIONS if v and o)
    print("  INJECTION-TOTALS|valid=%d|invalid=%d|passed=%d|failed=%d" % (valid, invalid, passed, valid - passed), flush=True)
    evidence = Path(os.environ.get(
        "FOAMCAD_Q16_EVIDENCE", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-q16_interrupt_recovery_check-q16-injections.json")))
    try:  # a passing check run keeps no output, so the injection record is written here (PLAN-015 12.4)
        import json  # noqa: PLC0415
        evidence.write_text(json.dumps({
            "check": "q16_interrupt_recovery_check.py sections G+H", "oracle": "foamcad.support.recovery_oracle",
            "input_route": "child FoamCADCmd processes killed by os._exit at a hook; in-process fault injection; no GUI",
            "seeds": "none (stages are deterministic hooks)", "child_timeout_s": 240,
            "totals": {"valid": valid, "invalid": invalid, "passed": passed, "failed": valid - passed},
            "injections": [{"name": n, "stage": st, "valid": v, "ok": o} for n, st, v, o in _INJECTIONS],
        }, indent=2), encoding="utf-8")
    except OSError:
        pass
    check("at least 10 valid autosave/replace-stage injections ran", valid >= 10, "valid=%d invalid=%d" % (valid, invalid))
    check("no injection was invalid (missed its stage)", invalid == 0, "invalid=%d" % invalid)


def main():
    work = tempfile.mkdtemp(prefix="q16_")
    try:
        for step in (section_a_cancel, section_b_stale, section_c_closed, section_d_failed_save,
                     section_e_kill, section_f_crash_restart,
                     section_g_autosave_injections, section_h_inprocess_autosave_faults):
            try:
                step(work)
            except Exception:
                import traceback
                traceback.print_exc()
                check("%s did not raise" % step.__name__, False, "see traceback")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("\n%s: %d failure(s)" % ("FAIL" if _failures else "PASS", len(_failures)), flush=True)
    return 1 if _failures else 0


def _run():
    if ROLE == "save_loop":
        child_save_loop()
        return 0
    if ROLE == "checkpoint_crash":
        child_checkpoint_crash()
        return 0
    if ROLE == "autosave_inject":
        child_autosave_inject()
        return 0
    if ROLE == "two_docs":
        child_two_docs()
        return 0
    try:
        return main()
    except Exception:
        import traceback
        traceback.print_exc()
        print("  [FAIL] check raised")
        return 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]) or __name__ == "q16child":
    if ROLE or __name__ != "q16child":
        sys.exit(_run())
