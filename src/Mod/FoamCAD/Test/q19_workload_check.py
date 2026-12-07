# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q19 qualification: repeated-session workload on the airliner / Porsche 911 / quadcopter fixtures (CR-21).

Plan III.3 CR-21, III.7 Q19: "airliner/Porsche/quadcopter edit, heal, save, export and repeated-session
workload -> reproducible wall time / GUI stall / memory and correctness across edits; no new unexplained
memory growth".  This is the headless MEASUREMENT half; the GUI-stall half is q19_workload_gui_check.py.

One repetition of the fixed workload, per fixture, on a freshly opened document and a fresh facade session:

    open          FoamApp.openDocument(fixture .FCStd)              (quadcopter: built once from its STEP)
    session       Facade over the document (+ cad/prep/cfd/naming/publish handlers)
    edit          DIRECT.MOVE.BODY of the largest solid, +1 mm in X
    heal          PREP.HEAL of a copy of a mid-size solid carrying a 5e-5 mm chamfer
    save          DOC.SAVE_AS (overwrite) to the work folder
    export_step   DOC.EXPORT.STEP (whole model unless Q19_EXPORT=subset)
    undo          DOC.HISTORY.UNDO twice (heal, then edit)
    reopen        FoamApp.openDocument of the file that was saved (the edit and the heal must be in it)
    close         closeDocument x2 + gc

Per repetition it records wall time of every step, current working set and private bytes after the close,
and correctness numbers (solid count, summed volume, validity, displacement, heal deviation, STEP size /
solid count, undo restoration).  Across repetitions:

  * RSS growth: slope, per repetition, of the post-close TRIMMED working set and TRIMMED private bytes over
    the LAST HALF of the repetitions (after two warm-up repetitions), relative to the warm-up level.  PASS bar:
    < 5 %.  "Trimmed" = gc.collect + CRT _heapmin + HeapCompact of every process heap, so
    free-but-retained allocator pages are returned where the allocator can; raw (untrimmed) series are recorded next to them.  The bar itself is unchanged.
  * bounded growth: the trimmed series must decelerate (last-third slope <= 75 % of the early slope); a leak
    stays linear.  Measured on the airliner over 30 repetitions the trimmed private bytes rise ~8 MiB/rep in
    repetitions 2..12 and ~1.4 MiB/rep in 17..30 (Plan/artifacts/parity-completion-20261020/waveA/Q19).
  * live memory: native heap blocks retained per repetition (budget = the known PREP.HEAL FixSmallFace retention
    plus headroom), live heap bytes and Python object growth.
  * correctness stable: every correctness number identical (volumes to 1e-9 relative) across repetitions.

Wall-time numbers are RECORDED (p50 / p95 / max, cold = repetition 1, warm = 2..N); no pass bar is invented.

Environment (all optional):
  Q19_FIXTURES  comma list of small,airliner,porsche,quadcopter   (default airliner; the quadcopter's whole-model STEP export alone is ~90-120 s per
                repetition, so it is opt-in)
  Q19_REPS      repetitions per fixture                      (default 26: two warm-up repetitions, then the 24 cycles the
                retention plateau rule needs; about 5-6 minutes on the airliner)
  Q19_OUT       path of the JSON result                      (default <FOAMCAD_CHECK_OUTPUT or tmp>/q19_workload.json)
  Q19_WORK      work folder for saved/exported files         (default a fresh temp folder)
  Q19_EXPORT    all | subset | first                         (default first: whole model on repetition 1 only,
                the edited + healed objects afterwards -- a whole-airliner STEP is ~140 s per repetition)

LIMITS (stated, not hidden): "cold" is the first repetition in a fresh process, not a cold OS file cache;
RSS is Windows working set / private bytes of this process, which includes OCCT heap that the allocator may
keep rather than return, so a flat series is the evidence, a single value is not; GPU is not exercised
headless (see q19_workload_gui_check.py); the fixtures are read from the benchmark artifact folders and are
never written to.
"""

from __future__ import annotations

import ctypes
import gc
import hashlib
import json
import math
import os
import pickle
import shutil
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from q19_stats import PLATEAU_MIN_LATE_POINTS, allocator_series, decelerates, pymalloc_arenas, retention  # noqa: E402  BUG-2183/2482: the noise-aware retention verdict

import FoamApp  # noqa: E402
import Part  # noqa: E402

if os.environ.get("Q19_USE_SRC") == "1":  # explicit: measure the source tree (recorded in the result)
    sys.path.insert(0, str(_HERE))
try:  # default: measure the BUILD (FoamCAD's own module path), not a source tree other people are editing
    import foamcad  # noqa: F401, E402
except ImportError:
    sys.path.insert(0, str(_HERE))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.naming.handlers import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.publish.handlers import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

ARTIFACTS = Path(os.environ.get("FOAMCAD_PLAN_ARTIFACTS", r"N:\FoamCAD\Plan\artifacts"))
FIXTURES = {
    "airliner": ARTIFACTS / "airliner-benchmark-20260930" / "output" / "FoamCAD_Airliner_Benchmark.FCStd",
    "porsche": ARTIFACTS / "porsche911-benchmark-20260930" / "output" / "P911_normalized.FCStd",
    "quadcopter": ARTIFACTS / "quadcopter-benchmark-20260930" / "output" / "quadcopter_assembly.step",
    # PLAN-015 N9-07: the small fixture of the retention campaign, generated once (see ensure_small_fixture)
    "small": ARTIFACTS / "plan015-W1-20261022" / "N9-07" / "small_fixture.FCStd",
}
STEPS = ("open", "session", "edit", "heal", "save", "export_step", "undo", "close", "reopen")
RSS_GROWTH_BAR = 0.05
# Live native heap blocks retained per repetition after warm-up.  The airliner workload's PREP.HEAL leaves ~1,780
# blocks behind (FoamCAD's Part.ShapeFix.FixSmallFace wrapper, BUG-670; every other step: < 10); the budget is that
# known retention plus headroom, so a NEW leak shows up here while the known one does not mask it.
LIVE_BLOCKS_PER_REP_BUDGET = 2500
DECELERATION_MAX = 0.75
MOVE_MM = 1.0
# PLAN-015 N9-07 (Q19_EXTENDED=1): per cycle also revisions, configurations, previews, a drawing and a cancelled
# transaction, plus handle / thread / child-process counters, and the section 12.3 verdict in MiB per cycle.
EXTENDED = os.environ.get("Q19_EXTENDED") == "1"
FIT_MIB_PER_CYCLE_BAR = 0.5
TOTAL_GROWTH_BAR = 0.05
TRACE_PY = os.environ.get("Q19_TRACE_PY") == "1"  # tracemalloc diff of the Python-object growth, from cycle 4 to the end
PREVIEW_EVERY = int(os.environ.get("Q19_PREVIEW_EVERY", "5"))
AMD_MB_PER_CLOSED_VIEW = 1.2  # declared driver allowance (PLAN-015 1.2); headless runs open no 3D view

_failures: list[str] = []
_passes = [0]


def check(name: str, ok: bool, detail: str = "") -> None:
    detail = detail if len(detail) <= 240 else detail[:240] + "..."
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)
    if ok:
        _passes[0] += 1
    else:
        _failures.append(name)


# ------------------------------------------------------------------ memory


class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def memory() -> dict:
    """Working set, peak working set and private bytes of this process, in MiB."""
    counters = _PMC()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return {"rss_mib": None, "peak_rss_mib": None, "private_mib": None}
    mib = 1024.0 * 1024.0
    return {"rss_mib": counters.WorkingSetSize / mib, "peak_rss_mib": counters.PeakWorkingSetSize / mib,
            "private_mib": counters.PagefileUsage / mib}


def heap_profile() -> dict:
    """Where the committed memory is, in MiB: live (busy) bytes and free-but-committed bytes of the process
    heaps (HeapWalk), and committed bytes by region type (VirtualQuery).  Separates 'something still holds
    this' (busy grows) from 'the allocator keeps it' (busy flat, free grows).  Test/_heapblocks.py."""
    try:
        import _heapblocks  # noqa: PLC0415

        heaps = _heapblocks.heaps()
        regions = _heapblocks.regions()
    except Exception as exc:  # noqa: BLE001 - diagnostics only
        return {"error": repr(exc)}
    arenas = pymalloc_arenas()  # BUG-2482: pymalloc arenas are private bytes HeapWalk does not see
    return {"py_blocks": sys.getallocatedblocks(), "py_arenas": arenas[0] if arenas else None,
            "py_arena_mib": arenas[1] if arenas else None, "py_allocator": arenas[2] if arenas else None,
            "heap_busy_mib": sum(h[1] for h in heaps), "heap_free_mib": sum(h[2] for h in heaps),
            "heap_busy_blocks": sum(h[3] for h in heaps), "committed_private_mib": regions.get("private"),
            "committed_mapped_mib": regions.get("mapped"), "committed_image_mib": regions.get("image")}


