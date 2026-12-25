# SPDX-License-Identifier: LGPL-2.1-or-later
"""Single release-evidence runner (Master Plan closure program, Phase 1).

One command that:

  * discovers the FoamCADCmd binary and the environment it needs to boot
    (the bundled Python + Qt + OCCT DLLs live in the pixi env, not beside the
    exe — Windows resolves them by PATH, so this sets it up);
  * runs every FC/RG runtime check in a real FoamCADCmd session;
  * runs the unit suite under the bundled interpreter;
  * executes each check exactly once through a direct ``.FCMacro`` wrapper and
    judges its ``[FAIL]`` accounting as well as abort and return signals —
    FoamCAD's normal ``.py`` loader retries a module under ``__main__`` after
    an import-time exception, so direct launch can mask the first execution;
  * records every check, its [PASS]/[FAIL] tallies, and build provenance to a
    JSON evidence file, and returns non-zero if anything failed.

This runs on ordinary CPython (it *orchestrates* FoamCADCmd via subprocess); it
does not import FoamCAD itself.

Usage:
    python Distribution/run_checks.py                 # all headless checks + unit tests
    python Distribution/run_checks.py --list          # list what would run
    python Distribution/run_checks.py --filter fc5    # only checks matching a substring
    python Distribution/run_checks.py --no-units      # skip the unit suite
    python Distribution/run_checks.py --no-native     # skip the native unit modules
    python Distribution/run_checks.py --include-gui    # also attempt GUI-only checks
    python Distribution/run_checks.py --json out.json  # where to write the evidence

Environment overrides (all optional; discovery is the default):
    FOAMCAD_CMD_EXE   full path to FoamCADCmd(.exe)
    FOAMCAD_BUILD_DIR    build tree root holding bin/ (a clone's build elsewhere)
    FOAMCAD_PIXI_ENV     path to the pixi env that supplies python/Qt/OCCT DLLs
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# BUG-2328: incremental evaluate/validate and memoised undo records are checked against the full path
# in the unit suite and every functional check this runner starts (children inherit the environment);
# the timed checks in VERIFY_OFF run without it unless the caller set the variable.
_VERIFY_FROM_CALLER = "FOAMCAD_VERIFY_INCREMENTAL" in os.environ
os.environ.setdefault("FOAMCAD_VERIFY_INCREMENTAL", "1")

# Checks that need a real display / GUI session and cannot pass headless.
#
# Reported as skipped-by-design *with the reason attached*, not silently omitted.
# The distinction is the whole point of Phase 1's "GUI checks run without manual
# log interpretation": a check that vanishes from the tally reads as a check that
# does not exist, and a check that fails because there is no display reads as a
# defect in the product. Neither is true, and the runner has to say which.
#
# The reason is written as an instruction, because a skip nobody can act on is a
# skip that becomes permanent. Every entry here is runnable today via
# `Distribution/gui_evidence.py`, which drives a real self-closing Qt session.
GUI_ONLY = {
    "commit_model_live_check.py": (
        "needs a real GUI session: it clicks in the live 3D view to commit a "
        "tool (PLAN-021 step 2B). Run: python Distribution/gui_evidence.py "
        "--script Test/commit_model_live_check.py"
    ),
    "m4pc_lod_check.py": (
        "needs a real GUI session: it orbits a live 3D view and pixel-compares "
        "the settled image. Run: python Distribution/gui_evidence.py "
        "--script Test/m4pc_lod_check.py"
    ),
    "fc1_gui_landing_check.py": (
        "needs a real GUI session: it asks which workbench the application "
        "actually landed in, which only exists once Qt has built the main "
        "window. Run: python Distribution/gui_evidence.py "
        "--script Test/fc1_gui_landing_check.py"
    ),
    "gui_workflows_check.py": (
        "needs a real GUI session: every assertion is about live Qt docks, "
        "Coin draggers and an application-lifetime timer. Headless it can only "
        "report that FoamApp.GuiUp is false, which is a property of the runner, "
        "not of the product. Run: python Distribution/gui_evidence.py "
        "--script Test/gui_workflows_check.py"
    ),
    "gui_interaction_reliability_check.py": (
        "needs a real GUI session: it drives pointer interaction against live "
        "Qt docks and a Coin manipulator, neither of which exists headless. "
        "Run: python Distribution/gui_evidence.py "
        "--script Test/gui_interaction_reliability_check.py"
    ),
    "gui_handle_render_check.py": (
        "needs a real GUI session: its evidence is what the View3DInventor "
        "actually rendered, captured with view.saveImage, and the end-on test "
        "it asserts on reads the live camera. Headless there is no camera and "
        "no GL context to capture. Run: python Distribution/gui_evidence.py "
        "--script Test/gui_handle_render_check.py"
    ),
    "gui_fillet_roundtrip_check.py": (
        "needs a real GUI session: the point of the check is that view "
        "providers attach on load, which is the half FoamCADCmd cannot "
        "supply -- headless it would re-test the case that was already clean. "
        "Run: python Distribution/gui_evidence.py "
        "--script Test/gui_fillet_roundtrip_check.py"
    ),
    "gui_rendering_parity_check.py": (
        "needs a real GUI session: operand visibility and highlight parity are "
        "properties of the rendered view. Run: python "
        "Distribution/gui_evidence.py --script Test/gui_rendering_parity_check.py"
    ),
    "combined_model_check.py": (
        "needs a real GUI session: its first assertion is that one is active, "
        "so headless it reports the runner's own state rather than the "
        "product's. Run: python Distribution/gui_evidence.py "
        "--script Test/combined_model_check.py"
    ),
    "live_pointer_drag_check.py": (
        "needs a real GUI session: it drives pointer drags against the live "
        "manipulator and scores nothing at all without a viewport. Run: python "
        "Distribution/gui_evidence.py --script Test/live_pointer_drag_check.py"
    ),
    "gui_sketch_render_check.py": (
        "needs a real GUI session: it activates a workbench and renders sketch "
        "geometry in a live view. Run: python Distribution/gui_evidence.py "
        "--script Test/gui_sketch_render_check.py"
    ),
    "nonfacade_runtime_check.py": (
        "needs a real GUI session: it records GUI-thread recomputes, drives the "
        "live Python console and times the first BIM tab open. Run: python "
        "Distribution/gui_evidence.py --script Test/nonfacade_runtime_check.py"
    ),
    "drafting_context_check.py": (
        "needs a real GUI session: it drives the Drafting ribbon buttons and the Split tool's click in the live "
        "main window (FoamGui.setActiveDocument and the Qt event loop exist only there). Run: python "
        "Distribution/gui_evidence.py --script Test/drafting_context_check.py"
    ),
    "property_editor_recompute_check.py": (
        "needs a real GUI session: it edits a property in the live Properties editor "
        "(BUG-2209). Run: python Distribution/gui_evidence.py "
        "--script Test/property_editor_recompute_check.py --timeout 600"
    ),
    "bug2299_crash_exit_check.py": (
        "is a plain-Python driver that starts the real FoamCAD.exe, crashes it from a worker thread and "
        "judges its exit code and dump; it cannot run inside FoamCADCmd and needs no other GUI running "
        "(GUI.lock). Run: python Test/bug2299_crash_exit_check.py [--exe PATH]"
    ),
    "blend_failure_native_check.py": (
        "needs a real GUI session: it sets display properties (CAD.DISPLAY.SET), which exist only where the "
        "object has a view provider, so headless it rolls back with 'has no view provider'. Run: python "
        "Distribution/gui_evidence.py --script Test/blend_failure_native_check.py"
    ),
    "commit_redo_gate_check.py": (
        "needs the result of a real GUI run: it reads the stall log and driver record that "
        "Plan/artifacts/commit-redo-gui-20261109/run_cut.sh writes from a live pavilion session and judges "
        "the GUI-thread blocks in it (BUG-2185/2186). Run the GUI cut first, then: python "
        "Test/commit_redo_gate_check.py <outdir>"
    ),
}


def gui_only_reason(name: str, path: "Path | None" = None) -> "str | None":
    """Why *name* cannot run headless, or None when it can.

    Every ``*_gui_check.py`` drives a main window or a live view by naming
    convention; headless it only reports that FoamGui has no main window.
    A check under another name that says in its own docstring that it runs as
    ``gui_evidence.py ... --script Test/<its name>`` is live too (BUG-2468).
    """
    if name in GUI_ONLY:
        return GUI_ONLY[name]
    if name.endswith("_gui_check.py"):
        return ("needs a real GUI session (a *_gui_check.py drives the main "
                "window or a live view). Run: python Distribution/gui_evidence.py "
                f"--script Test/{name}")
    if path is not None and _runs_under_gui_evidence(name, path):
        return ("needs a real GUI session (its docstring runs it through gui_evidence.py). Run: "
                f"python Distribution/gui_evidence.py --script Test/{name}")
    return None


def _runs_under_gui_evidence(name: str, path: Path) -> bool:
    """True when the module docstring of *path* gives a gui_evidence.py run line for itself."""
    import ast
    try:
        doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8", errors="replace"))) or ""
    except (OSError, SyntaxError, ValueError):
        return False
    return bool(re.search(r"gui_evidence\.py[^\n]*--script\s+(?:\S*/)?" + re.escape(name), doc))


# Checks name their evidence folder in a FOAMCAD_*_OUT variable. Unset, some
# abort on a KeyError and others write into the current directory, so each run
# defaults every such variable the script mentions to its private output root.
_OUTPUT_VARIABLE = re.compile(r"FOAMCAD_[A-Z0-9_]*_OUT\b")


# Checks that are stages of one pipeline rather than independent cases.
#
# ``mcp_plan_check`` builds the six-model corpus through the real stdio MCP
# boundary and writes it to the output root it is given; ``human_edit_plan_check``
# then reopens those saved models to exercise native edits and checkpoint
# restore. Run independently, each with its own scratch directory, the second
# dies on a missing ``model.foamcad`` -- which is exactly what it did for as long
# as the runner treated every ``*_check.py`` as standalone.
#
# The value is the position in the group; the group shares one output root for
# the whole run, so a later stage can read what an earlier one wrote.
STAGED = {
    "mcp_plan_check.py": 0,
    "mcp_manipulation_check.py": 1,
    "human_edit_plan_check.py": 2,
}


# Checks whose measured runtime exceeds the default ``--timeout`` (BUG-261).
# The value is the check's own budget (s); ``--timeout`` raises it, never
# lowers it.  shell_benchmark is dominated by pre-existing fuse/wall/edit
# validation (Plan/artifacts/fix-round-2-20261013/shell-perf), measured
# 1133-1346 s on a loaded 7950X.  closed_shell_tree no longer needs an entry:
# its band oracle (BUG-271) brought it from 743-875 s to 225 s.
CHECK_TIMEOUT = {
    # BUG-4305: the check grew (Porsche closed outward skin, FEATURE.SET edits, wall/lost-wall probes) since the
    # 1133-1346 s that set 2400: 2242 s alone on the lead PC (2026-12-01), 1579-2336 s in ten passing merge runs and
    # two 2404 s TIMEOUTs (--jobs 4), and a 2404 s TIMEOUT alone on the idle ERE-3 (2026-12-03). 3600 s is 1.6x the
    # lead-PC idle run.
    "shell_benchmark_native_check.py": 3600,
    # BUG-1594: one idle outward CAD.SHELL of BODY_OML_Arched (measured 585 s alone, 681 s in the 2026-11-06 base run) plus
    # the same shell under full CPU load (limit 3x idle); the 600 s default cannot hold even the idle half.
    "shell_benchmark_load_native_check.py": 2400,
    "q19_workload_check.py": 720,  # measured 440-480 s for 24 repetitions x 1.5; the 600 s default is too short
    # PLAN-019 P2 change-set checks (discovered by the *_check.py glob).  Measured (P2/TEST evidence): roundtrip
    # 12-170 s, fixtures 259-330 s (not heavy; heavy needs FOAMCAD_CHANGESET_HEAVY=1), fuzz 10000 ops 160 s.
    # The default fuzz is 500 ops; the gate-size run (FOAMCAD_CHANGESET_OPS=10000) is made on its own in the background.
    "changeset_roundtrip_check.py": 600,
    "changeset_fixtures_check.py": 900,
    "changeset_fuzz_check.py": 600,
    # PLAN-019 P3-L2: replays the DIRECT / PREP certification checks with every command routed (several checks in one run).
    "p3l2_routed_replay_check.py": 1800,
    # PLAN-021 2A: every pavilion Pull fixture, inline and worker; about 15 min alone (lane 2A), more under load.
    "pull_fixture_set_check.py": 1800,
    # PLAN-021 3A r15: nine routed edits of the damaged pavilion body, each a worker heal; measured 1457 s for all nine
    # beside a CAD.SHELL run (cut 382, fuse 139, common 105, common_plain 180, fillet 128, fillet_box 7, pull 250,
    # second 147, placed 118 s); 2400 s is 1.65x that, as for the shell benchmarks.
    "offload_heal_pavilion_check.py": 2400,
    # PLAN-032: passing runs so near the 600 s default that a slower hour makes them a TIMEOUT. ERE-3: pavilion_tolerance
    # 421-605 s, prop_root_boolean_fillet_native 442-575 s; twice the longest.
    "pavilion_tolerance_check.py": 1200,
    "prop_root_boolean_fillet_native_check.py": 1200,
}


# BUG-4007: budgets of the two whole-suite stages. The unit suite measured 1008 s alone on a full checkout (12989 tests,
# 9ddbe34e85; 530 s for 12138 tests on 074ce3c760) and the native modules 1554 s for 941 tests on 074ce3c760, so the
# old 1800 s cap left under 1.2x headroom for the native stage. The 1c0a7f836c full run, beside four GUI sessions and
# other lanes, hit both caps (units TIMEOUT, native 84/97 modules) while each stage passes on a quiet machine. Twice the
# measured time plus load room, as CHECK_TIMEOUT does for the heavy checks (1.65x-3x idle).
UNITS_TIMEOUT = 3600
NATIVE_TIMEOUT = 3600


# BUG-2328: checks that assert a time or a ratio, or record timings compared run to run, run with
# FOAMCAD_VERIFY_INCREMENTAL=0: the switch makes the parameter and undo-record paths 2-5x slower.
VERIFY_OFF = {
    "assembly_insert_scaling_native_check.py", "boolean_scale_check.py", "bug2328_scaling_check.py",
    "cfd_stress_1000_check.py", "op_scaling_native_check.py", "open_prefetch_native_check.py",
    "par_recompute_scaling_check.py", "prime_preview_check.py", "pull_large_curved_native_check.py",
    "pull_seams_native_check.py", "q07_mechanism_check.py", "q19_workload_check.py", "rg6_benchmark_check.py",
    "sched_latency_check.py", "shell_benchmark_load_native_check.py", "w4_h12_surface_anchor_check.py",
    "wall_thickness_check.py",
    # timings recorded as evidence, not asserted
    "shell_benchmark_native_check.py", "q20_scale_check.py", "w3_scale_solve_check.py",
}


# Per-repetition seconds for the q19 workload by fixture (BUG-1592): the airliner measures ~20 s, the heavy fixtures
# 60-150 s with the whole-model export on repetition 1.  A fixed 720 s cap blocked 30-cycle heavy campaigns.
_Q19_SECONDS_PER_REP = {"small": 10, "airliner": 30, "porsche": 120, "quadcopter": 240}


# BUG-3316: parts of a check the owner has paused. The runner sets the check's variable to 1 unless the caller set
# it, the check skips that part with a [KNOWN-GAP] line, and the runner reports the paused part with this reason
# (and refuses the run as the release baseline). q22: the install/upgrade/rollback/uninstall round trip copies the
# 8250-file stage several times and ran past 600 s; installer round trips are paused since 2026-10-21.
PAUSED_PARTS = {
    "q22_install_check.py": (
        "FOAMCAD_INSTALLERS_PAUSED",
        "install/upgrade/rollback/uninstall round trip not run: installer round trips are paused by the owner "
        "(BUG-761/1013/1202/1203); the package and installer-script checks still run. Run the round trip with "
        "FOAMCAD_INSTALLERS_PAUSED=0",
    ),
    # BUG-4098: the loaded half starts one busy-loop process per core; the owner forbids synthetic load on this machine.
    "shell_benchmark_load_native_check.py": (
        "FOAMCAD_SYNTHETIC_LOAD_PAUSED",
        "loaded half not run: synthetic CPU load is paused by the owner (BUG-4098); the idle shell still runs. Run the "
        "loaded half with FOAMCAD_SYNTHETIC_LOAD_PAUSED=0 on a dedicated machine",
    ),
}


def paused_part(name: str, env: dict) -> "tuple | None":
    """(variable, reason) when part of *name* is paused for this run, else None (the caller set the variable to 0)."""
    entry = PAUSED_PARTS.get(name)
    if entry is None or env.get(entry[0], "1").strip() == "0":
        return None
    return entry


def check_budget(name: str, env: dict) -> int:
    """The check's own time budget (s): the static table, scaled for q19 by Q19_REPS x Q19_FIXTURES.

    q19's default run (26 airliner repetitions) is scaled too (BUG-2465): the 720 s table entry was its quiet time
    x 1.5, and a loaded machine ran every step 2.5-3x slower and timed out at 3 lines."""
    base = CHECK_TIMEOUT.get(name, 0)
    if name != "q19_workload_check.py":
        return base
    try:
        reps = int(env.get("Q19_REPS") or 26)  # q19_workload_check.DEFAULT_REPS
    except ValueError:
        reps = 26
    fixtures = [f.strip() for f in (env.get("Q19_FIXTURES") or "airliner").split(",") if f.strip()]
    estimate = 300 + sum(reps * _Q19_SECONDS_PER_REP.get(f, 120) for f in fixtures)
    return max(base, estimate)


#: BUG-3996: commit (GiB) one check's or the native session's whole process tree may hold. The machine's limit is
#: ~148 GB and FoamCAD's own workers are capped at 4 GiB each; 0 turns the cap off.
CHECK_MEMORY_GB = 24
#: BUG-3996: free system commit (GiB) below which the runner starts no further check. On 2026-11-24 the machine ran
#: out of commit mid-run and every later check failed with paging-file errors that looked like product faults.
COMMIT_FLOOR_GB = 8


def gib_setting(env: dict, name: str, default: float) -> float:
    """A GiB setting from *env* (invalid or missing: *default*)."""
    try:
        return float(env.get(name) or default)
    except ValueError:
        return default


def free_commit_bytes() -> "int | None":
    """Free system commit (bytes) -- the page-file-backed headroom -- or None where it cannot be read."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64)]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullAvailPageFile)


