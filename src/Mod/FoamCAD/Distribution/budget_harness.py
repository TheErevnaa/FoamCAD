# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 section 9 budget table as a harness (N9-20, wave W3).

This module is plain CPython: no FoamCAD, no Qt. It holds

* ``BUDGETS``: the frozen budget table (metric, statistic, comparison, limit), exactly the numbers
  of PLAN-015 section 9. A limit is never relaxed here; a miss is reported as a miss.
* ``Recorder``: collects raw samples per metric and turns them into a per-metric verdict record
  (PASS / MISS / INSUFFICIENT / NOT_MEASURED / REPORT) plus the M4 gate verdict.
* ``capture_environment``: GPU and driver, power plan, scaling, RAM, background load, whether the
  run is on the discrete-GPU reference tier.
* ``regression``: the ">10% median slowdown over >=5 runs" rule against earlier records.
* ``render_markdown``: the table and the measured record as text.

The measuring itself runs inside the live GUI (``Test/w3_budget_gui_check.py``, real QTest input)
and feeds samples into a ``Recorder``. Keeping the verdict logic here lets a unit test prove that a
number above its limit is a MISS and that missing data is never a pass.

CLI::

    python Distribution/budget_harness.py --table                 # print the budget table
    python Distribution/budget_harness.py --render record.json    # render a record as markdown
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA = "foamcad.budget-record/1"

PASS = "PASS"
MISS = "MISS"
INSUFFICIENT = "INSUFFICIENT"  # fewer samples than the metric needs: never a pass
NOT_MEASURED = "NOT_MEASURED"  # could not be driven: never a pass
REPORT = "REPORT"  # recorded, no numeric budget in the plan

NOT_PASSING = (MISS, INSUFFICIENT, NOT_MEASURED)


@dataclass(frozen=True)
class Budget:
    id: str
    metric: str
    stat: str  # p50 | p95 | p99 | max | min | count | last | none
    op: str  # "<=" | "==" | "none" (report only)
    limit: float | None
    unit: str
    plan: str  # wording of the plan table row this comes from
    min_samples: int = 5
    gated: bool = True  # part of the M4 gate


def _b(*args, **kwargs):
    return Budget(*args, **kwargs)


#: PLAN-015 section 9, N9-20 table. Numbers copied, not tuned.
BUDGETS: tuple[Budget, ...] = (
    _b("click.p95", "Click-to-highlight", "p95", "<=", 100.0, "ms", "p95 <= 100 ms", 30),
    _b("click.p99", "Click-to-highlight", "p99", "<=", 200.0, "ms", "p99 <= 200 ms", 30),
    _b("popup.p95", "Context popup", "p95", "<=", 150.0, "ms", "p95 <= 150 ms", 10),
    _b("popup.wrong_target", "Context popup", "count", "==", 0.0, "count", "never wrong-target during hit-testing", 10),
    _b("preview.light.p95", "Lightweight preview", "p95", "<=", 150.0, "ms",
       "p95 <= 150 ms after input settles", 10),
    _b("preview.heavy.pending", "Heavy preview", "max", "<=", 250.0, "ms",
       "heavy previews show pending within 250 ms", 3),
    _b("frame.p95", "Frame time (small document)", "p95", "<=", 33.3, "ms", "p95 <= 33.3 ms", 30),
    _b("frame.large.p95", "Frame time (largest loaded fixture)", "p95", "<=", 33.3, "ms", "p95 <= 33.3 ms", 24),
    _b("stall.routine", "Event-loop stalls in routine work", "count", "==", 0.0, "count",
       "no unexplained stall > 250 ms", 1),
    _b("cancel.ack", "Cancel acknowledged", "max", "<=", 250.0, "ms", "acknowledged <= 250 ms", 5),
    _b("cancel.discard", "Cancel worker discard", "max", "<=", 2000.0, "ms", "worker discard <= 2 s", 5),
    _b("autosave.age", "Autosave recovery age", "max", "<=", 300.0, "s", "recovery age <= 5 min or a visible warning", 1),
    _b("autosave.main_thread", "Autosave main-thread checkpoint", "p95", "<=", 100.0, "ms",
       "main-thread checkpoint <= 100 ms target", 5),
    _b("autosave.main_thread.large", "Autosave main-thread checkpoint (largest fixture)", "max", "<=", 100.0, "ms",
       "main-thread checkpoint <= 100 ms target", 1),
    _b("newdoc.warm", "Warm new document", "max", "<=", 1000.0, "ms",
       "<= 1 s (about 1.3 s was the baseline, not a pass)", 5),
    _b("scale.1000.exact", "1,000 occurrences, exact: open", "last", "<=", 15000.0, "ms", "<= 15 s exact", 1),
    _b("scale.1000.light", "1,000 occurrences, lightweight: open", "last", "<=", 10000.0, "ms", "<= 10 s lightweight", 1),
    _b("scale.10000.light", "10,000 occurrences, lightweight: open", "last", "<=", 60000.0, "ms", "<= 60 s lightweight", 1),
    _b("scale.progress_cancel", "1,000/10,000 open: progress and cancel", "none", "none", None, "", "with progress and cancel", 1),
    _b("scale.10000.memory", "10,000 occurrences: bounded memory", "none", "none", None, "MB", "bounded memory (no number in the plan)", 1,
       gated=False),
    _b("scale.10000.select", "10,000 occurrences: usable selection", "p95", "<=", 100.0, "ms",
       "usable selection (judged against the click budget)", 10),
    # BUG-4454: BUG-1673's 2000-body click p95, not a row of the plan table (so not gated), judged like the 10k one.
    _b("scale.2000.light.select", "2,000 occurrences, lightweight: click to select (BUG-1673)", "p95", "<=", 100.0,
       "ms", "BUG-1673: 2000-body click p95 (judged against the click budget)", 10, gated=False),
    _b("scale.2000.exact.select", "2,000 occurrences, exact: click to select (BUG-1673)", "p95", "<=", 100.0,
       "ms", "BUG-1673: 2000-body click p95 (judged against the click budget)", 10, gated=False),
    _b("regression", "Regression", "none", "none", None, "", "investigate > 10% median slowdown over >= 5 runs", 5,
       gated=False),
)
BY_ID = {b.id: b for b in BUDGETS}


