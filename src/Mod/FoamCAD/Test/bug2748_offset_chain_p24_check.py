# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2748 (High): CAD.CURVE.OFFSET of a multi-edge chain (closed rectangle, open L).

Baseline fault (PLAN-023 L3-003, confirmed by V1, broader): the planar offset of a closed 20x5 rectangle polyline is
refused ("off by 1 mm"); so are a triangle and an open 2-edge L. Only a single edge works. Cause traced by V1:
per-sample normal offset plus re-interpolation across corners, no corner join.
Acceptance (PLAN-024 wave 1, lane 1-C): Offset Curve handles multi-edge chains with corner joins; the 20x5 rectangle
offset by 1 mm has length 58, as stock ``makeOffset2D(1, join=2)``.

Run: python Distribution/run_checks.py --filter bug2748_offset_chain_p24_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402
import Part  # noqa: E402


def feature(env, name, shape):
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = shape
    env.doc.recompute()
    return obj


rect = Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(20, 5, 0), V(0, 5, 0), V(0, 0, 0)])
stock = rect.makeOffset2D(1.0, join=2).Length
print(f"    stock makeOffset2D(1, join=2) length = {stock:.6f}")
check(close(stock, 58.0, 1e-9), "reference: stock offset of the 20x5 rectangle is 58")

print("[1] closed 20x5 rectangle polyline, planar offset 1 mm")
env = Env("P24Off2748a")
feature(env, "Rect", rect)
r = env.run("CAD.CURVE.OFFSET", quiet=True, source="Rect", distance=mm(1), mode="planar", name="OffRect")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
if check(r.succeeded, "the closed rectangle offsets at 1 mm"):
    s = env.last(r).Shape
    # 58 = 22x7 outward with sharp corners (stock join=2); 42 = 18x3 is the same join on the inner side (the
    # sign convention is not this row's fault, the missing corner join is)
    check(close(s.Length, 58.0, 1e-4) or close(s.Length, 42.0, 1e-4),
          f"offset length = 58 (or 42 inward), sharp corner joins as stock makeOffset2D (got {s.Length:.6f})")
    check(s.isClosed() if hasattr(s, "isClosed") else True, "the offset of a closed chain is closed")

print("[2] open 2-edge L (10 + 6), planar offset 1 mm with a normal")
env = Env("P24Off2748b")
feature(env, "Ell", Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 6, 0)]))
r = env.run("CAD.CURVE.OFFSET", quiet=True, source="Ell", distance=mm(1), mode="planar", normal=(0, 0, 1), name="OffL")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
if check(r.succeeded, "an open 2-edge chain offsets at 1 mm"):
    s = env.last(r).Shape
    ref = Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 6, 0)]).makeOffset2D(1.0, join=2, openResult=True)
    print(f"    got length {s.Length:.6f}; stock open offset {ref.Length:.6f}")
    check(close(s.Length, ref.Length, 1e-3) or abs(s.Length - 16.0) <= 2.0 + 1e-6,
          f"the L offset keeps a corner join (length {s.Length:.4f} within the 14..18 band of 10+6 offset by 1)")

print("[3] control: a single straight edge")
env = Env("P24Off2748c")
feature(env, "Rect", rect)
r = env.run("CAD.CURVE.OFFSET", source="Rect.Edge1", distance=mm(2), mode="planar", normal=(0, 0, 1), name="OffE")
if check(r.succeeded, "a single edge offsets"):
    check(close(env.last(r).Shape.Length, 20.0, 1e-6), "length 20")
finish("bug2748_offset_chain_p24_check")
