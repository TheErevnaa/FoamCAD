"""Pure lifecycle regression: execute only staged class ASTs with fake UI/native APIs."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import gc
import weakref
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

path=Path(__file__).resolve().parents[1]/'Gui'/'commands_assembly_scale.py'
tree=ast.parse(path.read_text(encoding='utf-8'))
classes=ast.Module(body=[n for n in tree.body if isinstance(n,ast.ClassDef) and n.name in ('_OpenSession','_OpenProgress')],type_ignores=[])
qt=types.ModuleType('PySide')
qt.QtCore=types.SimpleNamespace(QTimer=types.SimpleNamespace(singleShot=lambda *_:None))
qt.QtWidgets=types.SimpleNamespace(QApplication=types.SimpleNamespace(overrideCursor=lambda:None))
warnings=[]
docs={}
ns=dict(__name__='staged_cancel', __package__='', tr=str, FoamApp=types.SimpleNamespace(getDocument=lambda n:docs[n],listDocuments=lambda:docs),
        time=types.SimpleNamespace(perf_counter=lambda:10),CLOSE_QUIET_S=.5,
        _OPEN_SESSIONS={},_OPEN_FINISHING={},OPEN_STATE={},_CHECKED=set(),
        FoamGui=types.SimpleNamespace(getMainWindow=lambda:None), _key_down=lambda _:False)
exec(compile(classes,str(path),'exec'),ns)

class IdentityTests(unittest.TestCase):
    def setUp(self):
        modules=patch_modules({"PySide":qt, "statusbar":types.SimpleNamespace(user_warning=warnings.append)})
        modules.start()
        self.addCleanup(modules.stop)
        docs.clear();ns['_OPEN_SESSIONS'].clear();ns['_OPEN_FINISHING'].clear();ns['OPEN_STATE'].clear();ns['_CHECKED'].clear()
    def session(self, document):
        s=ns['_OpenSession'].__new__(ns['_OpenSession'])
        s.document=document;s.name='Retry';s.path='retry.FCStd';s.widget=None
        s.last_tick=0;s.quiet_since=0;s.started=0;s.count=37;s.total=600;s.cancelled=True
        ns['_OPEN_SESSIONS'][s.name]=s;ns['_OPEN_FINISHING'][id(s)]=s
        ns['OPEN_STATE'].update(session_id=id(s),finished=False)
        return s
    def test_same_name_replacement_is_never_closed(self):
        old=self.session(object()); replacement=types.SimpleNamespace(Restoring=False)
        docs['Retry']=replacement
        old.finish()
        self.assertIs(docs['Retry'],replacement)
        self.assertTrue(ns['OPEN_STATE']['closed'])
    def test_old_finish_preserves_new_session_and_record(self):
        old=self.session(object()); new=self.session(types.SimpleNamespace(Restoring=False))
        docs['Retry']=new.document
        old.finish()
        self.assertIs(ns['_OPEN_SESSIONS']['Retry'],new)
        self.assertEqual(ns['OPEN_STATE'],dict(session_id=id(new),finished=False))
        self.assertNotIn(id(old),ns['_OPEN_FINISHING'])
        self.assertIs(ns['_OPEN_FINISHING'][id(new)],new)
    def test_native_failure_does_not_silently_claim_closed(self):
        original=types.SimpleNamespace(Restoring=False);old=self.session(original);docs['Retry']=original
        old.finish()
        self.assertFalse(ns['OPEN_STATE']['closed'])
        self.assertIs(docs['Retry'],original)
    def test_deleted_original_removes_session_before_retry(self):
        original=types.SimpleNamespace(Name='Retry');self.session(original)
        ns['_CHECKED'].add('Retry')
        ns['_OpenProgress']().slotDeletedDocument(original)
        self.assertNotIn('Retry',ns['_OPEN_SESSIONS'])
        self.assertNotIn('Retry',ns['_CHECKED'])
    def test_late_deleted_callback_does_not_remove_replacement_session(self):
        original=types.SimpleNamespace(Name='Retry');new=self.session(object())
        ns['_OpenProgress']().slotDeletedDocument(original)
        self.assertIs(ns['_OPEN_SESSIONS']['Retry'],new)

    def test_weak_timer_owner_survives_native_deletion_until_cleanup(self):
        pending = []
        # Deliberately model the weakest timer binding: the timer cannot keep
        # the non-QObject Python receiver alive by itself.
        with patch.object(qt.QtCore.QTimer, 'singleShot',
                          new=lambda _ms, fn: pending.append(weakref.WeakMethod(fn))):
            document = types.SimpleNamespace(Name='Retry', FileName='retry.FCStd')
            session = ns['_OpenSession'](document, 600)
            session.cancelled = True
            session.last_tick = 0
            session.quiet_since = 0
            widget_calls = []
            session.widget = types.SimpleNamespace(hide=lambda:widget_calls.append('hide'),
                                                  deleteLater=lambda:widget_calls.append('delete'))
            reference = weakref.ref(session)
            token = id(session)
            ns['_OpenProgress']().slotDeletedDocument(document)
            del session
            gc.collect()
            self.assertIsNotNone(reference(), 'native deletion must retain the pending receiver')
            pending.pop(0)()()
            gc.collect()
        self.assertEqual(widget_calls, ['hide', 'delete'])
        self.assertTrue(ns['OPEN_STATE']['finished'])
        self.assertTrue(ns['OPEN_STATE']['closed'])
        self.assertNotIn(token, ns['_OPEN_FINISHING'])
        self.assertIsNone(reference(), 'completed cleanup must release the receiver')

if __name__ == "__main__":
    unittest.main(verbosity=2)
