# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1661/1730 native restore abort: real observer request, cleanup and retry.

No timer or raised Python exception substitutes for native interruption. Requests
come from a document observer, the same boundary as the GUI progress adapter.
The separate GUI check drives real Esc and Cancel with OS input.
"""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import check as _check, failures

def check(label, condition, detail=''):
    _check(condition, label + (' -- ' + str(detail) if detail != '' else ''))

root = Path(os.environ.get('FOAMCAD_RESTORE_OUT', tempfile.mkdtemp(prefix='restore-abort-')))
root.mkdir(parents=True, exist_ok=True)
path = root / 'cancel-restore.FCStd'
fixture = FoamApp.newDocument('AbortFixture')
for i in range(600):
    obj = fixture.addObject('Part::Feature', 'Body%04d' % i)
    obj.Shape = Part.makeBox(2, 3, 4, FoamApp.Vector(i * 4, 0, 0))
fixture.recompute()
fixture.saveAs(str(path))
FoamApp.closeDocument(fixture.Name)
original_file = hashlib.sha256(path.read_bytes()).hexdigest()
prior = FoamApp.newDocument('AbortPrior')
prior.UndoMode = 1
solid = prior.addObject('Part::Feature', 'Keep')
solid.Shape = Part.makeBox(7, 8, 9)
prior.recompute()
prior_name = prior.Name
before = set(FoamApp.listDocuments())
records = []

class CancelObserver:
    def __init__(self, phase):
        self.phase = phase
        self.count = 0
        self.shapes = 0
        self.requested = None
        self.error = ''
    def slotCreatedObject(self, obj):
        if not obj.Document.Restoring:
            return
        self.count += 1
        if self.phase == 'objects' and self.count == 37:
            self.request()
    def slotChangedObject(self, obj, prop):
        if self.phase != 'files' or prop != 'Shape' or not obj.Document.Restoring or obj.Shape.isNull():
            return
        self.shapes += 1
        if self.shapes == 7:
            self.request()
    def request(self):
        self.requested = time.perf_counter()
        try:
            FoamApp.Base.ProgressIndicator().cancel()
        except Exception as exc:
            self.error = str(exc)

try:
    for attempt in range(6):
        phase = 'objects' if attempt < 3 else 'files'
        FoamApp.setActiveDocument(prior_name)
        observer = CancelObserver(phase)
        FoamApp.addDocumentObserver(observer)
        error = ''
        opened = None
        try:
            opened = FoamApp.openDocument(str(path))
        except Exception as exc:
            error = str(exc)
        finally:
            FoamApp.removeDocumentObserver(observer)
        delay = (time.perf_counter() - observer.requested) * 1000 if observer.requested else None
        record = dict(attempt=attempt, phase=phase, created=observer.count, restored_shapes=observer.shapes, error=error,
                      request_error=observer.error, request_to_return_ms=delay,
                      documents=sorted(FoamApp.listDocuments()))
        records.append(record)
        prefix = 'abort %s %d' % (phase, attempt)
        check(prefix + ': request reached the native API', observer.requested is not None and not observer.error, observer.error)
        check(prefix + ': native restore raised cancellation', 'cancel' in error.lower(), error)
        stopped_early = 37 <= observer.count <= 38 if phase == 'objects' else 7 <= observer.shapes <= 8
        check(prefix + ': stops before full restore (at most one object/file after request)', stopped_early, record)
        check(prefix + ': partial document removed before return', set(FoamApp.listDocuments()) == before)
        check(prefix + ': previous active document restored', FoamApp.ActiveDocument is not None and FoamApp.ActiveDocument.Name == prior_name)
        check(prefix + ': existing geometry and undo state intact', abs(solid.Shape.Volume - 504) < 1e-8 and len(prior.Objects) == 1 and prior.UndoCount == 0)
        check(prefix + ': source file bytes unchanged', hashlib.sha256(path.read_bytes()).hexdigest() == original_file)
        # Clean the old binary's intentionally failing red without leaking docs.
        for name in set(FoamApp.listDocuments()) - before:
            FoamApp.closeDocument(name)
    # Direct restore/load own an existing document: the new open-only request
    # must not interrupt them and leave a partial model without GUI finalization.
    for route in ('restore', 'load'):
        direct = FoamApp.newDocument('DirectRestore')
        direct.FileName = str(path)
        observer = CancelObserver('objects')
        FoamApp.addDocumentObserver(observer)
        direct_error = ''
        try:
            getattr(direct, route)(*([str(path)] if route == 'load' else []))
        except Exception as exc:
            direct_error = str(exc)
        finally:
            FoamApp.removeDocumentObserver(observer)
        check('direct ' + route + ': request arrived but did not abort',
              observer.requested is not None and not direct_error, direct_error)
        check('direct ' + route + ': full finalized model retained',
              len(direct.Objects) == 600 and not direct.Restoring
              and abs(sum(o.Shape.Volume for o in direct.Objects) - 14400) < 1e-6)
        FoamApp.closeDocument(direct.Name)
    retry = FoamApp.openDocument(str(path))
    check('normal open after six aborts restores every object', len(retry.Objects) == 600 and not retry.Restoring)
    check('normal retry geometry matches closed-form volume', abs(sum(o.Shape.Volume for o in retry.Objects) - 14400) < 1e-6)
    FoamApp.closeDocument(retry.Name)
    check('retry closes without residual partial documents', set(FoamApp.listDocuments()) == before)
finally:
    (root / 'native-restore-cancel.json').write_text(json.dumps(records, indent=2), encoding='utf-8')
    for name in set(FoamApp.listDocuments()) - (before - {prior_name}):
        FoamApp.closeDocument(name)
print('w4_restore_cancel completed: %d failure(s)' % len(failures), flush=True)
sys.exit(1 if failures else 0)