# --------------------------------------------------------------------------- statistics

def percentile(values, fraction: float):
    """Nearest-rank percentile (the conservative choice for a small sample)."""
    data = sorted(float(v) for v in values)
    if not data:
        return None
    rank = max(1, math.ceil(fraction * len(data)))
    return data[min(rank, len(data)) - 1]


def statistic(stat: str, samples):
    data = [float(s) for s in samples]
    if stat == "none" or not data and stat != "count":
        return None
    if stat == "p50":
        return statistics.median(data)
    if stat == "p95":
        return percentile(data, 0.95)
    if stat == "p99":
        return percentile(data, 0.99)
    if stat == "max":
        return max(data)
    if stat == "min":
        return min(data)
    if stat == "last":
        return data[-1]
    if stat == "count":
        return float(sum(data)) if data else 0.0  # samples are 0/1 event flags or counts
    raise ValueError("unknown statistic " + stat)


def judge(budget: Budget, samples) -> tuple[str, float | None]:
    """Verdict and value for *samples* against *budget*. Missing data is never PASS."""
    n = len(samples)
    if budget.op == "none":
        return (REPORT if n else NOT_MEASURED), (statistic("last", samples) if n else None)
    if n < budget.min_samples:
        return (INSUFFICIENT if n else NOT_MEASURED), (statistic(budget.stat, samples) if n else None)
    value = statistic(budget.stat, samples)
    if budget.op == "<=":
        return (PASS if value <= budget.limit else MISS), value
    if budget.op == "==":
        return (PASS if value == budget.limit else MISS), value
    raise ValueError("unknown comparison " + budget.op)


# --------------------------------------------------------------------------- environment

def _run(command: list[str], timeout: float = 20.0) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
        return (done.stdout or "").strip()
    except Exception as exc:  # noqa: BLE001 - environment capture must never stop a run
        return "unavailable: %s" % exc


def _powershell(script: str) -> str:
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=40.0)


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]


def ram_mb() -> dict:
    if os.name != "nt":
        return {"note": "windows only"}
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return {"total_mb": round(status.ullTotalPhys / 1048576), "free_mb": round(status.ullAvailPhys / 1048576),
            "load_percent": int(status.dwMemoryLoad)}


class _FileTime(ctypes.Structure):
    _fields_ = [("lo", ctypes.c_ulong), ("hi", ctypes.c_ulong)]


def _times() -> tuple[int, int, int]:
    idle, kernel, user = _FileTime(), _FileTime(), _FileTime()
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    return tuple((t.hi << 32) | t.lo for t in (idle, kernel, user))


