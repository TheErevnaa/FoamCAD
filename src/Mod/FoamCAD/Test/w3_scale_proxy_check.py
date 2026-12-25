# SPDX-License-Identifier: LGPL-2.1-or-later
"""W3 N9-21: collision and measurement never silently use a lightweight display proxy.

A lightweight occurrence links a bounding-box stand-in, not the exact part. Two parts whose boxes
overlap while their exact shapes keep clear of each other (a sphere past the corner of a block) are the
discriminating case: an interference run on the proxies would report a collision that does not exist.

Pass for a lightweight assembly = the operation refuses and names lightweight, or it reports from the exact
geometry (no collision here). Fail = it succeeds and reports a collision that only the proxies have.
Headless; run through Distribution/run_checks.py (FoamCADCmd).
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402

import q20_scale_fixture as fixture  # noqa: E402
from foamcad.cad import assembly_scale  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def build(doc):
    block = doc.addObject("Part::Feature", "Block")
    block.Shape = Part.makeBox(20, 20, 10)
    ball = doc.addObject("Part::Feature", "Ball")
    ball.Shape = Part.makeSphere(10)
    for item in (block, ball):
        item.Visibility = False
    assembly = doc.addObject("Assembly::AssemblyObject", "Assembly")
    made = []
    for name, source, at in (("OccBlock", block, (0, 0, 0)), ("OccBall", ball, (28, 28, 5))):
        link = assembly.newObject("App::Link", name)
        link.LinkedObject = source
        link.Placement = FoamApp.Placement(FoamApp.Vector(*at), FoamApp.Rotation())
        made.append(link)
    doc.recompute()
    return assembly, made


def interference(run, assembly):
    result = run("CAD.ASSEMBLY.INTERFERENCE", ok=False, assembly=assembly.Name)
    report = None
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "kind", "") == "interference_report":
            report = artifact.payload
    return result, report


def judge(tag, result, report):
    """True when the outcome is honest about a lightweight assembly."""
    if not result.succeeded:
        ok = "lightweight" in result.message.lower()
        check(tag + "refused and names lightweight (%s)" % result.message[:110], ok)
        return
    count = (report or {}).get("interference_count")
    check(tag + "succeeded; interference_count=%r, must be 0 (the exact shapes do not touch)" % count,
          count == 0)


def try_candidate_guard():
    """W3S_TRY_GUARD=1: apply the proposed fix for assembly_tools.leaf_occurrences in memory, to show it turns the
    red lines green without editing another agent's file. The same three lines go into leaf_occurrences' walk()."""
    from foamcad.cad import assembly_tools

    original = assembly_tools.leaf_occurrences

    def guarded(assembly, **options):
        for link in assembly_scale.occurrences(assembly):
            if assembly_scale.is_lightweight(link):
                raise assembly_tools._helpers()[0](
                    "%s is lightweight (a bounding-box stand-in); restore the exact shape (Lightweight, "
                    "Show as Exact shape) before comparing geometry" % link.Label)
        return original(assembly, **options)

    assembly_tools.leaf_occurrences = guarded


def main() -> int:
    import os

    if os.environ.get("W3S_TRY_GUARD") == "1":
        try_candidate_guard()
        print("[INFO] candidate guard applied in memory", flush=True)
    doc = FoamApp.newDocument("W3ScaleProxy")
    try:
        run = fixture.session(doc)
        assembly, links = build(doc)
        names = [link.Name for link in links]

        result, report = interference(run, assembly)
        check("exact control: interference runs and finds 0 collisions (%s)" %
              (report or {}).get("interference_count"),
              result.succeeded and (report or {}).get("interference_count") == 0)
        ball = [e for e in report["pairs"]] if report else []
        check("exact control: the boxes do overlap but the pair is not reported as interfering",
              all(not row["interferes"] for row in ball))

        run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly=assembly.Name, targets=names)
        check("both occurrences are lightweight", assembly_scale.summary(assembly)["lightweight"] == 2)
        result, report = interference(run, assembly)
        judge("lightweight both: ", result, report)

        run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly=assembly.Name, targets=[names[0]], enabled=False)
        result, report = interference(run, assembly)
        judge("lightweight one: ", result, report)

        run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly=assembly.Name, targets=[names[1]], enabled=False)
        result, report = interference(run, assembly)
        check("restored to exact: finds 0 collisions again",
              result.succeeded and (report or {}).get("interference_count") == 0)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("W3 SCALE PROXY: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
