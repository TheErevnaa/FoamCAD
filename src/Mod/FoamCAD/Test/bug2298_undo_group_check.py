# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2298 native check (FoamCADCmd): a workflow run with undo_group is ONE undo step, all-or-nothing.
Run:  FoamCADCmd Test/bug2298_undo_group_check.py
"""
from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

from foamcad.agent import JobManager, JobStep  # noqa: E402


def steps(n, bad=False):
    rows = [JobStep("CAD.PRIMITIVE.CREATE", {"kind": "box", "name": f"Box{i}", "length": mm(5), "width": mm(5),
                                             "height": mm(5)}) for i in range(n)]
    if bad:
        rows.append(JobStep("CAD.PRIMITIVE.CREATE", {"kind": "nonsense", "name": "Bad"}))
    return rows


def main():
    env = Env("bug2298")
    doc = env.doc
    print("[1] a plain run leaves one undo step per command")
    JobManager(env.facade).run(steps(4))
    check(len(doc.UndoNames) >= 4, f"undo steps after 4 commands: {len(doc.UndoNames)}")
    for _ in range(len(doc.UndoNames)):
        doc.undo()
    check(not [o for o in doc.Objects if o.Name.startswith("Box")], "undone to an empty document")

    print("[2] undo_group=True: one transaction")
    before = len(doc.UndoNames)
    result = JobManager(env.facade).run(steps(4), undo_group=True)
    check(result.ok, "the grouped run succeeded")
    check(len(doc.UndoNames) == before + 1, f"exactly one undo step added ({before} -> {len(doc.UndoNames)})")
    doc.undo()
    check(not [o for o in doc.Objects if o.Name.startswith("Box")], "ONE undo removes all four boxes")
    doc.redo()
    check(len([o for o in doc.Objects if o.Name.startswith("Box")]) == 4, "one redo brings them back")
    doc.undo()

    print("[3] a failing step discards the whole group")
    head = env.graph.head
    before = len(doc.UndoNames)
    result = JobManager(env.facade).run(steps(3, bad=True), undo_group=True)
    check(not result.ok and result.rolled_back, "the failed grouped run is rolled back")
    check(not [o for o in doc.Objects if o.Name.startswith("Box")], "no box survived")
    check(env.graph.head == head and len(doc.UndoNames) == before, "head rewound and no undo step left")
    finish("BUG2298")


main()
