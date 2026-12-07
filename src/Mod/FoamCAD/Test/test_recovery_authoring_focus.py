"""Late startup recovery must not take the authoring window or consume Undo."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import os
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
SOURCE=Path(os.environ.get('FOAMCAD_RECOVERY_UNDER_TEST',str(ROOT/'Gui/recovery_dialog.py')))
class Signal:
    def __init__(self): self.callbacks=[]
    def connect(self,callback): self.callbacks.append(callback)
class Dialog:
    def __init__(self,*args): self.visible=False;self.raised=0;self.activated=0;self.finished=Signal()
    def setModal(self,value): self.modal=value
    def show(self): self.visible=True
    def hide(self): self.visible=False
    def raise_(self): self.raised+=1
    def activateWindow(self): self.activated+=1
    def isVisible(self): return self.visible
    def isModal(self): return self.modal
    def setAttribute(self,*args): pass
class Timer:
    def __init__(self,*args): self.timeout=Signal()
    def setObjectName(self,*args):pass
    def setInterval(self,*args):pass
    def start(self):pass
    def stop(self):pass
    def deleteLater(self):pass
    @staticmethod
    def singleShot(*args):pass

class RecoveryAuthoringFocus(unittest.TestCase):
    def setUp(self):
        self.documents={};self.tool=False;self.offers=[];self.modal=None
        fc=ModuleType('FoamApp'); fc.listDocuments=lambda:self.documents
        fc.Console=SimpleNamespace(PrintWarning=lambda text:None)
        gui=ModuleType('FoamGui'); gui.getMainWindow=lambda:object()
        class Object:
            def __init__(self,*args):pass
        self.app=SimpleNamespace(installEventFilter=lambda obj:None)
        core=SimpleNamespace(QTimer=Timer,QObject=Object,QEvent=SimpleNamespace(KeyPress=1,MouseButtonPress=2,Wheel=3),
                             Qt=SimpleNamespace(WA_ShowWithoutActivating=1))
        widgets=SimpleNamespace(QApplication=SimpleNamespace(activeModalWidget=lambda:self.modal,instance=lambda:self.app))
        self.modules=patch_modules({'FoamApp':fc,'FoamGui':gui,'PySide':SimpleNamespace(QtCore=core,QtWidgets=widgets)})
        self.modules.start();self.addCleanup(self.modules.stop)
        spec=importlib.util.spec_from_file_location('Gui.recovery_dialog_focus_under_test',SOURCE)
        self.m=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.m)
        self.m._STARTUP_USED=[False]
        self.catalog=SimpleNamespace(records=[object()],errors=[])
        self.pending_calls=[]
        def pending(): self.pending_calls.append(True);return self.catalog
        self.m._store=lambda:SimpleNamespace(pending=pending)
        self.m._dialog_class=lambda:Dialog
        self.m._tool_open=lambda:self.tool
        self.m._offer_recovery_button=lambda count:self.offers.append(count)
    def show(self):return self.m.show_pending_recovery(self.catalog)
    def tick(self):self.m._WATCHER[0].timeout.callbacks[0]()
    def test_idle_startup_still_offers_recovery(self):
        dialog=self.show();self.assertTrue(dialog.isVisible());self.assertEqual(dialog.raised,1)
    def test_late_scan_after_committed_modified_document_does_not_show_or_raise(self):
        self.documents={'Model':SimpleNamespace(Modified=True)}
        dialog=self.show();self.assertFalse(dialog.isVisible());self.assertEqual(dialog.raised,0)
        self.assertEqual(self.offers,[1]);self.assertEqual(len(self.catalog.records),1)
    def test_late_scan_after_clean_open_also_does_not_interrupt(self):
        self.documents={'Model':SimpleNamespace(Modified=False)}
        self.assertFalse(self.show().isVisible())
    def test_tool_ends_without_automatic_dialog_reappearing(self):
        self.tool=True;dialog=self.show();self.assertFalse(dialog.isVisible())
        self.tool=False;self.tick();self.assertFalse(dialog.isVisible());self.assertEqual(dialog.raised,0)
    def test_prior_user_input_blocks_even_when_document_is_closed(self):
        self.m._STARTUP_USED[0]=True
        self.assertFalse(self.show().isVisible())
    def test_authoring_started_after_idle_offer_hides_it_and_keeps_catalog(self):
        dialog=self.show();self.documents={'New':object()};self.tick()
        self.assertFalse(dialog.isVisible());self.assertEqual(len(self.catalog.records),1)
    def test_manual_request_reveals_same_deferred_catalog_without_retirement(self):
        self.documents={'Model':object()};dialog=self.show()
        requested=self.m.show_pending_recovery(self.catalog,automatic=False)
        self.assertIs(requested,dialog);self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.activated,1);self.assertEqual(self.pending_calls,[])
    def test_native_modal_cannot_trigger_an_automatic_offer_after_work(self):
        dialog=self.show();self.modal=Dialog();self.modal.show();self.tick();self.assertFalse(dialog.isVisible())
        self.modal=None;self.documents={'Model':object()};self.tick()
        self.assertFalse(dialog.isVisible());self.assertEqual(dialog.raised,1)

    def test_restoring_document_is_not_inspected_for_deferred_offer(self):
        class Restoring:
            Restoring=True
            @property
            def Objects(self): raise AssertionError('unsafe native document access')
            @property
            def ViewObject(self): raise AssertionError('unsafe view access')
        self.documents={'Restoring':Restoring()}
        self.assertFalse(self.show().isVisible())
    def test_startup_input_filter_never_consumes_authoring_input(self):
        self.m.install_recovery_discovery()
        event=SimpleNamespace(type=lambda:1)
        watched=SimpleNamespace(window=lambda:object())
        self.assertFalse(self.m._ACTIVITY_FILTER[0].eventFilter(watched,event))
        self.assertTrue(self.m._STARTUP_USED[0])
    def test_recovery_own_input_does_not_hide_review(self):
        dialog=self.show();self.m.install_recovery_discovery()
        watched=SimpleNamespace(window=lambda:dialog)
        self.assertFalse(self.m._ACTIVITY_FILTER[0].eventFilter(watched,SimpleNamespace(type=lambda:2)))
        self.assertFalse(self.m._STARTUP_USED[0]);self.documents={'Recovered':object()}
        self.tick();self.assertTrue(dialog.isVisible())

    def test_controlled_manual_discovery_installs_tracker_when_auto_prompt_disabled(self):
        with mock.patch.dict(os.environ, {'FOAMCAD_DISABLE_RECOVERY_PROMPT':'1'}):
            self.m.install_recovery_discovery()
            self.assertIsNotNone(self.m._ACTIVITY_FILTER[0])
            dialog=self.show()
            watched=SimpleNamespace(window=lambda:dialog)
            self.m._ACTIVITY_FILTER[0].eventFilter(watched,SimpleNamespace(type=lambda:2))
            self.documents={'Recovered':object()};self.tick()
            self.assertTrue(dialog.isVisible())
    def test_direct_show_without_startup_install_tracks_recovery_review(self):
        dialog=self.show()
        self.assertIsNotNone(self.m._ACTIVITY_FILTER[0])
        watched=SimpleNamespace(window=lambda:dialog)
        self.m._ACTIVITY_FILTER[0].eventFilter(watched,SimpleNamespace(type=lambda:1))
        self.documents={'Recovered':object()};self.tick()
        self.assertTrue(dialog.isVisible())

if __name__=='__main__':unittest.main()
