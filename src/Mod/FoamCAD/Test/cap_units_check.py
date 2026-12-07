"""Cap specs carry units like every other length on the command boundary.

Contract A.3 forbids unit-bare dimensional values, and `to_mm` enforces it by
refusing a bare number and naming the contract. Cap specs were the one
dimensional input that escaped: `centre` and `radius` arrived as naked floats
and were used as millimetres whatever the caller meant, so a duct capped with
`radius=Quantity(0.5, "in")` would have been capped at half a millimetre --
and the extraction then fails, or worse succeeds against the wrong opening.

Run under foamcadcmd:  foamcadcmd Test/cap_units_check.py
"""
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.cfd.handlers import _cap_specs  # noqa: E402


class _Ctx:
    """The two things `_cap_specs` reads: the command's params and warnings."""

    def __init__(self, caps):
        self.warnings = []
        self.command = type("C", (), {
            "command_id": "CFD.EXTRACT_INTERNAL",
            "params": {"caps": caps},
        })()


results = []


def check(condition, description):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", description), flush=True)
    results.append(bool(condition))


# An inch is 25.4 mm. Before the fix this arrived as the number 1.
ctx = _Ctx([{"centre": (Quantity(1.0, "in"), Quantity(0.0, "mm"), Quantity(0.0, "mm")),
             "normal": (0, 0, 1),
             "radius": Quantity(1.0, "in")}])
spec = _cap_specs(ctx)[0]
check(abs(spec["radius"] - 25.4) < 1e-9, "radius 1 in -> %.4f mm" % spec["radius"])
check(abs(spec["centre"][0] - 25.4) < 1e-9, "centre x 1 in -> %.4f mm" % spec["centre"][0])
check(spec["normal"] == (0, 0, 1), "normal is left bare: a direction is not a length")
check(not ctx.warnings, "a Quantity produces no assumption warning")

# A bare number still works, and says so rather than assuming in silence.
bare = _Ctx([{"centre": (5.0, 0.0, 0.0), "normal": (0, 0, 1), "radius": 8.0}])
spec2 = _cap_specs(bare)[0]
check(abs(spec2["radius"] - 8.0) < 1e-9, "a bare radius is still read as mm")
check(any("carries no unit" in w for w in bare.warnings),
      "and the assumption is recorded (%d warning(s))" % len(bare.warnings))

print("")
print("CAP UNITS CHECK: %s" % ("ALL CHECKS PASSED" if all(results) else "FAILED"))

# This check is a top-level script with no main(), so it had no exit path at
# all: it printed FAILED and still exited 0. The verdict above and the exit
# status must be the same statement, or the suite scores a failure as a pass.
raise SystemExit(0 if all(results) else 1)
