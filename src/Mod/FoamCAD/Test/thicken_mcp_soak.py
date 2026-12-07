# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-319: the 450-cycle CAD.SURFACE.THICKEN soak through the real stdio MCP server.

Port of the THICKEN wave-2 lane E soak (Plan/artifacts/thicken-w2-20261013/fix-round-2/mcp-soak: lane_e_mcp.soak
plus the watch2.py exit-code / commit-headroom watcher) to this tree's server and harness (mcp_batch_matrix_check).
BUG-319: in the red 300-cycle run the server died silently near cycle 256 (empty server.log, no traceback), likely
while the machine was out of commit; not reproduced in 2 later runs. Long and heavy, so it is not a *_check.py and
run_checks never runs it. Run it alone on a quiet machine (ERE-3), from the source root (foamcad-src):

    build\\release\\bin\\FoamCADCmd.exe src\\Mod\\FoamCAD\\Test\\thicken_mcp_soak.py

Environment: FOAMCAD_SOAK_CYCLES (default 450), FOAMCAD_SOAK_EVERY (sample period, default 10), FOAMCAD_SOAK_OUT
(output folder, default a new temp folder). Writes soak.json there and prints one line per sample.

Per cycle: one THICKEN of an open B-spline patch (offsets (1, 0), (1, 1), (2, -0.5), (1, 0.5) reversed in turn), one
DOC.HISTORY.UNDO, then the object list must equal the fixture's. Every sample reads the server's private bytes and
handle count and the system commit headroom; a server exit is recorded with its code, cycle and the headroom.

PASS (all of): every cycle ran and the server is alive at the end (the BUG-319 bar); every thicken and undo
committed and left the fixture's objects; handle growth after the warm-up <= 20; private growth after the warm-up
<= 0.15 MB per cycle over the last third of the run (cycles 300-449 of 450), as the Theil-Sen slope (median of the
pairwise slopes, so one sample taken while the heap gave memory back does not decide it). The old bar was 25 MB over
100 cycles; the 2026-10-13 green build grew 14.5 MB over 100 cycles and 26.9 MB over 280 (0.096 MB/cycle, the
session history the server keeps by design), the red build 0.36-0.39.

