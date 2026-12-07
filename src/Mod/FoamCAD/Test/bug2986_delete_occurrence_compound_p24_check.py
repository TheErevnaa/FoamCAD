# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-H, BUG-2986 (Medium): after Delete Occurrence the assembly's shape is correct at once.

Baseline fault (PLAN-023A A-L5-009, A4 recheck): after a GUI Delete Occurrence the Asm compound kept the stale shape
(volume 2000 with one 1000 mm3 occurrence left); undo and redo made it 1000.
Acceptance (PLAN-024 wave 1, lane 1-H): after Delete Occurrence the compound is correct at once (1000), also after a
Move, in one undo step.
Run: python Distribution/run_checks.py --filter bug2986_delete_occurrence_compound_p24_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, check, close, finish, mm  # noqa: E402


def volume(obj):
    """The assembly's compound as the audit read it (``obj.Shape``), else ``Part.getShape``."""
    import Part
    try:
        shape = obj.Shape
    except AttributeError:
        shape = Part.getShape(obj)
    return round(shape.Volume, 3) if shape is not None and not shape.isNull() else None


for move_first in (False, True):
    label = "after a Move" if move_first else "fresh"
    env = Env("P24Asm2986" + ("m" if move_first else "f"))
    env.box("PB", 10, 10, 10)
    asm = env.run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
    links = []
    for x in (0, 30):
        r = env.run("CAD.ASSEMBLY.INSERT", assembly=asm, source_document=env.doc.Name, source="PB",
                    position=[mm(x), mm(0), mm(0)])
        links.append(r.created[0].identifier)
    a = env.doc.getObject(asm)
    print(f"    {label}: Asm volume with two occurrences {volume(a)}")
    check(close(volume(a) or 0, 2000.0), f"{label}: fixture: Asm has two 1000 mm3 occurrences")
    if move_first:
        r = env.run("CAD.ASSEMBLY.DRAG", assembly=asm, target=links[1], translation=[mm(5), mm(0), mm(0)],
                    commit=True)
        check(r.succeeded, f"{label}: fixture: the occurrence moved ({r.message if not r.succeeded else 'ok'})")
    steps = len(env.doc.UndoNames)
    r = env.run("CAD.ASSEMBLY.DELETE.OCCURRENCE", assembly=asm, target=links[1])
    check(r.succeeded, f"{label}: Delete Occurrence committed")
    vol = volume(a)
    print(f"    {label}: Asm volume after delete {vol}, touched={'Touched' in a.State}")
    check(close(vol or 0, 1000.0), f"{label}: the Asm compound is 1000 mm3 right after the delete (got {vol})")
    check(len(env.doc.UndoNames) == steps + 1, f"{label}: one undo step ({env.doc.UndoNames[:3]})")
    env.doc.undo()
    check(close(volume(a) or 0, 2000.0), f"{label}: undo restores 2000 mm3 (got {volume(a)})")
    env.doc.redo()
    check(close(volume(a) or 0, 1000.0), f"{label}: redo gives 1000 mm3 (got {volume(a)})")
finish("bug2986_delete_occurrence_compound_p24_check")
