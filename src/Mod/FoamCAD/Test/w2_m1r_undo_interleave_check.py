# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 N9-M1R, gate 3 (BUG-1441 / BUG-378): a facade edit on a document that is not the active one
leaves no step on the active one, and FoamCAD's linked-document undo still works.

Native (FoamCADCmd), API route: facade commands. FoamCAD's `Document::_openTransaction` parks an empty
"-> label" step (same transaction id) on the application's active document whenever another document opens a
transaction, and clears that document's redo list while doing so. The user sees a dead Undo in the document
they are looking at and loses their Redo. Every row asserts the exact undo/redo names of BOTH documents and
the exact content (object name, type, volume, face count), not counts.

Run:  run.sh N9-M1R checks w2_m1r_undo_interleave <out>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, check, failures, finish, mm  # noqa: E402

import FoamApp  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Source  # noqa: E402

LABEL = "FoamCAD: Primitive Create"
_n = [0]


def session(name):
    env = Env(name)
    from foamcad.prep.handlers import register_all as register_prep
    register_prep(env.facade)  # DOC.HISTORY.* live with the prep handlers
    env.doc.UndoMode = 1
    env.doc.MaxUndoStackSize = 200
    return env


def content(doc):
    def shape(o):
        s = getattr(o, "Shape", None)
        return None if s is None or s.isNull() else (round(s.Volume, 6), len(s.Faces))
    return sorted((o.Name, o.TypeId, shape(o)) for o in doc.Objects)


def box(env, edge, mode=ExecutionMode.EXECUTE, kind="box"):
    _n[0] += 1
    return env.facade.execute(Command(
        command_id="CAD.PRIMITIVE.CREATE", actor=Actor.USER, source=Source.GUI,
        expected_revision=env.graph.head, idempotency_key=f"m1r-{_n[0]}", mode=mode,
        params=dict(kind=kind, length=mm(edge), width=mm(edge), height=mm(edge))))


def history(env, op):
    _n[0] += 1
    return env.facade.execute(Command(
        command_id=op, actor=Actor.USER, source=Source.GUI,
        expected_revision=env.graph.head, idempotency_key=f"m1r-{_n[0]}", params={}))


def names(doc):
    return list(doc.UndoNames), list(doc.RedoNames)


def active_name():
    doc = FoamApp.activeDocument()
    return None if doc is None else doc.Name


def activate(env):
    FoamApp.setActiveDocument(env.doc.Name)


A = session("M1RA")
B = session("M1RB")
activate(A)

print("[1] a background edit leaves the active document's undo AND redo lists alone")
check(box(A, 5).succeeded, "A: user edit 1")
check(history(A, "DOC.HISTORY.UNDO").succeeded, "A: undone (a redo is now available)")
check(names(A.doc) == ([], [LABEL]), f"A before: undo [] redo [{LABEL}] (got {names(A.doc)})")
a_content = content(A.doc)
r = box(B, 10)
check(r.succeeded, "B (not active): box 10 committed")
check(names(B.doc) == ([LABEL], []), f"B: exactly one real step (got {names(B.doc)})")
check(names(A.doc) == ([], [LABEL]), f"A after B's edit: no placeholder, redo kept (got {names(A.doc)})")
check(content(A.doc) == a_content, "A content untouched")
check(active_name() == "M1RA", f"the application's active document is restored (got {active_name()})")
check(history(A, "DOC.HISTORY.REDO").succeeded and names(A.doc) == ([LABEL], []),
      f"A: the redo still works (got {names(A.doc)})")

print("[2] refused and dry-run edits on the background document leave nothing anywhere")
b_names, a_names = names(B.doc), names(A.doc)
bad = box(B, 10, kind="nonsense")
check(not bad.succeeded, "B: refused edit is refused")
check(names(B.doc) == b_names and names(A.doc) == a_names, "refusal: no step in either document")
dry = box(B, 12, mode=ExecutionMode.DRY_RUN)
check(dry.succeeded or dry.status.name == "PLANNED", f"B: dry run planned ({dry.status})")
check(names(B.doc) == b_names and names(A.doc) == a_names, "dry run: no step in either document")
check(active_name() == "M1RA", "active document restored after refusal and dry run")