def cpu_load_percent(seconds: float = 1.0) -> float | None:
    """System-wide CPU use over *seconds* (sleeps; call it before a measurement, not in one)."""
    if os.name != "nt":
        return None
    a = _times()
    time.sleep(seconds)
    b = _times()
    idle = b[0] - a[0]
    total = (b[1] - a[1]) + (b[2] - a[2])  # kernel time includes idle
    return round(100.0 * (total - idle) / total, 1) if total else None


def classify_gpu(renderer: str) -> str:
    """'discrete' | 'integrated' | 'software' | 'unknown' from a GL_RENDERER / adapter name."""
    name = (renderer or "").lower()
    if not name:
        return "unknown"
    if any(k in name for k in ("llvmpipe", "software", "microsoft basic", "warp", "gdi generic")):
        return "software"
    if "nvidia" in name or "geforce" in name or "quadro" in name or "rtx" in name:
        return "discrete"
    if "intel" in name:
        return "integrated"
    if "radeon" in name or "amd" in name:
        # AMD APUs are named "AMD Radeon(TM) Graphics" / "Radeon 780M"; cards say "RX", "Pro", "Vega 64".
        if "radeon rx" in name or "radeon pro" in name or "radeon vii" in name:
            return "discrete"
        if "graphics" in name or name.rstrip().endswith("m"):
            return "integrated"
        return "unknown"
    return "unknown"


def nvidia_smi() -> dict:
    """Name, driver and memory use of the NVIDIA GPU, if nvidia-smi is installed."""
    out = _run(["nvidia-smi", "--query-gpu=name,driver_version,memory.used,memory.total",
                "--format=csv,noheader,nounits"], timeout=15.0)
    parts = [p.strip() for p in out.splitlines()[0].split(",")] if out and not out.startswith("unavailable") else []
    if len(parts) == 4:
        return {"name": parts[0], "driver": parts[1], "used_mb": float(parts[2]), "total_mb": float(parts[3])}
    return {"raw": out[:200]}


def attribute_render_gpu(evidence: dict, nvidia: dict) -> dict:
    """Which adapter holds this process's GPU memory, and is it the NVIDIA (discrete) one?

    ``evidence``: {"process": [{n, mb}], "adapters": [{n, mb}]} from the Windows GPU counters, whose
    instance names carry the adapter LUID. The NVIDIA adapter is the LUID whose dedicated usage is closest to
    nvidia-smi's memory.used (sampled at the same moment). A guess, labelled as such; it fails safe to 'unknown'.
    """
    import re

    def luid(name):
        found = re.search(r"luid_(0x[0-9a-f]+_0x[0-9a-f]+)", str(name).lower())
        return found.group(1) if found else None

    per_process: dict = {}
    for row in evidence.get("process", []) or []:
        key = luid(row.get("n"))
        if key:
            per_process[key] = per_process.get(key, 0.0) + float(row.get("mb", 0))
    adapters = {luid(r.get("n")): float(r.get("mb", 0)) for r in evidence.get("adapters", []) or [] if luid(r.get("n"))}
    if not per_process or max(per_process.values()) < 1.0:
        return {"renders_on": "unknown", "why": "no GPU memory attributed to this process"}
    mine = max(per_process, key=per_process.get)
    used = nvidia.get("used_mb")
    if used is None or not adapters:
        return {"renders_on": "unknown", "process_luid": mine, "why": "no nvidia-smi reading to identify the NVIDIA adapter"}
    nvidia_luid = min(adapters, key=lambda k: abs(adapters[k] - used))
    close = abs(adapters[nvidia_luid] - used) <= max(150.0, 0.2 * used)
    if not close:
        return {"renders_on": "unknown", "process_luid": mine, "why": "no adapter matches nvidia-smi memory.used"}
    return {"renders_on": "discrete" if mine == nvidia_luid else "other (not the NVIDIA GPU)", "process_luid": mine,
            "nvidia_luid": nvidia_luid, "process_mb": per_process[mine], "nvidia_used_mb": used,
            "method": "adapter LUID matched to nvidia-smi memory.used; heuristic"}