def commit_floor_refusal(free: "int | None", floor_gb: float) -> str:
    """Why no further check may start (empty when one may): BUG-3996."""
    if free is None or floor_gb <= 0 or free >= floor_gb * 2**30:
        return ""
    return (f"free system commit {free / 2**30:.1f} GiB is below the {floor_gb:g} GiB floor; "
            f"the machine is out of memory, so later checks would fail for reasons that are not theirs")


# ---------------------------------------------------------------------------------------------------------------
# PARCHK (owner 2026-11-26): --jobs N runs independent checks in a pool of N workers. Each worker has its own temp
# dir, FoamCAD user profile (FOAMCAD_USER_HOME: config, Diagnostics, checkpoints, cache, app temp) and LOCALAPPDATA
# (session discovery records, the shared repair cache, the per-user worker admission database), so no two
# concurrent checks share a file a check writes. All share the one read-only build/release. Checks that must have
# the machine to themselves run one at a time after the pool, in the runner's own environment, exactly as a
# serial run starts them.

#: Default cap on --jobs (owner 2026-11-26: 3 or 4 workers at most); FOAMCAD_CHECK_MAX_JOBS raises it.
MAX_JOBS = 4

#: Checks that need the machine alone under --jobs > 1, with the reason. VERIFY_OFF (timed checks, BUG-2328) and
#: CHECK_TIMEOUT entries of TAIL_BUDGET_S or more (the pavilion/benchmark runs) are added by serial_tail_reason(), as
#: is any check whose peak commit in the last evidence file reached TAIL_MEMORY_MB. Entries here: a wall-clock bar
#: asserted in the check, or machine state outside a worker's copies.
SERIAL_TAIL = {
    "bug2559_edge_loop_native_check.py": "asserts a 0.5 s Select Edge Loop bar on the pavilion",
    "bug2560_select_similar_native_check.py": "asserts a per-slice millisecond bar on the pavilion",
    "bug2581_2582_display_cost_native_check.py": "asserts a display-cost time bar",
    "bug2598_many_picks_native_check.py": "asserts a 50 ms pick bar",
    "bug2613_sliced_save_wall_native_check.py": "asserts the sliced save's wall time against its work time",
    "idle_pool_cpu_check.py": "measures idle worker-pool CPU and a first-result time bound",
    "match_native_check.py": "asserts seam targeting under 15 s (BUG-166)",
    "p24_w6e_rows_check.py": "asserts a refusal under 60 s",
    "plan022_model_rebuild_check.py": "asserts a parameter-to-STL rebuild under 5 s",
    "worker_process_check.py": "asserts a spinning worker is killed within 60 s of its limit",
    "render_outline_mcp_check.py": "asserts tessellation reuse answers under 1 s",
    "pavilion_tolerance_check.py": "pavilion heal, timed and about 1 GiB",
    "q22_install_check.py": "stages an 8250-file package beside the build tree and inspects the real profile dirs",
}
#: A CHECK_TIMEOUT budget (s) from which a check runs in the serial tail; shorter budgets hold 2x their measured
#: time (the change-set checks), so those share the pool.
TAIL_BUDGET_S = 1800
#: A check whose recorded peak commit reached this (MiB) runs in the serial tail.
TAIL_MEMORY_MB = 4096
#: Commit (MiB) assumed for a check with no recorded peak, and the margin over a recorded one.
DEFAULT_NEED_MB = 1024
NEED_MARGIN = 1.25
#: Commit (MiB) reserved for the two whole-suite stages when they run in the pool.
STAGE_NEED_MB = {"units": 4096, "native": 8192}


