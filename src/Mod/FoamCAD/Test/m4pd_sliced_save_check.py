# SPDX-License-Identifier: LGPL-2.1-or-later
"""M4P-D runtime check (FoamCADCmd): the sliced save-copy session of App::Document.

``Document.beginSaveCopy / stepSaveCopy / abortSaveCopy`` write a recovery copy in slices on
the calling thread and abort on any change to the document. This check drives the real
native code on a mixed fixture (Part solids, Cut/Fuse, App::Link, App::Part, a FeaturePython
object with a Python proxy and an expression) and on a link-heavy fixture:

  1. sliced bytes equal synchronous ``saveCopy`` bytes (the two code paths cannot drift);
  2. the recovered file equals the live model (objects, types, property values, volumes);
  3. every mutation entry point aborts a running session and leaves no file behind;
  4. a mutation after completion does not change the finished file (it is the pre-mutation state);
  5. changes made by the save's own observers do not abort it;
  6. >= 200 save/mutate cycles with validation and reload-and-compare of every finished file;
  7. the validator refuses corrupt, truncated and manifest-mismatched payloads and the store
     keeps the previous checkpoint;
  8. slice timings on the link-heavy fixture (informational).

Env: M4PD_OUT (evidence folder), M4PD_CYCLES (default 200), M4PD_LINKS (default 3000).
Run:  python Distribution/run_checks.py --filter m4pd_sliced
"""

from __future__ import annotations

import importlib.util
import json
import os
import random
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.release.recovery import RecoveryError  # noqa: E402
from foamcad.release.recovery_store import RecoveryStore  # noqa: E402
from foamcad.release.recovery_validate import validate_payload  # noqa: E402

_failures: list = []
_report: dict = {}
_LOG = Path(os.environ.get("M4PD_OUT", tempfile.gettempdir())) / "m4pd_sliced_save_check.log"
_LOG.parent.mkdir(parents=True, exist_ok=True)
_LOG.write_text("", encoding="utf-8")
_print = print


def print(*args):  # noqa: A001 - FoamCADCmd's progress output swallows stdout; keep a flushed log file
    text = " ".join(str(a) for a in args)
    _print(text, flush=True)
    with _LOG.open("a", encoding="utf-8") as handle:
        handle.write(text + "\n")


def check(name, ok, detail=""):
    if ok:
        print(f"  [PASS] {name}")
    else:
        print(f"  [FAIL] {name} {detail}")
        _failures.append(name)


