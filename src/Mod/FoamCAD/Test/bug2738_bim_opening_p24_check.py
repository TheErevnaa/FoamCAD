# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2738 (Critical): CAD.BIM.OPENING (Window, Door) has a shape and cuts the wall.

Baseline fault (PLAN-023 L6-002, confirmed by V2): Window and Door make an object with a null shape, the wall is not
cut (volume unchanged at 2.4e9 mm3), the Door is named Window; on reopen the wall recompute raises from
ArchWindow.getSubVolume.
Acceptance (PLAN-024 wave 1, lane 1-E): Window and Door have a shape, cut the wall, sit at the offset measured from
the wall start (param_spec: to the opening's near edge), a Door is named Door; save and reopen recomputes clean.

Run: python Distribution/run_checks.py --filter bug2738_bim_opening_p24_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402
import FoamApp  # noqa: E402

env = Env("P24Open2738")
rw = env.run("CAD.BIM.WALL", start=(mm(0), mm(0), mm(0)), end=(mm(6000), mm(0), mm(0)), thickness=mm(200),
             height=mm(3000), align="Center")
check(rw.succeeded, "fixture wall commits")
wall = env.last(rw)
env.doc.recompute()
v0 = wall.Shape.Volume
print(f"    wall volume before {v0:.6g}")

rwin = env.run("CAD.BIM.OPENING", kind="window", wall=wall.Name, offset=mm(1000), width=mm(1200), height=mm(1200),
               sill=mm(900))
rdoor = env.run("CAD.BIM.OPENING", kind="door", wall=wall.Name, offset=mm(4000), width=mm(900), height=mm(2100))
check(rwin.succeeded and rdoor.succeeded, "window and door commit")
env.doc.recompute()
win, door = env.last(rwin), env.last(rdoor)
for tag, o in (("window", win), ("door", door)):
    if o is None:
        check(False, f"{tag} object exists")
        continue
    null = o.Shape.isNull()
    print(f"    {tag}: Name={o.Name} Label={o.Label} IfcType={getattr(o, 'IfcType', None)} null_shape={null}")
    check(not null, f"the {tag} has a shape")
check(door is not None and door.Name.startswith("Door") and door.Label.startswith("Door"),
      f"the door is named Door (Name={getattr(door, 'Name', None)}, Label={getattr(door, 'Label', None)})")

v1 = wall.Shape.Volume
cut = v0 - v1
want = 1200 * 1200 * 200 + 900 * 2100 * 200
print(f"    wall volume after {v1:.6g}; removed {cut:.6g}, expected {want:.6g}")
check(close(cut, want, 0.02), "the wall loses the window and door volumes (within 2%)")
mid_win = V(1000 + 600, 0, 900 + 600)
mid_door = V(4000 + 450, 0, 1050)
bb = wall.Shape.BoundBox
for tag, p in (("window", mid_win), ("door", mid_door)):
    # inside the wall's extent (a wall centred on its start, BUG-2737, does not reach x=4450) and not solid there
    check(bb.isInside(p) and not wall.Shape.isInside(p, 1e-6, True),
          f"the wall is open at the {tag} centre ({p.x:.0f}, {p.z:.0f}); wall x {bb.XMin:.0f}..{bb.XMax:.0f}")
check(wall.Shape.isInside(V(900, 0, 1500), 1e-6, True) and wall.Shape.isInside(V(2300, 0, 1500), 1e-6, True)
      and not wall.Shape.isInside(mid_win, 1e-6, True),
      "the window opening starts at the offset from the wall start (open at x=1600, solid at x=900 and x=2300)")

print("[2] save and reopen recomputes clean")
path = os.path.join(tempfile.mkdtemp(prefix="p24_2738_"), "opening.FCStd")
env.doc.saveAs(path)
name = env.doc.Name
FoamApp.closeDocument(name)
doc = FoamApp.openDocument(path)
for o in doc.Objects:
    o.touch()
doc.recompute()
bad = [o.Name for o in doc.Objects if "Invalid" in o.State or "Error" in o.State]
check(not bad, f"no object is invalid after reopen and recompute (invalid: {bad})")
w2 = doc.getObject(rw.created[0].identifier)
check(w2 is not None and close(w2.Shape.Volume, v1, 1e-6), "the reopened wall keeps the cut volume")
FoamApp.closeDocument(doc.Name)
finish("bug2738_bim_opening_p24_check")