def serial_tail_reason(name: str, history: "dict | None" = None) -> str:
    """Why *name* must run alone after the pool (empty: it may share the machine)."""
    if name in SERIAL_TAIL:
        return SERIAL_TAIL[name]
    if name in VERIFY_OFF:
        return "asserts or records timings (VERIFY_OFF, BUG-2328)"
    if CHECK_TIMEOUT.get(name, 0) >= TAIL_BUDGET_S:
        return f"heavy: own {CHECK_TIMEOUT[name]} s budget (CHECK_TIMEOUT)"
    peak = ((history or {}).get(name) or {}).get("peak_memory_mb") or 0
    if peak >= TAIL_MEMORY_MB:
        return f"memory-heavy: peak {peak / 1024:.1f} GiB in the last evidence"
    return ""


def load_history(path: "Path | None") -> dict:
    """{check: {"peak_memory_mb", "elapsed_s"}} from an evidence file ({} when there is none or it cannot be read)."""
    if path is None:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {r["check"]: {"peak_memory_mb": r.get("peak_memory_mb"), "elapsed_s": r.get("elapsed_s")}
            for r in data.get("checks") or () if isinstance(r, dict) and r.get("check")}


def newest_evidence(distribution: Path) -> "Path | None":
    """The newest evidence file the runner wrote (canonical or partial), for the memory/time history."""
    found = [p for p in [distribution / "release-evidence.json",
                         *(distribution / "anomalies").glob("release-evidence*.json")] if p.is_file()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def need_mb(names: list, history: dict, cap_mb: "float | None" = None) -> float:
    """Commit (MiB) to reserve for a pool unit: its largest recorded peak with a margin, or the default."""
    peaks = [((history.get(n) or {}).get("peak_memory_mb") or 0) * NEED_MARGIN for n in names]
    need = max([DEFAULT_NEED_MB, *peaks])
    return min(need, cap_mb) if cap_mb else need


def partition(scripts: list, history: dict) -> tuple:
    """(pool units, tail): units are lists of scripts run in order on one worker (the STAGED chain is one unit and
    goes first), the rest longest-recorded first and otherwise in declared order; the tail keeps declared order."""
    staged = [s for s in scripts if s.name in STAGED]
    tail = [s for s in scripts if s.name not in STAGED and serial_tail_reason(s.name, history)]
    rest = [s for s in scripts if s.name not in STAGED and not serial_tail_reason(s.name, history)]
    rest.sort(key=lambda s: -((history.get(s.name) or {}).get("elapsed_s") or 0))  # stable: ties keep order
    return ([staged] if staged else []) + [[s] for s in rest], tail


def admit(free: "int | None", reserved: float, need: float, floor: float, busy: bool) -> str:
    """"start", "wait" or "abort" for the next pool unit (all sizes in bytes).

    Nothing running: the serial rule (start unless free commit is below the floor, BUG-3996). Others running: start
    only when free commit less what the running units may still take and this unit's need stays above the floor;
    otherwise wait for one to finish."""
    if free is None or floor <= 0:
        return "start"
    if not busy:
        return "start" if free >= floor else "abort"
    return "start" if free - reserved - need >= floor else "wait"


SEED_FILES = ("user.cfg", "system.cfg")
#: BUG-4060: an isolated profile (a pool worker's here, a GUI evidence session's in gui_evidence.py) starts from
#: these versioned preferences, not from the owner's live user.cfg, so checks do not drift with personal
#: preferences (that file changed in the middle of a run). They are the owner's v1-0 preferences of 2026-11-27 with
#: recent files, dialog folders, absolute paths and brand-named keys removed; change them here, in a commit, when a
#: check needs a different start.
VERSIONED_PROFILE = Path(__file__).resolve().parent / "gui_profile"


def seed_digest(folder: "Path | None") -> str:
    """sha256 (16 hex) over the seed files in *folder*, so a record says which preferences the session started from."""
    import hashlib  # noqa: PLC0415
    h = hashlib.sha256()
    for name in SEED_FILES:
        if folder is not None and (Path(folder) / name).is_file():
            h.update(name.encode() + b"\0" + (Path(folder) / name).read_bytes() + b"\0")
    return h.hexdigest()[:16]


def profile_source() -> Path:
    """The folder whose user.cfg/system.cfg a worker's profile starts from: the versioned profile (BUG-4060)."""
    return VERSIONED_PROFILE


def profile_seed(jobs: int, source: Path) -> dict:
    """The evidence record of what the checks' profiles started from."""
    if jobs <= 1:
        return {"isolated": False, "source": None, "digest": None,
                "note": "serial run: checks run in the runner's own environment"}
    return {"isolated": True, "source": str(source), "digest": seed_digest(source),
            "seeded": [n for n in SEED_FILES if (source / n).is_file()]}


def worker_env(base: dict, root: Path, worker: int, source: "Path | None" = None) -> dict:
    """*base* with worker *worker*'s private temp, FoamCAD profile and LOCALAPPDATA under *root* (made here)."""
    folder = root / f"worker-{worker}"
    temp, home, local = folder / "temp", folder / "profile", folder / "localappdata"
    for path in (temp, home, local):
        path.mkdir(parents=True, exist_ok=True)
    if source is not None:
        for name in SEED_FILES:
            if (source / name).is_file() and not (home / name).exists():
                import shutil  # noqa: PLC0415
                shutil.copy2(source / name, home / name)
    return dict(base, TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp), FOAMCAD_USER_HOME=str(home),
                LOCALAPPDATA=str(local), FOAMCAD_CHECK_WORKER=str(worker))