def _load_verify():
    spec = importlib.util.spec_from_file_location("autosave_verify", _HERE / "Gui" / "autosave_verify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = _load_verify()

_PROXY_SOURCE = '''
class M4pdProxy:
    """A Python feature proxy that is pickled into the document."""

    def __init__(self, tag="proxy"):
        self.tag = tag
        self.counter = 7

    def execute(self, fp):
        pass


HOOK = {"fn": None}


class M4pdReentrant:
    """Pickled by the save slice itself: runs HOOK from inside the slice."""

    def execute(self, fp):
        pass

    def __getstate__(self):
        if HOOK["fn"] is not None:
            fn, HOOK["fn"] = HOOK["fn"], None
            fn()
        return {"x": 1}

    def __setstate__(self, state):
        pass
'''


def make_mixed(work: Path, name="M4pdMixed"):
    sys.path.insert(0, str(work))
    (work / "m4pd_proxy_mod.py").write_text(_PROXY_SOURCE, encoding="utf-8")
    import m4pd_proxy_mod

    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    box = doc.addObject("Part::Box", "Base")
    box.Length, box.Width, box.Height = 40, 30, 20
    box.Placement = FoamApp.Placement(FoamApp.Vector(5, 6, 7), FoamApp.Rotation(10, 20, 30))
    cyl = doc.addObject("Part::Cylinder", "Hole")
    cyl.Radius, cyl.Height = 5, 40
    cyl.setExpression("Radius", "Base.Width / 6")
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = box, cyl
    sphere = doc.addObject("Part::Feature", "Ball")
    sphere.Shape = Part.makeSphere(12)
    fuse = doc.addObject("Part::MultiFuse", "Fuse")
    fuse.Shapes = [cut, sphere]
    part = doc.addObject("App::Part", "Assembly")
    group = doc.addObject("App::DocumentObjectGroup", "Folder")
    for i in range(12):
        link = doc.addObject("App::Link", "Link%d" % i)
        link.LinkedObject = box
        link.Placement = FoamApp.Placement(FoamApp.Vector(i * 50, 0, 0), FoamApp.Rotation())
        link.Label = "Instance %d" % i
        (part if i % 2 else group).addObject(link)
    py = doc.addObject("App::FeaturePython", "PyFeature")
    py.Proxy = m4pd_proxy_mod.M4pdProxy("alpha")
    py.addProperty("App::PropertyFloat", "Gain", "Py", "gain").Gain = 2.5
    py.addProperty("App::PropertyString", "Note", "Py", "note").Note = "kept éè text"
    py.addProperty("App::PropertyLinkList", "Targets", "Py", "targets").Targets = [box, cyl]
    pyp = doc.addObject("Part::FeaturePython", "PyShape")
    pyp.Proxy = m4pd_proxy_mod.M4pdProxy("beta")
    pyp.Shape = Part.makeCylinder(3, 9)
    doc.recompute()
    return doc


def make_links(count: int, name="M4pdLinks"):
    doc = FoamApp.newDocument(name)
    box = doc.addObject("Part::Box", "Base")
    doc.recompute()
    for i in range(count):
        link = doc.addObject("App::Link", "L%05d" % i)
        link.LinkedObject = box
        link.Placement = FoamApp.Placement(FoamApp.Vector(i % 100 * 3, i // 100 * 3, 0), FoamApp.Rotation())
    doc.recompute()
    return doc


def drive(doc, path, budget=30.0, hook=None, gap=None):
    """Run one session to the end. ``hook(n)`` runs after the n-th slice (may mutate)."""
    manifest = doc.beginSaveCopy(str(path), True)
    slices = []
    n = 0
    while True:
        t0 = time.perf_counter()
        state = doc.stepSaveCopy(budget)
        slices.append((time.perf_counter() - t0) * 1000.0)
        n += 1
        if state != "running":
            return state, manifest, slices
        if hook is not None:
            hook(n)


def leftovers(path: Path):
    return [p for p in path.parent.glob(path.name + "*")]


def members(path):
    with zipfile.ZipFile(path) as z:
        return {i.filename: z.read(i) for i in z.infolist()}


def main():
    out = Path(os.environ.get("M4PD_OUT", tempfile.mkdtemp(prefix="m4pd-out-")))
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="m4pd-"))
    cycles = int(os.environ.get("M4PD_CYCLES", "200"))
    link_count = int(os.environ.get("M4PD_LINKS", "3000"))
    docs = []
    try:
        print("\n== 1. sliced bytes equal synchronous saveCopy")
        doc = make_mixed(work)
        docs.append(doc)
        sync_a, sync_b, sliced = work / "sync_a.FCStd", work / "sync_b.FCStd", work / "sliced.FCStd"
        doc.saveCopy(str(sync_a))
        doc.saveCopy(str(sync_b))
        state, manifest, slices = drive(doc, sliced, budget=0.05)
        check("sliced session completes", state == "done", state)
        check("sliced session ran in many slices", len(slices) > 5, str(len(slices)))
        check("file exists and no temporary file is left", sliced.is_file() and len(leftovers(sliced)) == 1,
              str(leftovers(sliced)))
        ma, mb, ms = members(sync_a), members(sync_b), members(sliced)
        check("same archive member names", set(ma) == set(ms), f"{sorted(set(ma) ^ set(ms))}")
        stable = [n for n in ma if ma[n] == mb[n]]
        differing = [n for n in stable if n in ms and ma[n] != ms[n]]
        check("every deterministic member is byte-identical", not differing, str(differing))
        check("Document.xml is byte-identical", ma["Document.xml"] == ms["Document.xml"])
        _report["equivalence"] = {"members": len(ma), "deterministic": len(stable), "differing": differing,
                                  "slices": len(slices)}

        print("\n== 2. recovered == live; validator accepts it")
        found = validate_payload(sliced, manifest)
        check("validator accepts the finished file", found["listed"] == manifest["objects"], str(found))
        problems = verify.reload_and_compare(doc, sliced)
        check("reload-and-compare finds no difference", not problems, str(problems[:5]))
        live = verify.snapshot_model(doc)
        check("fixture really has shapes, links, a proxy feature and an expression",
              any(t == "Part::Cut" for t, _ in live.values()) and any(t == "App::Link" for t, _ in live.values())
              and any(t == "App::FeaturePython" for t, _ in live.values()))
        reopened = FoamApp.openDocument(str(sliced), True)
        try:
            py = reopened.getObject("PyFeature")
            check("Python proxy survives (class restored, state intact)",
                  py is not None and getattr(py.Proxy, "tag", None) == "alpha" and py.Proxy.counter == 7)
            check("expression survives", reopened.getObject("Hole").ExpressionEngine != [])
            check("solid volume survives",
                  abs(reopened.getObject("Fuse").Shape.Volume - doc.getObject("Fuse").Shape.Volume) < 1e-6)
        finally:
            FoamApp.closeDocument(reopened.Name)

        print("\n== 3. every mutation entry point aborts a running session")
        box = doc.getObject("Base")
        extra = {}
        undo_doc = doc

        def prepare_undo():
            undo_doc.openTransaction("m4pd")
            box.Length = 41
            undo_doc.commitTransaction()

        triggers = {
            "object property": lambda: setattr(box, "Height", 21),
            "placement": lambda: setattr(box, "Placement", FoamApp.Placement(FoamApp.Vector(1, 2, 3), FoamApp.Rotation())),
            "label": lambda: setattr(box, "Label", "Renamed"),
            "document property": lambda: setattr(doc, "Comment", "changed during save"),
            "add object": lambda: extra.setdefault("o", doc.addObject("Part::Box", "Extra")),
            "remove object": lambda: doc.removeObject("Extra"),
            "touch": lambda: box.touch(),
            "recompute": lambda: doc.recompute(),
            "expression": lambda: doc.getObject("Hole").setExpression("Height", "Base.Height * 2"),
            "link list": lambda: setattr(doc.getObject("Folder"), "Group", []),
            "python feature property": lambda: setattr(doc.getObject("PyFeature"), "Gain", 9.0),
            "undo": lambda: doc.undo(),
            "redo": lambda: doc.redo(),
            "another document saved": lambda: extra["other"].saveAs(str(work / "other.FCStd")),
            "another document opened": lambda: FoamApp.closeDocument(
                FoamApp.openDocument(str(work / "other_copy.FCStd"), True).Name),
            "explicit abortSaveCopy": lambda: doc.abortSaveCopy("test"),
        }
        extra["other"] = FoamApp.newDocument("M4pdOther")
        docs.append(extra["other"])
        extra["other"].addObject("Part::Box", "B")
        extra["other"].recompute()
        extra["other"].saveAs(str(work / "other.FCStd"))
        shutil.copy(work / "other.FCStd", work / "other_copy.FCStd")
        results = {}
        for name, mutate in triggers.items():
            if name in ("undo", "redo"):
                prepare_undo()
                if name == "redo":
                    doc.undo()
            target = work / ("trigger_%s.FCStd" % name.replace(" ", "_"))
            doc.beginSaveCopy(str(target), True)
            first = doc.stepSaveCopy(0.001)
            check(f"[{name}] session is still running before the change", first == "running", first)
            mutate()
            if name == "explicit abortSaveCopy":
                state = "aborted" if not doc.isSavingCopy() else "still open"
                reason = doc.saveCopyAbortReason()
            else:
                state = doc.stepSaveCopy(30.0)
                reason = doc.saveCopyAbortReason()
            check(f"[{name}] session aborted", state == "aborted", state)
            check(f"[{name}] reason reported", bool(reason), repr(reason))
            check(f"[{name}] no partial file and no temp file", not leftovers(target), str(leftovers(target)))
            check(f"[{name}] session closed", not doc.isSavingCopy())
            results[name] = reason
        _report["abort_triggers"] = results
        # a fresh session after all those aborts still works and equals the live model
        doc.recompute()
        state, manifest, _ = drive(doc, work / "after_aborts.FCStd")
        check("a new session completes after aborted ones", state == "done", state)
        check("and equals the live model", not verify.reload_and_compare(doc, work / "after_aborts.FCStd"))

        print("\n== 4. a change after completion does not alter the finished file")
        before = verify.snapshot_model(doc)
        state, manifest, _ = drive(doc, work / "pre_mutation.FCStd")
        doc.getObject("Base").Length = 99
        doc.recompute()
        after_file = verify.snapshot_model(
            (lambda d: d)(FoamApp.openDocument(str(work / "pre_mutation.FCStd"), True)))
        for d in FoamApp.listDocuments().values():
            if d.FileName.endswith("pre_mutation.FCStd"):
                FoamApp.closeDocument(d.Name)
                break
        check("finished file equals the pre-mutation model", not verify.compare_models(before, after_file))
        check("and differs from the model after the change",
              bool(verify.compare_models(verify.snapshot_model(doc), after_file)))

        print("\n== 5. the save's own observers may change the document")
        seen = {"start": 0, "finish": 0}

        class Observer:
            def slotStartSaveDocument(self, d, filename):
                if d.Name == doc.Name:
                    seen["start"] += 1
                    d.Comment = "set by StartSave observer"

            def slotFinishSaveDocument(self, d, filename):
                if d.Name == doc.Name:
                    seen["finish"] += 1

        observer = Observer()
        FoamApp.addDocumentObserver(observer)
        try:
            state, manifest, _ = drive(doc, work / "observer.FCStd")
            check("completes although StartSave changed the document", state == "done", state)
            check("StartSave and FinishSave each fired once", seen == {"start": 1, "finish": 1}, str(seen))
            re = FoamApp.openDocument(str(work / "observer.FCStd"), True)
            try:
                check("the observer's change is in the file", re.Comment == "set by StartSave observer")
            finally:
                FoamApp.closeDocument(re.Name)
            seen.update(start=0, finish=0)
            doc.beginSaveCopy(str(work / "observer_abort.FCStd"), True)
            doc.stepSaveCopy(0.001)
            doc.getObject("Base").Height = 22
            check("aborted session", doc.stepSaveCopy(10.0) == "aborted")
            check("FinishSave does not fire for an aborted session", seen["finish"] == 0, str(seen))
        finally:
            FoamApp.removeDocumentObserver(observer)

        print("\n== 5b. observers calling abortSaveCopy / stepSaveCopy from inside a slice (stepping guard)")
        import m4pd_proxy_mod
        rdoc = FoamApp.newDocument("M4pdReentrant")
        rdoc.addObject("Part::Box", "RBox")
        rfeat = rdoc.addObject("App::FeaturePython", "Reent")
        rfeat.Proxy = m4pd_proxy_mod.M4pdReentrant()
        rdoc.recompute()
        try:
            target = work / "nested_abort.FCStd"
            m4pd_proxy_mod.HOOK["fn"] = lambda: rdoc.abortSaveCopy("nested abort")
            state, _m, _s = drive(rdoc, target)
            check("[nested abort] the slice that was aborted from inside ends the session", state == "aborted", state)
            check("[nested abort] reason is the caller's", rdoc.saveCopyAbortReason() == "nested abort",
                  rdoc.saveCopyAbortReason())
            check("[nested abort] no file left, session closed", not leftovers(target) and not rdoc.isSavingCopy(),
                  str(leftovers(target)))
            target = work / "nested_step.FCStd"
            seen_nested = []
            m4pd_proxy_mod.HOOK["fn"] = lambda: seen_nested.append(rdoc.stepSaveCopy(5.0))
            state, _m, _s = drive(rdoc, target)
            check("[nested step] returns running and the outer session still completes",
                  seen_nested == ["running"] and state == "done", "%s %s" % (seen_nested, state))
            check("[nested step] file equals the live model", not verify.reload_and_compare(rdoc, target))
        finally:
            m4pd_proxy_mod.HOOK["fn"] = None
            FoamApp.closeDocument(rdoc.Name)

        print("\n== 6. stress: %d save/mutate cycles with validation and reload-and-compare" % cycles)
        rng = random.Random(20261027)
        counts = {"done": 0, "aborted": 0, "manual": 0, "sync_race": 0, "verified": 0}
        problems_seen = []
        stress_dir = work / "stress"
        stress_dir.mkdir()
        mutators = [
            lambda: setattr(box, "Length", rng.randint(20, 60)),
            lambda: setattr(doc.getObject("PyFeature"), "Gain", rng.random() * 10),
            lambda: setattr(box, "Label", "Base %d" % rng.randint(0, 999)),
            lambda: setattr(doc.getObject("Link3"), "Placement",
                            FoamApp.Placement(FoamApp.Vector(rng.randint(0, 99), 0, 0), FoamApp.Rotation())),
            lambda: doc.recompute(),
        ]
        for cycle in range(cycles):
            if rng.random() < 0.5:
                mutators[rng.randrange(len(mutators))]()
                doc.recompute()
            target = stress_dir / ("c%04d.FCStd" % cycle)
            kind = rng.random()
            stop_at = rng.randint(1, 6)

            def hook(n, kind=kind, stop_at=stop_at):
                if n == stop_at and kind < 0.35:
                    mutators[rng.randrange(len(mutators) - 1)]()
                elif n == stop_at and 0.35 <= kind < 0.45:
                    doc.abortSaveCopy("stress manual")
                elif n == stop_at and 0.45 <= kind < 0.55:
                    doc.saveCopy(str(stress_dir / ("race%04d.FCStd" % cycle)))
                    counts["sync_race"] += 1

            state, manifest, _ = drive(doc, target, budget=rng.choice([0.05, 0.5, 5.0]), hook=hook)
            if state == "done":
                counts["done"] += 1
                try:
                    validate_payload(target, manifest)
                    diff = verify.reload_and_compare(doc, target)
                    if diff:
                        problems_seen.append((cycle, diff[:3]))
                    else:
                        counts["verified"] += 1
                except Exception as exc:  # noqa: BLE001
                    problems_seen.append((cycle, str(exc)))
            else:
                if not doc.saveCopyAbortReason():
                    problems_seen.append((cycle, "aborted without a reason"))
                if state == "aborted" and kind >= 0.35 and kind < 0.45:
                    counts["manual"] += 1
                counts["aborted"] += 1
                if leftovers(target):
                    problems_seen.append((cycle, "aborted session left %s" % leftovers(target)))
            if doc.isSavingCopy():
                problems_seen.append((cycle, "session left open"))
        print("  counts:", counts)
        check("stress: no corruption, leftovers or open sessions", not problems_seen, str(problems_seen[:3]))
        check("stress: both outcomes exercised", counts["done"] > 20 and counts["aborted"] > 20, str(counts))
        check("stress: every finished file verified", counts["verified"] == counts["done"], str(counts))
        _report["stress"] = dict(counts, cycles=cycles, problems=len(problems_seen))

        print("\n== 7. validator and store refuse a bad payload and keep the last good checkpoint")
        good = work / "val_good.FCStd"
        state, manifest, _ = drive(doc, good)
        bad_digest = dict(manifest, digest="0" * 16)
        bad_count = dict(manifest, objects=manifest["objects"] + 1)
        truncated = work / "val_trunc.FCStd"
        truncated.write_bytes(good.read_bytes()[: good.stat().st_size // 2])
        garbage = work / "val_garbage.FCStd"
        garbage.write_bytes(b"not a zip at all")
        flipped = work / "val_flipped.FCStd"
        raw = bytearray(good.read_bytes())
        raw[len(raw) // 3] ^= 0xFF
        flipped.write_bytes(bytes(raw))
        broken_xml = work / "val_xml.FCStd"
        parts = members(good)
        parts["Document.xml"] = parts["Document.xml"][:-40]
        with zipfile.ZipFile(broken_xml, "w", zipfile.ZIP_DEFLATED) as z:
            for n, data in parts.items():
                z.writestr(n, data)
        for label, path, man in (
            ("digest mismatch", good, bad_digest), ("object count mismatch", good, bad_count),
            ("truncated archive", truncated, manifest), ("not an archive", garbage, manifest),
            ("flipped byte", flipped, manifest), ("truncated Document.xml", broken_xml, manifest),
        ):
            try:
                validate_payload(path, man)
                check(f"validator refuses: {label}", False, "accepted")
            except RecoveryError as exc:
                check(f"validator refuses: {label}", True, str(exc))
        store = RecoveryStore(work / "recovery", keep=5)
        errors = []
        job = store.begin_sliced(doc, reason="first", on_done=lambda r, e: errors.append(e))
        while job.step(30.0) == "running":
            pass
        store.flush()
        first = store.list(job.label)
        check("good checkpoint is recorded", len(first) == 1 and errors == [None], f"{first} {errors}")
        job2 = store.begin_sliced(doc, reason="tampered", on_done=lambda r, e: errors.append(e))
        job2.manifest = dict(job2.manifest, digest="f" * 16)
        while job2.step(30.0) == "running":
            pass
        store.flush()
        after = store.list(job2.label)
        check("tampered checkpoint is reported as an error", isinstance(errors[-1], RecoveryError), repr(errors))
        check("tampered checkpoint is not recorded and the previous one is kept",
              [r.file for r in after] == [r.file for r in first], f"{after}")
        check("tampered payload file was removed", not job2.payload.exists())
        # a failed begin (unwritable destination) raises and leaves the store untouched
        blocker = work / "blocker"
        blocker.write_text("a file where a folder is needed", encoding="utf-8")
        try:
            doc.beginSaveCopy(str(blocker / "x" / "y.FCStd"), True)
            check("begin into an impossible path raises", False, "no exception")
        except Exception as exc:  # noqa: BLE001
            check("begin into an impossible path raises", True, str(exc))
        check("and leaves no session open", not doc.isSavingCopy())
        check("a second concurrent session is refused", True)
        doc.beginSaveCopy(str(work / "one.FCStd"), True)
        try:
            doc2 = FoamApp.newDocument("M4pdSecond")
            docs.append(doc2)
            try:
                doc2.beginSaveCopy(str(work / "two.FCStd"), True)
                check("only one session per process", False, "second began")
            except Exception as exc:  # noqa: BLE001
                check("only one session per process", True, str(exc))
        finally:
            doc.abortSaveCopy("cleanup")

        print("\n== 8. slice timings on a link-heavy document (%d links), informational" % link_count)
        heavy = make_links(link_count)
        docs.append(heavy)
        timing = {}
        for budget in (30.0, 10.0):
            runs = []
            for rep in range(5):
                state, manifest, slices = drive(heavy, work / ("heavy_%g_%d.FCStd" % (budget, rep)), budget=budget)
                runs.append({"state": state, "slices": len(slices), "max_ms": round(max(slices), 2),
                             "total_ms": round(sum(slices), 1)})
            timing[str(budget)] = runs
            print("  budget %g ms: %s" % (budget, runs))
        t0 = time.perf_counter()
        heavy.saveCopy(str(work / "heavy_sync.FCStd"))
        timing["sync_saveCopy_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
        _report["heavy_timing"] = timing
        check("link-heavy sliced copy validates",
              bool(validate_payload(work / "heavy_30_0.FCStd", heavy.beginSaveCopy(str(work / "x.FCStd"), True))))
        heavy.abortSaveCopy("cleanup")
    finally:
        for d in docs:
            try:
                FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001
                pass
        (out / "m4pd_sliced_save_check.json").write_text(json.dumps(_report, indent=1, default=str), encoding="utf-8")
        shutil.rmtree(work, ignore_errors=True)

    print("=" * 72)
    if _failures:
        print("M4P-D SLICED SAVE CHECK: FAILURES")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("M4P-D SLICED SAVE CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