Lead ruling 2026-12-04 (PLAN-027 step 13, lane G run 3): allocator commit that levels off is not a leak. On idle
ERE-3 the server's live heap stayed flat while its committed heap rose and then levelled (NT heap fragmentation in
native code; mimalloc for the server's Python did not change it): the slope fell from 0.20 MB/cycle over cycles
10-300 to 0.07 over 300-449. So the late third is judged; the slope from the warm-up to cycle 300 (the old
300-cycle figure) is reported as a [NOTE] and does not decide.
"""
import ctypes
import json
import os
import sys
import time
from ctypes import wintypes

VARIANTS = [("1/0", {"offset1": 1.0}), ("1/1", {"offset1": 1.0, "offset2": 1.0}),
            ("2/-0.5", {"offset1": 2.0, "offset2": -0.5}), ("rev 1/0.5", {"offset1": 1.0, "offset2": 0.5, "reverse": True})]
WARM_CYCLE = 10
HANDLE_LIMIT = 20
GROWTH_MB_PER_CYCLE = 0.15
#: BUG-319: the judged slope runs over the last third of the cycles done; the early slope ends at this cycle.
EARLY_END_CYCLE = 300


class _Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD), ("ullTotalPhys", ctypes.c_uint64),
                ("ullAvailPhys", ctypes.c_uint64), ("ullTotalPageFile", ctypes.c_uint64),
                ("ullAvailPageFile", ctypes.c_uint64), ("ullTotalVirtual", ctypes.c_uint64),
                ("ullAvailVirtual", ctypes.c_uint64), ("ullAvailExtendedVirtual", ctypes.c_uint64)]


def proc_stats(pid):
    """Private MB, working set MB and handle count of a process; None when it cannot be opened."""
    kernel, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
    handle = kernel.OpenProcess(0x0400 | 0x0010, False, pid)
    if not handle:
        return None
    try:
        counters, count = _Counters(), wintypes.DWORD()
        counters.cb = ctypes.sizeof(counters)
        if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return None
        kernel.GetProcessHandleCount(handle, ctypes.byref(count))
        return {"private_mb": round(counters.PrivateUsage / 1e6, 2), "working_set_mb": round(counters.WorkingSetSize / 1e6, 2),
                "handles": count.value}
    finally:
        kernel.CloseHandle(handle)


def commit_headroom_gb():
    """System commit still available (page-file backed), in GB."""
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(status)
    ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(status))
    return round(status.ullAvailPageFile / 2**30, 2)


def theil_sen(points):
    """Median of the pairwise slopes of (x, y) points; 0.0 for fewer than two distinct x."""
    slopes = sorted((y2 - y1) / (x2 - x1) for i, (x1, y1) in enumerate(points) for x2, y2 in points[i + 1:] if x2 != x1)
    if not slopes:
        return 0.0
    mid = len(slopes) // 2
    return slopes[mid] if len(slopes) % 2 else (slopes[mid - 1] + slopes[mid]) / 2


def verdict(cycles, completed, alive, all_ok, readings):
    """The soak's result fields from its samples (each {"cycle", "private_mb", "handles", ...})."""
    rows = [r for r in readings if r.get("private_mb") is not None]
    warm = next((r for r in rows if r["cycle"] >= WARM_CYCLE), rows[0] if rows else None)
    last = rows[-1] if rows else None
    growth = round(last["private_mb"] - warm["private_mb"], 2) if warm else None
    handles = (last["handles"] - warm["handles"]) if warm else None
    judged = [r for r in rows if warm and r["cycle"] >= max(warm["cycle"], completed - completed // 3)]
    rate = round(theil_sen([(r["cycle"], r["private_mb"]) for r in judged]), 3)
    early = [r for r in rows if warm and warm["cycle"] <= r["cycle"] <= EARLY_END_CYCLE]
    early_rate = round(theil_sen([(r["cycle"], r["private_mb"]) for r in early]), 3)
    ok = (completed == cycles and alive and all_ok and handles is not None and handles <= HANDLE_LIMIT
          and len(judged) >= 3 and rate <= GROWTH_MB_PER_CYCLE)
    return {"cycles_asked": cycles, "cycles_done": completed, "server_alive_at_end": alive, "all_ok": all_ok,
            "private_growth_mb_after_warmup": growth, "growth_mb_per_cycle": rate,
            "judged_from_cycle": judged[0]["cycle"] if judged else None,
            "early_mb_per_cycle_to_%d" % EARLY_END_CYCLE: early_rate, "handle_growth_after_warmup": handles,
            "status": "PASS" if ok else "FAIL"}


def main(out, cycles, every):
    import queue

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import mcp_surface_ops_matrix_check as S  # purges foamcad and puts this tree's module first
    from foamcad.agent.job import JobStep

    B = S.B

    class SoakServer(B.Server):
        """B.Server that notices a dead server within seconds and keeps only the last replies."""

        calls = 0

        def rpc(self, method, params):
            SoakServer.calls += 1
            request = {"jsonrpc": "2.0", "id": SoakServer.calls, "method": method, "params": params}
            self.process.stdin.write(json.dumps(request) + "\n")
            self.process.stdin.flush()
            deadline = time.monotonic() + 600
            while True:
                try:
                    reply = json.loads(self.lines.get(timeout=5))
                    break
                except queue.Empty:
                    if self.process.poll() is not None:
                        raise RuntimeError("server exited with code %s (0x%X)" % (
                            self.process.returncode, self.process.returncode & 0xFFFFFFFF))
                    if time.monotonic() > deadline:
                        raise
            self.transcript.append({"request": request, "response": reply})
            del self.transcript[:-40]
            return reply

    def run(server, tag, ops):
        steps = [JobStep(op, params, step_id="s%d" % i) for i, (op, params) in enumerate(ops)]
        receipts = B.run_recipe(server, tag, steps, tag)
        return receipts, len(receipts) == len(ops) and all(S.Family.committed(r) for r in receipts)

    B.OUT = out
    out.mkdir(parents=True, exist_ok=True)
    record = {"cycles_asked": cycles, "variants": [v[0] for v in VARIANTS], "readings": [], "notes": [], "death": None}
    started = time.perf_counter()
    server = SoakServer("soak")
    completed, all_ok, headroom_min = 0, True, commit_headroom_gb()
    try:
        _receipts, ok = run(server, "fixture", S.patch("Patch", 0, 60))
        base = server.snapshot()[2]
        record["fixture_objects"] = sorted(base)
        if not ok:
            raise RuntimeError("the patch fixture did not commit")
        for cycle in range(cycles):
            label, offsets = VARIANTS[cycle % len(VARIANTS)]
            params = {k: (v if isinstance(v, bool) else S.mm(v)) for k, v in offsets.items()}
            made, ok_make = run(server, "t%d" % cycle, [("CAD.SURFACE.THICKEN", dict(name="S%d" % cycle, source="Patch", **params))])
            undone, ok_undo = run(server, "u%d" % cycle, [("DOC.HISTORY.UNDO", {})])
            objects = server.snapshot()[2]
            same = sorted(objects) == sorted(base)
            if not (ok_make and ok_undo and same) and len(record["notes"]) < 20:
                record["notes"].append({"cycle": cycle, "variant": label, "thicken": ok_make, "undo": ok_undo,
                                        "objects": sorted(objects), "receipt": S.Family.text((made or undone or [{}])[-1])[:400]})
            all_ok = all_ok and ok_make and ok_undo and same
            completed = cycle + 1
            if cycle % every == 0 or cycle == cycles - 1:
                headroom = commit_headroom_gb()
                headroom_min = min(headroom_min, headroom)
                row = dict({"cycle": cycle, "variant": label, "seconds": round(time.perf_counter() - started, 1),
                            "commit_headroom_gb": headroom}, **(proc_stats(server.process.pid) or {}))
                record["readings"].append(row)
                print("SOAK cycle %d %s private %s MB handles %s commit headroom %.1f GB" % (
                    cycle, label, row.get("private_mb"), row.get("handles"), headroom), flush=True)
    except Exception as exc:  # a dead server or a crashed step ends the soak; it is recorded, not hidden
        code = server.process.poll()
        record["death"] = {"cycle": completed, "error": repr(exc)[:600], "exit_code": code,
                           "exit_code_hex": None if code is None else "0x%X" % (code & 0xFFFFFFFF),
                           "commit_headroom_gb": commit_headroom_gb()}
        print("SOAK stopped at cycle %d: %r (server exit %s)" % (completed, exc, code), flush=True)
    alive = server.process.poll() is None
    server.close()
    record.update(verdict(cycles, completed, alive, all_ok, record["readings"]))
    record.update({"seconds": round(time.perf_counter() - started, 1), "commit_headroom_min_gb": headroom_min,
                   "server_log_tail": (out / "soak" / "server.log").read_text(encoding="utf-8", errors="replace")[-2000:]})
    (out / "soak.json").write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
    print("[NOTE] early slope (warm-up to cycle %d): %s MB/cycle; not judged (lead ruling 2026-12-04)" % (
        EARLY_END_CYCLE, record["early_mb_per_cycle_to_%d" % EARLY_END_CYCLE]), flush=True)
    print("BUG-319 THICKEN MCP SOAK: %s, %d of %d cycles, growth %s MB, late slope %s MB/cycle from cycle %s (bar %s), "
          "handles %+d, all ok %s; %s" % (
        record["status"], completed, cycles, record["private_growth_mb_after_warmup"], record["growth_mb_per_cycle"],
        record["judged_from_cycle"], GROWTH_MB_PER_CYCLE, record["handle_growth_after_warmup"] or 0, all_ok,
        out / "soak.json"), flush=True)
    return record["status"] == "PASS"


if __name__ == "__main__" or globals().get("__spec__") is None or any(
        a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    import tempfile
    from pathlib import Path
    _out = os.environ.get("FOAMCAD_SOAK_OUT") or tempfile.mkdtemp(prefix="foamcad-thicken-soak-")
    sys.exit(0 if main(Path(_out), int(os.environ.get("FOAMCAD_SOAK_CYCLES", "450")),
                       int(os.environ.get("FOAMCAD_SOAK_EVERY", "10"))) else 1)
