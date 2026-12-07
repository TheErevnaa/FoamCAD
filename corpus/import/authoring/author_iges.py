# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the IGES import case (WP-I1; artifact 5 §4).

Certifies DOC.IMPORT.IGES: importing a box preserves its volume. IGES is a
surface-exchange format and carries faces, not a solid; the importer sews a
closed shell into one solid (solids == 1), so the import is usable as a body.

**The golden volume is l*w*h in closed form, not read from the importer.**
Deterministic: IGES export is stable for this shape once the two wall-clock
dates OCCT embeds in the global section are frozen -- see
`_freeze_iges_timestamps`. Without that the fixture rewrote itself on every
run and could not satisfy the byte-identical regeneration rule.

Run:  foamcadcmd corpus/import/authoring/author_iges.py
"""

from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path

import FoamApp  # noqa: F401,E402
import Part  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
L, W, H = 60, 50, 40
V = float(L * W * H)


#: A fixed stamp for the two dates IGES embeds. Fifteen characters, because
#: the Hollerith prefix that introduces them declares that length.
_FROZEN_STAMP = "20260101.000000"


def _freeze_iges_timestamps(path: Path) -> None:
    """Replace the wall-clock dates OCCT writes into the IGES global section.

    IGES records two dates in section G: field 12, when the file was
    generated, and field 18, when the model was created. OCCT fills both from
    the clock, so re-running this script rewrote `box.iges` every time with a
    file that differed from the committed one in exactly those two fields.

    That breaks the rule every corpus case is held to -- a golden must
    regenerate byte-identically, so that it can be shown not to have been
    copied from the implementation under test. An embedded wall-clock is
    precisely the nondeterminism that rule exists to catch, and this fixture
    was quietly failing it while looking fine, because the geometry never
    changed and nobody diffs a 60 KB IGES file by eye.

    The substitution is length-preserving on purpose. IGES is a fixed-column
    format: 72 characters of payload followed by a section letter and an
    eight-digit sequence number. The replacement stamp is the same fifteen
    characters the Hollerith prefix declares, so every byte offset, every
    column boundary and every sequence number is untouched.

    The date is metadata, not geometry. Freezing it changes nothing the case
    asserts: the volume, the face count and the solid count are
    all read back from the file after this runs.
    """
    raw = path.read_text(encoding="ascii")
    frozen = re.sub(r"(?<=15H)\d{8}\.\d{6}", _FROZEN_STAMP, raw)
    if frozen != raw:
        with io.open(path, "w", encoding="ascii", newline="") as handle:
            handle.write(frozen)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def main() -> int:
    failures = []
    box = Part.makeBox(L, W, H)
    case_dir = _ROOT / "iges" / f"box_{L}x{W}x{H}"
    ref = case_dir / "input" / "box.iges"
    ref.parent.mkdir(parents=True, exist_ok=True)
    box.exportIges(str(ref))
    _freeze_iges_timestamps(ref)
    reloaded = Part.Shape()
    reloaded.read(str(ref))
    rv = reloaded.Volume
    roundtrip = abs(rv - box.Volume) / box.Volume if box.Volume else 0.0
    print(f"IGES round-trip {roundtrip:.2e}; imported solids={len(reloaded.Solids)}")

    _write(case_dir / "case.yaml",
           "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
           "#   foamcadcmd corpus/import/authoring/author_iges.py\n"
           "#\n"
           "# Golden volume is l*w*h in closed form, NOT read from the importer.\n"
           "# IGES is surface-exchange: the importer sews the closed shell into a solid.\n"
           "case_id: import.iges.box\n"
           "operation: DOC.IMPORT.IGES\n"
           "geometry_class: analytic_solid\n"
           "source: iges\n"
           f'description: "import a {L}x{W}x{H} box via IGES; volume preserved, sewn into one solid"\n'
           "input:\n"
           f"  file: iges/box_{L}x{W}x{H}/input/box.iges\n"
           "  units: mm\n"
           "tolerance_basis:\n"
           f"  roundtrip_rel: {float(f'{roundtrip:.3e}')}\n"
           "  derived_tol_rel: 1e-06\n"
           "expect:\n"
           "  status: COMMITTED\n"
           "  solids: 1\n"
           "  faces: 6\n"
           f"  volume: {{ value: {round(V, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
           "determinism:\n  repeat: 3\n  identical: true\n")
    _write(case_dir / "expected" / "truth.json", json.dumps(
        {"case_id": "import.iges.box", "operation": "DOC.IMPORT.IGES",
         "reference_file": "input/box.iges",
         "analytic": {"volume_mm3": round(V, 6), "rule": "l*w*h"},
         "expect": {"solids": 1, "faces": 6, "valid": True},
         "tolerance_basis": {"roundtrip_rel": float(f"{roundtrip:.3e}"), "derived_tol_rel": 1e-06,
                             "note": "IGES surface exchange; the closed shell is sewn into a solid"}},
        indent=2, sort_keys=True) + "\n")

    for a in (case_dir / "case.yaml", case_dir / "expected" / "truth.json", ref):
        if not a.exists():
            failures.append(a.name)
    print(f"AUTHORED IGES case into {_ROOT / 'iges'}" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


_code = main()
if __name__ == "__main__":
    sys.exit(_code)
