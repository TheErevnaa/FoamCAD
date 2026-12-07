# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real Qt regression for zero-origin Pull, exact entry and result separation."""
from job_wait import preview_result, resolve  # noqa: E402
import os
import tempfile
from pathlib import Path
import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest
from Gui import options_host, preview

out=Path(os.environ.get('FOAMCAD_PULL_REFERENCE_OUT', os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-pull_reference_gui_check"))).resolve()
out.mkdir(parents=True,exist_ok=True)
failed=[]
def check(ok,label):
 print(('[PASS] ' if ok else '[FAIL] ')+label,flush=True)
 if not ok: failed.append(label)
for policy in ('Modify','New body','New component'):
 doc=App.newDocument('PullReference'+policy.replace(' ',''))
 box=doc.addObject('Part::Box','Box');box.Length=30;box.Width=10;box.Height=10;doc.recompute()
 Gui.activeDocument().activeView().viewAxonometric();Gui.activeDocument().activeView().fitAll()
 Gui.Selection.clearSelection();Gui.Selection.addSelection(doc.Name,box.Name,'Face6')
 # BUG-3009: Pull recalls the last committed distance and result (2C.5, BUG-2416: a prefilled value commits on
 # Enter); this check is about the zero origin, so each round starts with nothing remembered
 options_host.save_options('Pull',{})
 Gui.runCommand('FoamCAD_Pull');QtTest.QTest.qWait(250)
 dock=options_host._find();widget,units=dock._foamcad_fields['distance'];pill=dock._foamcad_handle.pill
 print('   opened at %r (selection %r)'%(widget.value(),[(x.ObjectName,x.SubElementNames) for x in Gui.Selection.getSelectionEx()]),flush=True)
 check(widget.value()==0,policy+': opens at zero')
 check(len(doc.Objects)==1 and abs(box.Shape.Volume-3000)<1e-7,policy+': opening leaves original unchanged')
 dock._foamcad_fields['result_policy'][0].setCurrentText(policy)
 for text,value in [('9 mm',9),('3 mm',3),('0',0),('3',3)]:
  pill.line_edit.setText(text)
  check(pill.apply_input_preview(),policy+': accepts '+text)
  check(abs(widget.value()-value)<1e-9,policy+': exact field equals '+str(value))
  result=preview_result(dock)  # a tool preview is scheduled (PLAN-019 P5): wait for its outcome (BUG-3009)
  if result is None or str(result.status.value)!='PLANNED': print('   preview %s: %r'%(text,getattr(result,'message',result)),flush=True)
  check(result is not None and str(result.status.value)=='PLANNED',policy+': preview succeeds '+text)
  check(len(doc.Objects)==1 and abs(box.Shape.Volume-3000)<1e-7,policy+': preview never commits '+text)
  artifacts=[a.payload for a in result.artifacts if a.kind=='geometry-preview']
  if value==0:
   check(preview._OVERLAY[0] is None,policy+': zero restores starting surface')
  else:
   check(any(a.get('role')=='added' for a in artifacts),policy+': added material has its own preview role')
   added=sum(a.get('volume',0) for a in artifacts if a.get('role')=='added')
   check(abs(added-300*value)<1e-5,policy+': added preview measured from original face '+text)
 pill.line_edit.setText('3 kg');check(not pill.apply_input_preview() and widget.value()==3,policy+': incompatible units safely refused')
 units.setCurrentText('cm');pill.line_edit.setText('3 mm')
 check(pill.apply_input_preview() and abs(widget.value()-.3)<1e-9,policy+': explicit units converted to selected display units')
 units.setCurrentText('mm');pill.line_edit.setText('3 mm')
 check(pill.apply_input_preview() and widget.value()==3,policy+': return to mm display keeps exact 3 mm')
 dock._foamcad_preview()
 QtTest.QTest.qWait(400)
 Gui.getMainWindow().grab().save(str(out/(policy.replace(' ','-')+'-preview.png')))
 result=resolve(dock._foamcad_apply());QtTest.QTest.qWait(200)
 check(result is not None and result.succeeded,policy+': Done commits')
 feature=doc.getObject(result.created[-1].identifier) if result and result.created else None
 solids=[o for o in doc.Objects if hasattr(o,'Shape') and not o.Shape.isNull() and o.Shape.Solids and o.ViewObject.Visibility and o.TypeId!='App::Part']
 if policy=='Modify':
  check(feature is not None and abs(feature.Shape.Volume-3900)<1e-5,'Modify: final volume is original plus 3 mm, not 9+3 or 5+3')
 else:
  check(feature is not None and abs(feature.Shape.Volume-900)<1e-5,policy+': new solid is only the 3 mm extrusion')
  check(box.ViewObject.Visibility and abs(box.Shape.Volume-3000)<1e-7,policy+': original solid remains separate and unchanged')
 Gui.getMainWindow().grab().save(str(out/(policy.replace(' ','-')+'-committed.png')))
 doc.saveAs(str(out/(policy.replace(' ','-')+'.FCStd')))
 doc.undo();check(len(doc.Objects)==1 and abs(box.Shape.Volume-3000)<1e-7,policy+': one undo restores original')
 App.closeDocument(doc.Name)
doc=App.newDocument('PullZeroDone')
box=doc.addObject('Part::Box','Box');doc.recompute()
Gui.Selection.clearSelection();Gui.Selection.addSelection(doc.Name,box.Name,'Face6')
options_host.save_options('Pull',{})  # BUG-3009: Done on a fresh Pull at zero, not on a recalled 3 mm
Gui.runCommand('FoamCAD_Pull');QtTest.QTest.qWait(100)
dock=options_host._find();undo_before=len(doc.UndoNames)
result=resolve(dock._foamcad_apply());QtTest.QTest.qWait(150)
print('   zero Done: %r objects %r undo %r -> %r'%(getattr(result,'message',result),[o.Name for o in doc.Objects],undo_before,len(doc.UndoNames)),flush=True)
check(len(doc.Objects)==1 and abs(box.Shape.Volume-1000)<1e-7,'Zero Done leaves original geometry and inventory unchanged')
check(len(doc.UndoNames)==undo_before,'Zero Done adds no undo entry')
check(options_host._find() is None,'Zero Done closes the tool cleanly')
App.closeDocument(doc.Name)
print('PULL REFERENCE: %s failures'%len(failed),flush=True)
if failed: raise RuntimeError('; '.join(failed))
