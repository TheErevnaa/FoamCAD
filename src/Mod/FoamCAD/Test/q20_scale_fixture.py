# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q20 fixture generator: assemblies of N occurrences from a few repeated parts and some unique ones.

Test fixture code, not product code: it builds the document with the FoamCAD API directly (one
``App::Link`` per occurrence, placed on a grid) so a 10,000-occurrence file does not take 10,000
facade transactions. The ground and fixed joints go through the facade (``run``) when one is given.

The parts are plain ``Part::Feature`` solids, so opening the file does not recompute them:

- repeated: a box with a through hole, a cylinder, a sphere, a torus (each shared by many occurrences);
- unique: ``unique_fraction`` of the occurrences (at least 5) each link a box with its own size and
  hole, so no two share a definition.
"""

from __future__ import annotations

import math
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

SIZES = (100, 1000, 10000)
SPACING = 70.0  # mm between occurrence origins; every part fits in a 60 mm cell


def default_dir() -> Path:
    import os

    return Path(os.environ.get("FOAMCAD_Q20_DIR") or Path(tempfile.gettempdir()) / "foamcad-q20")


def fixture_path(total: int, mode: str, directory: Path | None = None) -> Path:
    return (directory or default_dir()) / f"q20_{total}_{mode}.FCStd"


def repeated_shapes() -> list[tuple[str, object]]:
    import FoamApp
    import Part

    vector = FoamApp.Vector
    block = Part.makeBox(40, 40, 20)
    block = block.cut(Part.makeCylinder(8, 20, vector(20, 20, 0)))
    can = Part.makeCylinder(15, 45)
    ball = Part.makeSphere(22)
    ring = Part.makeTorus(20, 6)
    return [("RepBlock", block), ("RepCan", can), ("RepBall", ball), ("RepRing", ring)]


def unique_shape(index: int):
    import FoamApp
    import Part

    width = 25.0 + (index % 17) * 1.5
    depth = 20.0 + (index % 11) * 2.0
    height = 12.0 + (index % 7) * 3.0
    shape = Part.makeBox(width, depth, height)
    hole = 3.0 + (index % 5)
    return shape.cut(Part.makeCylinder(hole, height, FoamApp.Vector(width / 2, depth / 2, 0)))


def unique_count(total: int, unique_fraction: float = 0.05) -> int:
    return max(5, int(round(total * unique_fraction))) if total >= 20 else min(5, total)


def pump() -> None:
    """BUG-4555: in the GUI, let the event loop run between steps of a fixture build. The whole 1,000-occurrence
    build (links, recompute, joints, save, lightweight, save) took 7.6-7.9 s on ERE-3 as one GUI turn, so the 5 s hang
    watchdog fired in the m4pi check before any pick; a user makes the same document in separate commands, none of
    them longer than about 2.3 s. Headless (no GUI): nothing."""
    import FoamApp

    if not getattr(FoamApp, "GuiUp", 0):
        return
    try:
        from PySide6 import QtWidgets
    except ImportError:
        return
    app = QtWidgets.QApplication.instance()
    if app is not None:
        app.processEvents()


PUMP_EVERY = 100  # occurrences made between two event-loop turns (about 0.4 s on ERE-3)


def build_assembly(doc, total: int, *, unique_fraction: float = 0.05, joints: int = 6, run=None) -> dict:
    """Fill *doc* with an assembly of *total* occurrences; returns the counts and names."""
    import FoamApp
    import Part

    started = time.perf_counter()
    repeated = []
    for name, shape in repeated_shapes():
        feature = doc.addObject("Part::Feature", name)
        feature.Shape = shape
        feature.Visibility = False
        repeated.append(feature)
    n_unique = unique_count(total, unique_fraction)
    unique = []
    for index in range(n_unique):
        feature = doc.addObject("Part::Feature", "Uniq%04d" % index)
        feature.Shape = unique_shape(index)
        feature.Visibility = False
        unique.append(feature)
    assembly = doc.addObject("Assembly::AssemblyObject", "Assembly")
    # Every k-th occurrence is a unique part (once each), the rest cycle the repeated parts.
    stride = max(1, total // max(1, n_unique))
    columns = max(1, int(math.ceil(total ** (1.0 / 3.0))))
    placed_unique = 0
    links = []
    for index in range(total):
        use_unique = placed_unique < n_unique and index % stride == 0
        source = unique[placed_unique] if use_unique else repeated[index % len(repeated)]
        placed_unique += int(use_unique)
        link = assembly.newObject("App::Link", "Occ%05d" % index)
        link.LinkedObject = source
        x, y, z = index % columns, (index // columns) % columns, index // (columns * columns)
        link.Placement = FoamApp.Placement(
            FoamApp.Vector(x * SPACING, y * SPACING, z * SPACING), FoamApp.Rotation())
        link.Visibility = True
        links.append(link)
        if (index + 1) % PUMP_EVERY == 0:
            pump()
    pump()
    doc.recompute()
    made = time.perf_counter() - started
    pump()
    joint_names = []
    if run is not None and total >= 2:
        run("CAD.ASSEMBLY.GROUND", assembly=assembly.Name, target=links[0].Name)
        for index in range(1, min(joints, total - 1) + 1):
            result = run("CAD.ASSEMBLY.JOINT.CREATE", assembly=assembly.Name, joint_type="Fixed",
                         reference1=links[index - 1].Name, reference2=links[index].Name,
                         name="J%03d" % index, keep_position=True)
            joint_names.append("J%03d" % index)
    return {"assembly": assembly.Name, "occurrences": len(links),
            "repeated_sources": [f.Name for f in repeated], "unique_sources": len(unique),
            "unique_occurrences": placed_unique, "joints": joint_names, "build_s": round(made, 3)}


def session(doc):
    """A facade session on *doc*; ``run(operation, ok=True, **params)`` returns the result."""
    from foamcad.cad import register_all
    from foamcad.capability import CapabilityRegistry
    from foamcad.facade import Actor, Command, Facade, Source
    from foamcad.revision import OperationJournal, RevisionGraph
    from foamcad.semantic import RegionTable

    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    counter = [0]

    def run(operation, ok=True, **params):
        counter[0] += 1
        result = facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API,
            expected_revision=graph.head,
            idempotency_key=f"q20-{doc.Name}-{counter[0]}", params=params))
        if ok:
            assert result.succeeded, f"{operation}: {result.status.value}: {result.message}"
        return result

    run.graph = graph
    return run


def write_fixtures(total: int, directory: Path | None = None, *, unique_fraction: float = 0.05,
                   joints: int = 6) -> dict:
    """Build the assembly of *total* occurrences and save its exact and lightweight files."""
    import FoamApp

    directory = Path(directory or default_dir())
    directory.mkdir(parents=True, exist_ok=True)
    doc = FoamApp.newDocument("Q20Build%d" % total)
    try:
        run = session(doc)
        info = build_assembly(doc, total, unique_fraction=unique_fraction, joints=joints, run=run)
        exact = fixture_path(total, "exact", directory)
        pump()
        started = time.perf_counter()
        doc.saveAs(str(exact))
        info["save_exact_s"] = round(time.perf_counter() - started, 3)
        info["exact_file"], info["exact_bytes"] = str(exact), exact.stat().st_size
        names = [o.Name for o in doc.getObject(info["assembly"]).Group if o.TypeId == "App::Link"]
        pump()
        started = time.perf_counter()
        run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly=info["assembly"], targets=names)
        info["lightweight_apply_s"] = round(time.perf_counter() - started, 3)
        light = fixture_path(total, "lightweight", directory)
        pump()
        doc.saveAs(str(light))
        info["lightweight_file"], info["lightweight_bytes"] = str(light), light.stat().st_size
        pump()
        return info
    finally:
        FoamApp.closeDocument(doc.Name)


#: Set in the child FoamCADCmd that writes the fixture (see `write_in_child`): the folder to write it into.
WRITE_ENV = "W4H9_WRITE_FIXTURE_DIR"


def write_in_child(total: int, path: Path) -> str:
    """Write the missing fixture in a child FoamCADCmd; "" when it now exists, else why not."""
    import os
    import subprocess

    import FoamApp

    cmd = os.path.join(FoamApp.getHomePath(), "bin", "FoamCADCmd.exe")
    env = {**os.environ, WRITE_ENV: str(path.parent), "W3S_SOLVE_SIZE": str(total)}
    print("[INFO] fixture %s missing: writing it (%d occurrences) in a child FoamCADCmd" % (path, total), flush=True)
    try:
        done = subprocess.run([cmd, str(Path(__file__).with_name("w4_h9_memory_check.py"))], env=env, capture_output=True, text=True,
                              timeout=int(os.environ.get("W4H9_WRITE_TIMEOUT", "900")))
    except subprocess.TimeoutExpired as exc:
        return "the child writing it ran past %s s" % exc.timeout
    for line in done.stdout.splitlines():
        if line.startswith("W4H9 FIXTURE "):
            print("[INFO] " + line, flush=True)
    return "" if path.is_file() else "the child wrote no file (exit %s): %s" % (done.returncode,
                                                                              (done.stderr or done.stdout)[-400:])


# ------------------------------------------------------------------ measuring

def process_memory_mb() -> dict:
    """Working set, peak working set and private (committed) bytes of this process in MiB (Windows; ``None``
    elsewhere). The OS trims a working set under memory pressure; private bytes it does not (W7-X22)."""
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]

    try:
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters),
                                          counters.cb):
            return {"working_set_mb": None, "peak_working_set_mb": None, "private_mb": None}
    except (AttributeError, OSError):
        return {"working_set_mb": None, "peak_working_set_mb": None, "private_mb": None}
    mib = 1024.0 * 1024.0
    return {"working_set_mb": round(counters.WorkingSetSize / mib, 1),
            "peak_working_set_mb": round(counters.PeakWorkingSetSize / mib, 1),
            "private_mb": round(counters.PagefileUsage / mib, 1)}


def tessellated_counts(links, deflection: float = 0.5) -> dict:
    """Faces and triangles the occurrences' *current* definitions tessellate to (a model-level count,
    not the Coin scene graph): each distinct definition is tessellated once and counted per use."""
    per_source: dict = {}
    triangles = faces = 0
    for link in links:
        source = link.LinkedObject
        if source.Name not in per_source:
            shape = source.Shape
            per_source[source.Name] = (len(shape.Faces), len(shape.tessellate(deflection)[1]))
        f, t = per_source[source.Name]
        faces += f
        triangles += t
    return {"occurrences": len(links), "distinct_definitions": len(per_source), "faces": faces,
            "triangles": triangles, "deflection_mm": deflection}


def percentile(values, fraction: float):
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[min(len(ordered) - 1, int(math.ceil(fraction * len(ordered))) - 1)]


# ------------------------------------------------------------------ reporting

NOT_MEASURED = "not measured"


def _cell(value, fmt="{}"):
    return NOT_MEASURED if value is None else fmt.format(value)


def render_markdown(headless: dict | None, gui: dict | None) -> str:
    """The Q20 table from the two result documents; anything absent reads "not measured"."""
    rows: dict = {}
    for doc_name, source in (("headless", headless), ("gui", gui)):
        for case in (source or {}).get("cases", []):
            rows.setdefault((case.get("total"), case.get("mode")), {})[doc_name] = case
    lines = ["# Q20 scale results (exact and lightweight are separate rows)", ""]
    lines += ["| Occurrences | Mode | Load s (headless) | Recompute s | Solve s | Peak WS MiB (headless) "
              "| Model triangles (0.5 mm) | Coin triangles (GUI) | Orbit median ms | Orbit p95 ms "
              "| GUI load s | Notes |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for (total, mode), parts in sorted(rows.items(), key=lambda kv: (kv[0][0] or 0, kv[0][1] or "")):
        h, g = parts.get("headless", {}), parts.get("gui", {})
        note = h.get("error") or h.get("timeout") or g.get("error") or ""
        triangles = (h.get("model_geometry") or {}).get("triangles")
        orbit = g.get("orbit_ms") or {}
        lines.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            total, mode, _cell(h.get("load_s")), _cell(h.get("recompute_s")), _cell(h.get("solve_s")),
            _cell((h.get("peak_before_toggle") or {}).get("peak_working_set_mb")),
            _cell(triangles), _cell(g.get("coin_triangles")), _cell(orbit.get("median")),
            _cell(orbit.get("p95")), _cell(g.get("load_s")), note or ""))
    lines += ["", "Peak WS is the headless FoamCADCmd process's peak working set after load, recompute and "
              "solve, one process per row. Model triangles tessellate each distinct definition once at "
              "0.5 mm and count it per occurrence; Coin triangles are counted from the 3D view's scene "
              "graph in the GUI run. Orbit is the median / p95 frame time over a programmatic camera "
              "rotation. A cell reading \"not measured\" was not measured in the runs that produced these "
              "files.", ""]
    return "\n".join(lines)
