# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2192 native check: a fuse names its duplicate elements the same in every process.

`ElementMap::renameDuplicateElement` drew the `;D<hex>` suffix from `std::random_device`, so two processes
running the same fuse got different element maps (stable within one process). The fix hashes element type,
index and attempt. This check runs the fuse here and in a second FoamCADCmd process and compares the maps.

Run: FoamCADCmd.exe Test/fuse_name_determinism_check.py
Expected on a fixed build: "[PASS] duplicate names (;D) present: 6 ..." and
"[PASS] element map identical across two processes", then "RESULT: PASS". Build 2 (before the fix): FAIL.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

import FoamApp
import Part

V = FoamApp.Vector
CHILD = "FOAMCAD_FUSE_NAMES_CHILD_FILE"  # BUG-2514: run_checks sets every FOAMCAD_*_OUT name to its output folder


def fuse_map():
    """A plate fused with a pre-fused tool: the fuse renames duplicate elements (6 `;D` names)."""
    plate = Part.makeBox(100, 100, 10)
    tool = Part.makeCylinder(8, 30, V(20, 50, -10)).fuse(Part.makeCylinder(8, 30, V(50, 50, -10)))
    return sorted(plate.fuse(tool).ElementMap.items())


def digest(items):
    return hashlib.sha256(json.dumps(items).encode()).hexdigest()[:16]


def main():
    if os.environ.get(CHILD):
        with open(os.environ[CHILD], "w", encoding="utf-8") as handle:
            json.dump(fuse_map(), handle)
        return 0
    fails = []

    def check(ok, what):
        print(("  [PASS] " if ok else "  [FAIL] ") + what, flush=True)
        if not ok:
            fails.append(what)

    here = fuse_map()
    dups = [k for k, _v in here if ";D" in k]
    check(len(dups) > 0, "duplicate names (;D) present: %d, e.g. %s" % (len(dups), dups[:2]))
    check(here == fuse_map(), "element map identical twice in one process")
    out = os.path.join(tempfile.mkdtemp(prefix="foamcad-2192-"), "child.json")
    exe = os.path.join(FoamApp.getHomePath(), "bin", "FoamCADCmd.exe" if os.name == "nt" else "FoamCADCmd")
    run = subprocess.run([exe, os.path.abspath(__file__)], env=dict(os.environ, **{CHILD: out}),
                         capture_output=True, text=True, timeout=120)
    there = None
    if os.path.exists(out):
        with open(out, encoding="utf-8") as handle:
            there = [tuple(pair) for pair in json.load(handle)]
    check(there is not None, "second process wrote its map (rc=%s)" % run.returncode)
    if there is not None:
        differ = sorted({k for k, _ in here} ^ {k for k, _ in there})
        check(here == there, "element map identical across two processes (%s vs %s; %d names differ, e.g. %s)"
              % (digest(here), digest(there), len(differ), differ[:2]))
    print("RESULT: %s" % ("PASS" if not fails else "FAIL (%d)" % len(fails)), flush=True)
    return 1 if fails else 0


if __name__ in ("__main__", "fuse_name_determinism_check"):
    code = main()
    if __name__ == "__main__":
        sys.exit(code)
