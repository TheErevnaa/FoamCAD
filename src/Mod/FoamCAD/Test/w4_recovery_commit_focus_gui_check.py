"""External live oracle: initial recovery arrival after Pull/Chamfer Enter commit.

Run via gui_evidence with FOAMCAD_DISABLE_RECOVERY_PROMPT=1. That isolates
profile checkpoints; this check explicitly invokes production discovery UI
using a real temporary integrity-checked store. Selection/setup are declared
API setup; mode/distance, commit, Undo/Redo and recovery controls use Qt input.
No focus correction occurs between Enter commit, recovery arrival and Ctrl+Z.
Since BUG-4653 (owner, 2026-12-09) an automatic arrival builds no dialog, it only
shows the status bar button; the dialog opens on a click there (BUG-4981).
"""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _qt_live  # noqa: E402 - BUG-4533

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
import shiboken6
from foamcad.release import RecoveryStore
from Gui import options_host, recovery_dialog

out=Path(os.environ.get('FOAMCAD_RECOVERY_FOCUS_OUT',
    os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_recovery_commit_focus_gui_check")))
out.mkdir(parents=True,exist_ok=True)
app=QtWidgets.QApplication.instance()
main=Gui.getMainWindow()
checks=[]
evidence={}

def check(label,ok,detail=None):
    checks.append(dict(label=label,passed=bool(ok),detail=detail))
    print('[%s] %s -- %s'%('PASS' if ok else 'FAIL',label,detail),flush=True)

def settle(seconds):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        app.processEvents();time.sleep(.01)

def until(predicate,seconds=5):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if predicate():return True
        settle(.02)
    return bool(predicate())

def focus():
    def label(w):
        return None if w is None else '%s/%s'%(w.metaObject().className(),w.objectName())
    return dict(active=label(app.activeWindow()),focus=label(app.focusWidget()),
                modal=label(app.activeModalWidget()),popup=label(app.activePopupWidget()))

def model(doc):
    return dict(names=sorted(o.Name for o in doc.Objects),undo=doc.UndoCount,redo=doc.RedoCount,
                visible=[(o.Name,round(o.Shape.Volume,9),o.Shape.isValid()) for o in doc.Objects
                         if hasattr(o,'Shape') and o.ViewObject.Visibility and not o.Shape.isNull()])

def checkpoint_hashes(folder):
    return {str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(folder).rglob('*') if p.is_file()}

class Elsewhere(Exception):
    """W7-X34 (BUG-3040): no FoamCAD window is active, so another application holds the foreground (a concurrent
    session). Activation cannot be measured then; a FoamCAD focus steal leaves one of its own windows active."""

def os_foreground():
    # the operating system's foreground window: its process (ours or not), class and title
    try:
        import ctypes
        from ctypes import wintypes
        u=ctypes.windll.user32;h=u.GetForegroundWindow();pid=wintypes.DWORD()
        u.GetWindowThreadProcessId(h,ctypes.byref(pid))
        title=ctypes.create_unicode_buffer(256);u.GetWindowTextW(h,title,256)
        cls=ctypes.create_unicode_buffer(256);u.GetClassNameW(h,cls,256)
        return dict(pid=pid.value,ours=pid.value==os.getpid(),cls=cls.value,title=title.value)
    except Exception as exc:
        return dict(error=repr(exc))

transitions=[]
QtGui.QGuiApplication.instance().focusWindowChanged.connect(
    lambda w:transitions.append((round(time.monotonic(),3),None if w is None else w.objectName() or w.title(),
                                 os_foreground())))

def foreground(where):
    if app.activeWindow() is None and not until(lambda:app.activeWindow() is not None,2):
        evidence.setdefault('lost_foreground',[]).append(dict(where=where,os=os_foreground(),
                                                               transitions=transitions[-8:]))
        if os_foreground().get('ours'):
            check('FoamCAD keeps an active window %s'%where,False,(focus(),os_foreground()))
            return
        raise Elsewhere('%s: %s; OS foreground %s'%(where,focus(),os_foreground()))

def shown_dialogs():
    return [w for w in _qt_live.top_level_widgets() if w.objectName()=='FoamCADRecoveryDialog' and w.isVisible()]

def arrive():
    # the automatic arrival, as at start-up: the scan runs on a thread and ends with the button; returns the button
    recovery_dialog._DIALOG[0]=None
    if recovery_dialog._PROMPT[0] is not None:recovery_dialog._PROMPT[0].hide()
    recovery_dialog.discover_pending_recovery()
    until(lambda:recovery_dialog._SCAN[0] is None and recovery_dialog._PROMPT[0] is not None
          and recovery_dialog._PROMPT[0].isVisible(),10)
    settle(.5)
    return recovery_dialog._PROMPT[0]

def review(prompt):
    # a real click on the button; the dialog it opened
    QtTest.QTest.mouseClick(prompt,QtCore.Qt.LeftButton)
    until(lambda:bool(shown_dialogs()),10);settle(.3)
    if recovery_dialog._DIALOG[0] is None:raise RuntimeError('the recovery button opened no dialog')
    return recovery_dialog._DIALOG[0]

original=(recovery_dialog._store,recovery_dialog._DIALOG[0])
watermark_before=recovery_dialog._watermark()
owned=[]
dialog=None
try:
    check('isolated blank startup has no pre-existing document',not App.listDocuments(),list(App.listDocuments()))
    with tempfile.TemporaryDirectory(prefix='recovery-focus-') as folder:
        seed=App.newDocument('RecoveryFocusSeed');owned.append(seed.Name)
        seed.addObject('Part::Box','Seed');seed.recompute()
        store=RecoveryStore(folder,clock_ns=lambda:101)
        store.checkpoint(seed,reason='focus regression checkpoint')
        App.closeDocument(seed.Name)
        baseline=checkpoint_hashes(folder)
        recovery_dialog._store=lambda:store

        # Blank-start control: offered by the button, then visible, selectable and
        # dismissible. No restore or checkpoint deletion is authorized by this oracle.
        prompt=arrive()
        check('blank startup shows the button and no dialog',prompt is not None and prompt.isVisible()
              and '(1)' in prompt.text() and not shown_dialogs(),focus())
        dialog=review(prompt)
        table=dialog.findChild(QtWidgets.QTreeWidget,'FoamCADRecoveryCandidates')
        check('blank startup offers the checkpoint',dialog.isVisible() and table is not None
              and table.topLevelItemCount()==1,focus())
        item=table.topLevelItem(0)
        QtTest.QTest.mouseClick(table.viewport(),QtCore.Qt.LeftButton,QtCore.Qt.NoModifier,
                               table.visualItemRect(item).center())
        settle(.1)
        check('blank startup recovery remains interactive',table.currentItem() is item
              and dialog.restore_button.isEnabled(),focus())
        later=next(b for b in dialog.findChildren(QtWidgets.QPushButton) if b.text()=='Later')
        QtTest.QTest.mouseClick(later,QtCore.Qt.LeftButton);settle(.2)
        check('Later dismisses without changing checkpoint bytes',not dialog.isVisible()
              and checkpoint_hashes(folder)==baseline)

        # Match failing C4 action class: Pull on one edge, Chamfer, typed
        # distance, Enter commit, settled Ctrl+Z. Setup focus is allowed only
        # before opening the tool; do not repair focus after the commit.
        doc=App.newDocument('RecoveryCommitFocus');owned.append(doc.Name)
        doc.UndoMode=1
        box=doc.addObject('Part::Box','Block');box.Length=40;box.Width=40;box.Height=40
        doc.recompute()
        Gui.activeDocument().activeView().viewAxonometric();Gui.activeDocument().activeView().fitAll()
        main.activateWindow();main.raise_();settle(.3)
        until(lambda:app.activeWindow() is main,5);foreground('before the Pull')
        Gui.Selection.clearSelection();Gui.Selection.addSelection(doc.Name,box.Name,'Edge1')
        before=model(doc)
        Gui.runCommand('FoamCAD_Pull');settle(.3)
        dock=options_host._find()
        check('Pull edge options opened',dock is not None and dock.isVisible())
        mode=dock._foamcad_fields['mode'][0]
        target=mode.findText('Chamfer')
        check('Chamfer mode is available',target>=0)
        if target<0:raise RuntimeError('Chamfer mode missing')
        mode.setFocus()
        while mode.currentIndex()!=target:
            QtTest.QTest.keyClick(mode,QtCore.Qt.Key_Down if mode.currentIndex()<target else QtCore.Qt.Key_Up)
            settle(.03)
        settle(.15);dock=options_host._find()
        distance=dock._foamcad_fields['distance'][0];edit=distance.lineEdit()
        QtTest.QTest.mouseDClick(edit,QtCore.Qt.LeftButton)
        QtTest.QTest.keyClick(edit,QtCore.Qt.Key_A,QtCore.Qt.ControlModifier)
        QtTest.QTest.keyClicks(edit,'8.3')
        QtTest.QTest.keyClick(edit,QtCore.Qt.Key_Return)
        committed=until(lambda:doc.UndoCount==before['undo']+1,10)
        until(lambda:options_host._find() is None or not options_host._find().isVisible(),3)
        after=model(doc)
        check('Enter commits one valid Chamfer undo step',committed and after['undo']==before['undo']+1
              and len(after['visible'])==1 and abs(after['visible'][0][1]-62622.2)<1e-6
              and all(o[2] for o in after['visible']),after)
        evidence['before_recovery_focus']=focus()
        fw=app.focusWidget();chain=[]
        while fw is not None:chain.append('%s/%s:%s'%(fw.metaObject().className(),fw.objectName(),fw.isVisible()));fw=fw.parentWidget()
        evidence['after_commit_focus_chain']=chain[:8]
        evidence['after_commit_options_dock']=None if options_host._find() is None else options_host._find().isVisible()
        foreground('after the Enter commit')
        check('commit naturally returns active window to main',app.activeWindow() is main,focus())

        prompt=arrive()
        evidence['after_initial_recovery_focus']=focus()
        foreground('after the recovery arrival')
        check('automatic recovery arrival defers dialog and preserves main activation',not shown_dialogs()
              and app.activeWindow() is main and app.activeModalWidget() is None,focus())
        check('deferred recovery remains discoverable',prompt is not None and prompt.isVisible()
              and prompt.isEnabled())
        check('deferral keeps checkpoint catalog and watermark',len(store.pending().records)==1
              and checkpoint_hashes(folder)==baseline and recovery_dialog._watermark()==watermark_before)
        # Deliver to the actual keyboard owner. No canvas.setFocus, activation,
        # QAction trigger or document.undo() may mask a stolen active window.
        recipient=app.focusWidget() or app.activeWindow()
        check('keyboard recipient exists',recipient is not None,focus())
        # BUG-3040: QTest with a None target aborts the process (0xC0000409, no record); stop with an error instead
        if recipient is None:raise RuntimeError('no keyboard recipient: FoamCAD is not the active window')
        QtTest.QTest.keyClick(recipient,QtCore.Qt.Key_Z,QtCore.Qt.ControlModifier)
        until(lambda:doc.UndoCount!=after['undo'])
        undone=model(doc);evidence['undo_focus']=focus()
        check('Ctrl+Z reaches model and restores exact prior history/model',
              undone['names']==before['names'] and undone['visible']==before['visible']
              and undone['undo']==before['undo'] and undone['redo']==1,undone)
        # Native command readiness updates on the event loop after Undo.
        # Preserve the no-refocus invariant; match the campaign's250ms settle
        # and enabled-action gate before sending the keyboard Redo input.
        settle(.25)
        redo_action=next((a for a in main.findChildren(QtGui.QAction) if a.objectName()=='Std_Redo'),None)
        ready=until(lambda:redo_action is not None and redo_action.isEnabled(),4)
        evidence['redo_readiness']=dict(ready=ready,focus=focus(),
            shortcuts=[] if redo_action is None else [k.toString() for k in redo_action.shortcuts()])
        check('native Redo is enabled after verified Undo',ready,evidence['redo_readiness'])
        foreground('before Ctrl+Y')
        recipient=app.focusWidget() or app.activeWindow()
        check('keyboard recipient exists for Redo',recipient is not None,focus())
        if recipient is None:raise RuntimeError('no keyboard recipient for Redo: FoamCAD is not the active window')
        QtTest.QTest.keyClick(recipient,QtCore.Qt.Key_Y,QtCore.Qt.ControlModifier)
        until(lambda:doc.RedoCount==0)
        redone=model(doc)
        check('Ctrl+Y restores committed Chamfer',redone['names']==after['names']
              and redone['visible']==after['visible'] and redone['undo']==after['undo'],redone)
        if prompt is not None:
            dialog=review(prompt)
            table=dialog.findChild(QtWidgets.QTreeWidget,'FoamCADRecoveryCandidates')
            check('explicit Recovery click reveals the preserved catalog',dialog.isVisible()
                  and table.topLevelItemCount()==1 and dialog.restore_button.isEnabled(),focus())
        check('recovery focus test never changes checkpoint bytes',checkpoint_hashes(folder)==baseline)
except Elsewhere as exc:
    evidence['elsewhere']=str(exc)
    print('[SKIP] another application holds the foreground, activation cannot be measured (%s); rerun'%exc,
          flush=True)
finally:
    evidence['checks']=checks
    (out/'record.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
    if dialog is not None and shiboken6.isValid(dialog):dialog.reject()
    recovery_dialog._store,recovery_dialog._DIALOG[0]=original
    for name in owned:
        if name in App.listDocuments():App.closeDocument(name)

failed=sum(not c['passed'] for c in checks)
print('RECOVERY COMMIT FOCUS: %d pass, %d fail'%(len(checks)-failed,failed),flush=True)
if failed:raise RuntimeError('recovery focus regression: %d failure(s)'%failed)