def trim_heap() -> None:
    """Give back what the allocators hold but the program no longer uses, so the next memory() reads live data.

    gc.collect (Python objects, dropping document wrappers), the CRT heap (_heapmin: OCCT allocates through
    malloc) and every Win32 process heap (HeapCompact).
    No EmptyWorkingSet: it would report ~2 MiB whatever the program holds, which measures nothing.
    """
    gc.collect()
    gc.collect()
    try:
        ctypes.cdll.msvcrt._heapmin()
    except (OSError, AttributeError):
        pass
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetProcessHeaps.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        count = kernel.GetProcessHeaps(0, None)
        heaps = (wintypes.HANDLE * max(count, 1))()
        count = min(kernel.GetProcessHeaps(count, heaps), len(heaps))
        kernel.HeapCompact.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        class _OptimizeResources(ctypes.Structure):  # HEAP_OPTIMIZE_RESOURCES_INFORMATION
            _fields_ = [("Version", wintypes.DWORD), ("Flags", wintypes.DWORD)]

        kernel.HeapSetInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
        optimize = _OptimizeResources(1, 0)  # Windows 8.1+: decommit the heap's unused low-fragmentation segments
        for i in range(count):
            kernel.HeapCompact(heaps[i], 0)
            kernel.HeapSetInformation(heaps[i], 3, ctypes.byref(optimize), ctypes.sizeof(optimize))  # HeapOptimizeResources
    except (OSError, AttributeError):
        pass


def os_counters() -> dict:
    """PLAN-015 N9-07: GDI / USER objects, kernel handles, threads and child processes of this process.

    GetGuiResources(0)=GDI, (1)=USER; GetProcessHandleCount; Toolhelp snapshots count this process's threads and
    its direct child processes (a worker the product started and did not reap shows up here)."""
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        user = ctypes.WinDLL("user32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        proc = kernel.GetCurrentProcess()
        user.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        user.GetGuiResources.restype = wintypes.DWORD
        count = wintypes.DWORD(0)
        kernel.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.GetProcessHandleCount(proc, ctypes.byref(count))
        out = {"gdi": int(user.GetGuiResources(proc, 0)), "user": int(user.GetGuiResources(proc, 1)),
               "handles": int(count.value)}

        class _THREAD(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
                        ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", ctypes.c_long),
                        ("tpDeltaPri", ctypes.c_long), ("dwFlags", wintypes.DWORD)]

        class _PROC(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_char * 260)]

        kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        pid = os.getpid()
        threads = children = 0
        snap = kernel.CreateToolhelp32Snapshot(0x4, 0)  # TH32CS_SNAPTHREAD
        entry = _THREAD()
        entry.dwSize = ctypes.sizeof(entry)
        ok = kernel.Thread32First(snap, ctypes.byref(entry))
        while ok:
            threads += entry.th32OwnerProcessID == pid
            ok = kernel.Thread32Next(snap, ctypes.byref(entry))
        kernel.CloseHandle(snap)
        snap = kernel.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        pentry = _PROC()
        pentry.dwSize = ctypes.sizeof(pentry)
        ok = kernel.Process32First(snap, ctypes.byref(pentry))
        while ok:
            children += pentry.th32ParentProcessID == pid
            ok = kernel.Process32Next(snap, ctypes.byref(pentry))
        kernel.CloseHandle(snap)
        out.update({"threads": threads, "child_processes": children})
        return out
    except Exception as exc:  # noqa: BLE001 - diagnostics only
        return {"error": repr(exc)}


