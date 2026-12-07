# BUG-610: PREP.DEFEATURE.HOLE on a compound of two touching solids must keep the body count.
import sys

import FoamApp, Part
from foamcad.prep import handlers as H

def run():
    a = Part.makeBox(20, 20, 10)
    a = a.cut(Part.makeCylinder(3, 10, FoamApp.Vector(10, 10, 0)))
    b = Part.makeBox(20, 20, 10, FoamApp.Vector(20, 0, 0))  # touches a on x=20
    comp = Part.makeCompound([a, b])
    hole = [i for i, f in enumerate(comp.Faces, 1) if type(f.Surface).__name__ == "Cylinder"]
    res = H._fill_holes(comp, hole)
    n_in, n_out = len(comp.Solids), len(res.Solids)
    vol_ok = abs(res.Volume - (20*20*10*2)) < 1e-6
    print("solids in/out:", n_in, n_out, "volume", res.Volume)
    ok = n_in == n_out == 2 and vol_ok
    print("  [PASS]" if n_in == n_out == 2 else "  [FAIL]", f"the hole fill keeps the body count ({n_in} in, {n_out} out)")
    print("  [PASS]" if vol_ok else "  [FAIL]", f"the volume is the two blocks' 8000 mm3 ({res.Volume:.6g})")
    print("BUG610", "PASS" if ok else "FAIL")
    # Exit unconditionally, as every other check here does: foamcadcmd runs this as a
    # module, not __main__, and the runner grades the [PASS]/[FAIL] lines above.
    sys.exit(0 if ok else 1)


run()
