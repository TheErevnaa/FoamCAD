# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q20 headless check (AS-8 / UX-0.8/9): lightweight, suppress and large mode on scaled assemblies.

Correctness (PASS/FAIL lines): occurrence counts, that lightweight shows exactly the exact shape's
box and restoring gives back the same definitions and the same total volume, one undo step per
operation, suppress/unsuppress of joints, large mode's threshold and notice, persistence across save
and reopen. Then the measurements: one FoamCADCmd worker process per (size, mode) so that exact and
lightweight are labelled separately and do not share a peak working set.

Environment:
  FOAMCAD_Q20_SIZES    comma list of occurrence counts to measure (default "100"; the Q20 corpus is
                       "100,1000,10000")
  FOAMCAD_Q20_DIR      where the generated fixtures are written (default <temp>/foamcad-q20)
  FOAMCAD_Q20_OUT      where q20_results.json / q20_results.md go (default = FOAMCAD_Q20_DIR)
  FOAMCAD_Q20_TIMEOUT  seconds one worker may take before it is recorded as a timeout (default 600)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402

import q20_scale_fixture as fixture  # noqa: E402
from foamcad.cad import assembly_scale  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def total_volume(links) -> float:
    return sum(Part.getShape(link).Volume for link in links)


def boxes(links) -> list:
    out = []
    for link in links:
        b = Part.getShape(link).optimalBoundingBox(False, False)
        out.append((b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax))
    return out


def worst_box_gap(first, second) -> float:
    return max(max(abs(a - b) for a, b in zip(x, y)) for x, y in zip(first, second))


