# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 30, runtime: work that grows out of hand (F-16-1, 12, 13, 14, 15).

A long text in one sketch costs about what the same letters cost in several; a wrap's time does not follow the cube of
the gap close; a pattern up to a sketch without geometry, now or emptied later, is refused before any list is built;
counts have a limit that the refusal names.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np  # noqa: E402
from changeset_canon import check, finish  # noqa: E402
from p38_l30_support import Rig, mm  # noqa: E402

WORDS = "The quick brown fox jumps over the lazy dog and runs away from it"


def seconds(work):
    start = time.perf_counter()
    result = work()
    return time.perf_counter() - start, result


def text():
    rig = Rig()
    parts = [rig.sketch(f"Part{i}") for i in range(5)]
    whole = rig.sketch("Whole")

    def write(sketch, letters):
        return rig.run("CAD.SKETCH.TEXT", sketch=sketch.Name, text=letters, height=mm(5), position=[mm(0), mm(0)])
    split, done = seconds(lambda: [write(s, WORDS[10 * i:10 * i + 10]) for i, s in enumerate(parts)])
    check(all(r.succeeded for r in done), "control: five sketches of 10 letters (%.2f s)" % split)
    one, result = seconds(lambda: write(whole, WORDS[:50]))
    check(result.succeeded and one < 4 * split,
          "F-16-12: 50 letters in one sketch cost %.2f s, less than 4 times the five sketches" % one)
    check(whole.solve() == 0, "the sketch with the long text solves")


def wrap():
    from foamcad.prep import wrap_kernel
    corners = np.array([[x, y, z] for x in (0, 20) for y in (0, 20) for z in (0, 10)], float)
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    box = np.array([[corners[a], corners[b], corners[c]] for a, b, c, _d in quads]
                   + [[corners[a], corners[c], corners[d]] for a, _b, c, d in quads])
    small, first = seconds(lambda: wrap_kernel.wrap_envelope(box, resolution=2.0, gap_close=10))
    check(len(first.faces) > 0, "control: gap close 10 mm (%.2f s)" % small)
    large, second = seconds(lambda: wrap_kernel.wrap_envelope(box, resolution=2.0, gap_close=60))
    check(len(second.faces) == len(first.faces) and large < 2.0, "F-16-13: gap close 60 mm takes %.2f s, under 2 s" % large)


def pattern():
    from foamcad.cad import pattern_ext
    rig = Rig()
    rig.box()
    sketch = rig.sketch("Ref")
    asked, real = [], pattern_ext.linear_offsets

    def watched(count, *rest):  # a fault here would take all memory: seen, not suffered
        asked.append(count)
        if count > 10 * pattern_ext.MAX_INSTANCES:
            raise pattern_ext.PatternExtError("the check stopped a list of %.1e places" % count)
        return real(count, *rest)
    pattern_ext.linear_offsets = watched
    try:
        up_to = dict(base="Box", axis="X", spacing=mm(25), up_to="Ref")
        r = rig.run("CAD.PATTERN.LINEAR", **up_to)
        check(not r.succeeded and "Ref" in r.message and not [c for c in asked if c > 10000],
              "F-16-1: up to an empty sketch is refused by name: %s" % r.message[:120])
        rig.run("CAD.SKETCH.RECTANGLE", sketch="Ref", points=[[mm(100), mm(0)], [mm(120), mm(10)]])
        r = rig.run("CAD.PATTERN.LINEAR", **up_to)
        check(r.succeeded, "control: up to the drawn sketch")
        asked.clear()
        sketch.delGeometries(list(range(sketch.GeometryCount)))
        rig.doc.recompute()
        check(not [c for c in asked if c > 10000], "F-16-1: the reference emptied later asks for no endless list")
    finally:
        pattern_ext.linear_offsets = real
    try:
        built = len(pattern_ext.parse_skip("1-200000"))
    except pattern_ext.PatternExtError:
        built = 0
    check(built <= 10000, "F-16-1: skip '1-200000' does not build %d numbers" % built)


def limits():
    from foamcad.facade import params
    for operation, key, good, bad, rest in (
            ("CAD.BIM.STAIRS", "steps", 2000, 2001, {}),
            ("CAD.PATTERN.LINEAR", "count", 10000, 10001, {"base": "Box", "spacing": mm(25)}),
            ("CAD.PATTERN.CIRCULAR", "count", 10000, 10001, {"base": "Box"}),
            ("CAD.PATTERN.DRIVEN", "count", 10000, 10001, None)):
        if rest is None:
            from foamcad.facade.param_spec import SPEC
            check(SPEC[operation][key].type.maximum == good, "F-16-15: %s %s has the limit %d" % (operation, key, good))
            continue
        try:
            params.check(operation, {**rest, key: good})
            check(True, "control: %s %s=%d is allowed" % (operation, key, good))
        except ValueError as exc:
            check(False, "control: %s %s=%d: %s" % (operation, key, good, exc))
        try:
            params.check(operation, {**rest, key: bad})
            check(False, "F-16-14/15: %s %s=%d is refused" % (operation, key, bad))
        except ValueError as exc:
            check("<=" in str(exc), "F-16-14/15: %s %s=%d is refused with the limit: %s" % (operation, key, bad, exc))


def stairs():
    rig = Rig()
    # Large enough for 2001 steps, or the smallest size of a step refuses them first.
    made = rig.run("CAD.BIM.STAIRS", steps=17, height=mm(30000), length=mm(60000))
    check(made.succeeded, "control: stairs of 17 steps %s" % made.message[:100])
    name = next(o.Name for o in rig.doc.Objects if "NumberOfSteps" in o.PropertiesList)
    result = rig.run("CAD.FEATURE.SET", object=name, property="NumberOfSteps", value=20)
    check(result.succeeded, "control: 20 steps by CAD.FEATURE.SET %s" % result.message[:100])
    result = rig.run("CAD.FEATURE.SET", object=name, property="NumberOfSteps", value=2001)
    check(not result.succeeded and "2000" in result.message,
          "F-16-14: 2001 steps by CAD.FEATURE.SET is refused with the limit: %s" % result.message[:150])


for part in (stairs, limits, pattern, wrap, text):
    part()
finish("p38_l30_no_growth_check")
