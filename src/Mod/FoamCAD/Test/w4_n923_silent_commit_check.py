# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 F-D BUG-1902/1903/1904: requests that used to commit silently (headless).

A missing or unknown input is refused with a message that names the operation, the problem and the way out,
or, where the missing input has a documented default, commits with a warning that says the default was used.

Run:  foamcadcmd Test/w4_n923_silent_commit_check.py
"""
import sys
from pathlib import Path

import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, check, finish, mm  # noqa: E402


def fresh(tag):
    env = Env("SilentCommit" + tag)
    b = env.doc.addObject("Part::Feature", "Block")
    b.Shape = Part.makeBox(40, 40, 20)
    env.doc.recompute()
    return env


def names(env):
    return sorted(o.Name for o in env.doc.Objects)


# Refusals: nothing may be created.
env = fresh("A")
before = names(env)
r = env.run("DIRECT.PULL.PLANAR", base="Block", seed=1, distance=mm(5), target_body="Zzz", quiet=True)
check(not r.succeeded and "Zzz" in r.message and "target_body" in r.message, "unknown target_body is refused: " + r.message[:140])
check(names(env) == before, "the refused pull created no object")

env = fresh("B")
before = names(env)
placement = tuple(env.doc.Block.Placement.Base)
r = env.run("DIRECT.MOVE.BODY", base="Block", quiet=True)
check(not r.succeeded and "no motion" in r.message, "DIRECT.MOVE.BODY with no motion is refused: " + r.message[:140])
check(names(env) == before and tuple(env.doc.Block.Placement.Base) == placement, "the refused move changed nothing")
r = env.run("DIRECT.MOVE.BODY", base="Block", position=(mm(5), mm(0), mm(0)), quiet=True)
check(r.succeeded and abs(env.doc.Block.Placement.Base.x - 5) < 1e-9, "a move with a position still works")

# BUG-1902/1903/1904 (H-4): a missing selection or placement is refused outright; nothing may be created.
for tag, op, params, needles in (
    ("C", "CAD.CHAMFER", dict(base="Block", distance=mm(1)), ("no edges or faces", "edges=[", "nothing was changed")),
    ("D", "CAD.FILLET", dict(base="Block", radius=mm(1)), ("no edges or faces", "edges=[", "nothing was changed")),
    ("E", "CAD.HOLE", dict(base="Block", hole_type="simple", diameter=mm(3)), ("no face and no position", "face=", "nothing was changed")),
    ("F", "CAD.DATUM.CREATE", dict(kind="plane", name="D"), ("no reference and no position", "reference=", "nothing was changed")),
):
    env = fresh(tag)
    before = names(env)
    r = env.run(op, quiet=True, **params)
    check(not r.succeeded and all(n in r.message for n in needles),
          f"{op} without {'edges' if tag in 'CD' else 'placement'} is refused with the way out: {r.message[:170]}")
    check(names(env) == before and not r.warnings, f"the refused {op} created nothing and warned of no default")

# A fully specified request still works and carries no default warning.
env = fresh("G")
r = env.run("CAD.FILLET", base="Block", radius=mm(1), edges=[1], quiet=True)
check(r.succeeded and not any("documented default" in w for w in r.warnings), "CAD.FILLET with edges= works")
env = fresh("G2")
r = env.run("CAD.FILLET", base="Block", radius=mm(1), edges=list(range(1, 13)), quiet=True)
check(r.succeeded, "CAD.FILLET with all 12 edge indices given deliberately works")
env = fresh("G3")
r = env.run("CAD.CHAMFER", base="Block", distance=mm(1), faces=[1], quiet=True)
check(r.succeeded, "CAD.CHAMFER with faces= works")
env = fresh("H")
r = env.run("CAD.DATUM.CREATE", kind="plane", name="D", position=(mm(0), mm(0), mm(5)), quiet=True)
check(r.succeeded and not any("documented default" in w for w in r.warnings), "CAD.DATUM.CREATE with position= works")
env = fresh("I")
r = env.run("CAD.HOLE", base="Block", hole_type="simple", diameter=mm(3), position=(mm(10), mm(10), mm(0)), quiet=True)
check(r.succeeded, "CAD.HOLE with an explicit position (legacy axis path) works")

finish("W4 N923 SILENT COMMIT CHECK")
