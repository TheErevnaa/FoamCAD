# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1570: an exchange export must not consume the next model undo.

Oracle: export STEP and BREP after an undoable move. The authoring head and
undo count stay unchanged, receipt identifies that retained authoring revision,
and one undo still reverses the move. Written files remain readable afterward.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import FoamApp
# Exercise the deployed module copy, including when this new oracle is run
# against the pre-fix binary/module tree to retain the real red baseline.
sys.path.insert(0, str(Path(FoamApp.getHomePath()) / 'Mod/FoamCAD/Test'))
from a7_env import Env, check, failures, mm
import Part
from foamcad.facade import Actor, Command, Source
import foamcad.facade.dispatch as dispatch
print('export undo module under test:', dispatch.__file__, flush=True)

root = Path(os.environ.get('FOAMCAD_EXPORT_UNDO_OUT', tempfile.mkdtemp(prefix='export-undo-')))
root.mkdir(parents=True, exist_ok=True)
env = Env('ExportUndo')
from foamcad.publish.handlers import register_all
register_all(env.facade)
env.doc.UndoMode = 1
obj = env.doc.addObject('Part::Feature', 'Box')
obj.Shape = Part.makeBox(7, 8, 9)
env.doc.recompute()
try:
    # A facade move provides the real transaction which export must not hide.
    move = env.run('DIRECT.MOVE.BODY', base='Box', position=[mm(3), mm(0), mm(0)])
    check(move.succeeded, 'fixture move commits')
    moved = obj.Shape.BoundBox.XMin
    head = str(env.facade.head)
    undo = env.doc.UndoCount
    check(abs(moved - 3) < 1e-8 and undo > 0, 'fixture has the declared translated geometry and undo')
    for kind, suffix in (('STEP', 'step'), ('BREP', 'brep')):
        path = root / ('body.' + suffix)
        command = Command(command_id='DOC.EXPORT.' + kind, actor=Actor.USER, source=Source.GUI,
                          expected_revision=env.facade.head, idempotency_key='export-undo-' + kind,
                          params=dict(path=str(path)))
        result = env.facade.execute(command)
        check(result.succeeded and path.is_file(), kind + ': export writes its file')
        check(env.doc.UndoCount == undo, kind + ': export adds no invisible undo step')
        check(str(env.facade.head) == head, kind + ': export keeps the authoring revision')
        receipt = json.loads(Path(str(path) + '.json').read_text(encoding='utf-8'))
        check(receipt['revision'] == head, kind + ': receipt names the retained authoring revision')
        replay = env.facade.execute(command)
        check(replay.succeeded and 'replay' in replay.message and env.doc.UndoCount == undo,
              kind + ': identical retry does not rewrite the existing file or add undo')
        shape = Part.read(str(path))
        check(shape.isValid() and abs(shape.Volume - 504) < 1e-6 and abs(shape.BoundBox.XMin - 3) < 1e-6,
              kind + ': independent kernel read matches closed form and exported position')
    env.doc.undo()
    check(abs(obj.Shape.BoundBox.XMin) < 1e-8, 'one undo after export reverses the model move')
    check(all((root / ('body.' + ext)).is_file() for ext in ('step', 'brep')), 'undo preserves exchange files')
finally:
    FoamApp.closeDocument(env.doc.Name)
print('w4_export_undo completed: %d failure(s)' % len(failures), flush=True)
sys.exit(1 if failures else 0)