print("[3] interleaved edits, exact history and content in both documents, then unwind")
plan = [("A", "A"), ("B", "A"), ("B", "B"), ("A", "B"), ("A", "A"), ("B", "A"), ("A", "B"), ("B", "B")] * 3
envs = {"A": A, "B": B}
snap = {k: [content(e.doc)] for k, e in envs.items()}      # content after each kept step
want = {k: names(e.doc)[0] for k, e in envs.items()}       # expected undo names
start = dict(want)                                          # undo names before the interleaving
for i, (target, active) in enumerate(plan):
    activate(envs[active])
    other = "B" if target == "A" else "A"
    other_before = (names(envs[other].doc), content(envs[other].doc))
    r = box(envs[target], 20 + i)
    ok = r.succeeded
    want[target] = want[target] + [LABEL]
    snap[target].append(content(envs[target].doc))
    if not (ok and names(envs[target].doc)[0] == want[target]
            and (names(envs[other].doc), content(envs[other].doc)) == other_before
            and active_name() == envs[active].doc.Name):
        check(False, f"round {i}: edit {target} while {active} active -> {names(A.doc)} / {names(B.doc)}")
        break
else:
    check(True, f"{len(plan)} interleaved edits: every step exact in both documents, the other document untouched, "
                "active document restored")
check(names(A.doc)[0] == want["A"] and names(B.doc)[0] == want["B"], "full undo lists are exactly the edits made")
for key in "AB":
    env, other = envs[key], envs["B" if key == "A" else "A"]
    activate(env)
    other_state = (names(other.doc), content(other.doc))
    good = True
    for step in range(len(snap[key]) - 1, 0, -1):
        good &= history(env, "DOC.HISTORY.UNDO").succeeded and content(env.doc) == snap[key][step - 1]
    check(good and names(env.doc)[0] == start[key] and (names(other.doc), content(other.doc)) == other_state,
          f"{key}: {len(snap[key]) - 1} undos walk back through the exact recorded contents; the other document is untouched")
    for step in range(1, len(snap[key])):
        good &= history(env, "DOC.HISTORY.REDO").succeeded and content(env.doc) == snap[key][step]
    check(good and names(env.doc)[0] == want[key], f"{key}: the same number of redos restores every recorded content")

print("[4] a command that really touches both documents keeps FoamCAD's linked-document undo")
LINKED = "LinkedTouch"
original = B.facade._handlers["CAD.PRIMITIVE.CREATE"]


def touching_both(ctx):
    original(ctx)
    A.doc.addObject("Part::Box", LINKED)   # the other (active) document changes inside the same transaction


B.facade._handlers["CAD.PRIMITIVE.CREATE"] = touching_both
activate(A)
a_before, b_before = content(A.doc), content(B.doc)
a_undo, b_undo = names(A.doc)[0], names(B.doc)[0]
r = box(B, 33)
B.facade._handlers["CAD.PRIMITIVE.CREATE"] = original
check(r.succeeded, "B: a command that also adds an object to the active document A")
check(any(row[0] == LINKED for row in content(A.doc)), "A really gained the linked object")
check(len(names(A.doc)[0]) == len(a_undo) + 1, f"A: exactly one new step for it (got {names(A.doc)[0][len(a_undo):]})")
check(len(names(B.doc)[0]) == len(b_undo) + 1 and names(B.doc)[0][-1] == LABEL, "B: exactly one new step, its own label")
a_after, b_after = content(A.doc), content(B.doc)
A.doc.undo()
check(content(A.doc) == a_before, "undo in A removes the linked object")
B.doc.undo()
check(content(B.doc) == b_before, "undo in B removes B's box")
A.doc.redo()
B.doc.redo()
check(content(A.doc) == a_after and content(B.doc) == b_after, "redo restores both documents exactly")
check(active_name() == "M1RA", "active document restored after the linked command")

print("[5] with the edited document active nothing changes (the common path)")
activate(B)
before = names(B.doc)[0]
check(box(B, 7).succeeded and names(B.doc)[0] == before + [LABEL] and active_name() == "M1RB",
      "B active: one step, active document untouched")

for e in (A, B):
    FoamApp.closeDocument(e.doc.Name)
finish("W2 M1R UNDO INTERLEAVE CHECK")