def run_pool(units: list, jobs: int, run_unit, need_bytes, free_commit, floor_bytes: float, on_done,
             poll: float = 5.0) -> tuple:
    """Run *units* on *jobs* workers; return (results by unit index, abort reason, indexes never started).

    ``run_unit(unit, worker)`` -> (value, abort reason) runs in a thread; ``on_done(index, worker, value, seconds)``
    runs in the caller's thread as each unit ends. Admission (``admit``) holds a unit back while commit is short and
    stops starting units when the machine is out of commit with nothing of ours running."""
    import concurrent.futures as cf  # noqa: PLC0415

    pending = list(range(len(units)))
    running: dict = {}  # future -> (index, worker, need, started)
    idle = list(range(1, jobs + 1))
    done: dict = {}
    abort = ""
    with cf.ThreadPoolExecutor(max_workers=jobs) as pool:
        while running or (pending and not abort):
            while pending and idle and not abort:
                need = need_bytes(units[pending[0]])
                verdict = admit(free_commit(), sum(r[2] for r in running.values()), need, floor_bytes,
                                bool(running))
                if verdict == "abort":
                    abort = commit_floor_refusal(free_commit(), floor_bytes / 2**30) or "free commit below the floor"
                if verdict != "start":
                    break
                index, worker = pending.pop(0), idle.pop(0)
                running[pool.submit(run_unit, units[index], worker)] = (index, worker, need, time.monotonic())
            if not running:
                continue
            finished, _ = cf.wait(list(running), timeout=poll, return_when=cf.FIRST_COMPLETED)
            for future in finished:
                index, worker, _need, started = running.pop(future)
                idle.append(worker)
                idle.sort()
                value, reason = future.result()
                done[index] = value
                abort = abort or reason
                on_done(index, worker, value, time.monotonic() - started)
    return done, abort, pending


# FoamCAD's command-line handling for a ``.py`` file is deliberately
# import-first: it calls ``loadModule(stem)`` and, if that raises, retries the
# same file through ``runFile(..., __main__)``.  That is useful interactively
# and unsafe for evidence.  A check that raises on its first execution can run
# a second time in the same PID; if the retry passes, its return code masks the
# first execution.  ISSUE-4 captured exactly that sequence.
#
# ``.FCMacro`` files take FoamCAD's direct ``runFile`` branch, with no import
# retry.  This small wrapper therefore makes the check target execute exactly
# once while preserving FoamCAD's module-stem ``__name__``, target ``__file__``,
# and sibling-import path.
_SINGLE_EXECUTION_WRAPPER = """\
import os
from pathlib import Path
import runpy
import sys

_target = os.environ.get("FOAMCAD_CHECK_TARGET", "")
if not _target:
    raise RuntimeError("FOAMCAD_CHECK_TARGET is required")
_path = Path(_target).resolve()
sys.path.insert(0, str(_path.parent))
# Some checks write their model corpus to a directory named on the command
# line. FoamCAD gives a macro no arguments, so those checks used to die on
# sys.argv[1] -- or, guarded, do nothing at all -- and the runner scored them
# 0 pass / 0 fail. Hand every check a private, empty output root instead.
sys.argv[:] = [_target, os.environ.get("FOAMCAD_CHECK_OUTPUT", "")]
# A check signals its verdict by exiting non-zero, and under FoamCADCmd the
# SystemExit that does so TEARS THE PROCESS DOWN WITHOUT FLUSHING Python's
# stdout. The pipe keeps FoamCAD's own C++ console writes and loses every
# print() the check made -- so a check that exits to report failures arrives
# here as "0 pass / 0 fail", and the driver cannot tell it apart from a check
# that never ran. The act of reporting a failure destroyed the evidence of it.
# Flush in a finally, before the exception reaches FoamCAD's handler.
try:
    runpy.run_path(_target, run_name=_path.stem)
finally:
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
"""


# BUG-239: the native unit modules. Under the CPython unit lane they skip (no
# native FoamCAD), so Pull, shell, fillet, sweep, loft, prep and workflow tests
# were covered only by whoever remembered to run them under FoamCADCmd. The
# runner runs them there and gates on the count: every loaded test must run,
# none may fail, and a module whose every test skipped means the native runtime
# was not really there -- a failure, not a pass.
# BUG-5080: the runner finds the modules itself: every *_native.py, and every other test file that uses the
# program core (uses_core). A list by hand was always behind, and what it missed was skipped in both runners.
# corpus_24_qualification (once test_24_corpus_qualification) is not a test module: a standalone qualification
# runner (run it as a script) with no unittest cases (BUG-255).
#: Modules that only the program core brings. Not FoamGui: FoamCADCmd has no window, so tests of it use a stand-in.
CORE_MODULES = frozenset((
    "FoamApp", "Part", "PartDesign", "Sketcher", "Import", "Mesh", "MeshPart", "Points", "Surface", "TechDraw",
    "Spreadsheet", "Materials", "Measure", "Assembly", "AssemblyApp", "Draft", "Arch",
))


def uses_core(path: Path) -> bool:
    """Whether a test file imports the core or asks for it, wherever in the file: such a file needs FoamCADCmd."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return False  # a file that does not load is red in the unit stage
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names = [node.module or ""]
            if names[0].endswith("_native") and any(a.name == "native_foamcad" for a in node.names):
                return True
        elif isinstance(node, ast.Call) and ast.unparse(node.func).endswith(("find_spec", "import_module")):
            names = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
        else:
            continue
        if any(name.split(".")[0] in CORE_MODULES for name in names):
            return True
    return False


_NATIVE_SUITE_WRAPPER = """\
import json
import os
import sys
import time
import unittest

_test_dir = os.environ["FOAMCAD_NATIVE_TEST_DIR"]
_module_dir = os.path.dirname(_test_dir)
# The tests qualify the module tree under test, not FoamCAD's installed copy.
for _name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
    sys.modules.pop(_name)
sys.path.insert(0, _module_dir)
sys.path.insert(0, _test_dir)
_results = {}
for _module in os.environ["FOAMCAD_NATIVE_MODULES"].split(","):
    _started = time.time()
    try:
        _suite = unittest.defaultTestLoader.loadTestsFromName(_module)
        _loaded = _suite.countTestCases()
        with open(os.devnull, "w") as _sink:
            _run = unittest.TextTestRunner(stream=_sink, verbosity=0).run(_suite)
        _results[_module] = {
            "loaded": _loaded, "run": _run.testsRun, "failures": len(_run.failures),
            "errors": len(_run.errors), "skipped": len(_run.skipped),
            "skips": [[t.id(), r] for t, r in _run.skipped],
            "failed": [[t.id(), tb[-1500:]] for t, tb in _run.failures + _run.errors],
            "seconds": round(time.time() - _started, 1)}
    except BaseException as _exc:  # noqa: BLE001 - a module that cannot load is a result
        _results[_module] = {"load_error": repr(_exc)}
    with open(os.environ["FOAMCAD_NATIVE_RESULT"], "w", encoding="utf-8") as _out:
        json.dump(_results, _out, indent=1)