# ------------------------------------------------------------------ statistics


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile (no interpolation: with a handful of repetitions it must be an observed value)."""
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100.0 * len(ordered)))
    return ordered[rank - 1]


def summary(values: list[float]) -> dict:
    return {"n": len(values), "p50": percentile(values, 50), "p95": percentile(values, 95), "max": max(values),
            "min": min(values)} if values else {"n": 0}


def slope(ys: list[float]) -> float:
    """Least-squares slope of ys against 0..n-1."""
    n = len(ys)
    if n < 2:
        return 0.0
    mx, my = (n - 1) / 2.0, sum(ys) / n
    den = sum((i - mx) ** 2 for i in range(n))
    return sum((i - mx) * (y - my) for i, y in enumerate(ys)) / den


# ------------------------------------------------------------------ environment


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _tree_digest(root: Path, suffixes=(".py", ".csv", ".json", ".ui", ".svg")) -> tuple[str, int]:
    h = hashlib.sha256()
    count = 0
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix in suffixes and "__pycache__" not in path.parts and "Test" not in path.parts \
                and "Distribution" not in path.parts:
            h.update(path.relative_to(root).as_posix().encode())
            h.update(_sha256(path).encode())
            count += 1
    return h.hexdigest(), count


def _powershell(command: str) -> str:
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                             capture_output=True, text=True, timeout=60).stdout
        return " | ".join(line.strip() for line in out.splitlines() if line.strip())
    except Exception as exc:  # noqa: BLE001 - recorded, never fatal
        return f"unavailable: {exc!r}"


def environment_digest():
    try:
        manifest = Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD" / ".build_manifest.json"
        return json.loads(manifest.read_text("utf-8")).get("tree_digest")
    except (OSError, ValueError):
        return None


def environment() -> dict:
    info: dict = {"python": sys.version.split()[0], "platform": sys.platform}
    version = FoamApp.Version()
    info["core"] = ".".join(str(x) for x in version[:3]) + " " + str(version[3])
    info["occt"] = str(getattr(Part, "OCC_VERSION", None) or getattr(Part, "OCC_VERSION_STRING", None) or "unknown")
    try:
        from PySide6 import QtCore  # noqa: PLC0415

        info["qt"] = QtCore.qVersion()
    except Exception as exc:  # noqa: BLE001
        info["qt"] = f"unavailable: {exc!r}"
    module = Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD"
    manifest = module / ".build_manifest.json"
    try:
        loaded = json.loads(manifest.read_text("utf-8"))
        info["build_manifest_tree_digest"] = loaded.get("tree_digest")
        info["build_manifest_identical_to_src"] = loaded.get("identical_to_src")
    except (OSError, ValueError):
        info["build_manifest_tree_digest"] = None
        info["build_manifest_identical_to_src"] = None
    import foamcad as _foamcad  # noqa: PLC0415

    info["foamcad_imported_from"] = str(Path(_foamcad.__file__).resolve().parent)
    info["module_dir"] = str(module)
    info["build_module_tree_sha256"], info["build_module_files"] = _tree_digest(module)
    source = _HERE
    info["source_tree_sha256"], info["source_files"] = _tree_digest(source)
    info["source_matches_build"] = info["source_tree_sha256"] == info["build_module_tree_sha256"]
    try:
        info["git_head"] = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True,
                                          text=True, timeout=30).stdout.strip()
    except Exception:  # noqa: BLE001
        info["git_head"] = ""
    info["cpu"] = _powershell("(Get-CimInstance Win32_Processor | Select-Object -ExpandProperty Name) -join ' ; '")
    info["gpu"] = _powershell("(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name) -join ' ; '")
    info["ram_gib"] = _powershell("[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB,1)")
    info["fixtures"] = {name: {"path": str(path), "sha256": _sha256(path) if path.is_file() else None,
                               "bytes": path.stat().st_size if path.is_file() else None}
                        for name, path in FIXTURES.items()}
    return info


# ------------------------------------------------------------------ the workload


class Session:
    def __init__(self, doc):
        self.doc = doc
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=doc)
        for register in (register_cad, register_direct, register_prep, register_cfd, register_naming, register_publish):
            register(self.facade)
        if EXTENDED:  # PARAM.CONFIG.* for the configurations step
            from foamcad.param import register_all as register_param  # noqa: PLC0415
            register_param(self.facade)
        self._n = 0

    def run(self, command_id, mode=ExecutionMode.EXECUTE, **params):
        self._n += 1
        return self.facade.execute(Command(
            command_id=command_id, actor=Actor.USER, source=Source.GUI,
            expected_revision=self.graph.head, mode=mode,
            idempotency_key=f"q19-{self._n}", params=params))


def solids_of(doc) -> list:
    """Top-level objects that carry solids (consumed operands and hidden helper bodies are included: the
    count is a stable fingerprint of the file, not a statement about what is visible)."""
    return [o for o in doc.Objects if hasattr(o, "Shape") and hasattr(o, "Placement")
            and not o.Shape.isNull() and o.Shape.Solids]


def fingerprint(doc) -> dict:
    solids = solids_of(doc)
    return {"objects": len(doc.Objects), "solid_objects": len(solids),
            "volume_mm3": sum(o.Shape.Volume for o in solids)}


def validity(doc, limit: int = 40) -> dict:
    """isValid() of the `limit` largest solids (all of them for the small fixtures)."""
    solids = sorted(solids_of(doc), key=lambda o: (-o.Shape.Volume, o.Name))[:limit]
    return {"checked": len(solids), "invalid": sum(1 for o in solids if not o.Shape.isValid())}


def pick_targets(doc) -> tuple:
    """Deterministic: edit target = largest solid object; heal source = largest solid with 6..150 faces."""
    solids = sorted(solids_of(doc), key=lambda o: (-o.Shape.Volume, o.Name))
    edit = solids[0]
    sources = [o for o in solids if 6 <= len(o.Shape.Faces) <= 150 and o.Name != edit.Name]
    return edit, sources


def chipped_copy(doc, sources):
    """A copy of the first of `sources` that takes one 5e-5 mm chamfer: the real heal defect PREP.HEAL needs
    (see fc5_prepare_check).  Returns (copy, source)."""
    for source in sources:
        copy = _chip(doc, source)
        if copy is not None:
            return copy, source
    raise RuntimeError("no solid with a chamferable planar line edge among " + str([o.Name for o in sources[:10]]))


def _chip(doc, source):
    shape = source.Shape
    for edge in shape.Edges:
        if type(edge.Curve).__name__ != "Line":
            continue
        faces = shape.ancestorsOfType(edge, Part.Face)
        if not all(type(f.Surface).__name__ == "Plane" for f in faces):
            continue
        try:
            chipped = shape.makeChamfer(5e-5, [edge])
        except Exception:  # noqa: BLE001 - try the next edge
            continue
        obj = doc.addObject("Part::Feature", "Q19Dirty")
        obj.Shape = chipped
        doc.recompute()
        return obj
    return None


def bbox_x(obj) -> float:
    return obj.Shape.BoundBox.XMin


_STEP_RSS: dict = {}


def timed(times: dict, step: str, fn):
    start = time.perf_counter()
    try:
        return fn()
    finally:
        times[step] = time.perf_counter() - start
        _STEP_RSS[step] = memory()["rss_mib"]


def ensure_small_fixture(path: Path) -> None:
    """A deterministic 18-solid part model (boxes, cylinders, cones, spheres, a few fused): the 'small' fixture.
    Written once; later runs reuse the file so every cycle opens the same bytes."""
    if path.is_file():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = FoamApp.newDocument("Q19SmallBuild")
    for i in range(18):
        kind = i % 4
        if kind == 0:
            shape = Part.makeBox(10 + i, 12 + i, 8 + i)
        elif kind == 1:
            shape = Part.makeCylinder(4 + i * 0.3, 15 + i)
        elif kind == 2:
            shape = Part.makeCone(5 + i * 0.2, 2, 14 + i)
        else:
            shape = Part.makeBox(9 + i, 9, 9).fuse(Part.makeCylinder(3, 20 + i))
        shape.translate(FoamApp.Vector(i * 60, (i % 3) * 50, 0))
        obj = doc.addObject("Part::Feature", f"Small{i:02d}")
        obj.Shape = shape
    doc.recompute()
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)


def fixture_fcstd(name: str, work: Path) -> tuple[Path, float | None]:
    """The .FCStd to open.  The quadcopter only exists as a STEP assembly: build its FCStd once (timed
    separately, not part of the per-repetition workload) and reuse it for every repetition."""
    path = FIXTURES[name]
    if path.suffix.lower() == ".fcstd":
        return path, None
    target = work / f"{name}_fixture.FCStd"
    start = time.perf_counter()
    doc = FoamApp.newDocument("Q19Build")
    session = Session(doc)
    result = session.run("DOC.IMPORT.STEP", path=str(path))
    if not result.succeeded:
        raise RuntimeError(f"DOC.IMPORT.STEP failed: {result.message}")
    doc.saveAs(str(target))
    FoamApp.closeDocument(doc.Name)
    return target, time.perf_counter() - start


def extended_steps(doc, session, edit_name: str, small_name: str, times: dict, rep: int = 1) -> dict:
    """The cycle parts the plain workload leaves out (PLAN-015 N9-07): revisions, configurations, previews,
    drawings, cancellation.  Each is a try block that records ok / failure text, so a step that cannot run in this
    profile is reported as such instead of silently skipped; none of them is allowed to leave a new document."""
    out: dict = {}
    # previews and the cancelled edit use the mid-size copy (small_name): a preview of the airliner's largest body
    # tessellates the whole fuselage and exceeds 20 minutes, which is the preview cost, not retention.

    def step(name, fn):
        started = time.perf_counter()
        try:
            out[name] = fn()
        except Exception as exc:  # noqa: BLE001
            out[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        times["x_" + name] = time.perf_counter() - started
        print(f"      [extended] {name}: {times['x_' + name]:.2f}s {out[name]}", flush=True)

    def revisions():
        results = [session.run("DOC.REVISION.CREATE", label=f"q19-checkpoint-{i}") for i in range(3)]
        return {"ok": all(r.succeeded for r in results), "graph_revisions": len(list(session.graph._revisions))
                if hasattr(session.graph, "_revisions") else None, "message": "; ".join(r.message[:60] for r in results if not r.succeeded)}

    def configurations():
        name = f"q19cfg{session._n}"
        added = session.run("PARAM.CONFIG.ADD", name=name)
        active = session.run("PARAM.CONFIG.ACTIVATE", name=name) if added.succeeded else None
        removed = session.run("PARAM.CONFIG.DELETE", name=name) if added.succeeded else None
        ok = bool(added.succeeded and active.succeeded and removed.succeeded)
        return {"ok": ok, "message": "" if ok else "; ".join(r.message[:80] for r in (added, active, removed) if r is not None and not r.succeeded)}

    def previews():
        # PREVIEW_ONLY measures the command on a disposable clone of the whole document (~75 s on the airliner), so it
        # runs every Q19_PREVIEW_EVERY-th cycle; DRY_RUN runs every cycle.  Both must end CANCELLED / unchanged.
        body = doc.getObject(small_name)
        base = body.Placement.Base
        position = [Quantity(base.x + 2.0, "mm"), Quantity(base.y, "mm"), Quantity(base.z, "mm")]
        before = (body.Placement.Base.x, len(doc.Objects))
        modes = [ExecutionMode.DRY_RUN]
        if rep % PREVIEW_EVERY == 1 % PREVIEW_EVERY:
            modes.append(ExecutionMode.PREVIEW_ONLY)
        results = [session.run("DIRECT.MOVE.BODY", mode=mode, base=small_name, position=position) for mode in modes]
        unchanged = (doc.getObject(small_name).Placement.Base.x, len(doc.Objects)) == before
        statuses = [r.status.value for r in results]
        good = all(r.status.value in ("COMMITTED", "CANCELLED", "PLANNED") for r in results)
        return {"ok": bool(unchanged and good), "document_unchanged": unchanged, "modes": [m.value for m in modes],
                "statuses": statuses, "message": "; ".join(r.message[:60] for r in results if r.status.value not in ("COMMITTED", "CANCELLED", "PLANNED"))}

    def cancellation():
        # a started edit that is abandoned: native transaction aborted, the way Esc ends a tool
        body = doc.getObject(small_name)
        x0 = body.Placement.Base.x
        doc.openTransaction("q19-cancelled")
        body.Placement.Base = FoamApp.Vector(x0 + 3.0, body.Placement.Base.y, body.Placement.Base.z)
        doc.recompute()
        doc.abortTransaction()
        return {"ok": abs(doc.getObject(small_name).Placement.Base.x - x0) < 1e-9}

    def drawing():
        sheet = session.run("DRAWING.NEW_SHEET", name="Q19Sheet")
        if not sheet.succeeded:
            return {"ok": False, "message": sheet.message[:160]}
        page = sheet.created[0].identifier if sheet.created else "Q19Sheet"
        view = session.run("DRAWING.VIEW.BASE", sheet=page, source=[small_name], direction="front")
        removed = session.run("DRAWING.DELETE", objects=page)
        return {"ok": bool(view.succeeded and removed.succeeded), "message": (view.message if not view.succeeded else removed.message)[:160] if not (view.succeeded and removed.succeeded) else ""}

    for name, fn in (("revisions", revisions), ("configurations", configurations), ("previews", previews),
                     ("cancellation", cancellation), ("drawing", drawing)):
        step(name, fn)
    return out


def one_repetition(fixture: str, fcstd: Path, work: Path, export_mode: str, rep: int) -> dict:
    export_all = export_mode == "all" or (export_mode == "first" and rep == 1)
    times: dict = {}
    record: dict = {"rep": rep}
    doc = timed(times, "open", lambda: FoamApp.openDocument(str(fcstd)))
    record["open_fingerprint"] = fingerprint(doc)
    record["open_validity"] = validity(doc)
    session = timed(times, "session", lambda: Session(doc))
    edit, sources = pick_targets(doc)
    dirty, source = chipped_copy(doc, sources)
    record["targets"] = {"edit": edit.Name, "heal_source": source.Name}
    record["chip_volume_mm3"] = dirty.Shape.Volume
    edit_name = edit.Name
    x0, vol0, placement0 = bbox_x(edit), edit.Shape.Volume, FoamApp.Placement(edit.Placement)

    position = [Quantity(placement0.Base.x + MOVE_MM, "mm"), Quantity(placement0.Base.y, "mm"),
                Quantity(placement0.Base.z, "mm")]
    result = timed(times, "edit", lambda: session.run("DIRECT.MOVE.BODY", base=edit.Name, position=position))
    record["edit_ok"] = bool(result.succeeded)
    record["edit_message"] = "" if result.succeeded else result.message[:160]
    record["edit_displacement_mm"] = bbox_x(doc.getObject(edit.Name)) - x0
    record["edit_volume_rel_change"] = abs(doc.getObject(edit.Name).Shape.Volume - vol0) / max(vol0, 1e-12)

    result = timed(times, "heal", lambda: session.run("PREP.HEAL", target=dirty.Name, policy="declared_tolerance",
                                                      tolerance=Quantity(0.01, "mm")))
    record["heal_ok"] = bool(result.succeeded)
    record["heal_message"] = "" if result.succeeded else result.message[:160]
    healed = doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None
    record["healed_name"] = healed.Name if healed is not None else ""
    record["healed_valid"] = bool(healed is not None and healed.Shape.isValid())
    record["healed_volume_mm3"] = healed.Shape.Volume if healed is not None else None

    saved = work / f"{fixture}_rep{rep}.FCStd"
    result = timed(times, "save", lambda: session.run("DOC.SAVE_AS", path=str(saved), overwrite=True))
    record["save_ok"] = bool(result.succeeded)
    record["save_bytes"] = saved.stat().st_size if saved.is_file() else 0

    step = work / f"{fixture}_rep{rep}.step"
    params = {"path": str(step), "overwrite": True}
    if not export_all:
        params["objects"] = [edit.Name, record["healed_name"] or dirty.Name]
    result = timed(times, "export_step", lambda: session.run("DOC.EXPORT.STEP", **params))
    record["export_ok"] = bool(result.succeeded)
    record["export_whole_model"] = export_all
    record["export_message"] = "" if result.succeeded else result.message[:160]
    record["step_bytes"] = step.stat().st_size if step.is_file() else 0
    receipt = Path(str(step) + ".json")
    try:
        data = json.loads(receipt.read_text("utf-8")) if receipt.is_file() else {}
    except ValueError:
        data = {}
    record["step_objects"] = len(data.get("objects", [])) if isinstance(data.get("objects"), list) else None

    # After a save / export the head revision is one that "changed nothing", and the facade refuses
    # DOC.HISTORY.UNDO there on purpose (ADR-MCP-002): record that refusal, then undo the way Edit > Undo does
    # (the native document undo stack: one transaction each for the heal and the edit).
    refused = session.run("DOC.HISTORY.UNDO")
    record["facade_undo_after_save"] = {"succeeded": bool(refused.succeeded), "message": refused.message[:120]}

    def undo_twice():
        for _ in range(2):
            doc.undo()
        return [True, True] if doc.getObject(record["healed_name"]) is None else [False, False]

    record["undo_ok"] = timed(times, "undo", undo_twice)
    restored = doc.getObject(edit.Name)
    record["undo_displacement_mm"] = bbox_x(restored) - x0
    record["undo_healed_removed"] = doc.getObject(record["healed_name"]) is None if record["healed_name"] else None

    if EXTENDED:
        record["extended"] = extended_steps(doc, session, edit.Name, dirty.Name, times, rep)
        record["journal_entries"] = len(session.facade.journal) if hasattr(session.facade, "journal") else None

    # drop the session (facade, journal, graph) with the document so growth reflects what is retained
    holder = [session]
    if TRACE_PY:
        import weakref  # noqa: PLC0415
        try:
            record["_probe_refs"] = [weakref.ref(session.facade), weakref.ref(session.graph), weakref.ref(session.facade.journal)]
        except TypeError as exc:
            record["_probe_refs_error"] = repr(exc)
    del session

    def close_all():
        for name in list(FoamApp.listDocuments()):  # the undo/save path may swap the handle: close by name
            FoamApp.closeDocument(name)
        holder.clear()
        gc.collect()

    timed(times, "close", close_all)
    # the working document is closed first: openDocument() of a file that is already open returns that document
    def reopen():
        again = FoamApp.openDocument(str(saved))
        info = {"fingerprint": fingerprint(again), "edit_shift_mm": bbox_x(again.getObject(edit_name)) - x0,
                "healed_present": bool(record["healed_name"] and again.getObject(record["healed_name"]) is not None),
                "validity": validity(again)}
        FoamApp.closeDocument(again.Name)
        return info

    record["reopen"] = timed(times, "reopen", reopen)

    if TRACE_PY and "_probe_refs" in record:
        gc.collect()
        refs = record.pop("_probe_refs")
        alive = [r() for r in refs]
        record["facade_retained"] = [type(a).__name__ for a in alive if a is not None]
        if alive[0] is not None:
            chain = []
            for referrer in gc.get_referrers(alive[0]):
                if referrer is holder or type(referrer).__name__ == "frame":
                    continue
                chain.append(f"{type(referrer).__name__}:{str(referrer)[:100]}")
            record["facade_referrers"] = chain[:8]
            # follow the owners outward (depth 5): which module global / registry keeps this facade alive
            seen, frontier, paths = {id(alive[0])}, [(alive[0], type(alive[0]).__name__)], []
            for _depth in range(5):
                nxt = []
                for obj, path in frontier:
                    for referrer in gc.get_referrers(obj):
                        if id(referrer) in seen or type(referrer).__name__ in ("frame", "list_iterator") or referrer is frontier or referrer is alive:
                            continue
                        seen.add(id(referrer))
                        label = type(referrer).__name__
                        if isinstance(referrer, dict):
                            label += "{" + (str(referrer.get("__name__")) if "__name__" in referrer else ",".join(map(str, list(referrer)[:4]))) + "}"
                        elif hasattr(referrer, "__qualname__"):
                            label += "(" + referrer.__qualname__ + ")"
                        paths.append(path + " <- " + label)
                        nxt.append((referrer, path + " <- " + label))
                frontier = nxt[:60]
            record["facade_owner_paths"] = paths[:80]
        del alive
    record["times_s"] = times
    record["rss_after_step_mib"] = dict(_STEP_RSS)
    record["documents_left_open"] = len(FoamApp.listDocuments())
    record["memory_raw"] = memory()
    trim_heap()
    record["os_counters"] = os_counters()
    record["memory"] = memory()  # trimmed (see trim_heap)
    record["heap"] = heap_profile()
    return record


CORRECTNESS_KEYS = ("open_fingerprint.objects", "open_fingerprint.solid_objects", "open_fingerprint.volume_mm3",
                    "open_validity.checked", "open_validity.invalid", "targets.edit", "targets.heal_source",
                    "edit_ok", "heal_ok", "healed_valid", "save_ok", "export_ok",
                    "undo_ok", "undo_healed_removed", "facade_undo_after_save.succeeded", "documents_left_open", "reopen.fingerprint.objects",
                    "reopen.fingerprint.solid_objects", "reopen.healed_present", "reopen.validity.invalid")
CORRECTNESS_FLOATS = ("chip_volume_mm3", "healed_volume_mm3", "edit_displacement_mm", "undo_displacement_mm",
                      "reopen.edit_shift_mm", "reopen.fingerprint.volume_mm3")


def dig(record: dict, dotted: str):
    value = record
    for part in dotted.split("."):
        value = value[part]
    return value


def correctness_drift(records: list[dict]) -> list[str]:
    drift = []
    first = records[0]
    for key in CORRECTNESS_KEYS:
        values = [dig(r, key) for r in records]
        if any(v != values[0] for v in values):
            drift.append(f"{key}: {values}")
    for key in CORRECTNESS_FLOATS:
        values = [dig(r, key) for r in records]
        if any(v is None for v in values):
            if any(v is not None for v in values):
                drift.append(f"{key}: {values}")
            continue
        ref = values[0]
        if any(abs(v - ref) > 1e-9 * max(1.0, abs(ref)) for v in values):
            drift.append(f"{key}: {values}")
    return drift


def retention_verdict(name: str, records: list[dict], skip: int, result: dict, views_closed: int = 0) -> dict:
    """PLAN-015 section 12.3 retention verdict: fitted growth in MiB per cycle and as a fraction of the baseline,
    after subtracting the declared AMD per-closed-3D-view allowance (reported separately), plus the OS counters.

    A fitted slope above FIT_MIB_PER_CYCLE_BAR or total growth above TOTAL_GROWTH_BAR is FLAGGED.  A flag stands as
    a failure unless it carries a disposition that the same record supports: 'plateau' (q19_stats.retention, BUG-2482:
    enough cycles, a late slope under the bar, the series decelerates, the pymalloc arenas level off too; and live
    native heap blocks stay inside their budget).  Nothing is closed by a single pass."""
    allowance_mib = AMD_MB_PER_CLOSED_VIEW * views_closed / 1.048576
    verdict: dict = {"warmup_reps": skip, "cycles_fitted": len(records) - skip, "views_closed": views_closed,
                     "driver_allowance_total_mib": allowance_mib, "series": {}}
    cycles = len(records) - skip
    if cycles < 3:
        result["retention_verdict"] = verdict | {"note": "fewer than 3 post-warm-up cycles: no fit"}
        # BUG-2482: a run too short to judge is a failed run, said so -- never a pass, never read as a leak
        check(f"{name}: retention, memory and pymalloc arenas: not judged (too short) -- this run is insufficient, "
              f"which says nothing about a leak either way", False,
              f"{cycles} cycle(s) after {skip} warm-up; a verdict needs >= 3 (Q19_REPS >= {skip + 3})")
        return verdict
    per_cycle_allowance = allowance_mib / max(1, len(records))
    heap_ok = all("heap_busy_blocks" in r["heap"] for r in records)
    blocks_slope = slope([r["heap"]["heap_busy_blocks"] for r in records[skip:]]) if heap_ok else None
    arena_mib, allocator = allocator_series([r["heap"] for r in records[skip:]])  # BUG-4524: pymalloc or mimalloc
    if arena_mib:
        arena_fit = slope(arena_mib)
        verdict["series"][allocator] = {"first_mib": arena_mib[0], "last_mib": arena_mib[-1], "fit_mib_per_cycle": arena_fit}
        check(f"{name}: Python allocator ({allocator}) does not grow: fitted {arena_fit:+.3f} MiB/cycle (bar {FIT_MIB_PER_CYCLE_BAR}), {arena_mib[0]:.0f} -> {arena_mib[-1]:.0f} MiB",
              retention(arena_mib, FIT_MIB_PER_CYCLE_BAR, None)["ok"], str([round(a) for a in arena_mib[-6:]]))
    else:
        check(f"{name}: Python allocator memory: not judged (no pymalloc arena or mimalloc committed reading for every cycle) -- a measurement gap, not a leak finding",
              False, "sys._debugmallocstats gave neither table")
    for label, key in (("private bytes", "private_mib"), ("working set", "rss_mib")):
        ys = [r["memory"][key] - per_cycle_allowance * i for i, r in enumerate(records)][skip:]
        raw = [r["memory"][key] for r in records][skip:]
        baseline = ys[0]
        judged = retention(ys, FIT_MIB_PER_CYCLE_BAR, TOTAL_GROWTH_BAR, DECELERATION_MAX, arena_mib)
        fit, total, early, late, flagged = (judged[k] for k in ("fit", "total", "early", "late", "flagged"))
        blocks_ok = blocks_slope is None or blocks_slope <= LIVE_BLOCKS_PER_REP_BUDGET
        disposition = judged["disposition"] if blocks_ok or not flagged else ""
        why = judged["reason"] or ("" if blocks_ok else "live heap blocks over budget")
        verdict["series"][label] = {"fit_mib_per_cycle": fit, "raw_fit_mib_per_cycle": slope(raw),
                                    "total_growth_fraction": total, "early_slope": early, "late_slope": late,
                                    "flagged": flagged, "disposition": disposition, "baseline_mib": baseline,
                                    "reason": why}
        check(f"{name}: retention {label}: fitted {fit:+.3f} MiB/cycle (bar {FIT_MIB_PER_CYCLE_BAR}), total {total:+.2%} (bar {TOTAL_GROWTH_BAR:.0%}) over {cycles} cycles, driver allowance {allowance_mib:.1f} MiB",
              not flagged or bool(disposition), f"disposition={disposition or 'NONE'} early {early:+.2f} late {late:+.2f}" + (f" ({why})" if why else ""))
    counters = [r.get("os_counters", {}) for r in records]
    if all("error" not in c and "gdi" in c for c in counters):
        for key in ("gdi", "user", "handles", "threads"):
            ys = [c[key] for c in counters][skip:]
            fit = slope(ys)
            verdict["series"][key] = {"first": ys[0], "last": ys[-1], "fit_per_cycle": fit}
            check(f"{name}: {key} count does not grow (fit {fit:+.3f}/cycle, {ys[0]} -> {ys[-1]})",
                  fit <= 0.1 and ys[-1] - ys[0] <= max(5, 0.02 * ys[0]), f"{ys[:3]}..{ys[-3:]}")
        children = [c["child_processes"] for c in counters]
        verdict["series"]["child_processes"] = {"first": children[0], "last": children[-1], "max": max(children)}
        check(f"{name}: no orphan child process after the last cycle ({children[0]} -> {children[-1]})",
              children[-1] <= children[0], str(children[-5:]))
    else:
        check(f"{name}: OS counters available", False, str(counters[0]))
    if EXTENDED:
        journals = [r.get("journal_entries") for r in records]
        verdict["series"]["journal_entries_per_session"] = journals[:3]
    result["retention_verdict"] = verdict
    return verdict


def run_fixture(name: str, reps: int, work: Path, export_mode: str) -> dict:
    print(f"\nFIXTURE {name}: {reps} repetitions", flush=True)
    result: dict = {"fixture": name, "reps": reps}
    path = FIXTURES[name]
    if name == "small":
        ensure_small_fixture(path)
    check(f"{name}: fixture exists", path.is_file(), str(path))
    if not path.is_file():
        return result
    fcstd, build_s = fixture_fcstd(name, work)
    result["fixture_build_s"] = build_s
    result["memory_start"] = memory()
    records = []
    requested = reps
    budget_s = float(os.environ.get("Q19_BUDGET_S", "0") or 0)  # 0 = unlimited; run_checks kills a run at its own wall limit
    loop_start = time.time()
    for rep in range(1, reps + 1):
        if budget_s and records and time.time() - loop_start > budget_s:
            print(f"  [INFO] {name}: wall budget {budget_s:.0f}s used after {len(records)} of {requested} cycles: PARTIAL series", flush=True)
            break
        if TRACE_PY and rep == 4:
            import tracemalloc  # noqa: PLC0415
            tracemalloc.start(12)
            result["_trace_start"] = tracemalloc.take_snapshot()
        record = one_repetition(name, fcstd, work, export_mode, rep)
        # BUG-2475: kept as one pickled bytes object (over 512 bytes, so outside pymalloc). The record's ~57 small
        # objects, made while the document was open, otherwise each pinned a pymalloc arena of that peak: the check
        # itself grew arenas +1.6 per cycle while the product with no records kept stayed flat (INFRA cyc_b4_keep*).
        records.append(pickle.dumps(record))
        try:  # incremental: a run killed by its wrapper must still leave its measurements
            partial = Path(os.environ.get("Q19_OUT") or Path(tempfile.gettempdir()) / "q19_workload.json")
            partial.with_name(partial.stem + f"-{name}-partial.json").write_text(
                json.dumps({"fixture": name, "requested": requested, "records": [pickle.loads(r) for r in records]},
                           default=str), encoding="utf-8")
        except OSError:
            pass
        total = sum(record["times_s"].values())
        print(f"  rep {rep}: total {total:.2f}s  rss {record['memory_raw']['rss_mib']:.0f}->{record['memory']['rss_mib']:.0f} MiB  priv {record['memory_raw']['private_mib']:.0f}->{record['memory']['private_mib']:.0f} heap {record['heap']}  "
              + " ".join(f"{k}={v:.2f}" for k, v in record["times_s"].items()), flush=True)
        del record
    records = [pickle.loads(r) for r in records]
    result["records"] = records
    if TRACE_PY and "_trace_start" in result:
        import tracemalloc  # noqa: PLC0415
        gc.collect()
        diff = tracemalloc.take_snapshot().compare_to(result.pop("_trace_start"), "traceback")
        tracemalloc.stop()
        result["tracemalloc_top"] = [{"count_diff": d.count_diff, "size_diff_kib": round(d.size_diff / 1024, 1),
                                      "where": [str(f) for f in d.traceback.format()[-8:]]} for d in diff[:12]]
    reps = len(records)
    result["reps_requested"], result["reps_run"] = requested, reps
    check(f"{name}: all {requested} requested cycles ran", reps >= requested, f"{reps} of {requested}")

    first = records[0]
    check(f"{name}: edit commits and moves the body {MOVE_MM} mm", first["edit_ok"]
          and abs(first["edit_displacement_mm"] - MOVE_MM) < 1e-6, f"{first['edit_message']} dx={first['edit_displacement_mm']}")
    check(f"{name}: the move changes no volume", first["edit_volume_rel_change"] < 1e-9, str(first["edit_volume_rel_change"]))
    check(f"{name}: heal succeeds and its result is valid", first["heal_ok"] and first["healed_valid"], first["heal_message"])
    check(f"{name}: save and STEP export succeed", first["save_ok"] and first["export_ok"] and first["step_bytes"] > 0,
          first["export_message"])
    check(f"{name}: two undos restore the position and remove the heal result",
          first["undo_ok"] == [True, True] and abs(first["undo_displacement_mm"]) < 1e-6
          and first["undo_healed_removed"] is True, str((first["undo_ok"], first["undo_displacement_mm"])))
    check(f"{name}: the saved file reopens with the edit ({MOVE_MM} mm) and the heal result",
          abs(first["reopen"]["edit_shift_mm"] - MOVE_MM) < 1e-6 and first["reopen"]["healed_present"],
          str(first["reopen"]))
    check(f"{name}: no invalid solid in the opened model", first["open_validity"]["invalid"] == 0,
          str(first["open_validity"]))

    drift = correctness_drift(records)
    result["correctness_drift"] = drift
    check(f"{name}: correctness stable across {reps} repetitions", not drift, "; ".join(drift))

    # step_objects differs by design between the whole-model export (repetition 1) and the subset exports
    later = [r["step_objects"] for r in records if not r["export_whole_model"]]
    check(f"{name}: STEP export object count stable across the like-for-like repetitions", len(set(later)) <= 1, str(later))

    # Memory.  Trimmed series (live data) are the verdict; raw series (what the OS sees, allocator retention
    # included) are recorded.  Warm-up: two repetitions (one for fewer than 6): allocator pools, lazy imports
    # and the whole-model export fill once.  Slope over the LAST HALF of the repetitions after the warm-up.
    series = [r["memory"]["rss_mib"] for r in records]
    private = [r["memory"]["private_mib"] for r in records]
    raw_series = [r["memory_raw"]["rss_mib"] for r in records]
    raw_private = [r["memory_raw"]["private_mib"] for r in records]
    skip = 2 if reps >= 6 else 1
    result["warmup_reps"] = skip
    result["rss_mib"], result["private_mib"] = series, private
    result["rss_raw_mib"], result["private_raw_mib"] = raw_series, raw_private
    result["peak_rss_mib"] = records[-1]["memory"]["peak_rss_mib"]
    result["rss_growth_bar"] = RSS_GROWTH_BAR
    window_start = skip + (reps - skip) // 2
    for label, values in (("working set", series), ("private bytes", private)):
        baseline = values[skip - 1]
        window = values[window_start:]
        growth = slope(window) / baseline if baseline else 0.0
        key = "rss" if label == "working set" else "private"
        result[f"{key}_growth_per_rep_rel"] = growth
        result[f"{key}_window"] = [window_start + 1, reps]
        check(f"{name}: trimmed {label} growth per repetition (last half, reps {window_start + 1}..{reps}) < {RSS_GROWTH_BAR:.0%}",
              growth < RSS_GROWTH_BAR,
              f"slope {growth:+.4%}/rep; trimmed {[round(v) for v in values]} MiB; raw {[round(v) for v in (raw_series if key == 'rss' else raw_private)]} MiB")
        # Bounded growth: committed memory behind a fragmenting allocator climbs while the heap fills and then
        # flattens (airliner, 30 repetitions: +8 MiB/rep early, +1.4 MiB/rep in the second half).  A leak does
        # not flatten.  The slope of the last third must be at most DECELERATION_MAX of the early slope.
        third = max(3, (reps - skip) // 3)
        early_slope = slope(values[skip:skip + third])
        late_slope = slope(values[-third:])
        result[f"{key}_early_slope_mib"], result[f"{key}_late_slope_mib"] = early_slope, late_slope
        check(f"{name}: trimmed {label} growth is decelerating (last third <= {DECELERATION_MAX:.0%} of the early slope)",
              early_slope <= 0 or decelerates(values[skip:skip + third], values[-third:], DECELERATION_MAX),
              f"early (reps {skip + 1}..{skip + third}) {early_slope:+.2f} MiB/rep, late (last {third}) {late_slope:+.2f} MiB/rep")

    # Live (not merely committed) memory: what the program still holds.  Flat live blocks with rising committed
    # bytes is allocator retention; rising live blocks is a leak (BUG-670 bisect, KNOWN_ISSUES.md).
    heaps = [r["heap"] for r in records]
    if all("heap_busy_blocks" in h for h in heaps):
        blocks = [h["heap_busy_blocks"] for h in heaps]
        busy = [h["heap_busy_mib"] for h in heaps]
        pyb = [h["py_blocks"] for h in heaps]
        result["heap_busy_blocks"], result["heap_busy_mib"], result["py_blocks"] = blocks, busy, pyb
        per_rep = slope(blocks[skip:])
        result["live_blocks_per_rep"] = per_rep
        check(f"{name}: live native heap blocks retained per repetition <= {LIVE_BLOCKS_PER_REP_BUDGET} (known PREP.HEAL retention ~1,780)",
              per_rep <= LIVE_BLOCKS_PER_REP_BUDGET, f"{per_rep:+.0f} blocks/rep; blocks {blocks}")
        busy_growth = slope(busy[window_start:]) / busy[skip - 1] if busy[skip - 1] else 0.0
        check(f"{name}: live heap bytes growth per repetition (last half) < {RSS_GROWTH_BAR:.0%}",
              busy_growth < RSS_GROWTH_BAR, f"{busy_growth:+.3%}/rep; busy MiB {busy}")
        py_growth = slope(pyb[window_start:]) / pyb[skip - 1]
        check(f"{name}: Python object growth per repetition (last half) < 1%", py_growth < 0.01,
              f"{py_growth:+.4%}/rep; blocks {pyb}")
    else:
        check(f"{name}: heap profile available", False, str(heaps[0]))

    retention_verdict(name, records, skip, result)

    if EXTENDED:
        for key in ("revisions", "configurations", "previews", "cancellation", "drawing"):
            oks = [r.get("extended", {}).get(key, {}).get("ok") for r in records]
            errors = sorted({str(r.get("extended", {}).get(key, {}).get("error") or r.get("extended", {}).get(key, {}).get("message") or "")
                             for r in records} - {""})
            result.setdefault("extended_steps", {})[key] = {"ok": sum(1 for o in oks if o), "of": len(oks), "errors": errors[:3]}
            check(f"{name}: extended cycle step '{key}' succeeds every cycle", all(oks), f"{sum(1 for o in oks if o)}/{len(oks)} {errors[:2]}")

    steps = {}
    for step in STEPS:
        cold = records[0]["times_s"][step]
        warm_values = [r["times_s"][step] for r in records[1:]]
        steps[step] = {"cold_s": cold, "all": summary([r["times_s"][step] for r in records]),
                       "warm": summary(warm_values)}
    result["steps"] = steps
    totals = [sum(r["times_s"].values()) for r in records]
    result["total"] = {"cold_s": totals[0], "all": summary(totals), "warm": summary(totals[1:])}
    return result


# Two warm-up repetitions, then the cycles the plateau rule needs (q19_stats.retention: 3 x the late points).
# PERF r5: the default used to be 24, 22 measured cycles, and the rule could never be met.
DEFAULT_REPS = 2 + 3 * PLATEAU_MIN_LATE_POINTS


def main() -> int:
    names = [n.strip() for n in os.environ.get("Q19_FIXTURES", "airliner").split(",") if n.strip()]
    reps = int(os.environ.get("Q19_REPS", str(DEFAULT_REPS)))
    export_mode = os.environ.get("Q19_EXPORT", "first")
    out_root = os.environ.get("FOAMCAD_CHECK_OUTPUT") or tempfile.gettempdir()
    out = Path(os.environ.get("Q19_OUT") or Path(out_root) / "q19_workload.json")
    work = Path(os.environ.get("Q19_WORK") or tempfile.mkdtemp(prefix="foamcad-q19-"))
    work.mkdir(parents=True, exist_ok=True)
    print(f"Q19 workload: fixtures={names} reps={reps} export={export_mode} work={work}", flush=True)

    unknown = [n for n in names if n not in FIXTURES]
    check("fixture names are known", not unknown, str(unknown))
    if "small" in names:
        ensure_small_fixture(FIXTURES["small"])  # before environment() so its hash is recorded
    started = time.time()
    env = environment()
    check("environment recorded: build manifest tree digest, OCCT, Qt, CPU, GPU",
          bool(env["build_manifest_tree_digest"]) and env["occt"] != "unknown" and "unavailable" not in env["qt"]
          and bool(env["cpu"]) and bool(env["gpu"]), f"occt={env['occt']} qt={env['qt']} cpu={env['cpu']} gpu={env['gpu']}")
    # Informational, never a pass bar here: other agents edit the source tree while this runs.  The verdict
    # (and the digests) are in the JSON; run_qualification.py reports a stale build as UNQUALIFIED on its own.
    print(f"  [INFO] manifest identical_to_src={env['build_manifest_identical_to_src']} "
          f"tree_digest={env['build_manifest_tree_digest']}", flush=True)

    results = []
    for name in [n for n in names if n in FIXTURES]:
        try:
            results.append(run_fixture(name, reps, work, export_mode))
        except Exception as exc:  # noqa: BLE001 - one fixture failing must not hide the others
            import traceback  # noqa: PLC0415

            traceback.print_exc()
            check(f"{name}: workload ran to the end", False, f"{type(exc).__name__}: {exc}")
    after = environment_digest()
    env["build_manifest_tree_digest_at_end"] = after
    env["build_changed_during_run"] = after != env["build_manifest_tree_digest"]
    print(f"  [INFO] build manifest digest unchanged during the run: {not env['build_changed_during_run']}", flush=True)
    payload = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "wall_s": time.time() - started, "environment": env,
               "reps": reps, "export": export_mode, "results": results,
               "passes": _passes[0], "failures": _failures}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")
    print(f"\nresult written to {out}", flush=True)
    if os.environ.get("Q19_KEEP_WORK") != "1":
        shutil.rmtree(work, ignore_errors=True)
    print(f"\nQ19 workload: {_passes[0]} passed, {len(_failures)} failed", flush=True)
    if _failures:
        print("FAILED: " + "; ".join(_failures), flush=True)
        return 1
    return 0


_code = main()
if _code:
    sys.exit(_code)
