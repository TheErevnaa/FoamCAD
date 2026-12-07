# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2742 (High): CAD.SPLIT_LINE ``faces`` validators agree.

Baseline fault (PLAN-023 L1-016, root cause of L1-001): facade/params.py ``_INDEX_LISTS`` requires integer indices for
``faces`` while param_spec declares ``faces`` as OBJECTS ('Obj.FaceN'); over MCP a list of ints and a list of names
are both refused, only a bare string validates; the GUI pre-fills 'Box.Face6' and is refused.
Acceptance (PLAN-024 wave 1, lane 1-G): ``faces`` validators agree for SPLIT_LINE: the GUI default (a bare
'Box.Face6'), a list of ints and a list of names per the spec are all accepted and give the same split.

Fixture: Box 20x20x20 and a sketch line crossing its top face (Face6) at x=10 (the b1_splitline_check fixture; the
L1 'splitline' fixture, a centred 10x10 constrained sketch, does not divide any face even without ``faces``). The
GUI panel sends the picked faces as a list of names, so the list-of-names case is the GUI's payload.
Run: python Distribution/run_checks.py --filter bug2742_split_line_faces_p24_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import Env, check, close, finish, line2, make_sketch, xy_plane  # noqa: E402


def attempt(tag, faces):
    env = Env("P24Split2742" + tag)
    env.box("Box", 20, 20, 20)
    make_sketch(env, "Cut", xy_plane(20), [line2((10, -5), (10, 25))])
    r = env.run("CAD.SPLIT_LINE", quiet=True, target="Box", tool="Cut", mode="project", faces=faces)
    print(f"    [{tag}] faces={faces!r} -> {'committed' if r.succeeded else str(r.message)[:240]}")
    check(r.succeeded, f"faces={faces!r} is accepted ({tag})")
    if not r.succeeded:
        return None
    s = env.last(r).Shape
    return len(s.Faces), round(s.Area, 6)


results = {}
results["gui_default"] = attempt("Str", "Box.Face6")
results["int_list"] = attempt("Int", [6])
results["name_list"] = attempt("Names", ["Box.Face6"])
print(f"    results (faces, area): {results}")
got = [v for v in results.values() if v is not None]
check(len(got) == 3 and len(set(got)) == 1, "the three spellings give the same split")
check(bool(got) and got[0][0] == 7 and close(got[0][1], 2400.0, 1e-6),
      f"the top face is split in two: 7 faces, total area 2400 (got {got[0] if got else None})")
finish("bug2742_split_line_faces_p24_check")