sys.stdout.flush()
"""


class _ProcessTree:
    """Kill-on-close Windows job object holding a child and all its descendants.

    BUG-258 / BUG-319 (E10): ``subprocess.run(timeout=...)`` kills only the
    direct child. Worker or server processes a check starts survive it, keep
    build DLLs open and, when they inherited the output pipes, keep
    ``communicate()`` waiting long after FoamCADCmd itself exited. A job object
    lets the runner end the whole tree, and closes it if the runner dies.
    Elsewhere (or if the job API fails) it degrades to killing the child.

    BUG-3996: with *memory_bytes* the job also carries a JobMemoryLimit, so the
    kernel refuses the tree's commit past it; one runaway check can no longer
    exhaust the machine's commit limit and take every other process with it.
    """

    def __init__(self, proc: subprocess.Popen, memory_bytes: "int | None" = None):
        self.proc, self.job = proc, None
        self.memory_bytes = memory_bytes
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
            k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
            k32.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                      wintypes.DWORD, ctypes.c_void_p)
            k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
            k32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
            k32.CloseHandle.argtypes = (wintypes.HANDLE,)

            class Basic(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class Extended(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

            job = k32.CreateJobObjectW(None, None)
            if not job:
                return
            info = Extended()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if memory_bytes:
                info.BasicLimitInformation.LimitFlags |= 0x200  # JOB_OBJECT_LIMIT_JOB_MEMORY
                info.JobMemoryLimit = int(memory_bytes)
            if (k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
                    and k32.AssignProcessToJobObject(job, int(proc._handle))):
                self.job, self._k32, self._Extended = job, k32, Extended
            else:
                k32.CloseHandle(job)
        except Exception:  # noqa: BLE001 - fall back to killing the direct child
            self.job = None

    def peak_bytes(self) -> "int | None":
        """The most commit the whole tree held at once (None without a job)."""
        if not self.job:
            return None
        import ctypes

        info = self._Extended()
        if not self._k32.QueryInformationJobObject(self.job, 9, ctypes.byref(info), ctypes.sizeof(info), None):
            return None
        return int(info.PeakJobMemoryUsed)

    def kill(self) -> None:
        if self.job:
            self._k32.TerminateJobObject(self.job, 1)
        try:
            self.proc.kill()
        except OSError:
            pass

    def close(self) -> None:
        if self.job:
            self._k32.CloseHandle(self.job)  # kill-on-close ends any straggler
            self.job = None


def _drain(proc: subprocess.Popen) -> tuple:
    """Collect output after a kill, without waiting forever on an unkillable holder."""
    try:
        return proc.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        return "", "(output lost: a process outside the job still held the pipes)"


def run_tree(argv: list, env: dict, timeout: int, done=None, grace: float = 120.0,
             step: float = 5.0, memory_bytes: "int | None" = None) -> tuple:
    """Run *argv* with a whole-tree timeout and watchdogs; return (CompletedProcess, notes).

    Raises ``subprocess.TimeoutExpired`` (carrying the captured output) when the
    timeout passes. Two watchdogs end the tree early and say so in *notes*:
    ``done()`` reports complete results but the child has not exited within
    *grace* seconds (an exit hang, BUG-258), or the child exited but descendants
    still hold its output pipes after *grace* seconds.

    BUG-3996: *memory_bytes* caps the whole tree's commit (job memory limit). The
    returned process carries ``peak_memory`` (bytes, None where unmeasured), and a
    tree that reached its cap gets a "memory cap" note.
    """
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", env=env)
    tree = _ProcessTree(proc, memory_bytes)
    notes: list = []
    peak = None
    start = time.monotonic()
    since = None
    out = err = ""
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=step)
                break
            except subprocess.TimeoutExpired:
                now = time.monotonic()
                if now - start > timeout:
                    tree.kill()
                    out, err = _drain(proc)
                    raise subprocess.TimeoutExpired(argv, timeout, output=out, stderr=err) from None
                exited = proc.poll() is not None
                complete = bool(done and done())
                if not (exited or complete):
                    continue
                since = now if since is None else since
                if now - since > grace:
                    notes.append(
                        f"descendants still held the output pipes {grace:.0f} s after the child exited; tree killed"
                        if exited else
                        f"results complete but the process did not exit within {grace:.0f} s (exit hang); tree killed")
                    tree.kill()
                    out, err = _drain(proc)
                    break
    finally:
        peak = tree.peak_bytes()
        tree.close()
    if memory_bytes and peak is not None and peak >= 0.95 * memory_bytes:
        notes.append(f"memory cap: the process tree reached its {memory_bytes / 2**30:.1f} GiB job memory cap "
                     f"(peak {peak / 2**30:.2f} GiB); the kernel refused allocations past it (BUG-3996)")
    returncode = None if notes and "exit hang" in notes[0] else proc.returncode
    completed = subprocess.CompletedProcess(argv, returncode, out, err)
    completed.peak_memory = peak
    return completed, notes


def native_modules(test_dir: Path) -> list:
    return sorted(p.stem for p in test_dir.glob("test_*.py") if p.stem.endswith("_native") or uses_core(p))


def select_native(modules: list, needle: "str | None") -> list:
    """The native modules a --filter selects (all of them without one): BUG-412."""
    return [m for m in modules if not needle or needle in m]


def overall_ok(checks_ok: int, checks_total: int, units, native) -> bool:
    """A run that executed nothing is not a pass (BUG-673); otherwise every stage that ran must pass."""
    if checks_total == 0 and units is None and native is None:
        return False
    return (checks_ok == checks_total and (units is None or units["ok"])
            and (native is None or native["ok"]))


def native_verdict(modules: list, per_module: dict, timed_out: bool = False) -> tuple:
    """(ok, totals, problems) for one native run: the count gate."""
    totals = {key: sum(r.get(key, 0) for r in per_module.values())
              for key in ("loaded", "run", "failures", "errors", "skipped")}
    problems = [f"{name}: never ran" for name in modules if name not in per_module]
    for name, r in per_module.items():
        if "load_error" in r:
            problems.append(f"{name}: did not load ({r['load_error']})")
        elif r["run"] != r["loaded"]:
            problems.append(f"{name}: ran {r['run']} of {r['loaded']} loaded tests")
        elif r["run"] == 0:
            problems.append(f"{name}: no tests")
        elif r["skipped"] == r["run"]:
            problems.append(f"{name}: every test skipped ({r['skips'][0][1]})")
    if timed_out:
        problems.append("timed out")
    ok = (not problems and totals["failures"] == 0 and totals["errors"] == 0
          and totals["run"] > 0)
    return ok, totals, problems


#: BUG-258: seconds FoamCADCmd may take to exit after the last native module reports.
NATIVE_EXIT_GRACE = 120


def run_native(cmd: Path, env: dict, test_dir: Path, modules: list, timeout: int,
               memory_bytes: "int | None" = None) -> dict:
    """Run *modules* in one FoamCADCmd session and gate on the counts."""
    with tempfile.TemporaryDirectory(prefix="foamcad-native-",
                                     ignore_cleanup_errors=True) as temporary:  # BUG-1470
        wrapper = Path(temporary) / "native-suite.FCMacro"
        wrapper.write_text(_NATIVE_SUITE_WRAPPER, encoding="utf-8")
        result_path = Path(temporary) / "native.json"
        execution_env = dict(env, FOAMCAD_NATIVE_TEST_DIR=str(test_dir.resolve()),
                             FOAMCAD_NATIVE_MODULES=",".join(modules),
                             FOAMCAD_NATIVE_RESULT=str(result_path))
        timed_out = False
        watchdog: list = []

        def complete() -> bool:
            # The wrapper rewrites native.json after every module; all of them
            # present means the suite is done and only process exit remains.
            try:
                return set(modules) <= set(json.loads(result_path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                return False

        try:
            proc, watchdog = run_tree([str(cmd), str(wrapper)], execution_env, timeout,
                                      done=complete, grace=NATIVE_EXIT_GRACE, memory_bytes=memory_bytes)
            out, rc = (proc.stdout or "") + "\n" + (proc.stderr or ""), proc.returncode
        except subprocess.TimeoutExpired as exc:
            out, rc, timed_out = str(exc.stdout or ""), None, True
        try:
            per_module = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            per_module = {}
    ok, totals, problems = native_verdict(modules, per_module, timed_out)
    if watchdog:
        # Fail closed: an exit hang is a defect even when every test passed.
        problems = problems + watchdog
        ok = False
    return {
        "ok": ok,
        "summary": (f"{len(per_module)}/{len(modules)} modules, {totals['run']} tests, "
                    f"{totals['failures']} failures, {totals['errors']} errors, "
                    f"{totals['skipped']} skipped"),
        "totals": totals, "returncode": rc, "timed_out": timed_out, "problems": problems,
        "modules": per_module,
        "output_tail": "\n".join(out.splitlines()[-(8 if ok else 200):]),
    }


def repo_root(start: Path) -> "Path | None":
    for candidate in (start, *start.parents):
        if (candidate / "corpus").is_dir() and (candidate / "src").is_dir():
            return candidate
    return None


def module_root(runner: Path) -> "Path | None":
    """Return the FoamCAD module tree that owns *runner*.

    The release runner is installed into copied build trees. Repository-root
    discovery remains necessary for the source-owned corpus and build tools,
    but selecting tests from that root would silently test the source module
    instead of the copied payload.
    """
    candidate = runner.resolve().parent.parent
    required = (candidate / "Distribution", candidate / "Test", candidate / "foamcad")
    return candidate if all(path.is_dir() for path in required) else None


def find_foamcadcmd(root: Path) -> "Path | None":
    override = os.environ.get("FOAMCAD_CMD_EXE")
    if override:
        p = Path(override)
        return p if p.exists() else None
    names = ("FoamCADCmd.exe", "foamcadcmd", "FoamCADCmd")
    build = os.environ.get("FOAMCAD_BUILD_DIR")  # BUG-239: a build outside <root>/build
    if build:
        for name in names:
            p = Path(build) / "bin" / name
            if p.exists():
                return p
        return None
    # Prefer a build tree, newest config first, then any match under the root.
    for cfg in ("release", "debug", "relwithdebinfo"):
        for name in names:
            p = root / "build" / cfg / "bin" / name
            if p.exists():
                return p
    for name in names:
        hits = sorted(root.glob(f"build/**/bin/{name}"))
        if hits:
            return hits[0]
    return None


def find_pixi_env(root: Path) -> "Path | None":
    override = os.environ.get("FOAMCAD_PIXI_ENV")
    if override:
        p = Path(override)
        return p if p.exists() else None
    default = root / ".pixi" / "envs" / "default"
    if any(default.glob("python3*.dll")) or (default / "python.exe").exists():  # python311.dll on 3.11, python314.dll on 3.14
        return default
    envs = root / ".pixi" / "envs"
    if envs.is_dir():
        for child in sorted(envs.iterdir()):
            if (child / "python.exe").exists():
                return child
    return None


def build_env(pixi: "Path | None", cmd: Path) -> dict:
    env = dict(os.environ)
    parts = [str(cmd.parent)]
    if pixi is not None:
        parts += [
            str(pixi),
            str(pixi / "Library" / "bin"),
            str(pixi / "DLLs"),
            str(pixi / "Library" / "mingw-w64" / "bin"),
        ]
        env["PYTHONHOME"] = str(pixi)
    env["PATH"] = os.pathsep.join(parts + [env.get("PATH", "")])
    return env


def provenance(root: Path) -> dict:
    def git(*args):
        try:
            return subprocess.run(
                ["git", "-C", str(root), *args],
                capture_output=True, text=True, timeout=30,
            ).stdout.strip()
        except Exception:
            return ""

    dirty = bool(git("status", "--porcelain"))
    return {
        "source_revision": git("rev-parse", "HEAD"),
        "source_revision_short": git("rev-parse", "--short", "HEAD"),
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": dirty,
    }


def baseline_refusals(start: dict, end: dict, args, build_check: str, results: "list | None" = None) -> list:
    """Why this run cannot be the committed release evidence (empty when it can): BUG-269."""
    reasons = []
    if not start.get("source_revision"):
        reasons.append("source revision unknown")
    if start.get("dirty"):
        reasons.append("working tree is dirty")
    if (end.get("source_revision"), end.get("dirty")) != (start.get("source_revision"), start.get("dirty")):
        reasons.append("source tree changed during the run")
    if build_check != "identical to src":
        reasons.append(f"build not verified against src ({build_check})")
    for flag, label in (("filter", "--filter"), ("no_units", "--no-units"), ("no_native", "--no-native")):
        if getattr(args, flag, None):
            reasons.append(f"partial run ({label})")
    if isinstance(getattr(args, "only", None), list) and args.only:  # a list once parsed
        reasons.append("partial run (--only)")
    if getattr(args, "exclude", None):
        reasons.append("partial run (--exclude: " + ", ".join(args.exclude) + ")")
    paused = [r["check"] for r in results or () if r.get("paused_part")]
    if paused:
        reasons.append("partial run (paused part: " + ", ".join(paused) + ")")
    aborted = [r["machine_abort"] for r in results or () if r.get("machine_abort")]
    if aborted:
        reasons.append("partial run (machine abort: " + aborted[0] + ")")
    return reasons


def run_check(cmd: Path, env: dict, script: Path, timeout: int,
              shared_output: "Path | None" = None, memory_bytes: "int | None" = None) -> dict:
    execution_env = dict(env)
    execution_env["FOAMCAD_CHECK_TARGET"] = str(script.resolve())
    if script.name in VERIFY_OFF and not _VERIFY_FROM_CALLER:
        execution_env["FOAMCAD_VERIFY_INCREMENTAL"] = "0"
    paused = paused_part(script.name, env)
    if paused:
        execution_env[paused[0]] = "1"
    started = time.monotonic()
    try:
        # A timed-out child can still hold the macro; its cleanup error must not
        # end the run and skip every later check (BUG-1470).
        with tempfile.TemporaryDirectory(prefix="foamcad-check-wrapper-",
                                         ignore_cleanup_errors=True) as temporary:
            wrapper = Path(temporary) / f"{script.stem}-single-execution.FCMacro"
            wrapper.write_text(_SINGLE_EXECUTION_WRAPPER, encoding="utf-8")
            output_root = (shared_output if shared_output is not None
                           else Path(temporary) / "output")
            output_root.mkdir(exist_ok=True)
            execution_env["FOAMCAD_CHECK_OUTPUT"] = str(output_root)
            try:
                source = script.read_text(encoding="utf-8", errors="replace")
            except OSError:
                source = ""
            for name in set(_OUTPUT_VARIABLE.findall(source)):
                execution_env.setdefault(name, str(output_root))
            proc, watchdog = run_tree([str(cmd), str(wrapper)], execution_env, timeout,
                                      memory_bytes=memory_bytes)
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        for note in watchdog:
            out += f"\n[runner] {note}"
        rc = proc.returncode
        timed_out = False
        peak = getattr(proc, "peak_memory", None)
        memory_capped = any(note.startswith("memory cap:") for note in watchdog)
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") + "\n" + (exc.stderr or "") if exc.stdout else ""
        rc = None
        timed_out = True
        peak, memory_capped = None, False

    fails = out.count("[FAIL]")
    passes = out.count("[PASS]")
    # An uncaught exception inside a check is a CRASH, not a pass.
    #
    # The single-execution macro reports an uncaught target exception as
    # "Exception while processing file: ..." even though FoamCADCmd exits 0.
    # So a check could raise KeyError a third of the way through, never reach
    # its remaining sections, emit no [FAIL] at all, and otherwise be graded
    # PASS on the partial [PASS] count it had already printed. That is not
    # hypothetical -- cad_corpus_check aborted on a KeyError and twelve
    # operations were reported certified while their sections never ran.
    #
    # This is why "rc alone is insufficient" was already true and still not
    # sufficient: the marker accounting has to notice the abort as well.
    # ONLY foamcadcmd's own abort marker counts.
    #
    # A bare "Traceback" does not: FoamCAD prints one for every recompute error
    # it CATCHES and handles, and a check that deliberately exercises a refusal
    # path produces those on purpose. Treating any traceback as an abort marked
    # fc4_direct_edit_check as crashed when it runs to completion and passes --
    # a false alarm that briefly became a filed issue against the product.
    #
    # "Exception while processing file" is printed only when the exception
    # escaped the script itself, which is exactly the case this detects.
    aborted = "Exception while processing file" in out

    # Does the check's own verdict agree with the markers we counted?
    #
    # A check returns non-zero exactly when it recorded a failure, so `rc == 0`
    # with `[FAIL]` markers present means the two accounts of the same run
    # disagree, and one of them is describing something other than the check's
    # assertions.
    #
    # This is not hypothetical. `worker_process_check` once produced 104
    # markers and 4 failures, followed by rc 0. Its retained output proved the
    # file ran twice in one PID: the first module execution raised after a real
    # staging race; FoamCAD's `.py` loader retried it under `__main__`; and the
    # retry passed. The `.FCMacro` wrapper above removes that retry path, while
    # this independent discrepancy guard remains defence in depth.
    #
    # Rather than guess again, record the disagreement as its own fact. A run
    # whose two accounts differ cannot support a release claim either way, and
    # the failure mode this guards against is the quiet one -- surplus [PASS]
    # markers inflating a check that really failed.
    discrepancy = ""
    if not timed_out and rc is not None:
        if rc == 0 and fails > 0:
            discrepancy = (f"the check returned 0 but {fails} [FAIL] marker(s) were "
                           f"counted; the markers and the check's own verdict disagree")
        elif rc != 0 and fails == 0 and not aborted:
            discrepancy = (f"the check returned {rc} but no [FAIL] marker was counted; "
                           f"the failure it recorded never reached the output")

    # A check passes only if it produced pass markers, none failed, it did not
    # time out, it did not abort, and the process did not crash (rc 0).
    ok = (
        (not timed_out)
        and (rc == 0)
        and (fails == 0)
        and (passes > 0)
        and (not aborted)
        and (not discrepancy)
        and (not memory_capped)  # BUG-3996: a tree that hit its memory cap did not run as intended
    )
    # Keep enough output to DIAGNOSE an anomaly, not merely to notice one.
    #
    # Eight lines is right for a healthy run and useless for a strange one. The
    # then-unexplained 104-marker run was overwritten before anyone could read it,
    # and the next occurrence had to be waited for. An anomaly that discards
    # its own evidence guarantees the investigation starts from nothing, so a
    # run that failed, aborted or disagreed with itself keeps a real excerpt.
    keep = 400 if (not ok) else 8

    # A failed or self-contradicting run keeps its FULL output in a file of its
    # own, beside the evidence rather than inside it.
    #
    # `release-evidence.json` is rewritten by the next run, and the anomaly this
    # exists for is intermittent -- so the one run that captured it is
    # overwritten by the routine run that follows, and the investigation starts
    # from nothing again. That happened twice while chasing ISSUE-4: the
    # 104-marker run was diagnosed, lost, reproduced, and lost again, both times
    # to a subsequent green run.
    #
    # Named per check and per stamp so nothing overwrites anything, and best
    # effort because a check result must never be lost to a failure in the code
    # that files it.
    anomaly_path = ""
    if not ok:
        try:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            folder = script.parent.parent / "Distribution" / "anomalies"
            folder.mkdir(parents=True, exist_ok=True)
            anomaly = folder / f"{script.stem}-{stamp}.txt"
            anomaly.write_text(out, encoding="utf-8", errors="replace")
            anomaly_path = str(anomaly)
        except Exception:  # noqa: BLE001 - diagnostics must not break the run
            anomaly_path = ""

    return {
        "check": script.name,
        "passes": passes,
        "fails": fails,
        "returncode": rc,
        "timed_out": timed_out,
        "ok": ok,
        "aborted": aborted,
        "discrepancy": discrepancy,
        "anomaly_log": anomaly_path,
        "output_tail": "\n".join(out.splitlines()[-keep:]),
        "paused_part": paused[1] if paused else "",
        "memory_capped": memory_capped,
        "peak_memory_mb": None if peak is None else round(peak / 2**20),
        "elapsed_s": round(time.monotonic() - started, 1),
    }


def unit_interpreter(pixi: "Path | None") -> tuple:
    """The interpreter the unit suite runs under, with the environment it needs.

    Some tests import pivy, which exists only in the bundled environment. Under
    an ambient CPython those tests error out and take the whole campaign red
    while saying nothing about the module under test, so prefer the bundled
    interpreter and fall back to this one only when there is no bundle.
    """
    if pixi is not None:
        bundled = pixi / ("python.exe" if os.name == "nt" else "bin/python")
        if bundled.exists():
            env = dict(os.environ)
            env["PYTHONHOME"] = str(pixi)
            env["PATH"] = os.pathsep.join([
                str(pixi), str(pixi / "Library" / "bin"), str(pixi / "DLLs"),
                env.get("PATH", ""),
            ])
            return bundled, env
    return sys.executable, dict(os.environ)


def run_units(test_dir: Path, timeout: int, pixi: "Path | None" = None, extra_env: "dict | None" = None) -> dict:
    interpreter, env = unit_interpreter(pixi)
    env.update(extra_env or {})  # PARCHK: a pool worker's private temp/profile/LOCALAPPDATA
    try:
        # Whole-tree timeout and pipe watchdog (BUG-258): tests start FoamCADCmd
        # and servers too, and a survivor holding the pipes hangs the stage.
        proc, watchdog = run_tree(
            [str(interpreter), "-m", "unittest", "discover", "-s", str(test_dir), "-p", "test_*.py"],
            env, timeout,
        )
    except subprocess.TimeoutExpired as exc:
        # Report it as a failed stage; a traceback here lost the whole run.
        def text(v):
            return v.decode(errors="replace") if isinstance(v, bytes) else (v or "")
        tail = (text(exc.stdout) + "\n" + text(exc.stderr)).splitlines()[-400:]
        return {"ok": False, "summary": f"TIMEOUT after {timeout} s", "returncode": None,
                "interpreter": str(interpreter), "output_tail": "\n".join(tail)}
    out = (proc.stdout or "") + "\n" + (proc.stderr or "") + "".join(f"\n[runner] {n}" for n in watchdog)
    ok = proc.returncode == 0 and not watchdog
    # unittest prints "OK" / "FAILED (...)" and "Ran N tests" on stderr.
    ran = ""
    for line in out.splitlines():
        if line.startswith("Ran "):
            ran = line.strip()
    lines = out.splitlines()
    keep = 20 if ok else 400
    return {
        "ok": ok,
        "summary": ran or ("OK" if ok else "FAILED"),
        "returncode": proc.returncode,
        "interpreter": str(interpreter),
        # A failed campaign must preserve the failing test names and traceback.
        # Previously only "Ran N tests" survived, forcing a full isolated
        # repetition merely to discover what had already been printed.
        "output_tail": "\n".join(lines[-keep:]),
    }


def main(argv=None) -> int:
    # A check's output tail can hold characters the console code page cannot
    # print (cp1252); replace them rather than crash the whole run.
    sys.stdout.reconfigure(errors="replace", line_buffering=True)  # PARCHK: the log is flushed line by line
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--filter", help="only run checks and native modules whose name contains this")
    parser.add_argument("--exclude", action="append", default=[], metavar="CHECK.py",
                        help="explicitly skip a named check, recording it as unqualified; never release-baseline eligible")
    parser.add_argument("--only", action="append", default=[], metavar="CHECK.py[,CHECK.py...]",
                        help="run only these named checks (repeatable or comma-separated); a partial run")
    parser.add_argument("--jobs", type=int, default=1,
                        help=f"run independent checks in a pool of N isolated workers (default 1: serial; at most "
                             f"{MAX_JOBS} unless FOAMCAD_CHECK_MAX_JOBS raises it)")
    parser.add_argument("--history", type=Path,
                        help="evidence file whose peak_memory_mb/elapsed_s guide --jobs admission and order "
                             "(default: the newest one in Distribution)")
    parser.add_argument("--list", action="store_true", help="list checks and exit")
    parser.add_argument("--no-units", action="store_true", help="skip the unit suite")
    parser.add_argument("--no-native", action="store_true",
                        help="skip the native unit modules under FoamCADCmd")
    parser.add_argument("--native-timeout", type=int, default=NATIVE_TIMEOUT,
                        help="timeout for the native unit modules (s)")
    parser.add_argument("--include-gui", action="store_true", help="also attempt GUI-only checks")
    parser.add_argument("--timeout", type=int, default=600, help="per-check timeout (s)")
    parser.add_argument("--units-timeout", type=int, default=UNITS_TIMEOUT,
                        help="timeout for the whole unit suite (s)")
    parser.add_argument("--json", type=Path, help="evidence output path")
    parser.add_argument("--skip-build-check", action="store_true",
                        help="run even when build/release differs from src (recorded in the evidence)")
    parser.add_argument("--check-memory-gb", type=float,
                        default=gib_setting(os.environ, "FOAMCAD_CHECK_MEMORY_GB", CHECK_MEMORY_GB),
                        help="commit cap for each check's process tree (GiB, 0 = off; BUG-3996)")
    parser.add_argument("--commit-floor-gb", type=float,
                        default=gib_setting(os.environ, "FOAMCAD_CHECK_COMMIT_FLOOR_GB", COMMIT_FLOOR_GB),
                        help="stop starting checks when free system commit drops below this (GiB, 0 = off)")
    args = parser.parse_args(argv)
    max_jobs = int(gib_setting(os.environ, "FOAMCAD_CHECK_MAX_JOBS", MAX_JOBS))
    if not 1 <= args.jobs <= max_jobs:
        parser.error(f"--jobs must be 1..{max_jobs} (FOAMCAD_CHECK_MAX_JOBS raises the cap)")
    args.only = [n.strip() for item in args.only for n in item.split(",") if n.strip()]
    memory_bytes = int(args.check_memory_gb * 2**30) if args.check_memory_gb > 0 else None

    root = repo_root(Path(__file__).resolve())
    if root is None:
        print("ERROR: could not locate the repository root (corpus/ + src/).", file=sys.stderr)
        return 2
    module = module_root(Path(__file__).resolve())
    if module is None:
        print("ERROR: could not locate the runner's FoamCAD module tree.", file=sys.stderr)
        return 2
    test_dir = module / "Test"

    scripts = sorted(test_dir.glob("*_check.py")) + [test_dir / "fc0_vertical_slice.py"]
    scripts = [s for s in scripts if s.exists()]
    # Independent checks first, then the staged pipeline in declared order.
    scripts = ([s for s in scripts if s.name not in STAGED]
               + sorted((s for s in scripts if s.name in STAGED),
                        key=lambda s: STAGED[s.name]))
    if args.filter:
        scripts = [s for s in scripts if args.filter in s.name]
    if args.only:
        unknown = set(args.only) - {s.name for s in scripts}
        if unknown:
            parser.error("--only names a check not in scope: " + ", ".join(sorted(unknown)))
        scripts = [s for s in scripts if s.name in args.only]

    # Partitioned, not filtered away: a skipped check keeps its name, its reason
    # and its line in the evidence file.
    skipped: list[dict] = []
    unknown_exclusions = set(args.exclude) - {s.name for s in scripts}
    if unknown_exclusions:
        parser.error("excluded check not in selected scope: " + ", ".join(sorted(unknown_exclusions)))
    skipped.extend({"check": s.name, "skipped": True,
                    "reason": "explicit --exclude (not qualified by this run)", "explicit_exclusion": True}
                   for s in scripts if s.name in args.exclude)
    scripts = [s for s in scripts if s.name not in args.exclude]
    if not args.include_gui:
        skipped.extend([
            {"check": s.name, "skipped": True, "reason": gui_only_reason(s.name, s)}
            for s in scripts if gui_only_reason(s.name, s)
        ])
        scripts = [s for s in scripts if not gui_only_reason(s.name, s)]

    history_path = args.history or newest_evidence(test_dir.parent / "Distribution")
    history = load_history(history_path)

    if args.list:
        print(f"repository root: {root}")
        print(f"module tree    : {module}")
        for s in scripts:
            tail_reason = serial_tail_reason(s.name, history) if args.jobs > 1 else ""
            print(f"  check: {s.name}" + (f" (serial tail: {tail_reason})" if tail_reason else ""))
        for entry in skipped:
            print(f"  skip : {entry['check']} — {entry['reason']}")
        if not args.no_units:
            print("  units: test_*.py (CPython)")
        if not args.no_native:
            for name in select_native(native_modules(test_dir), args.filter):
                print(f"  native: {name} (FoamCADCmd)")
        return 0

    build_check = "skipped (--skip-build-check)"
    if not args.skip_build_check:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import build_integrity
        refusal = build_integrity.require_fresh(root)
        if refusal:
            print("ERROR: refusing to run; the checks would test a stale build.\n" + refusal,
                  file=sys.stderr)
            return 2
        build_check = "identical to src"

    cmd = find_foamcadcmd(root)
    if cmd is None:
        print("ERROR: FoamCADCmd not found. Set FOAMCAD_CMD_EXE.", file=sys.stderr)
        return 2
    pixi = find_pixi_env(root)
    env = build_env(pixi, cmd)

    prov = provenance(root)
    print("=" * 72)
    print("FoamCAD release-evidence runner")
    print(f"  root      : {root}")
    print(f"  module    : {module}")
    print(f"  FoamCADCmd: {cmd}")
    print(f"  pixi env  : {pixi if pixi else '(none found — relying on ambient PATH)'}")
    print(f"  revision  : {prov['source_revision_short']} ({prov['branch']}){' DIRTY' if prov['dirty'] else ''}")
    print("=" * 72)

    results = []
    staging = tempfile.TemporaryDirectory(prefix="foamcad-staged-")
    staged_root = Path(staging.name)
    machine_abort = ""
    order = {s.name: i for i, s in enumerate(scripts)}

    def timeout_of(s: Path) -> int:
        return max(args.timeout, check_budget(s.name, os.environ))

    def report(r: dict) -> None:
        print(f"\n--- {r['check']} ---")
        if r.get("machine_abort"):
            print(f"  [ABORT] {r['machine_abort']}")
            print(f"  [ABORT] {len(r['not_run'])} check(s) not run"
                  + ("; unit and native stages skipped" if args.jobs <= 1 else ""))
            return
        status = "PASS" if r["ok"] else ("TIMEOUT" if r["timed_out"] else "FAIL")
        print(f"  [{status}] {r['passes']} pass / {r['fails']} fail / rc={r['returncode']}")
        print(f"  [TIME] {r.get('elapsed_s', 0):.1f} s on worker {r.get('worker', 0)}")
        if r.get("memory_capped") or (r.get("peak_memory_mb") or 0) >= 4096:
            print(f"  [MEM] peak {r['peak_memory_mb'] / 1024:.1f} GiB"
                  + (f" -- reached the {args.check_memory_gb:g} GiB cap" if r.get("memory_capped") else ""))
        if r.get("paused_part"):
            print(f"  [PAUSED] {r['paused_part']}")
        if r.get("anomaly_log"):
            print(f"  [INFO] full output kept: {r['anomaly_log']}")
        if r.get("discrepancy"):
            # Named, not folded into the fail count: "the two accounts of this
            # run disagree" is a different fact from "an assertion failed", and
            # collapsing them loses the one that needs investigating.
            print(f"  [WARN] evidence integrity: {r['discrepancy']}")
        if not r["ok"]:
            print("  tail:")
            for line in r["output_tail"].splitlines():
                print(f"    {line}")

    def report_units(u: dict) -> None:
        print("\n--- unit suite ---")
        print(f"  [{'PASS' if u['ok'] else 'FAIL'}] {u['summary']}")
        if "worker" in u:
            print(f"  [TIME] {u['elapsed_s']:.1f} s on worker {u['worker']}")
        if not u["ok"]:
            print("  tail:")
            for line in u["output_tail"].splitlines():
                print(f"    {line}")

    def report_native(n: dict) -> None:
        print("\n--- native unit modules (FoamCADCmd) ---")
        print(f"  [{'PASS' if n['ok'] else 'FAIL'}] {n['summary']}")
        if "worker" in n:
            print(f"  [TIME] {n['elapsed_s']:.1f} s on worker {n['worker']}")
        for problem in n["problems"]:
            print(f"    {problem}")
        for r in n["modules"].values():
            for test_id, why in r.get("skips", []):
                print(f"    skipped {test_id}: {why}")
            for test_id, trace in r.get("failed", []):
                print(f"    FAILED {test_id}")
                for line in trace.splitlines()[-6:]:
                    print(f"      {line}")

    def abort_entry(name: str, reason: str, not_run: list) -> dict:
        return {"check": name, "ok": False, "machine_abort": reason, "not_run": not_run,
                "passes": 0, "fails": 0, "returncode": None, "timed_out": False}

    def run_serial(sequence: list) -> str:
        """Run *sequence* one at a time in the runner's own environment (worker 0); the abort reason or ""."""
        for index, s in enumerate(sequence):
            # BUG-3996: a machine out of commit fails every later check for its own
            # reasons; stop and say so instead of filing a cascade of false faults.
            reason = commit_floor_refusal(free_commit_bytes(), args.commit_floor_gb)
            if not reason:
                try:
                    r = run_check(cmd, env, s, timeout_of(s), staged_root if s.name in STAGED else None, memory_bytes)
                except OSError as exc:  # e.g. WinError 1455: no commit left to start the child
                    reason = f"could not start the check: {exc}"
            if reason:
                results.append(abort_entry(s.name, reason, [x.name for x in sequence[index:]]))
                report(results[-1])
                return reason
            r["worker"] = 0
            results.append(r)
            report(r)
        return ""

    units = native = None
    tail: list = []
    if args.jobs <= 1:
        machine_abort = run_serial(scripts)
    else:
        # PARCHK: the pool. The two whole-suite stages go in first (the longest units), then the STAGED chain,
        # then the independent checks; the serial tail runs after the pool drains.
        pool_units: list = []
        if not args.no_units:
            pool_units.append(("units", None))
        if not args.no_native:
            selected = select_native(native_modules(test_dir), args.filter)
            if selected:
                pool_units.append(("native", selected))
            else:
                print("\n--- native unit modules (FoamCADCmd) ---")
                print("  (no native module matches --filter %r)" % args.filter)
        chains, tail = partition(scripts, history)
        pool_units += [("checks", chain) for chain in chains]
        jobs_root = Path(tempfile.mkdtemp(prefix="foamcad-jobs-"))
        source = profile_source()
        cap_mb = memory_bytes / 2**20 if memory_bytes else None
        print(f"\n--- pool: {args.jobs} workers, {len(pool_units)} units, {len(tail)} check(s) in the serial tail; "
              f"worker state under {jobs_root} ---")

        def need(unit: tuple) -> float:
            if unit[0] != "checks":
                return STAGE_NEED_MB[unit[0]] * 2**20
            return need_mb([s.name for s in unit[1]], history, cap_mb) * 2**20

        def run_unit(unit: tuple, worker: int) -> tuple:
            overlay = worker_env({}, jobs_root, worker, source)
            wenv = dict(env, **overlay)
            if unit[0] == "units":
                return run_units(test_dir, args.units_timeout, pixi, overlay), ""
            if unit[0] == "native":
                return run_native(cmd, wenv, test_dir, unit[1], args.native_timeout, memory_bytes), ""
            out: list = []
            for index, s in enumerate(unit[1]):
                try:
                    r = run_check(cmd, wenv, s, timeout_of(s), staged_root if s.name in STAGED else None,
                                  memory_bytes)
                except OSError as exc:
                    return ({"results": out, "unrun": [x.name for x in unit[1][index:]]},
                            f"could not start the check: {exc}")
                r["worker"] = worker
                out.append(r)
            return {"results": out, "unrun": []}, ""

        def on_done(index: int, worker: int, value: dict, seconds: float) -> None:
            kind = pool_units[index][0]
            if kind == "checks":
                for r in value["results"]:
                    report(r)
                return
            value.update(worker=worker, elapsed_s=round(seconds, 1))
            (report_units if kind == "units" else report_native)(value)

        done, machine_abort, never = run_pool(pool_units, args.jobs, run_unit, need, free_commit_bytes,
                                              args.commit_floor_gb * 2**30, on_done)
        unrun: list = []
        for index, unit in enumerate(pool_units):
            value = done.get(index)
            if unit[0] == "units":
                units = value
            elif unit[0] == "native":
                native = value
            elif value is not None:
                results.extend(value["results"])
                unrun += value["unrun"]
        unrun += [s.name for i in never if pool_units[i][0] == "checks" for s in pool_units[i][1]]
        if machine_abort:
            unrun += [s.name for s in tail]
            unrun.sort(key=lambda n: order[n])
            results.append(abort_entry(unrun[0] if unrun else "(pool)", machine_abort, unrun))
            report(results[-1])
        else:
            if tail:
                print(f"\n--- serial tail: {len(tail)} check(s) that need the machine alone ---")
            machine_abort = run_serial(tail)
        results.sort(key=lambda r: (bool(r.get("machine_abort")), order.get(r["check"], len(order))))
        import shutil  # noqa: PLC0415
        shutil.rmtree(jobs_root, ignore_errors=True)
        print("\n--- per-check summary (declared order) ---")
        for r in results:
            if r.get("machine_abort"):
                print(f"  ABORT    {len(r['not_run'])} not run from {r['check']}")
                continue
            status = "PASS" if r["ok"] else ("TIMEOUT" if r["timed_out"] else "FAIL")
            print(f"  {status:8} {r.get('elapsed_s', 0):8.1f} s  w{r.get('worker', 0)}  {r['check']}")

    for entry in skipped:
        print(f"\n--- {entry['check']} ---")
        print("  [SKIP] explicitly excluded (not qualified)" if entry.get("explicit_exclusion")
              else "  [SKIP] skipped by design (needs a display)")
        print(f"  reason: {entry['reason']}")

    if args.jobs <= 1 and not args.no_units and not machine_abort:
        units = run_units(test_dir, args.units_timeout, pixi)
        report_units(units)

    if args.jobs <= 1 and not args.no_native and not machine_abort:
        selected = select_native(native_modules(test_dir), args.filter)
        if selected:
            native = run_native(cmd, env, test_dir, selected, args.native_timeout, memory_bytes)
            report_native(native)
        else:
            # BUG-412: a --filter that names no native module runs none of them.
            print("\n--- native unit modules (FoamCADCmd) ---")
            print("  (no native module matches --filter %r)" % args.filter)

    checks_ok = sum(1 for r in results if r["ok"])
    checks_total = len(results)
    all_ok = overall_ok(checks_ok, checks_total, units, native)

    print("\n" + "=" * 72)
    print(
        f"checks: {checks_ok}/{checks_total} passed"
        + ((f"; {len(skipped)} skipped (display-only or explicit exclusion)" if args.exclude
            else f"; {len(skipped)} skipped by design (needs a display)") if skipped else "")
        + (f"; units: {units['summary']}" if units else "")
        + (f"; native: {native['summary']}" if native else "")
    )
    print(f"OVERALL: {'PASS' if all_ok else 'FAIL'}")
    print("=" * 72)

    evidence = {
        "provenance": prov,
        "module_root": str(module),
        "build_copy_check": build_check,
        "copied_module": module.resolve() != (root / "src" / "Mod" / "FoamCAD").resolve(),
        "foamcadcmd": str(cmd),
        "pixi_env": str(pixi) if pixi else None,
        "checks": results,
        "checks_passed": checks_ok,
        "checks_total": checks_total,
        # Named, with reasons. A GUI check that is merely absent from this file
        # cannot be told apart from one that was never written.
        "checks_skipped": skipped,
        "units": units,
        "native_units": native,
        "overall_ok": all_ok,
        "check_memory_gb": args.check_memory_gb,
        "machine_abort": machine_abort,
        "jobs": args.jobs,
        "profile_seed": profile_seed(args.jobs, profile_source()),
        "jobs_history": str(history_path) if history_path else None,
        "serial_tail": [{"check": s.name, "reason": serial_tail_reason(s.name, history)} for s in tail],
    }
    # BUG-269: only a full run of a clean, unchanged tree against a build that
    # matches it may become the committed release-evidence.json. Anything else
    # still writes its evidence, under anomalies/ (git-ignored), and says why.
    refusals = baseline_refusals(prov, provenance(root), args, build_check, results)
    evidence["baseline_eligible"] = not refusals
    evidence["baseline_refusals"] = refusals
    canonical = test_dir.parent / "Distribution" / "release-evidence.json"
    out_path = args.json
    if out_path is None:
        if refusals:
            out_path = (test_dir.parent / "Distribution" / "anomalies"
                        / f"release-evidence-partial-{time.strftime('%Y%m%d-%H%M%S')}.json")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            print(f"not the release baseline ({'; '.join(refusals)}); {canonical.name} left unchanged")
        else:
            out_path = canonical
    try:
        out_path.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"evidence written: {out_path}")
    except OSError as exc:
        print(f"WARNING: could not write evidence to {out_path}: {exc}", file=sys.stderr)

    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
