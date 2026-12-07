# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: M4P-A diagnostic. Substage cost of Document.saveCopy on the 10k fixture.

Env: M4PA_FILE (fixture), M4PA_OUT (folder), M4PA_REPS (default 3).
Matrix of preference settings around saveCopy, each timed REPS times; plus a cProfile of one default save.
Diagnostic only: no assertion on timing.
"""
import cProfile
import io
import json
import os
import pstats
import shutil
import sys
import tempfile
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    path = os.environ.get("M4PA_FILE", str(Path(tempfile.gettempdir()) / "foamcad-q20" / "q20_10000_lightweight.FCStd"))
    if not Path(path).is_file() and "M4PA_FILE" not in os.environ:  # BUG-3042: self-contained
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import q20_scale_fixture as q20

        q20.write_fixtures(10000, Path(path).parent)
    out = Path(os.environ.get("M4PA_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-m4pa_savecopy_profile_gui_check")))
    out.mkdir(parents=True, exist_ok=True)
    reps = int(os.environ.get("M4PA_REPS", "3"))
    app = QtWidgets.QApplication.instance()
    doc = FoamApp.openDocument(path)
    FoamApp.setActiveDocument(doc.Name)
    end = time.perf_counter() + 30
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.01)
    group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Document")
    saved = {k: (k in group.GetInts(), group.GetInt(k, 7)) for k in ("CompressionLevel",)}
    saved_bools = {k: (k in group.GetBools(), group.GetBool(k, d)) for k, d in (("SaveBinaryBrep", False), ("SaveThumbnail", True))}
    tmp = Path(tempfile.mkdtemp(prefix="m4pa-"))
    results = {"file": path, "objects": len(doc.Objects), "rows": {}}

    def save_once(tag, i):
        target = tmp / ("%s_%d.FCStd" % (tag, i))
        t0 = time.perf_counter()
        doc.saveCopy(str(target))
        dt = (time.perf_counter() - t0) * 1000.0
        size = target.stat().st_size
        target.unlink()
        return round(dt, 1), size

    def run(tag, level=None, binary=None, thumb=None):
        try:
            if level is not None:
                group.SetInt("CompressionLevel", level)
            if binary is not None:
                group.SetBool("SaveBinaryBrep", binary)
            if thumb is not None:
                group.SetBool("SaveThumbnail", thumb)
            rows = [save_once(tag, i) for i in range(reps)]
        finally:
            for k, (had, v) in saved.items():
                group.SetInt(k, v) if had else group.RemInt(k)
            for k, (had, v) in saved_bools.items():
                group.SetBool(k, v) if had else group.RemBool(k)
        results["rows"][tag] = {"ms": [r[0] for r in rows], "bytes": rows[-1][1]}
        print("%-22s %s bytes=%d" % (tag, [r[0] for r in rows], rows[-1][1]), flush=True)

    save_once("warm", 0)
    run("default")
    run("level1", level=1)
    run("level0", level=0)
    run("binary", binary=True)
    run("nothumb", thumb=False)
    run("level1_binary", level=1, binary=True)
    run("level1_binary_nothumb", level=1, binary=True, thumb=False)
    run("level0_binary_nothumb", level=0, binary=True, thumb=False)

    # Archive anatomy of one default copy, and the same copy written by a headless FoamCADCmd child (no GuiDocument).
    import subprocess
    import zipfile

    anatomy = tmp / "anatomy.FCStd"
    doc.saveCopy(str(anatomy))
    with zipfile.ZipFile(anatomy) as archive:
        infos = sorted(archive.infolist(), key=lambda i: -i.file_size)
        results["archive"] = {"entries": len(infos), "uncompressed_total": sum(i.file_size for i in infos),
                              "largest": [(i.filename, i.file_size, i.compress_size) for i in infos[:6]],
                              "brep_entries": sum(1 for i in infos if i.filename.lower().endswith((".brp", ".brep")))}
    print("archive", results["archive"], flush=True)
    child = """
import FoamApp, time, os
argv = os.environ['M4PA_CHILD_ARGS'].split('|')
d = FoamApp.openDocument(argv[0])
r = []
for i in range(3):
    t = time.perf_counter()
    d.saveCopy(argv[1] + str(i) + '.FCStd')
    r.append(round((time.perf_counter() - t) * 1000, 1))
print('HEADLESS_SAVECOPY_MS', r)
"""
    script = tmp / "child.py"
    script.write_text(child, encoding="utf-8")
    exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe"
    try:
        run = subprocess.run([str(exe), "-c", "exec(open(r'%s').read())" % script], capture_output=True, text=True, timeout=300,
                             env=dict(os.environ, M4PA_CHILD_ARGS="%s|%s" % (path, tmp / "hl")))
        results["headless"] = chr(10).join(l for l in (run.stdout + run.stderr).splitlines() if "HEADLESS" in l or "rror" in l)[-1500:]
    except Exception as exc:  # noqa: BLE001 - diagnostic only
        results["headless"] = "failed: %r" % (exc,)
    print("headless", results["headless"], flush=True)

    prof = cProfile.Profile()
    prof.enable()
    save_once("prof", 0)
    prof.disable()
    buf = io.StringIO()
    pstats.Stats(prof, stream=buf).sort_stats("tottime").print_stats(25)
    results["profile_default"] = buf.getvalue()
    (out / "savecopy_profile.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(buf.getvalue()[:3000], flush=True)
    FoamApp.closeDocument(doc.Name)
    shutil.rmtree(tmp, ignore_errors=True)
    # BUG-3042: a diagnostic, not a timing gate; what it asserts is that the profile was measured and written
    written = (out / "savecopy_profile.json").is_file() and bool(results["rows"])
    print("[%s] save-copy profile written (%d settings)" % ("PASS" if written else "FAIL", len(results["rows"])),
          flush=True)
    print("M4PA SAVECOPY PROFILE: %d pass, %d fail" % (int(written), int(not written)), flush=True)
    return 0


if __name__ in ("__main__", "m4pa_savecopy_profile_gui_check"):
    sys.exit(main())
