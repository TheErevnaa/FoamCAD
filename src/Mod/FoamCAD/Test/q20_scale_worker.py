# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q20 measurement worker: one (size, mode) case in its own FoamCADCmd process.

Run by ``q20_scale_check.py`` as ``FoamCADCmd q20_scale_worker.py`` with ``FOAMCAD_Q20_CASE`` set to
``{"file": ..., "mode": "exact"|"lightweight", "total": N}``. A process per case keeps the peak
working set of one mode from carrying over into the other. Prints one ``Q20RESULT {json}`` line.

Measured: load of the saved file, a full recompute (every link touched), a native solve through the
facade, the model-level triangle count of what the occurrences currently show, working set and peak
working set, and the time of switching representation (exact -> lightweight -> exact, or the
reverse). Orbit frame time and the Coin triangle count need a GUI and are in q20_scale_gui_check.py.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def measure(case: dict) -> dict:
    import FoamApp

    import q20_scale_fixture as fixture

    result = {"total": case["total"], "mode": case["mode"], "file": case["file"]}
    memory = fixture.process_memory_mb()
    result["baseline_working_set_mb"] = memory["working_set_mb"]
    started = time.perf_counter()
    doc = FoamApp.openDocument(case["file"])
    result["load_s"] = round(time.perf_counter() - started, 3)
    assembly = doc.getObject("Assembly")
    from foamcad.cad import assembly_scale

    links = assembly_scale.occurrences(assembly)
    result["occurrences"] = len(links)
    result["lightweight_occurrences"] = sum(1 for link in links if assembly_scale.is_lightweight(link))
    result["objects"] = len(doc.Objects)
    result["after_load"] = fixture.process_memory_mb()

    started = time.perf_counter()
    for link in links:
        link.touch()
    assembly.touch()
    touched = time.perf_counter() - started
    started = time.perf_counter()
    count = doc.recompute()
    result["recompute_s"] = round(time.perf_counter() - started, 3)
    result["recompute_objects"] = count
    result["touch_s"] = round(touched, 3)

    run = fixture.session(doc)
    started = time.perf_counter()
    solved = run("CAD.ASSEMBLY.SOLVE", ok=False, assembly=assembly.Name)
    result["solve_s"] = round(time.perf_counter() - started, 3)
    result["solve_succeeded"] = bool(solved.succeeded)
    result["solve_status"] = solved.status.value if hasattr(solved.status, "value") else str(solved.status)
    result["solve_message"] = (solved.message or "")[:400]  # W3 N9-21: a ROLLED_BACK solve carries its reason

    result["model_geometry"] = fixture.tessellated_counts(links)
    result["peak_before_toggle"] = fixture.process_memory_mb()

    # Switching representation: the time of the facade operation over every occurrence.
    names = [link.Name for link in links]
    first_enabled = case["mode"] != "lightweight"
    for label, enabled in (("switch_a", first_enabled), ("switch_b", not first_enabled)):
        started = time.perf_counter()
        run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly=assembly.Name, targets=names, enabled=enabled)
        result[label] = {"to": "lightweight" if enabled else "exact",
                         "seconds": round(time.perf_counter() - started, 3)}
    result["restored_definitions_match"] = [link.LinkedObject.Name for link in
                                            assembly_scale.occurrences(assembly)] == \
        [link.LinkedObject.Name for link in links]
    result["final"] = fixture.process_memory_mb()
    FoamApp.closeDocument(doc.Name)
    return result


def main() -> None:
    case = json.loads(os.environ["FOAMCAD_Q20_CASE"])
    try:
        out = measure(case)
    except Exception as exc:  # noqa: BLE001 - the parent records the failure
        out = {"total": case.get("total"), "mode": case.get("mode"), "error": repr(exc),
               "trace": traceback.format_exc()[-1500:]}
    print("Q20RESULT " + json.dumps(out), flush=True)


if "FOAMCAD_Q20_CASE" in os.environ:
    main()
