# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-432: a save killed in flight by a real process kill keeps a recoverable document (FoamCADCmd).

Run: python Distribution/run_checks.py --filter save_kill_check

The check builds a multi-megabyte document, then repeatedly starts a CHILD FoamCADCmd that opens it and saves
it in a loop (a new generation number in a label before each save) and terminates that child
(TerminateProcess) at staggered moments while it is saving. Only the child it started is ever killed. After
every kill:

  * the project file, or what `interrupted_save.scan/recover` restores, is a complete FCStd zip;
  * FoamCAD opens it and the generation it holds is one the child wrote (no torn or older-than-saved state);
  * the run records how many kills landed while a temporary save file was on disk (mid-save).

PLAN-015 N9-03a adds an injection matrix (``run_matrix``): save-new / overwrite / replace x interrupted before write /
during write / during replace, each killed for real (the frozen on-disk state classifies the stage; a kill that missed
its stage is INVALID, not a pass) or built as a labelled constructed on-disk state, plus read-only target, missing
destination, Unicode and spaces in paths, disk full (simulated), unavailable backup and newer-schema qualification.
Every recovered document is verified by ``foamcad.support.recovery_oracle`` (geometry + metadata), never by file presence.
Env: SAVE_MATRIX_SEED (default 20261022), SAVE_MATRIX_NEED (valid real kills per before/during-write cell, default 3),
SAVE_MATRIX_RECORD (JSON record path).

