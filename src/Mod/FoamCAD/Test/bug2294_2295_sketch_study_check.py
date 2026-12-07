# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2293 / 2294 / 2295 / 2281 native check (FoamCADCmd): rounded-rectangle sketch bindings move jointly,
and PARAM.STUDY.RUN records a failing point instead of aborting.

* 10 x 10 mm nose station, corner radius 4: width 10 -> 9 / height 10 -> 8.5 and 10 -> 12 / 10 -> 12
  through PARAM.SET + PARAM.REGENERATE (BUG-2295; the tail-station jump of BUG-2293 is the same joint move);
* PARAM.SET rebuild:true writes the sketch bindings with no PARAM.REGENERATE (BUG-2281 repro attempt);
* a 6-point study over the three bound parameters returns a table; a point that cannot be reached is a
  `failed` row, the others keep their measures, and the model is back at its starting values (BUG-2294).
Run:  FoamCADCmd Test/bug2294_2295_sketch_study_check.py
"""
from _bugfix_env import Env, check, finish, mm, rounded_rectangle  # noqa: E402,I001


def datum(sk, name):
    return float(sk.Constraints[sk.getIndexByName(name)].Value)


def main():
    env = Env("bug2294")
    sk = rounded_rectangle(env.doc, "Nose", 10.0, 10.0, 4.0)
    for name, value in (("Width", 10.0), ("Height", 10.0), ("Corner", 4.0)):
        check(env.run("PARAM.REGISTER", name=name, value=mm(value), minimum=mm(0.5)).succeeded, f"register {name}")
    for parameter, constraint in (("width", "w"), ("height", "h"), ("corner", "rad")):
        r = env.run("PARAM.BIND.SKETCH", parameter=parameter, object="Nose", constraint=constraint)
        check(r.succeeded, f"bind {parameter} -> Nose.{constraint}: {r.message}")

    print("[1] BUG-2295: joint moves of the rounded rectangle")
    # both sides stay above 2 x the corner radius (8): 7.5 high with radius 4 has no solution
    for width, height in ((9.0, 8.5), (12.0, 12.0), (10.0, 10.0)):
        r = env.run("PARAM.REGENERATE", values={"width": mm(width), "height": mm(height)})
        check(r.succeeded, f"regenerate width {width} height {height}: {r.message}")
        check(abs(datum(sk, "w") - width) < 1e-6 and abs(datum(sk, "h") - height) < 1e-6,
              f"sketch datums follow ({datum(sk, 'w'):.4f} x {datum(sk, 'h'):.4f})")

    print("[2] BUG-2281: PARAM.SET rebuild:true applies the binding by itself")
    r = env.run("PARAM.SET", parameter="Width", value=mm(11.0), rebuild=True)
    check(r.succeeded, f"PARAM.SET rebuild:true: {r.message}")
    check(abs(datum(sk, "w") - 11.0) < 1e-6, f"the bound sketch constraint is 11 with no PARAM.REGENERATE ({datum(sk, 'w')})")
    env.run("PARAM.SET", parameter="Width", value=mm(10.0), rebuild=True)

    print("[3] BUG-2294: the study records failures and keeps the other points")
    points = [{"width": mm(w), "height": mm(h), "corner": mm(c)}
              for w, h, c in ((8.5, 7.5, 3.0), (12, 12, 4.5), (9, 11, 3.5), (0.6, 0.6, 3.9), (10.5, 9.5, 4.0), (11, 8, 2.5))]
    r = env.run("PARAM.STUDY.RUN", points=points, measures=["area"], objects=["Nose"])
    check(r.succeeded, f"the study returns a table: {r.message}")
    table = next((a.payload for a in r.artifacts if a.kind == "parameter_study"), {})
    rows = table.get("rows", [])
    check(len(rows) == 6, f"six rows come back ({len(rows)})")
    check(any(row["status"] == "ok" for row in rows), "reachable points have their measures")
    # only point 4 (0.6 x 0.6 with a corner of 3.9) is impossible; a failure must not take the points after it down
    check([row["index"] for row in rows if row["status"] == "failed"] == [4],
          f"exactly the impossible point fails ({[(row['index'], row['status']) for row in rows]})")
    for row in rows:
        if row["status"] == "failed":
            print(f"    point {row['index']} failed: {row['reason']}", flush=True)
    check(abs(datum(sk, "w") - 10.0) < 1e-6 and abs(datum(sk, "h") - 10.0) < 1e-6 and abs(datum(sk, "rad") - 4.0) < 1e-6,
          "the sketch is back at the starting values after the study")
    finish("BUG2294_2295")


main()