def capture_environment(gl_renderer: str = "", screen: dict | None = None, render_gpu: dict | None = None) -> dict:
    """Everything the plan asks a reference tier to record. Parts that fail say so."""
    adapters = _powershell("Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,DriverDate,"
                           "AdapterRAM,CurrentHorizontalResolution,CurrentVerticalResolution | ConvertTo-Json -Compress")
    try:
        parsed = json.loads(adapters)
        adapters = parsed if isinstance(parsed, list) else [parsed]
    except Exception:  # noqa: BLE001
        adapters = [{"raw": adapters}]
    plan = _run(["powercfg", "/getactivescheme"])
    busy = _powershell("Get-Process | Sort-Object CPU -Descending | Select-Object -First 6 "
                       "Name,Id,@{n='cpu_s';e={[math]::Round($_.CPU,1)}},@{n='ws_mb';e={[math]::Round($_.WorkingSet64/1MB)}}"
                       " | ConvertTo-Json -Compress")
    try:
        busy = json.loads(busy)
    except Exception:  # noqa: BLE001
        pass
    foamcad = _powershell("(Get-Process FoamCAD -ErrorAction SilentlyContinue | Measure-Object).Count")
    renderer_class = classify_gpu(gl_renderer)
    if renderer_class == "unknown" and render_gpu and render_gpu.get("renders_on") == "discrete":
        renderer_class = "discrete"  # from the GPU-memory attribution, not from GL_RENDERER
    names = [str(a.get("Name", "")) for a in adapters if isinstance(a, dict)]
    return {
        "gl_renderer": gl_renderer or "unavailable (not measured inside the GUI)",
        "gl_renderer_class": renderer_class,
        "render_gpu_attribution": render_gpu or {},
        "nvidia_smi": nvidia_smi(),
        "reference_tier": renderer_class == "discrete",
        "tier_note": ("discrete GPU renders: reference tier" if renderer_class == "discrete" else
                      "NOT the reference tier (render GPU is %s); results are not a high-end/reference result"
                      % renderer_class),
        "adapters": adapters,
        "adapter_classes": {n: classify_gpu(n) for n in names},
        "power_plan": plan,
        "screen": screen or {},
        "ram": ram_mb(),
        "cpu_load_percent_before": cpu_load_percent(1.0),
        "busiest_processes": busy,
        "foamcad_processes_running": foamcad,
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
    }


def candidate_sha(repo: str | Path | None = None) -> str:
    repo = repo or Path(__file__).resolve().parents[3]
    return _run(["git", "-C", str(repo), "rev-parse", "HEAD"]) or "unknown"


# --------------------------------------------------------------------------- recorder

