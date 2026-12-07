"""PYSIDE-3463: a per-document dispatcher must not own/delete Qt's main QThread."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
ROOT=(Path(__file__).resolve().parents[1] if Path(__file__).resolve().parent.name=='Test'
      else Path(r'N:\FoamCAD\foamcad-src\src\Mod\FoamCAD'))
SOURCE=Path(os.environ.get('FOAMCAD_AGENT_UNDER_TEST',str(ROOT/'Gui/agent_session.py')))
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))  # loaded inside the Gui package: relative imports resolve

class BoundSignal:
    def connect(self,callback,*args):self.callback=callback
    def emit(self,*args):self.callback(*args)
class Signal:
    def __init__(self,*args):pass
    def __get__(self,instance,owner):
        if instance is None:return self
        return instance.__dict__.setdefault('_bound_signal',BoundSignal())

class DispatcherThreadOwnership(unittest.TestCase):
    def setUp(self):
        self.main=SimpleNamespace(alive=True)
        self.worker=object();self.current=self.main;self.bad_getters=0
        fixture=self
        class QObject:
            def __init__(self):self.adopted=None
            def thread(self):
                # Model the official old binding heuristic: the returned QThread
                # becomes owned by the short-lived receiver. Disposal then loses it.
                fixture.bad_getters+=1;self.adopted=fixture.main;return fixture.main
            def dispose(self):
                if self.adopted is not None:self.adopted.alive=False
        class QThread:
            @staticmethod
            def currentThread():return fixture.current if fixture.main.alive else None
        core=SimpleNamespace(QObject=QObject,QThread=QThread,Signal=Signal,Qt=SimpleNamespace(QueuedConnection=1))
        patch=patch_modules({'PySide':SimpleNamespace(QtCore=core)})
        patch.start();self.addCleanup(patch.stop)
        spec=importlib.util.spec_from_file_location('Gui.agent_ownership_under_test',SOURCE)
        self.module=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.module)
    def test_nine_document_dispatcher_lifetimes_preserve_main_thread(self):
        for _ in range(9):
            dispatcher=self.module._QtOwnerDispatcher()
            self.assertTrue(dispatcher.on_owner_thread())
            dispatcher._runner.dispose()
            self.assertTrue(self.main.alive,'a short-lived Runner disposed the process main QThread')
        self.assertEqual(self.bad_getters,0)
    def test_dispatcher_routes_by_its_constructing_thread(self):
        dispatcher=self.module._QtOwnerDispatcher()
        self.assertIs(dispatcher._owner_thread,self.main)
        self.assertTrue(dispatcher.on_owner_thread())
        self.current=self.worker;self.assertFalse(dispatcher.on_owner_thread())
        self.current=self.main;self.assertTrue(dispatcher.on_owner_thread())
        dispatcher._runner.dispose();self.assertTrue(self.main.alive)
    def test_owner_direct_callback_and_error_contract_survives_disposal_of_another_dispatcher(self):
        previous=self.module._QtOwnerDispatcher();previous._runner.dispose()
        dispatcher=self.module._QtOwnerDispatcher()
        self.assertTrue(self.main.alive)
        self.assertEqual(dispatcher.call(lambda:'same owner'), 'same owner')
        def fail():raise ValueError('structured caller error')
        with self.assertRaisesRegex(ValueError,'structured caller error'):dispatcher.call(fail)

if __name__=='__main__':unittest.main()
