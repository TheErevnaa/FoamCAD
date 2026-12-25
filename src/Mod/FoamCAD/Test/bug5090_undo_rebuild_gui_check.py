# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5090 live Qt: what Undo and Redo leave to rebuild runs in a worker; an opened file's first edit is taken back
without computing anything.

A fused bar is shelled through the boolean tree and the opening (as the P911 body, shell_benchmark_gui_check.py, but
in seconds). With no state on record and the size limit set to nothing, every rebuild after Undo/Redo goes to a
worker: it adds no undo step, keeps Redo, ends at the same solids, gives way to an Undo pressed while it runs, and
ends with the document. The file is then saved, closed and opened: Undo and Redo of its first edit bring back the very
same shapes, and a later edit upstream still rebuilds the whole shell.

Run: python Distribution/gui_evidence.py --script Test/bug5090_undo_rebuild_gui_check.py
"""
from job_wait import _pump_until, resolve, wait_idle  # noqa: E402
import shutil
import tempfile
import time
from pathlib import Path
from unittest import mock

import FoamApp as App
import FoamGui as Gui

from foamcad.cad import closed_shell, features
from foamcad.cad.handlers import GeometryError
from foamcad.facade import Actor, Command, Quantity, Source
from foamcad.facade.history import forget_states
from Gui import history_observer, job_host
from Gui.commands import invoke, session

failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(seconds):
    _pump_until(lambda: False, seconds)


def mm(value):
    return Quantity(float(value), 'mm')


def run(command_id, **params):
    result = resolve(invoke(command_id, **params))
    settle(0.3)
    if result is None or not result.succeeded:
        check(False, '%s: %s' % (command_id, getattr(result, 'message', None)))
    return result


def model():
    return {o.Name: (o.Visibility, o.Shape.hashCode() if hasattr(o, 'Shape') else None) for o in doc.Objects}


def sizes():
    return {o.Name: (len(o.Shape.Faces), round(o.Shape.Volume, 6)) for o in doc.Objects if hasattr(o, 'Shape')}


def differs(now, then):
    return sorted(n for n in set(now) | set(then) if now.get(n) != then.get(n))


def stale():
    return [o.Name for o in doc.Objects if 'Touched' in o.State or 'Invalid' in o.State]


def make(length):
    """The fused bar, shelled in this process with the whole-body methods made to fail."""
    made = App.newDocument('Undo5090')
    App.setActiveDocument(made.Name)
    run('CAD.PRIMITIVE.CREATE', kind='box', name='A', length=mm(10), width=mm(20), height=mm(20))
    run('CAD.PRIMITIVE.CREATE', kind='box', name='B', length=mm(length), width=mm(20), height=mm(20),
        position=(mm(9), mm(0), mm(0)))
    run('CAD.BOOLEAN.FUSE', base='A', tools=['B'], name='Bar')
    top = next(i for i, f in enumerate(made.Bar.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.999)
    recompute, attempt = features._recompute, closed_shell._attempt

    def no_thickness(ctx, obj, *args, **kwargs):
        if obj.TypeId == 'Part::Thickness':
            raise GeometryError('made to fail')
        return recompute(ctx, obj, *args, **kwargs)
    with mock.patch.object(features, '_recompute', no_thickness), \
            mock.patch.object(closed_shell, '_attempt', lambda obj, again: 'made to fail' if (
                obj.TypeId == 'Part::Offset' and obj.Source.Name == 'Bar') else attempt(obj, again)):
        facade = session(made)
        result = facade.execute(Command(
            command_id='CAD.SHELL', actor=Actor.USER, source=Source.GUI, expected_revision=facade.head,
            idempotency_key='bug5090-%d' % length, params=dict(base='Bar', faces=[top], thickness=mm(2), name='Shell')))
    settle(0.5)
    check(result.succeeded and made.getObject('Shell_Opening') is not None
          and any(isinstance(getattr(o, 'Proxy', None), closed_shell.OperandFuse) for o in made.Objects),
          'the shell is made by the boolean tree and the opening: %s' % result.message)
    return made


def undo_redo(command):
    """Run Undo or Redo with no state on record, up to the moment its rebuild is a job."""
    forget_states(doc)
    Gui.runCommand(command, 0)
    return _pump_until(lambda: bool(job_host.host().jobs()), 10.0)


doc = make(21)
at2 = sizes()
run('CAD.FEATURE.SET', object='Shell', property='ShellThickness', value=mm(3))
at3 = sizes()
undone = len(doc.UndoNames)
check(at2['Shell'] != at3['Shell'], 'the edit changes the shell (%r -> %r)' % (at2['Shell'], at3['Shell']))
with mock.patch.object(history_observer, '_INLINE_FACES', -1):
    check(undo_redo('Std_Undo'), 'the rebuild after Undo is a job')
    check(wait_idle(120.0), 'it ends')
    settle(0.5)
    check(sizes() == at2 and not stale(), 'Undo ends at 2 mm (differ %r, stale %r)' % (differs(sizes(), at2), stale()))
    check((len(doc.UndoNames), len(doc.RedoNames)) == (undone - 1, 1), 'it adds no undo step and keeps Redo (%d, %d)'
          % (len(doc.UndoNames), len(doc.RedoNames)))

    check(undo_redo('Std_Redo'), 'the rebuild after Redo is a job')
    Gui.runCommand('Std_Undo', 0)
    started = time.perf_counter()
    check(wait_idle(120.0), 'Undo pressed while it runs: everything ends (%.1f s)' % (time.perf_counter() - started))
    settle(1.0)
    check(wait_idle(120.0) and sizes() == at2 and not stale(),
          'the shell is 2 mm (differ %r, stale %r)' % (differs(sizes(), at2), stale()))
    check((len(doc.UndoNames), len(doc.RedoNames)) == (undone - 1, 1), 'the undo list is that of the 2 mm shell')

    check(undo_redo('Std_Redo') and wait_idle(120.0), 'Redo again')
    settle(0.5)
    check(sizes() == at3 and not stale(), 'Redo ends at 3 mm (differ %r, stale %r)' % (differs(sizes(), at3), stale()))
    Gui.runCommand('Std_Undo', 0)
    settle(1.0)
    wait_idle(120.0)

    folder = tempfile.mkdtemp(prefix='foamcad-bug5090-')
    saved = str(Path(folder) / 'shell.FCStd')
    doc.saveAs(saved)
    settle(0.5)
    check(undo_redo('Std_Redo'), 'a rebuild runs when the document closes')
    App.closeDocument(doc.Name)
    settle(2.0)
    check(wait_idle(60.0), 'closing the document ends it')

# ---- The file opened again: the undo of its first edit.
doc = App.openDocument(saved)
App.setActiveDocument(doc.Name)
settle(3.0)
before, sized = model(), sizes()
check(sized == at2, 'the opened file holds the 2 mm shell (differ %r)' % differs(sized, at2))
run('CAD.FEATURE.SET', object='Shell', property='ShellThickness', value=mm(3))
after = model()
check(sizes() == at3, 'its first edit: 3 mm (differ %r)' % differs(sizes(), at3))
for command, then in (('Std_Undo', before), ('Std_Redo', after), ('Std_Undo', before)):
    Gui.runCommand(command, 0)
    settle(1.0)
    check(not job_host.host().jobs() and not differs(model(), then) and not stale(),
          '%s: the very same shapes and visibility, nothing computed (differ %r, stale %r)'
          % (command, differs(model(), then), stale()))
run('CAD.FEATURE.SET', object='B', property='Length', value=mm(31))
long = sizes()
App.closeDocument(doc.Name)
doc = make(31)
check(sizes() == long, 'an edit upstream after that rebuilds the whole shell, as built from scratch (differ %r)'
      % differs(sizes(), long))
App.closeDocument(doc.Name)
shutil.rmtree(folder, ignore_errors=True)
print('BUG-5090 UNDO REBUILD GUI: %d failures' % len(failed), flush=True)
if failed:
    raise RuntimeError('; '.join(failed))
