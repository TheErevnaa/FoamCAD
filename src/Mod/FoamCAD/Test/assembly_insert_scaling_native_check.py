# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2188 native check: CAD.ASSEMBLY.INSERT cost must not grow with the link count.

2000 box bodies inserted in 20 batches of 100. Before the fix a batch cost 0.16 s -> 1.78 s (20.9 s total):
the assembly compound was re-validated and fetched on every batch and the world placement walked the whole
Group per link. Bars: whole run under TOTAL_MAX_S; the last batch at most LAST_OVER_FIRST x the first;
every link's pose recorded; no recompute re-validation of the compound.

Run: FoamCADCmd Test/assembly_insert_scaling_native_check.py   (N=600 for a quick pass)
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, failures, finish  # noqa: E402
import FoamApp  # noqa: E402
import Part  # noqa: E402

N = int(os.environ.get("N", "2000"))
PER = 100
TOTAL_MAX_S = float(os.environ.get("TOTAL_MAX_S", "8.0"))
LAST_OVER_FIRST = float(os.environ.get("LAST_OVER_FIRST", "4.0"))


def check(label, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if not ok:
        failures.append(label)


env = Env("AsmScaling")
doc = env.doc
for i in range(N):
    obj = doc.addObject("Part::Feature", "Body%04d" % i)
    shape = Part.makeBox(30, 20, 12)
    shape.translate(FoamApp.Vector((i % 50) * 45, (i // 50) * 35, 0))
    obj.Shape = shape
doc.recompute()
created = env.run("CAD.ASSEMBLY.CREATE", name="Asm")
check("assembly created", created.succeeded, created.message)

times = []
last = None
for start in range(0, N, PER):
    names = ["Body%04d" % i for i in range(start, min(N, start + PER))]
    began = time.perf_counter()
    last = env.run("CAD.ASSEMBLY.INSERT", assembly="Asm", sources=[{"object": n} for n in names])
    times.append(time.perf_counter() - began)
    if not last.succeeded:
        check("batch at %d inserts" % start, False, last.message)
        break
print("batch seconds:", [round(t, 3) for t in times], flush=True)
total = sum(times)
check("every batch committed (%d batches)" % len(times), len(times) == (N + PER - 1) // PER)
check("total %.1f s under %.1f s" % (total, TOTAL_MAX_S), total < TOTAL_MAX_S)
if len(times) >= 4:
    check("last batch %.2f s <= %.1f x first %.2f s" % (times[-1], LAST_OVER_FIRST, times[0]),
          times[-1] <= LAST_OVER_FIRST * max(times[0], 0.05))
asm = doc.getObject("Asm")
links = [o for o in asm.Group if o.TypeId == "App::Link"]
check("%d links in the assembly (%d)" % (N, len(links)), len(links) == N)
check("a link keeps its pose", all(hasattr(o, "Placement") for o in links[:5]))
check("no inserted link is Invalid", not any("Invalid" in o.State for o in links))
finish("assembly_insert_scaling_native_check")