LIMITS (stated): the kill timing is real but not cycle-exact; Windows TerminateProcess is the only kill
exercised (no power loss, which also drops the OS write cache).
"""

import json
import os
import random
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

KILLS = int(os.environ.get("SAVE_KILL_ROUNDS", "10"))

CHILD = r'''
import os, FoamApp
doc = FoamApp.openDocument(os.environ["E9_KILL_DOC"])
flag = os.environ["E9_KILL_FLAG"]
marker = doc.getObject("Marker")
start = int(marker.Label[3:])
i = start
while True:
    i += 1
    marker.Label = "gen%d" % i
    with open(flag, "w") as handle:
        handle.write("%d saving" % i)
    doc.save()
    with open(flag, "w") as handle:
        handle.write("%d saved" % i)
'''


# ---------------------------------------------------------------------------------------------------------------
# PLAN-015 N9-03a injection matrix
# ---------------------------------------------------------------------------------------------------------------

BUILDER = r"""
def build_doc(FoamApp, Part, name, label, count):
    doc = FoamApp.newDocument(name)
    boxes = [Part.makeBox(1, 1, 1, FoamApp.Vector(2 * (i % 40), 2 * (i // 40), 0)) for i in range(count)]
    feature = doc.addObject("Part::Feature", "Bulk")
    feature.Shape = Part.makeCompound(boxes)
    marker = doc.addObject("App::FeaturePython", "Marker")
    marker.Label = label
    marker.addProperty("App::PropertyString", "Tag", "FoamCAD", "semantic tag")
    marker.Tag = label
    doc.recompute()
    return doc
"""
OLD_COUNT, NEW_COUNT = 2400, 2407

CHILD_MATRIX = BUILDER + r"""
import os, time, FoamApp, Part
mode, target, flag, go = (os.environ[k] for k in ("M_MODE", "M_TARGET", "M_FLAG", "M_GO"))
def mark(text):
    with open(flag, "w") as handle:
        handle.write(text)
if mode == "overwrite":
    doc = FoamApp.openDocument(target)
    doc.getObject("Bulk").Shape = Part.makeCompound(
        [Part.makeBox(1, 1, 1, FoamApp.Vector(2 * (i % 40), 2 * (i // 40), 0)) for i in range(@NEW@)])
    doc.getObject("Marker").Label = "new"
    doc.getObject("Marker").Tag = "new"
else:
    doc = build_doc(FoamApp, Part, "ChildNew", "new", @NEW@)
mark("ready")
deadline = time.time() + 180
while not os.path.exists(go) and time.time() < deadline:
    time.sleep(0.001)
mark("saving")
if mode == "overwrite":
    doc.save()
else:
    doc.saveAs(target)
mark("saved")
""".replace("@NEW@", str(NEW_COUNT))

STAGES = ("before_write", "during_write", "during_replace")
MODES = ("new", "overwrite", "replace")


def _sha(path):
    import hashlib

    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _temps(folder, name):
    from foamcad.support.interrupted_save import _TEMP_SUFFIX

    return [n for n in os.listdir(folder) if n.startswith(name) and _TEMP_SUFFIX.match(n[len(name):])]


def _zip_listable(path):
    try:
        with zipfile.ZipFile(path) as archive:
            return "Document.xml" in archive.namelist()
    except (OSError, zipfile.BadZipFile, EOFError, ValueError):
        return False


def run_matrix(check, work):
    import FoamApp
    import Part
    from foamcad.support import interrupted_save, recovery_oracle as oracle

    exec(BUILDER, globals())  # defines build_doc
    seed = int(os.environ.get("SAVE_MATRIX_SEED", "20261022"))
    need = int(os.environ.get("SAVE_MATRIX_NEED", "3"))
    rng = random.Random(seed)
    record_path = os.environ.get("SAVE_MATRIX_RECORD", "")
    exe = sys.executable
    mdir = work / "matrix"
    mdir.mkdir()
    rows = []  # one dict per injection
    problems = []

    def verdict(row, label, ok, detail=""):
        row["checks"].append({"label": label, "ok": bool(ok), "detail": str(detail)})
        if not ok:
            problems.append("%s: %s %s" % (row["id"], label, detail))
        check("[%s] %s%s" % (row["id"], label, (" -- " + str(detail)) if (detail and not ok) else ""), ok)

    def make_ref(name, label, count):
        path = str(mdir / name)
        doc = build_doc(FoamApp, Part, "Ref" + label, label, count)
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        return path

    old_ref = make_ref("old_ref.FCStd", "old", OLD_COUNT)
    new_ref = make_ref("new_ref.FCStd", "new", NEW_COUNT)
    old_snap, new_snap = oracle.snapshot_file(old_ref), oracle.snapshot_file(new_ref)
    old_sha = _sha(old_ref)
    check("oracle distinguishes the old and new fixtures", bool(oracle.compare(old_snap, new_snap)))
    check("oracle: a fixture compares equal to itself after reopen",
          oracle.compare(old_snap, oracle.snapshot_file(old_ref)) == [])

    def matches(snap):
        if not oracle.compare(old_snap, snap):
            return "old"
        if not oracle.compare(new_snap, snap):
            return "new"
        return "other"

    def content_of(path):
        if not os.path.exists(path):
            return "absent"
        if not interrupted_save.is_complete_document(path):
            return "corrupt"
        return matches(oracle.snapshot_file(path))

    def verify(row, folder, target, mode, stage, flag_state):
        """Invariants on the frozen on-disk state, then recovery, all judged by the oracle."""
        before = content_of(target)
        row["target_before_recovery"] = before
        if row["id"].endswith("pre_fix_missing"):
            verdict(row, "pre-BUG-240 state: project file absent (the state recovery must repair)", before == "absent", before)
        elif mode == "new":
            verdict(row, "save-new: no corrupt or third-state file at the target", before in ("absent", "new"), before)
        else:
            verdict(row, "target never corrupt, never a third state", before in ("old", "new"), before)
        if stage in ("before_write", "during_write") and mode != "new" and flag_state != "saved":
            verdict(row, "original is byte-identical (not overwritten)", os.path.exists(target) and _sha(target) == old_sha)
        if flag_state == "saved":
            verdict(row, "flag saved => target holds the new content (no false 'saved')", before == "new", before)
        found = interrupted_save.scan(target)
        row["scan"] = found.state if found else "clean"
        recovered = None
        if found is not None:
            recovered = interrupted_save.recover(found)
            row["recovered_path"] = os.path.basename(recovered)
            got = content_of(recovered)
            verdict(row, "recovered content is the new state (oracle)", got == "new", got)
            if found.state == "newer_temp":
                verdict(row, "project file untouched by a copy-style recovery", content_of(target) == before,
                        content_of(target))
        after = content_of(target)
        if mode == "new":
            if found is not None and found.state == "missing":
                verdict(row, "restored project file holds the new state (oracle)", after == "new", after)
            elif before == "absent":
                verdict(row, "nothing falsely reported: no document and none offered", found is None and after == "absent",
                        "%s/%s" % (row["scan"], after))
        else:
            verdict(row, "a valid document survives at the target (old or new)", after in ("old", "new"), after)
        if mode != "new" and flag_state != "saved" and before == "old":
            verdict(row, "last valid file survives with the old content", after == "old" or recovered is not None, after)
        stale = [n for n in os.listdir(folder) if n.endswith(".partial")]
        verdict(row, "no .partial recovery leftovers", not stale, str(stale))

    def classify(folder, target, mode, flag_state):
        name = os.path.basename(target)
        temps = _temps(folder, name)
        complete = [t for t in temps if interrupted_save.is_complete_document(os.path.join(folder, t))]
        if flag_state == "saved":
            return "completed", temps
        if temps:
            return ("during_replace" if complete else "during_write"), temps
        if mode == "new":
            return ("before_write" if not os.path.exists(target) else "after_replace"), temps
        if os.path.exists(target) and _sha(target) == old_sha:
            return "before_write", temps
        return "after_replace", temps

    def fresh_folder(variant):
        sub = "uni üñï 日本" if variant == "unicode" else "plain dir"
        folder = mdir / ("inj%03d" % (len(rows) + 1)) / sub
        folder.mkdir(parents=True)
        return folder

    fname = "doc.FCStd"

    def real_kill(mode, want, variant):
        folder = fresh_folder(variant)
        target = str(folder / (fname if variant == "plain" else "mödel ñame ファイル.FCStd"))
        if mode != "new":
            shutil.copy2(old_ref, target)
        flag, go = str(folder.parent / "flag.txt"), str(folder.parent / "go.txt")
        env = dict(os.environ, M_MODE=mode, M_TARGET=target, M_FLAG=flag, M_GO=go, PYTHONIOENCODING="utf-8")
        script = folder.parent / "child.py"
        script.write_text(CHILD_MATRIX, encoding="utf-8")
        child = subprocess.Popen([exe, str(script)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        row = {"id": "K%03d-%s-%s" % (len(rows) + 1, mode, want), "route": "real kill (TerminateProcess of own child)",
               "mode": mode, "requested": want, "variant": variant, "checks": []}
        try:
            deadline = time.time() + 240
            ready = False
            while time.time() < deadline and child.poll() is None:
                try:
                    if open(flag).read() == "ready":
                        ready = True
                        break
                except OSError:
                    pass
                time.sleep(0.01)
            if not ready:
                row.update(observed="child never ready", valid=False)
                child.kill()
                child.wait(30)
                rows.append(row)
                return row
            name = os.path.basename(target)
            Path(go).write_text("go")
            t0 = time.time()
            if want == "before_write":
                time.sleep(rng.uniform(0.0, 0.015))
            else:
                while time.time() - t0 < 60 and child.poll() is None:
                    temps = _temps(str(folder), name)
                    if temps and (want == "during_write" or _zip_listable(os.path.join(str(folder), temps[0]))):
                        break
            child.kill()
            child.wait(30)
            try:
                flag_state = open(flag).read()
            except OSError:
                flag_state = ""
            observed, temps = classify(str(folder), target, mode, flag_state)
            row.update(observed=observed, valid=(observed == want), flag=flag_state, temps=temps)
            verify(row, str(folder), target, mode, observed if observed in STAGES else "completed", flag_state)
        finally:
            if child.poll() is None:
                child.kill()
        rows.append(row)
        return row

    # ---- real kills: before/during write per mode until `need` are valid; during replace is a narrow window
    valid_count = {}
    for mode in MODES:
        for stage in STAGES:
            limit_valid = need if stage != "during_replace" else 1
            attempts = 0
            max_attempts = need * 4 if stage != "during_replace" else 10
            while valid_count.get((mode, stage), 0) < limit_valid and attempts < max_attempts:
                attempts += 1
                variant = "unicode" if (attempts % 3 == 0 and stage != "during_replace") else "plain"
                row = real_kill(mode, stage, variant)
                if row.get("valid"):
                    valid_count[(mode, stage)] = valid_count.get((mode, stage), 0) + 1

    # ---- constructed on-disk states (labelled): the states a kill leaves, built byte-for-byte from real saves
    def constructed(kind, mode):
        folder = fresh_folder("plain")
        target = str(folder / fname)
        stage = "during_write" if kind == "torn_temp" else "during_replace"
        row = {"id": "C%03d-%s-%s" % (len(rows) + 1, mode, kind), "route": "constructed on-disk state", "mode": mode,
               "requested": stage, "variant": "plain", "checks": []}
        temp = target + ".%08x" % rng.getrandbits(32)
        if mode != "new":
            shutil.copy2(old_ref, target)
            os.utime(target, (time.time() - 120, time.time() - 120))
        if kind == "torn_temp":
            data = Path(new_ref).read_bytes()
            Path(temp).write_bytes(data[: int(len(data) * 0.6)])
        else:
            shutil.copy2(new_ref, temp)
            os.utime(temp, None)
        if kind == "pre_fix_missing":  # builds before BUG-240: project renamed to the backup, kill before the final move
            backup = str(folder / "doc.20261008-101010.FCBak")
            shutil.copy2(target, backup)
            os.unlink(target)
        row.update(observed=stage, valid=True, flag="saving", temps=[os.path.basename(temp)])
        verify(row, str(folder), target, mode, stage, "saving")
        if kind == "pre_fix_missing":
            verdict(row, "backup kept after recovery", os.path.exists(str(folder / "doc.20261008-101010.FCBak")))
        rows.append(row)

    for mode in MODES:
        constructed("torn_temp", mode)
        constructed("temp_complete", mode)
    for mode in ("overwrite", "replace"):
        constructed("pre_fix_missing", mode)

    # ---- environment injections (in-process, real FoamCAD saves)
    def env_row(name, route="in-process API"):
        row = {"id": "E%03d-%s" % (len(rows) + 1, name), "route": route, "mode": "env", "requested": name,
               "observed": name, "valid": True, "variant": "plain", "checks": []}
        rows.append(row)
        return row

    def saved_doc(path, label="old", count=OLD_COUNT):
        doc = build_doc(FoamApp, Part, "Env" + label, label, count)
        doc.saveAs(path)
        return doc

    def close(doc):
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass

    def make_new(doc):
        doc.getObject("Bulk").Shape = Part.makeCompound(
            [Part.makeBox(1, 1, 1, FoamApp.Vector(2 * (i % 40), 2 * (i // 40), 0)) for i in range(NEW_COUNT)])
        doc.getObject("Marker").Label = "new"
        doc.getObject("Marker").Tag = "new"

    # read-only target
    folder = mdir / "env_ro"
    folder.mkdir()
    ro = str(folder / fname)
    doc = saved_doc(ro)
    before = _sha(ro)
    make_new(doc)
    os.chmod(ro, stat.S_IREAD)
    row = env_row("read_only_target")
    raised = None
    try:
        doc.save()
    except Exception as exc:  # noqa: BLE001
        raised = repr(exc)[:160]
    os.chmod(ro, stat.S_IREAD | stat.S_IWRITE)
    row["save_raised"] = raised
    close(doc)
    got = content_of(ro)
    if raised is not None:
        verdict(row, "read-only: save reported failure and the original is byte-identical", _sha(ro) == before, raised)
    else:
        verdict(row, "read-only: save reported success => target holds new content (no false saved)", got == "new",
                "content %s" % got)
    verdict(row, "read-only: target never corrupt", got in ("old", "new"), got)

    # missing destination directory
    row = env_row("missing_destination")
    doc = build_doc(FoamApp, Part, "EnvMissing", "new", NEW_COUNT)
    ghost = str(mdir / "no such dir" / "x.FCStd")
    raised = None
    try:
        doc.saveAs(ghost)
    except Exception as exc:  # noqa: BLE001
        raised = repr(exc)[:160]
    row["save_raised"] = raised
    created = os.path.exists(ghost)
    close(doc)
    # FoamCAD may refuse, or create the missing folder and save completely; both are acceptable, a torn file is not
    row["outcome"] = "refused" if raised is not None else ("folder created and saved" if created else "silent no-op")
    if raised is not None:
        verdict(row, "missing destination: refused with an error and no document written", not created)
    else:
        verdict(row, "missing destination: no error => a complete document equal to the saved content (oracle)",
                created and content_of(ghost) == "new", "created=%s content=%s" % (created, content_of(ghost) if created else ""))
    print("  [INFO] saveAs into a missing folder: %s" % row["outcome"], flush=True)

    # Unicode + spaces: save, overwrite, reopen by oracle, plus a constructed-temp recovery in the same folder
    folder = mdir / "env_unicode" / "sp ace üñï 日本 ملف"
    folder.mkdir(parents=True)
    uni = str(folder / "mödel ñame ファイル.FCStd")
    row = env_row("unicode_and_spaces_path")
    doc = saved_doc(uni)
    close(doc)  # snapshot_file opens the path: a document already open on it would be closed under us
    verdict(row, "unicode path: first save reopens equal to the old fixture (oracle)", content_of(uni) == "old",
            content_of(uni))
    doc = FoamApp.openDocument(uni)
    make_new(doc)
    doc.save()
    close(doc)
    verdict(row, "unicode path: overwrite reopens equal to the new fixture (oracle)", content_of(uni) == "new",
            content_of(uni))
    shutil.copy2(old_ref, uni)
    os.utime(uni, (time.time() - 120, time.time() - 120))
    shutil.copy2(new_ref, uni + ".0a1b2c3d")
    os.utime(uni + ".0a1b2c3d", None)  # copy2 keeps the fixture's old mtime; a real interrupted save is newer
    found = interrupted_save.scan(uni)
    row["scan"] = found.state if found else "clean"
    verdict(row, "unicode path: interrupted save found", found is not None and found.state == "newer_temp")
    if found is not None:
        verdict(row, "unicode path: recovered copy equals the new fixture (oracle)",
                content_of(interrupted_save.recover(found)) == "new")
    verdict(row, "unicode path: project file untouched", content_of(uni) == "old", content_of(uni))

    # disk full while recovering (simulated: a real volume cannot be filled without a quota)
    import errno

    folder = mdir / "env_full"
    folder.mkdir()
    full = str(folder / fname)
    shutil.copy2(old_ref, full)
    os.utime(full, (time.time() - 120, time.time() - 120))
    shutil.copy2(new_ref, full + ".0a1b2c3d")
    os.utime(full + ".0a1b2c3d", None)
    row = env_row("disk_full_during_recovery", route="in-process API, ENOSPC patched into shutil.copy2 (simulated)")
    found = interrupted_save.scan(full)
    real_copy = shutil.copy2

    def full_copy(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    shutil.copy2 = full_copy
    try:
        refused = False
        try:
            interrupted_save.recover(found)
        except OSError:
            refused = True
    finally:
        shutil.copy2 = real_copy
    verdict(row, "disk full: recovery refused with an error, not a silent success", refused)
    verdict(row, "disk full: no partial recovered copy or .partial left",
            not [n for n in os.listdir(folder) if "-recovered-" in n or n.endswith(".partial")], str(os.listdir(folder)))
    verdict(row, "disk full: original and complete temp both kept",
            content_of(full) == "old" and content_of(full + ".0a1b2c3d") == "new")
    again = interrupted_save.recover(interrupted_save.scan(full))
    verdict(row, "disk full: recovery succeeds once space is back (oracle)", content_of(again) == "new")

    # unavailable backup: directories squat on every backup name FoamCAD would use -> "No backup made", save continues
    folder = mdir / "env_backup"
    folder.mkdir()
    # the backup name depends on the machine profile (UseFCBakExtension); pin the policy this probe needs
    backup_params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Document")
    saved_backup_params = (backup_params.GetBool("CreateBackupFiles", True), backup_params.GetBool("UseFCBakExtension", True))
    backup_params.SetBool("CreateBackupFiles", True)
    backup_params.SetBool("UseFCBakExtension", True)
    bk = str(folder / fname)
    fixed = time.time() - 3600
    doc = saved_doc(bk)
    close(doc)
    os.utime(bk, (fixed, fixed))
    probe = FoamApp.openDocument(bk)
    probe.getObject("Marker").Label = "probe"
    probe.save()
    close(probe)
    baks = [n for n in os.listdir(folder) if n.lower().endswith((".fcbak", ".foamcad.bak"))]
    row = env_row("unavailable_backup")
    verdict(row, "backup probe: one real backup name learned", len(baks) == 1, str(baks))
    if len(baks) == 1:
        bak_ext = ".foamcad.bak" if baks[0].lower().endswith(".foamcad.bak") else ".FCBak"
        stem = baks[0][: -len(bak_ext)]
        os.unlink(str(folder / baks[0]))
        shutil.copy2(old_ref, bk)
        os.utime(bk, (fixed, fixed))
        for suffix in [""] + ["-%d" % i for i in range(1, 40)]:
            os.mkdir(str(folder / (stem + suffix + bak_ext)))
        doc = FoamApp.openDocument(bk)
        make_new(doc)
        raised = None
        try:
            doc.save()
        except Exception as exc:  # noqa: BLE001
            raised = repr(exc)[:160]
        close(doc)
        row["save_raised"] = raised
        got = content_of(bk)
        verdict(row, "no backup possible: save still lands the new content (BUG-248), or fails cleanly with the old file intact",
                got == "new" or (raised is not None and got == "old"), "raised=%s content=%s" % (raised, got))
        verdict(row, "no false saved state: no exception <=> new content", (raised is None) == (got == "new"),
                "raised=%s content=%s" % (raised, got))
    backup_params.SetBool("CreateBackupFiles", saved_backup_params[0])
    backup_params.SetBool("UseFCBakExtension", saved_backup_params[1])

    # newer / older workflow schema (qualification; there is no migration path: schema 1 is the only one read or written)
    from types import SimpleNamespace

    from foamcad.agent import persistence as workflow
    from foamcad.revision import OperationJournal, RevisionGraph
    from foamcad.semantic import RegionTable

    folder = mdir / "env_schema"
    folder.mkdir()
    for label, version in (("newer_schema_99", 99), ("malformed_schema", "x"), ("older_schema_0", 0)):
        row = env_row(label)
        path = str(folder / (label + ".FCStd"))
        doc = FoamApp.newDocument("Env" + label)
        doc.addObject("Part::Box", "Base").Length = "30 mm"
        doc.recompute()
        facade = SimpleNamespace(document=doc, _graph=RevisionGraph(), journal=OperationJournal(), _regions=RegionTable())
        workflow.save_to_document(facade)
        payload = json.loads(getattr(doc, workflow.PROPERTY))
        payload["schema_version"] = version
        stamped = json.dumps(payload)
        setattr(doc, workflow.PROPERTY, stamped)
        doc.saveAs(path)
        close(doc)
        reopened = FoamApp.openDocument(path)
        facade = SimpleNamespace(document=reopened, _graph=RevisionGraph(), journal=OperationJournal(),
                                 _regions=RegionTable())
        verdict(row, "%s: document still opens as geometry (oracle: Base solid volume)" % label,
                abs(reopened.getObject("Base").Shape.Volume - 30 * 10 * 10) < 1e-6)
        refused = False
        try:
            workflow.load_from_document(reopened)
        except workflow.SchemaVersionError as exc:
            refused = True
            row["refusal"] = str(exc)[:200]
        verdict(row, "%s: refused by the workflow loader with SchemaVersionError (no silent migration)" % label, refused)
        if version == 99:
            verdict(row, "newer schema: refusal names the newer FoamCAD", workflow.newer_schema_reason(reopened) is not None)
        saved = workflow.save_to_document(facade)
        verdict(row, "%s: this build never overwrites the stored history" % label,
                saved == (None, None) and getattr(reopened, workflow.PROPERTY) == stamped, str(saved)[:80])
        reopened.save()
        close(reopened)
        again = FoamApp.openDocument(path)
        verdict(row, "%s: stored text byte-identical after a normal save and reopen" % label,
                getattr(again, workflow.PROPERTY) == stamped)
        close(again)

    # ---- totals and record
    def tally(filter_fn):
        valid = [r for r in rows if r["valid"] and filter_fn(r)]
        invalid = [r for r in rows if not r["valid"] and filter_fn(r)]
        failed = [r for r in valid + invalid if any(not c["ok"] for c in r["checks"])]
        return len(valid), len(invalid), len(failed)

    real = tally(lambda r: r["route"].startswith("real"))
    built = tally(lambda r: r["route"].startswith("constructed"))
    envr = tally(lambda r: r["mode"] == "env")
    print("MATRIX real kills: valid %d, invalid(missed stage) %d, with failed checks %d" % real, flush=True)
    print("MATRIX constructed states: valid %d, invalid %d, with failed checks %d" % built, flush=True)
    print("MATRIX environment injections: valid %d, invalid %d, with failed checks %d" % envr, flush=True)
    cells = {}
    for r in rows:
        if r["valid"] and r["mode"] != "env":
            key = "%s/%s/%s" % (r["mode"], r["requested"], "real" if r["route"].startswith("real") else "constructed")
            cells[key] = cells.get(key, 0) + 1
    print("MATRIX valid injections per cell: %s" % json.dumps(cells, sort_keys=True), flush=True)
    total_valid = real[0] + built[0] + envr[0]
    check("matrix: >= 30 valid injections in total (%d)" % total_valid, total_valid >= 30)
    check("matrix: every mode has a valid real kill for before_write and during_write",
          all(valid_count.get((m, s), 0) >= 1 for m in MODES for s in ("before_write", "during_write")))
    check("matrix: zero checks failed across all injections (valid and invalid)", not problems)
    record = {"format": "foamcad.save-interruption-matrix", "version": 1, "seed": seed, "need_per_cell": need,
              "input_route": "real kill (TerminateProcess of an own FoamCADCmd child), constructed on-disk state, "
                             "in-process API",
              "oracle": "foamcad.support.recovery_oracle (geometry + metadata + FoamCAD tags)",
              "totals": {"real": dict(zip(("valid", "invalid", "failed"), real)),
                         "constructed": dict(zip(("valid", "invalid", "failed"), built)),
                         "environment": dict(zip(("valid", "invalid", "failed"), envr)), "total_valid": total_valid},
              "valid_per_cell": cells, "problems": problems, "rows": rows}
    if record_path:
        Path(record_path).write_text(json.dumps(record, indent=1), encoding="utf-8")
        print("MATRIX record written: %s" % record_path, flush=True)
    return len(problems)


def main():
    import FoamApp
    import Part
    from foamcad.support import interrupted_save

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("  [%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    work = Path(tempfile.mkdtemp(prefix="foamcad-savekill-"))
    target = str(work / "killed.FCStd")
    doc = FoamApp.newDocument("SaveKill")
    # BUG-2466: 3000 boxes, not 2400. The BREP writer now writes 1 as "1", not "1.00000000000000000" (general
    # format; BUG-2438's exact writer keeps it), so 2400 boxes saved 0.97 MB (1.14 MB before) and the fixture fell
    # under the 1 MB it needs for a save long enough to kill mid-write. 3000 boxes save 1.21 MB on build 2.
    boxes = [Part.makeBox(1, 1, 1, FoamApp.Vector(2 * (i % 40), 2 * (i // 40), 0)) for i in range(3000)]
    feature = doc.addObject("Part::Feature", "Bulk")
    feature.Shape = Part.makeCompound(boxes)
    marker = doc.addObject("App::FeaturePython", "Marker")
    marker.Label = "gen0"
    doc.recompute()
    doc.saveAs(target)
    FoamApp.closeDocument(doc.Name)
    size = os.path.getsize(target)
    check("fixture: a %.1f MB document saved" % (size / 1e6), size > 1_000_000)

    child_script = work / "child_saver.py"
    child_script.write_text(CHILD, encoding="utf-8")
    flag = str(work / "flag.txt")
    exe = sys.executable  # FoamCADCmd.exe under FoamCADCmd
    env = dict(os.environ, E9_KILL_DOC=target, E9_KILL_FLAG=flag)
    mid_save = recovered = 0
    last_gen = 0
    for round_ in range(KILLS):
        if os.path.exists(flag):
            os.remove(flag)
        child = subprocess.Popen([exe, str(child_script)], env=env, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.time() + 120
        # wait until the child is inside its second save, then stagger the kill across the save
        while time.time() < deadline:
            try:
                state = open(flag).read()
            except OSError:
                state = ""
            if state.startswith(str(last_gen + 2)) and state.endswith("saving"):
                break
            if child.poll() is not None:
                break
            time.sleep(0.005)
        time.sleep(0.03 * round_)
        temps_before = [n for n in os.listdir(work) if n.startswith("killed.FCStd.")]
        child.kill()  # TerminateProcess on the child this check started
        child.wait(30)
        temps = [n for n in os.listdir(work) if n.startswith("killed.FCStd.")]
        mid_save += int(bool(temps or temps_before))
        found = interrupted_save.scan(target)
        path = target
        if found is not None:
            path = interrupted_save.recover(found)
            recovered += 1
        complete = interrupted_save.is_complete_document(path)
        gen = -1
        if complete:
            reopened = FoamApp.openDocument(path)
            gen = int(reopened.getObject("Marker").Label[3:])
            FoamApp.closeDocument(reopened.Name)
            if path != target:  # newer_temp: carry the recovered state forward as the project file
                os.replace(path, target)
        check("kill %d: a complete document survives (state %s, temps %s, generation %d, previous %d)"
              % (round_ + 1, found.state if found else "clean", temps, gen, last_gen),
              complete and gen >= last_gen)
        last_gen = max(last_gen, gen)
        for name in os.listdir(work):  # leftover temp/backups from this round
            if name.startswith("killed.FCStd.") or name.endswith((".FCBak", ".foamcad.bak")):
                try:
                    os.remove(work / name)
                except OSError:
                    pass
    print("kills %d, landed with a temporary save file on disk %d, recovered by scan/recover %d"
          % (KILLS, mid_save, recovered), flush=True)
    check("at least one kill landed mid-save (a temporary save file was on disk): %d" % mid_save, mid_save >= 1)
    with zipfile.ZipFile(target) as archive:
        check("the final project file is a valid zip with Document.xml", "Document.xml" in archive.namelist())
    try:
        run_matrix(check, work)
    except Exception:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        check("injection matrix ran to completion", False)
    if not failed:  # keep the folders of a failing run for inspection
        shutil.rmtree(work, ignore_errors=True)
    print("\nsave kill: %d passed, %d failed" % (passed, failed), flush=True)
    return failed


if __name__ in ("__main__", "save_kill_check"):
    sys.exit(1 if main() else 0)
