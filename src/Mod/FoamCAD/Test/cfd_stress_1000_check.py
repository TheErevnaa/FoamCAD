# SPDX-License-Identifier: LGPL-2.1-or-later
"""IB-10 slice: 1000 parts, generated, under a time budget per build.

A 10x10x10 grid of 8 mm cubes on a 10 mm pitch (2 mm apart), built in code --
no corpus file. Five cubes are nudged to 0.2 mm from their +X neighbour, so
the near-miss scan has a known answer, not just a time.

  * broad phase: `candidate_pairs` over 1000 boxes finds exactly the grid's
    face/edge/corner neighbours, and nothing else;
  * `internal.find_leaks` over 1000 solids finds the five planted gaps, at
    their positions, and no others;
  * CFD.SUBTRACT_OBSTACLE obstacles=[1000 parts] through the facade: the
    overlap pre-check, one cut, one fluid solid of the right volume, and
    every obstacle face classified as wall.

Each step prints its wall time, so the run_checks record of every build
carries the numbers; a step over its budget fails.

Run:  foamcadcmd Test/cfd_stress_1000_check.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.cfd import internal  # noqa: E402
from foamcad.cfd.broadphase import box_of, candidate_pairs  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

N = 10            # parts per axis: N**3 = 1000
PITCH = 10.0
SIDE = 8.0
# Cubes moved to 0.2 mm from their +X neighbour; no two are grid neighbours.
NUDGED = (0, 234, 456, 678, 890)
NUDGE = 1.8
BUDGET_S = {"broad phase": 2.0, "find_leaks": 30.0, "subtract 1000": 120.0}
_failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)
    if not ok:
        _failures.append(name)


def timed(label: str, fn):
    start = time.perf_counter()
    value = fn()
    seconds = time.perf_counter() - start
    check(f"{label} within {BUDGET_S[label]:.0f} s", seconds <= BUDGET_S[label], f"{seconds:.2f} s")
    return value


def grid() -> list:
    """The 1000 cubes, index = i*N*N + j*N + k (i along X)."""
    shapes = []
    for i in range(N):
        for j in range(N):
            for k in range(N):
                index = len(shapes)
                x = i * PITCH + (NUDGE if index in NUDGED else 0.0)
                shapes.append(Part.makeBox(SIDE, SIDE, SIDE, V(x, j * PITCH, k * PITCH)))
    return shapes


def neighbour_pairs() -> int:
    """Pairs of distinct grid cells within one step on every axis."""
    total = 0
    for di in (0, 1):
        for dj in (-1, 0, 1):
            for dk in (-1, 0, 1):
                if (di, dj, dk) <= (0, 0, 0) and di == 0:
                    continue
                total += (N - di) * (N - abs(dj)) * (N - abs(dk))
    return total


def scans(shapes) -> None:
    print(f"\n{len(shapes)} generated parts: scans")
    boxes = [box_of(s) for s in shapes]
    pairs = timed("broad phase", lambda: candidate_pairs(boxes, 2.5))
    # Every nudged cube is 0.2 mm from +X and 3.8 mm from -X; with a 2.5 mm
    # reach the -X face/edge/corner pairs of a nudged cube drop out.
    lost = 0
    for n in NUDGED:
        i, j, k = n // (N * N), (n // N) % N, n % N
        if i > 0:
            lost += sum(1 for dj in (-1, 0, 1) for dk in (-1, 0, 1)
                        if 0 <= j + dj < N and 0 <= k + dk < N)
    expected = neighbour_pairs() - lost
    check("broad phase keeps exactly the grid neighbours", len(pairs) == expected,
          f"{len(pairs)} vs {expected}")

    leaks = timed("find_leaks", lambda: internal.find_leaks(shapes, max_gap=0.5))
    found = sorted(leak.between for leak in leaks)
    want = sorted((n, n + N * N) for n in NUDGED)
    check("find_leaks finds the five planted gaps and no others", found == want, str(found))
    check("each gap measured at 0.2 mm",
          all(abs(leak.gap_mm - 0.2) < 1e-6 for leak in leaks), str([round(l.gap_mm, 6) for l in leaks]))
    x_ok = all(abs(leak.location[0] - ((leak.between[0] // (N * N)) * PITCH + NUDGE + SIDE + 0.1)) < 1e-6
               for leak in leaks)
    check("each gap located between the two faces (x)", x_ok, str([l.location for l in leaks]))


def subtract(shapes) -> None:
    print(f"\nCFD.SUBTRACT_OBSTACLE with {len(shapes)} obstacles")
    doc = FoamApp.newDocument("cfdstress")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cfd(facade)
    names = []
    for n, shape in enumerate(shapes):
        obj = doc.addObject("Part::Feature", f"P{n}")
        obj.Shape = shape
        names.append(obj.Name)
    span = N * PITCH
    enc = doc.addObject("Part::Feature", "Enclosure")
    enc.Shape = Part.makeBox(span + 40, span + 40, span + 40, V(-20, -20, -20))
    doc.recompute()

    def run():
        return facade.execute(Command(
            command_id="CFD.SUBTRACT_OBSTACLE", actor=Actor.USER, source=Source.GUI,
            expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
            idempotency_key="cfdstress-1", params={"enclosure": enc.Name, "obstacles": names}))

    r = timed("subtract 1000", run)
    check("succeeds", r.succeeded, r.message[:200])
    if not r.succeeded:
        return
    fluid = doc.getObject(r.created[-1].identifier).Shape
    expected = (span + 40) ** 3 - len(shapes) * SIDE ** 3
    check("one fluid solid", len(fluid.Solids) == 1, str(len(fluid.Solids)))
    check("volume is the enclosure minus every part", abs(fluid.Volume - expected) < 1e-3 * len(shapes),
          f"{fluid.Volume:.3f} vs {expected:.3f}")
    prov = next((x.payload for x in r.artifacts if x.kind == "face_provenance"), {})
    faces = prov.get("faces", {})
    check("6000 wall faces, 6 far-field, none ambiguous",
          (len(faces.get("wall", [])), len(faces.get("farfield", [])), len(faces.get("ambiguous", [])))
          == (6 * len(shapes), 6, 0),
          f"{len(faces.get('wall', []))} / {len(faces.get('farfield', []))} / {len(faces.get('ambiguous', []))}")


def main() -> int:
    shapes = grid()
    for step in (scans, subtract):
        try:
            step(shapes)
        except Exception as exc:  # noqa: BLE001
            check(f"{step.__name__} raised", False, repr(exc))
    print(f"\n{'FAIL' if _failures else 'PASS'}: {len(_failures)} failure(s)")
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