def correctness(total: int, directory: Path) -> None:
    tag = "[%d] " % total
    doc = FoamApp.newDocument("Q20Check%d" % total)
    reopened = None
    try:
        run = fixture.session(doc)
        info = fixture.build_assembly(doc, total, run=run)
        assembly = doc.getObject(info["assembly"])
        links = assembly_scale.occurrences(assembly)
        names = [link.Name for link in links]
        check(tag + "fixture has %d occurrences (App::Link)" % total, len(links) == total)
        check(tag + "fixture mixes repeated and unique definitions (%d repeated kinds, %d unique)"
              % (len(info["repeated_sources"]), info["unique_sources"]),
              len({link.LinkedObject.Name for link in links}) ==
              len(info["repeated_sources"]) + info["unique_occurrences"]
              and info["unique_occurrences"] >= 5)
        check(tag + "fixture solves", run("CAD.ASSEMBLY.SOLVE", ok=False, assembly=assembly.Name).succeeded)
        sources = {link.LinkedObject.Name: link.LinkedObject for link in links}
        source_volume = {name: obj.Shape.Volume for name, obj in sources.items()}
        exact_names = [link.LinkedObject.Name for link in links]
        exact_volume = total_volume(links)
        exact_boxes = boxes(links)
        exact_geometry = fixture.tessellated_counts(links)

        # --- lightweight --------------------------------------------------------------
        undo_before = doc.UndoCount
        started = time.perf_counter()
        result = run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly=assembly.Name, targets=names)
        light_s = time.perf_counter() - started
        check(tag + "LIGHTWEIGHT is one undo step", doc.UndoCount == undo_before + 1)
        summary = assembly_scale.summary(assembly)
        check(tag + "every occurrence is lightweight (%s)" % summary,
              summary["lightweight"] == total and summary["exact"] == 0)
        light_geometry = fixture.tessellated_counts(links)
        distinct = len({link.LinkedObject.Name for link in links})
        check(tag + "one proxy per distinct definition (%d), not per occurrence" % distinct,
              distinct == len(set(exact_names)))
        check(tag + "lightweight draws 12 triangles per occurrence (%d vs %d exact)"
              % (light_geometry["triangles"], exact_geometry["triangles"]),
              light_geometry["triangles"] == 12 * total
              and light_geometry["triangles"] < exact_geometry["triangles"])
        gap = worst_box_gap(exact_boxes, boxes(links))
        check(tag + "each lightweight occurrence occupies the exact shape's box (worst gap %.2e mm)" % gap,
              gap < 1e-6)
        check(tag + "exact definitions are untouched while lightweight",
              all(abs(obj.Shape.Volume - source_volume[name]) == 0.0 for name, obj in sources.items()))
        check(tag + "the occurrences record their exact source",
              [assembly_scale.exact_source_name(link) for link in links] == exact_names)

        run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly=assembly.Name, targets=names, enabled=False)
        check(tag + "restore gives back the same definitions",
              [link.LinkedObject.Name for link in links] == exact_names)
        restored = total_volume(links)
        check(tag + "restore gives an identical total volume (%.9g vs %.9g mm^3)" % (restored, exact_volume),
              restored == exact_volume)
        check(tag + "restore gives the same boxes", worst_box_gap(exact_boxes, boxes(links)) == 0.0)

        doc.undo()  # undo the restore -> lightweight again
        check(tag + "undo of the restore is one step back to lightweight",
              assembly_scale.summary(assembly)["lightweight"] == total)
        doc.undo()  # undo LIGHTWEIGHT -> exact
        check(tag + "undo of LIGHTWEIGHT is one step back to exact",
              assembly_scale.summary(assembly)["lightweight"] == 0
              and [link.LinkedObject.Name for link in links] == exact_names)
        doc.redo()
        check(tag + "redo re-applies lightweight", assembly_scale.summary(assembly)["lightweight"] == total)
        doc.undo()

        # --- suppress ------------------------------------------------------------------
        joints_before = {o.Name: bool(o.Suppressed) for o in doc.Objects if o.Name.startswith("J0")}
        victim = links[3]  # joined by J003 (to 2) and J004 (to 4)
        undo_before = doc.UndoCount
        run("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly=assembly.Name, targets=[victim.Name])
        check(tag + "SUPPRESS.COMPONENT is one undo step", doc.UndoCount == undo_before + 1)
        check(tag + "suppressed occurrence is hidden",
              not victim.Visibility and assembly_scale.is_suppressed(victim))
        now = {o.Name: bool(o.Suppressed) for o in doc.Objects if o.Name.startswith("J0")}
        check(tag + "exactly the joints that reference it are suppressed (%s)"
              % sorted(k for k in now if now[k] and not joints_before[k]),
              sorted(k for k in now if now[k] and not joints_before[k]) == ["J003", "J004"])
        check(tag + "the assembly still solves with the component suppressed",
              run("CAD.ASSEMBLY.SOLVE", ok=False, assembly=assembly.Name).succeeded)
        refused = run("CAD.ASSEMBLY.SUPPRESS.COMPONENT", ok=False, assembly=assembly.Name,
                      targets=[links[0].Name])
        check(tag + "the grounded component cannot be suppressed (%s)" % refused.message,
              not refused.succeeded and "grounded" in refused.message)
        run("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly=assembly.Name, targets=[victim.Name],
            suppressed=False)
        after = {o.Name: bool(o.Suppressed) for o in doc.Objects if o.Name.startswith("J0")}
        check(tag + "unsuppress restores the joints and visibility",
              after == joints_before and victim.Visibility and not assembly_scale.is_suppressed(victim))
        check(tag + "the assembly solves after unsuppress",
              run("CAD.ASSEMBLY.SOLVE", ok=False, assembly=assembly.Name).succeeded)

        # --- large mode ----------------------------------------------------------------
        undo_before = doc.UndoCount
        below = run("CAD.ASSEMBLY.LARGE_MODE", assembly=assembly.Name, threshold=total)
        state = assembly_scale.large_mode_state(assembly)
        check(tag + "at the threshold (count %d, N %d) large mode stays off" % (total, total),
              not state["active"] and assembly_scale.summary(assembly)["lightweight"] == 0)
        run("CAD.ASSEMBLY.LARGE_MODE", assembly=assembly.Name, threshold=total - 1)
        state = assembly_scale.large_mode_state(assembly)
        summary = assembly_scale.summary(assembly)
        check(tag + "above the threshold it is on and every occurrence is lightweight (%s)" % summary,
              state["active"] and summary["lightweight"] == total)
        notice = assembly_scale.large_mode_notice(assembly)
        check(tag + "the notice names the counts: %r" % notice[:90],
              ("%d components" % total) in notice and str(total - 1) in notice)
        check(tag + "the assembly solves in large mode",
              run("CAD.ASSEMBLY.SOLVE", ok=False, assembly=assembly.Name).succeeded)

        # --- persistence ---------------------------------------------------------------
        path = directory / ("q20_check_%d.FCStd" % total)
        directory.mkdir(parents=True, exist_ok=True)
        doc.saveAs(str(path))
        FoamApp.closeDocument(doc.Name)  # openDocument of a file that is open returns the open document
        doc = None
        reopened = FoamApp.openDocument(str(path))
        asm2 = reopened.getObject(info["assembly"])
        check(tag + "reopened file is still lightweight with large mode on",
              assembly_scale.summary(asm2)["lightweight"] == total
              and assembly_scale.large_mode_state(asm2)["active"]
              and assembly_scale.large_mode_notice(asm2) == notice)
        run2 = fixture.session(reopened)
        run2("CAD.ASSEMBLY.LARGE_MODE", assembly=asm2.Name, enabled=False)
        links2 = assembly_scale.occurrences(asm2)
        check(tag + "large mode off after reopen restores the exact definitions",
              [link.LinkedObject.Name for link in links2] == exact_names
              and not assembly_scale.large_mode_state(asm2)["active"]
              and assembly_scale.large_mode_notice(asm2) == "")
        check(tag + "volume after reopen and restore is identical", total_volume(links2) == exact_volume)
        # BUG-2467: the occurrence placements reopen bit for bit; the definitions' BREP must too (BUG-2438's exact
        # writer). Name the definitions that do not, so a failure says which shape lost digits, and by how much.
        drift = {name: obj.Shape.Volume - source_volume[name]
                 for name, obj in ((n, reopened.getObject(n)) for n in source_volume)
                 if obj is not None and obj.Shape.Volume != source_volume[name]}
        check(tag + "every definition reopens with the same volume, bit for bit (%d of %d differ: %s)"
              % (len(drift), len(source_volume), sorted(drift.items())[:3]), not drift)

        # --- contract ------------------------------------------------------------------
        bad = run2("CAD.ASSEMBLY.LARGE_MODE", ok=False, assembly=asm2.Name, threshold=0)
        check(tag + "threshold 0 is refused by the facade contract", not bad.succeeded)
        bad = run2("CAD.ASSEMBLY.LIGHTWEIGHT", ok=False, assembly=asm2.Name, targets=["Nope"])
        check(tag + "an unknown target is refused: %s" % bad.message[:80], not bad.succeeded)
        bad = run2("CAD.ASSEMBLY.LIGHTWEIGHT", ok=False, assembly=asm2.Name, targets=[links2[0].Name],
                  mode="coarse")
        check(tag + "an option the operation does not have is refused", not bad.succeeded)
        print("[INFO] %d lightweight apply (all %d occurrences): %.3f s" % (total, total, light_s), flush=True)
    finally:
        for document in (doc, reopened):
            if document is not None:
                FoamApp.closeDocument(document.Name)


def run_worker(case: dict, timeout: int) -> dict:
    cmd = os.path.join(FoamApp.getHomePath(), "bin", "FoamCADCmd.exe")
    worker = str(Path(__file__).resolve().parent / "q20_scale_worker.py")
    env = {**os.environ, "FOAMCAD_Q20_CASE": json.dumps(case)}
    started = time.perf_counter()
    try:
        done = subprocess.run([cmd, worker], env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"total": case["total"], "mode": case["mode"],
                "timeout": "no result within %d s; the worker was stopped" % timeout,
                "wall_s": round(time.perf_counter() - started, 1)}
    for line in done.stdout.splitlines():
        if line.startswith("Q20RESULT "):
            out = json.loads(line[len("Q20RESULT "):])
            out["wall_s"] = round(time.perf_counter() - started, 1)
            return out
    return {"total": case["total"], "mode": case["mode"],
            "error": "worker produced no result (exit %s): %s" % (done.returncode, done.stderr[-300:])}


def main() -> int:
    sizes = [int(v) for v in os.environ.get("FOAMCAD_Q20_SIZES", "100").split(",") if v.strip()]
    directory = fixture.default_dir()
    out_dir = Path(os.environ.get("FOAMCAD_Q20_OUT") or directory)
    timeout = int(os.environ.get("FOAMCAD_Q20_TIMEOUT", "600"))
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {"sizes": sizes, "timeout_s": timeout, "fixture_dir": str(directory), "cases": [],
               "generation": [], "core": FoamApp.Version()[:3]}

    for total in sizes:
        if total <= 1000:
            correctness(total, directory)
        else:
            print("[INFO] correctness suite runs at <= 1000 occurrences; %d is measured and identity-checked only"
                  % total, flush=True)
        started = time.perf_counter()
        info = fixture.write_fixtures(total, directory)
        info["generate_wall_s"] = round(time.perf_counter() - started, 1)
        results["generation"].append(info)
        check("[%d] fixture files written (exact %.1f MB, lightweight %.1f MB)"
              % (total, info["exact_bytes"] / 1e6, info["lightweight_bytes"] / 1e6),
              Path(info["exact_file"]).exists() and Path(info["lightweight_file"]).exists())
        for mode in ("exact", "lightweight"):
            case = {"total": total, "mode": mode, "file": info[mode + "_file"]}
            measured = run_worker(case, timeout)
            results["cases"].append(measured)
            ok = "error" not in measured and "timeout" not in measured
            check("[%d] %s worker measured (%s)" % (total, mode,
                  "load %.2fs recompute %.2fs solve %.2fs peak %s MiB" % (
                      measured["load_s"], measured["recompute_s"], measured["solve_s"],
                      (measured["peak_before_toggle"] or {}).get("peak_working_set_mb"))
                  if ok else measured.get("error") or measured.get("timeout")), ok)
            if ok:
                check("[%d] %s worker: %d occurrences, %d lightweight" % (
                    total, mode, measured["occurrences"], measured["lightweight_occurrences"]),
                    measured["occurrences"] == total and measured["lightweight_occurrences"] ==
                    (total if mode == "lightweight" else 0))
                check("[%d] %s worker: switching there and back restores the same definitions" % (
                    total, mode), measured["restored_definitions_match"])
                check("[%d] %s worker: native solve succeeded" % (total, mode), measured["solve_succeeded"])

    json_path = out_dir / "q20_results.json"
    json_path.write_text(json.dumps(results, indent=1), encoding="utf-8")
    gui_path = out_dir / "q20_gui_results.json"
    gui = json.loads(gui_path.read_text(encoding="utf-8")) if gui_path.exists() else None
    (out_dir / "q20_results.md").write_text(fixture.render_markdown(results, gui), encoding="utf-8")
    print("Q20 SCALE: %d pass, %d fail (results: %s)" % (passed, failed, json_path), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