@dataclass
class Recorder:
    """Raw samples per budget id, plus free-form context. ``record()`` produces the JSON."""

    samples: dict = field(default_factory=dict)
    context: dict = field(default_factory=dict)
    reasons: dict = field(default_factory=dict)  # id -> why it could not be measured
    extras: dict = field(default_factory=dict)  # un-budgeted measurements (triangles, memory, ...)

    def add(self, budget_id: str, values, **context):
        if budget_id not in BY_ID:
            raise KeyError(budget_id)
        if isinstance(values, (int, float)):
            values = [values]
        self.samples.setdefault(budget_id, []).extend(float(v) for v in values)
        if context:
            self.context.setdefault(budget_id, {}).update(context)

    def not_measured(self, budget_id: str, reason: str):
        if budget_id not in BY_ID:
            raise KeyError(budget_id)
        self.reasons[budget_id] = reason

    def to_state(self) -> dict:
        """The raw samples and context, so a later run (another GUI session) can add to them."""
        return {"samples": self.samples, "context": self.context, "reasons": self.reasons, "extras": self.extras}

    def merge_state(self, state: dict) -> None:
        """Add another run's raw state: samples concatenate, list-valued context concatenates, the rest is kept."""
        for key, values in state.get("samples", {}).items():
            self.samples.setdefault(key, []).extend(values)
        for key, ctx in state.get("context", {}).items():
            mine = self.context.setdefault(key, {})
            for name, value in ctx.items():
                if isinstance(value, list) and isinstance(mine.get(name), list):
                    mine[name] = mine[name] + value
                else:
                    mine[name] = value
        for key, reason in state.get("reasons", {}).items():
            self.reasons.setdefault(key, reason)
        for key, value in state.get("extras", {}).items():
            self.extras.setdefault(key, value)

    def record(self, environment: dict | None = None, sha: str = "") -> dict:
        metrics = {}
        for budget in BUDGETS:
            samples = self.samples.get(budget.id, [])
            verdict, value = judge(budget, samples)
            if not samples and budget.id in self.reasons:
                verdict = NOT_MEASURED  # a reason with no samples: never a pass
            row = {"metric": budget.metric, "stat": budget.stat, "op": budget.op, "limit": budget.limit,
                   "unit": budget.unit, "plan": budget.plan, "gated": budget.gated, "n": len(samples),
                   "value": None if value is None else round(value, 3), "verdict": verdict,
                   "samples": [round(s, 3) for s in samples]}
            if budget.id in self.context:
                row["context"] = self.context[budget.id]
            if budget.id in self.reasons:
                row["reason"] = self.reasons[budget.id]
            metrics[budget.id] = row
        return {"schema": SCHEMA, "candidate_sha": sha or candidate_sha(), "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "environment": environment or {}, "metrics": metrics, "extras": self.extras, "gate": gate(metrics)}


def gate(metrics: dict) -> dict:
    """M4 gate verdict: met only when every gated budget is PASS. Anything else is not met."""
    gated = {k: v for k, v in metrics.items() if v.get("gated")}
    counts = {}
    for row in gated.values():
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    failing = sorted(k for k, v in gated.items() if v["verdict"] in NOT_PASSING)
    unmet = [k for k in failing]
    return {"met": not failing, "counts": counts, "not_passing": unmet,
            "note": "met only if every gated budget is PASS; MISS, INSUFFICIENT and NOT_MEASURED all count as not met"}


def regression(history: list[dict], current: dict, ids=None, threshold: float = 0.10, runs: int = 5) -> dict:
    """Median of each metric's value over *history* (earlier records) vs *current*.

    The plan asks for an investigation of a >10% median slowdown over >= 5 runs. Fewer than *runs*
    earlier records is INSUFFICIENT, never a clean bill.
    """
    out = {}
    for budget_id in ids or [b.id for b in BUDGETS if b.op == "<="]:
        earlier = [r["metrics"][budget_id]["value"] for r in history
                   if budget_id in r.get("metrics", {}) and r["metrics"][budget_id].get("value") is not None]
        now = current["metrics"].get(budget_id, {}).get("value")
        if now is None:
            continue
        if len(earlier) < runs:
            out[budget_id] = {"verdict": INSUFFICIENT, "runs": len(earlier), "now": now}
            continue
        base = statistics.median(earlier)
        slowdown = (now - base) / base if base else 0.0
        out[budget_id] = {"verdict": "INVESTIGATE" if slowdown > threshold else PASS, "median": round(base, 3),
                          "now": now, "slowdown": round(slowdown, 3), "runs": len(earlier)}
    return out


# --------------------------------------------------------------------------- rendering

def render_table() -> str:
    lines = ["| ID | Metric | Statistic | Budget | Plan wording | Min samples | Gated |", "|---|---|---|---|---|---|---|"]
    for b in BUDGETS:
        budget = "report only" if b.op == "none" else "%s %g %s" % (b.op, b.limit, b.unit)
        lines.append("| %s | %s | %s | %s | %s | %d | %s |" % (b.id, b.metric, b.stat, budget, b.plan, b.min_samples,
                                                            "yes" if b.gated else "no"))
    return "\n".join(lines)


def render_markdown(record: dict) -> str:
    env = record.get("environment", {})
    lines = ["# Budget record", "", "Candidate: `%s`  Created: %s" % (record.get("candidate_sha"), record.get("created")),
             "", "Tier: %s" % env.get("tier_note", "unknown"), "",
             "| ID | Metric | Value | Budget | n | Verdict |", "|---|---|---|---|---|---|"]
    for key, row in record["metrics"].items():
        budget = "report only" if row["op"] == "none" else "%s %g %s" % (row["op"], row["limit"], row["unit"])
        value = "-" if row["value"] is None else "%g %s" % (row["value"], row["unit"])
        lines.append("| %s | %s | %s | %s | %d | **%s** |" % (key, row["metric"], value, budget, row["n"], row["verdict"]))
        if row.get("reason"):
            lines.append("|  |  | %s |  |  |  |" % row["reason"].replace("|", "/"))
    g = record.get("gate", {})
    lines += ["", "M4 gate: **%s** (%s)" % ("MET" if g.get("met") else "NOT MET", g.get("counts"))]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--table", action="store_true", help="print the budget table")
    parser.add_argument("--render", metavar="RECORD", help="render a budget record JSON as markdown")
    parser.add_argument("--env", action="store_true", help="capture and print the environment record")
    args = parser.parse_args(argv)
    if args.table:
        print(render_table())
    elif args.render:
        print(render_markdown(json.loads(Path(args.render).read_text(encoding="utf-8"))))
    elif args.env:
        print(json.dumps(capture_environment(), indent=1))
    else:
        parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
