# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2662: FoamCAD's application-wide Python event filters go through one dispatcher filter.

Before this change, each of 16 filters (all migrated here; face focus's by CXX r12) was installed on the application by itself. Every event crossed into
Python once per filter, and each filter converted ``event.type()`` to an enum again: about 3800 events x 12
filters, and about 50000 ``EnumType.__call__`` per card open (PERF r12). Now one dispatcher filter reads the type
once and calls only the filters registered for it. These tests cover four things:

- the dispatcher contract: Qt's order, consume semantics, errors, and lifetime;
- the cost: at most one enum conversion per event, against one per filter on the old path;
- the source guard: no product file installs an application filter by itself;
- each migrated filter: the types it registers cover every type its code reads, and a representative event
  has the same effect through the dispatcher as on the old path.
"""
import ast
import enum
import gc
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

from Gui import event_dispatch  # noqa: E402  (no FoamApp/FoamGui dependency)


def _application(test):
    try:
        import PySide6
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        test.skipTest('PySide6 is not available')
    if 'PySide' not in sys.modules:
        sys.modules['PySide'] = PySide6
        test.addCleanup(sys.modules.pop, 'PySide', None)
    app = QtWidgets.QApplication.instance()
    if app is None:
        with mock.patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):
            app = QtWidgets.QApplication([])
    return QtCore, QtGui, QtWidgets, app


class _EnumCalls:
    """Counts ``EnumType.__call__`` -- the conversion shiboken runs for every ``event.type()`` -- while active."""

    def __enter__(self):
        self.count = 0
        code = enum.EnumType.__call__.__code__

        def profile(frame, what, _arg):
            if what == 'call' and frame.f_code is code:
                self.count += 1

        self._previous = sys.getprofile()
        sys.setprofile(profile)
        return self

    def __exit__(self, *_exc):
        sys.setprofile(self._previous)


class DispatcherContract(unittest.TestCase):
    def setUp(self):
        self.QtCore, self.QtGui, self.QtWidgets, self.app = _application(self)
        self.made = []

    def tearDown(self):
        for obj in self.made:
            event_dispatch.remove(self.app, obj)

    def _filter(self, log, name, result=False, kind_arg=False, parent=None):
        QtCore = self.QtCore
        if kind_arg:
            class Recorder(QtCore.QObject):
                def eventFilter(self, watched, event, kind=None):  # noqa: N802
                    log.append((name, int(kind)))
                    return result
        else:
            class Recorder(QtCore.QObject):
                def eventFilter(self, watched, event):  # noqa: N802
                    log.append((name, int(event.type())))
                    return result
        obj = Recorder(parent)
        self.made.append(obj)
        return obj

    def _send(self, kind, target=None):
        QtCore = self.QtCore
        target = target if target is not None else QtCore.QObject()
        if kind == QtCore.QEvent.KeyPress:
            # BUG-4516: QApplication::notify reads every KeyPress as a QKeyEvent, whatever the receiver. A bare
            # QEvent (16 bytes) was read past its end, and the unit suite segfaulted when that memory was unmapped.
            event = self.QtGui.QKeyEvent(kind, QtCore.Qt.Key_A, QtCore.Qt.NoModifier)
        else:
            event = QtCore.QEvent(kind)
        return QtCore.QCoreApplication.sendEvent(target, event)

    def test_one_qt_filter_on_the_application(self):
        QtCore = self.QtCore
        for name in 'abcde':
            event_dispatch.install(self.app, self._filter([], name), (QtCore.QEvent.KeyPress,))
        found = self.app.findChildren(QtCore.QObject, event_dispatch.OBJECT_NAME)
        self.assertEqual(len(found), 1)

    def test_only_the_registered_type_reaches_a_filter(self):
        QtCore = self.QtCore
        log = []
        event_dispatch.install(self.app, self._filter(log, 'keys'), (QtCore.QEvent.KeyPress,))
        self._send(QtCore.QEvent.User)
        self._send(QtCore.QEvent.Show)
        self.assertEqual(log, [])
        self._send(QtCore.QEvent.KeyPress)
        self.assertEqual(log, [('keys', int(QtCore.QEvent.KeyPress))])

    def test_newest_first_and_reinstall_moves_to_front(self):
        QtCore = self.QtCore
        log, kinds = [], (QtCore.QEvent.User,)
        first, second, third = (self._filter(log, n) for n in ('first', 'second', 'third'))
        for obj in (first, second, third):
            event_dispatch.install(self.app, obj, kinds)
        self._send(QtCore.QEvent.User)
        self.assertEqual([n for n, _ in log], ['third', 'second', 'first'])  # Qt: the last installed runs first
        del log[:]
        event_dispatch.install(self.app, first, kinds)
        self._send(QtCore.QEvent.User)
        self.assertEqual([n for n, _ in log], ['first', 'third', 'second'])

    def test_true_consumes_the_event(self):
        QtCore = self.QtCore
        log, kinds = [], (QtCore.QEvent.User,)
        event_dispatch.install(self.app, self._filter(log, 'late'), kinds)
        event_dispatch.install(self.app, self._filter(log, 'taker', result=True), kinds)

        class Receiver(QtCore.QObject):
            got = 0

            def event(self, event):
                Receiver.got += 1
                return super().event(event)

        receiver = Receiver()
        self.assertTrue(self._send(QtCore.QEvent.User, receiver))
        self.assertEqual([n for n, _ in log], ['taker'])
        self.assertEqual(Receiver.got, 0)

    def test_a_raising_filter_counts_as_false(self):
        QtCore = self.QtCore
        log = []

        class Broken(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802
                raise ValueError('boom')

        broken = Broken()
        self.made.append(broken)
        event_dispatch.install(self.app, self._filter(log, 'after'), (QtCore.QEvent.User,))
        event_dispatch.install(self.app, broken, (QtCore.QEvent.User,))
        with mock.patch.object(sys, 'stderr') as err:
            self._send(QtCore.QEvent.User)
        self.assertEqual([n for n, _ in log], ['after'])  # the next filter still ran
        self.assertIn('Broken', ''.join(str(c.args[0]) for c in err.write.call_args_list))

    def test_removed_filter_is_not_called_and_remove_reports(self):
        QtCore = self.QtCore
        log = []
        obj = self._filter(log, 'gone')
        event_dispatch.install(self.app, obj, (QtCore.QEvent.User,))
        self.assertTrue(event_dispatch.installed(self.app, obj))
        self.assertTrue(event_dispatch.remove(self.app, obj))
        self.assertFalse(event_dispatch.remove(self.app, obj))
        self._send(QtCore.QEvent.User)
        self.assertEqual(log, [])

    def test_removal_during_dispatch_skips_the_removed_filter(self):
        QtCore = self.QtCore
        log, kinds = [], (QtCore.QEvent.User,)
        victim = self._filter(log, 'victim')
        app = self.app

        class Remover(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802
                log.append(('remover', 0))
                event_dispatch.remove(app, victim)
                return False

        remover = Remover()
        self.made.append(remover)
        event_dispatch.install(self.app, victim, kinds)
        event_dispatch.install(self.app, remover, kinds)
        self._send(QtCore.QEvent.User)
        self.assertEqual([n for n, _ in log], ['remover'])  # Qt nulls a filter removed mid-dispatch, too

    def test_deleted_or_collected_filters_leave(self):
        QtCore = self.QtCore
        log = []
        parent = QtCore.QObject()
        owned = self._filter(log, 'owned', parent=parent)
        loose = self._filter(log, 'loose')
        self.made.clear()
        event_dispatch.install(self.app, owned, (QtCore.QEvent.User,))
        event_dispatch.install(self.app, loose, (QtCore.QEvent.User,))
        del owned, loose
        gc.collect()
        self._send(QtCore.QEvent.User)
        self.assertEqual([n for n, _ in log], ['owned'])  # the parent keeps it; Python dropped the loose one
        del log[:]
        parent.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        gc.collect()
        self._send(QtCore.QEvent.User)
        self.assertEqual(log, [])

    def test_kind_parameter_receives_the_type_read_once(self):
        QtCore = self.QtCore
        log = []
        event_dispatch.install(self.app, self._filter(log, 'k', kind_arg=True), (QtCore.QEvent.KeyPress,))
        self._send(QtCore.QEvent.KeyPress)
        self.assertEqual(log, [('k', int(QtCore.QEvent.KeyPress))])

    def test_key_presses_are_sent_as_key_events(self):
        """BUG-4516: a KeyPress these tests send is a whole QKeyEvent, never a bare QEvent."""
        QtCore = self.QtCore
        seen = []

        class Keys(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802
                seen.append((type(event).__name__, int(event.key())))
                return False

        keys = Keys()
        self.made.append(keys)
        event_dispatch.install(self.app, keys, (QtCore.QEvent.KeyPress,))
        self._send(QtCore.QEvent.KeyPress)
        self.assertEqual(seen, [('QKeyEvent', int(QtCore.Qt.Key_A))])


class EnumConversions(unittest.TestCase):
    """At most one ``event.type()`` conversion per event, whatever the number of filters."""

    def setUp(self):
        self.QtCore, _, _, self.app = _application(self)
        self.made = []

    def tearDown(self):
        for obj in self.made:
            event_dispatch.remove(self.app, obj)
            self.app.removeEventFilter(obj)

    def _typed_filters(self, count):
        QtCore = self.QtCore

        class Typed(QtCore.QObject):  # the old filters' shape: read the type, leave unless it is a key
            def eventFilter(self, watched, event, kind=None):  # noqa: N802
                kind = event.type() if kind is None else kind
                return kind == QtCore.QEvent.KeyPress and False

        made = [Typed() for _ in range(count)]
        self.made.extend(made)
        return made

    def _conversions(self, kind):
        QtCore = self.QtCore
        target, event = QtCore.QObject(), QtCore.QEvent(kind)
        with _EnumCalls() as calls:
            for _ in range(20):
                QtCore.QCoreApplication.sendEvent(target, event)
        return calls.count / 20.0

    def test_dispatcher_converts_once(self):
        QtCore = self.QtCore
        baseline = self._conversions(QtCore.QEvent.User)
        for obj in self._typed_filters(10):
            event_dispatch.install(self.app, obj, (QtCore.QEvent.KeyPress, QtCore.QEvent.User))
        self.assertLessEqual(self._conversions(QtCore.QEvent.User) - baseline, 1.0)
        self.assertLessEqual(self._conversions(QtCore.QEvent.Paint) - baseline, 1.0)

    def test_old_path_converts_once_per_filter(self):
        """The measure discriminates: ten filters installed on the application by themselves cost ten."""
        QtCore = self.QtCore
        baseline = self._conversions(QtCore.QEvent.User)
        for obj in self._typed_filters(10):
            self.app.installEventFilter(obj)
        self.assertGreaterEqual(self._conversions(QtCore.QEvent.User) - baseline, 10.0)


# ---------------------------------------------------------------- the migrated filters

# (file, filter class or handler function, the object passed to event_dispatch.install, its event types)
SITES = (
    ('Gui/commands_assembly_review.py', '_EscFilter', 'self.esc_filter', {'ShortcutOverride', 'KeyPress'}),
    ('Gui/commands_display.py', '_Filter', '_MENU_FILTER[0]', {'Show'}),
    ('Gui/context_edit.py', 'EscapeFilter', 'flt', {'KeyPress'}),
    ('Gui/command_help.py', 'F1Filter', 'window._foamcad_help_filter', {'KeyPress', 'WhatsThis'}),  # D-B090-1
    ('Gui/usability_session.py', 'Session', 'self', {'MouseMove', 'MouseButtonPress', 'MouseButtonRelease'}),
    ('Gui/toolmode.py', 'ToolKeyFilter', 'key_filter', {'ShortcutOverride', 'KeyPress'}),
    ('Gui/toolguides.py', 'cycle', 'cycle_filter', {'KeyPress'}),
    ('Gui/input_context.py', 'NativeMenuReturn', '_NATIVE_MENU[0]', {'Show'}),
    ('Gui/input_context.py', 'TextInputGuard', 'guard', {'ShortcutOverride'}),
    ('Gui/gestures.py', 'GestureFilter', 'gesture_filter',
     {'MouseButtonPress', 'MouseButtonDblClick', 'MouseButtonRelease', 'MouseMove', 'Leave', 'Wheel', 'KeyPress',
      'ShortcutOverride'}),
    ('Gui/statusbar.py', 'GestureFilter', 'gesture', {'MouseButtonPress', 'MouseMove', 'MouseButtonRelease'}),
    ('Gui/options_host.py', 'EscapeFilter', '_ESCAPE_FILTER[0]', {'ShortcutOverride', 'KeyPress'}),
    ('Gui/recovery_dialog.py', 'StartupUseFilter', '_ACTIVITY_FILTER[0]', {'KeyPress', 'MouseButtonPress', 'Wheel'}),
    ('Gui/sketch_fillet.py', 'escape_filter', 'escape', {'KeyPress'}),
    ('Gui/sketch_chamfer.py', 'escape_filter', 'escape', {'KeyPress'}),
    ('Gui/commands_focus.py', 'Filter', 'cls._instance', {'KeyPress'}),
)


def _event_names(node):
    """Every ``QEvent.<Name>`` / ``QEvent.Type.<Name>`` under *node*."""
    names = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Attribute):
            base = sub.value
            if isinstance(base, ast.Attribute) and base.attr == 'Type':
                base = base.value
            if isinstance(base, ast.Attribute) and base.attr == 'QEvent' or (
                    isinstance(base, ast.Name) and base.id == 'QEvent'):
                if sub.attr not in ('Type',):
                    names.add(sub.attr)
    return names


def _assigned(tree, name):
    """The value assigned to *name* (a plain name or a class attribute) anywhere in the file."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    return node.value
    return None


class SourceGuard(unittest.TestCase):
    APP_INSTALL = re.compile(r'(instance\(\)|\bapp|\bapplication|qApp)\.(install|remove)EventFilter\(')
    FOLLOW_UP = set()  # CXX r12 moved face focus's Esc filter (commands_focus) onto the dispatcher

    def test_no_product_file_installs_an_application_filter_itself(self):
        offenders = []
        for folder in ('Gui', 'foamcad'):
            for path in sorted((ROOT / folder).rglob('*.py')):
                if path.name == 'event_dispatch.py' or path.relative_to(ROOT).as_posix() in self.FOLLOW_UP:
                    continue
                for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                    if self.APP_INSTALL.search(line):
                        offenders.append('%s:%d: %s' % (path.relative_to(ROOT), number, line.strip()))
        self.assertEqual(offenders, [])

    def test_each_site_registers_every_type_its_filter_reads(self):
        for rel, name, obj, expected in SITES:
            with self.subTest(site='%s %s' % (rel, name)):
                source = (ROOT / rel).read_text(encoding='utf-8')
                tree = ast.parse(source)
                defs = [n for n in ast.walk(tree) if isinstance(n, (ast.ClassDef, ast.FunctionDef))
                        and n.name == name]
                self.assertEqual(len(defs), 1, 'one definition of %s' % name)
                calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                         and ast.unparse(n.func) == 'event_dispatch.install' and len(n.args) == 3
                         and ast.unparse(n.args[1]) == obj]
                self.assertEqual(len(calls), 1, 'one event_dispatch.install(..., %s, ...)' % obj)
                kinds = calls[0].args[2]
                registered = _event_names(kinds)
                if not registered:  # a name: key_events = (...), or GestureFilter._KINDS
                    target = kinds.id if isinstance(kinds, ast.Name) else kinds.attr
                    registered = _event_names(_assigned(tree, target))
                self.assertEqual(registered, expected)
                read = _event_names(defs[0])
                self.assertTrue(read, 'the filter reads at least one type')
                self.assertLessEqual(read, registered, 'types the filter reads but would never be given')

    def test_removals_go_through_the_dispatcher(self):
        for rel, name, obj, _kinds in SITES:
            source = (ROOT / rel).read_text(encoding='utf-8')
            if 'removeEventFilter(%s)' % obj.split('.')[-1] in source:
                with self.subTest(site=rel):
                    self.fail('%s removes %s from the application directly' % (rel, obj))


class _StubbedGui(unittest.TestCase):
    """A real QApplication and main window behind stub FoamApp / FoamGui modules."""

    def setUp(self):
        self.QtCore, self.QtGui, self.QtWidgets, self.app = _application(self)
        self.window = self.QtWidgets.QMainWindow()
        self.addCleanup(self.window.deleteLater)
        app_stub = types.ModuleType('FoamApp')
        app_stub.ActiveDocument = None
        app_stub.ParamGet = lambda *_a: mock.MagicMock()
        app_stub.Console = mock.MagicMock()
        gui_stub = types.ModuleType('FoamGui')
        gui_stub.getMainWindow = lambda: self.window
        gui_stub.ActiveDocument = None
        gui_stub.activeDocument = lambda: None
        gui_stub.Selection = mock.MagicMock()
        gui_stub.Control = mock.MagicMock()
        self.stubs = ModuleStubs({'FoamApp': app_stub, 'FoamGui': gui_stub})
        self.stubs.install()
        self.addCleanup(self.stubs.remove)

    def deliver(self, target, event):
        """Send *event*; True if an application filter consumed it (the target's own filter never saw it)."""
        QtCore, kind, seen = self.QtCore, event.type(), []

        class Probe(QtCore.QObject):
            def eventFilter(self, _watched, ev):  # noqa: N802
                if ev.type() == kind:
                    seen.append(True)
                return False

        probe = Probe()
        target.installEventFilter(probe)
        try:
            QtCore.QCoreApplication.sendEvent(target, event)
        finally:
            target.removeEventFilter(probe)
        return not seen

    def key(self, kind, key, target=None, text=''):
        QtCore, QtGui = self.QtCore, self.QtGui
        event = QtGui.QKeyEvent(kind, key, QtCore.Qt.NoModifier, text)
        return self.deliver(target or self.window, event), event

    def registered(self, obj):
        entry = event_dispatch.registry(self.app).find(obj)
        self.assertIsNotNone(entry, 'registered with the dispatcher')
        self.addCleanup(event_dispatch.remove, self.app, obj)
        return {self.QtCore.QEvent.Type(kind).name for kind in entry.types}

    def same_on_old_path(self, flt, scenario):
        """Run *scenario* through the dispatcher, then with *flt* installed on the application by itself (the
        old path: Qt calls eventFilter(watched, event)); both must give the same outcome."""
        new = scenario()
        event_dispatch.remove(self.app, flt)
        self.app.installEventFilter(flt)
        try:
            old = scenario()
        finally:
            self.app.removeEventFilter(flt)
        self.assertEqual(new, old, 'dispatcher vs old path')
        return new


class MigratedFilterBehaviour(_StubbedGui):
    """One test per migrated filter: it registers its types, and an event has the same effect as on the old path.

    Sites that need a live document or sketch session (assembly drag review, context edit, tool guides,
    sketch fillet, sketch chamfer) are covered by SourceGuard's per-site type check.
    """

    def test_options_escape_filter(self):
        from Gui import options_host
        with mock.patch.object(options_host, '_ESCAPE_FILTER', [None]):
            options_host._install_escape_filter()
            flt = options_host._ESCAPE_FILTER[0]
        self.assertEqual(self.registered(flt), {'ShortcutOverride', 'KeyPress'})
        with mock.patch.object(options_host, '_find', lambda: None):  # no options dock: Esc is not taken
            taken = self.same_on_old_path(flt, lambda: self.key(self.QtCore.QEvent.KeyPress,
                                                                self.QtCore.Qt.Key_Escape)[0])
        self.assertFalse(taken)

    def test_text_input_guard_keeps_printable_keys(self):
        from Gui import input_context
        input_context.install_text_input_guard(self.window)
        guard = self.window._foamcad_text_input_guard
        self.addCleanup(setattr, self.window, '_foamcad_text_input_guard', None)
        self.assertEqual(self.registered(guard), {'ShortcutOverride'})
        line = self.QtWidgets.QLineEdit(self.window)
        Q = self.QtCore

        def scenario():
            taken, event = self.key(Q.QEvent.ShortcutOverride, Q.Qt.Key_A, line, 'a')
            other, _event = self.key(Q.QEvent.ShortcutOverride, Q.Qt.Key_A, self.window, 'a')
            return taken, event.isAccepted(), other

        self.assertEqual(self.same_on_old_path(guard, scenario), (True, True, False))

    def test_text_input_guard_leaves_space_to_a_focused_button(self):
        """W7-X23: Space presses a focused ribbon button; the window's Space (Toggle Visibility) does not take it."""
        from Gui import input_context
        input_context.install_text_input_guard(self.window)
        guard = self.window._foamcad_text_input_guard
        self.addCleanup(setattr, self.window, '_foamcad_text_input_guard', None)
        button = self.QtWidgets.QToolButton(self.window)
        Q = self.QtCore

        def scenario():
            taken, event = self.key(Q.QEvent.ShortcutOverride, Q.Qt.Key_Space, button, ' ')
            other, _event = self.key(Q.QEvent.ShortcutOverride, Q.Qt.Key_Space, self.window, ' ')
            return taken, event.isAccepted(), other

        self.assertEqual(self.same_on_old_path(guard, scenario), (True, True, False))

    def test_native_menu_return_adds_its_action(self):
        from Gui import input_context
        with mock.patch.object(input_context, '_NATIVE_MENU', [None]), \
                mock.patch.object(input_context, 'viewport_context_actions_enabled', lambda: False), \
                mock.patch.object(input_context, 'is_model_viewport', lambda _w: True):
            flt = input_context.install_native_menu_return()
            self.assertEqual(self.registered(flt), {'Show'})

            def scenario():
                menu = self.QtWidgets.QMenu(self.window)
                menu.addAction('stock')
                self.QtCore.QCoreApplication.sendEvent(menu, self.QtCore.QEvent(self.QtCore.QEvent.Show))
                return [action.text() for action in menu.actions()]

            texts = self.same_on_old_path(flt, scenario)
        self.assertEqual(texts[0], input_context.USE_FOAMCAD_MENU)

    def test_menu_filter_drops_stock_appearance(self):
        from Gui import commands_display
        seen = []
        menu = self.QtWidgets.QMenu(self.window)
        with mock.patch.object(commands_display, '_MENU_FILTER', [None]), \
                mock.patch.object(commands_display, 'drop_stock_appearance', seen.append):
            commands_display._install_menu_filter()
            flt = commands_display._MENU_FILTER[0]
            self.assertEqual(self.registered(flt), {'Show'})

            def scenario():
                del seen[:]
                for kind in (self.QtCore.QEvent.Show, self.QtCore.QEvent.Hide):
                    self.QtCore.QCoreApplication.sendEvent(menu, self.QtCore.QEvent(kind))
                return list(seen)

            self.assertEqual(self.same_on_old_path(flt, scenario), [menu])

    def test_f1_opens_panel_help(self):
        from Gui import command_help
        shown = []
        flt = command_help.install(self.window)
        self.addCleanup(setattr, self.window, '_foamcad_help_filter', None)
        self.assertEqual(self.registered(flt), {'KeyPress', 'WhatsThis'})  # D-B090-1: What's This clicks
        Q = self.QtCore

        def scenario():
            del shown[:]
            taken, _event = self.key(Q.QEvent.KeyPress, Q.Qt.Key_F1)
            other, _event = self.key(Q.QEvent.KeyPress, Q.Qt.Key_F2)
            return taken, other, list(shown)

        with mock.patch.object(command_help, '_ribbon_button_at', lambda _w: None), \
                mock.patch.object(command_help, '_panel_action', lambda _w: 'Pull'), \
                mock.patch.object(command_help, 'show_help', lambda action, _win: shown.append(action) or True):
            self.assertEqual(self.same_on_old_path(flt, scenario), (True, False, ['Pull']))

    def test_startup_use_filter_marks_use(self):
        from Gui import recovery_dialog
        Q = self.QtCore
        with mock.patch.object(recovery_dialog, '_ACTIVITY_FILTER', [None]), \
                mock.patch.object(recovery_dialog, '_STARTUP_USED', [False]), \
                mock.patch.object(recovery_dialog, '_DIALOG', [None]):
            recovery_dialog._ensure_activity_tracker()
            flt = recovery_dialog._ACTIVITY_FILTER[0]
            self.assertEqual(self.registered(flt), {'KeyPress', 'MouseButtonPress', 'Wheel'})

            def scenario():
                recovery_dialog._STARTUP_USED[0] = False
                Q.QCoreApplication.sendEvent(self.window, Q.QEvent(Q.QEvent.User))
                before = recovery_dialog._STARTUP_USED[0]
                taken, _event = self.key(Q.QEvent.KeyPress, Q.Qt.Key_A)
                return before, taken, recovery_dialog._STARTUP_USED[0]

            self.assertEqual(self.same_on_old_path(flt, scenario), (False, False, True))

    def test_tool_key_filter_runs_tool_keys(self):
        from Gui import toolmode
        ran = []
        Q = self.QtCore

        def scenario():
            del ran[:]
            taken, _event = self.key(Q.QEvent.KeyPress, Q.Qt.Key_P)
            return taken, list(ran)

        with mock.patch.object(toolmode, '_FILTER', [None]), \
                mock.patch.object(toolmode, '_run_tool_key', lambda _w, e: ran.append(int(e.type())) or True):
            flt = toolmode._install_filter()
            self.assertEqual(self.registered(flt), {'ShortcutOverride', 'KeyPress'})
            taken, kinds = self.same_on_old_path(flt, scenario)
        self.assertTrue(taken)
        self.assertIn(int(Q.QEvent.ShortcutOverride), kinds)  # sendEvent(KeyPress) brings its ShortcutOverride

    def test_navigation_gestures_end_drag_on_escape(self):
        from Gui import gestures, input_context
        with mock.patch.object(gestures, '_FILTER', [None]), \
                mock.patch.object(input_context, 'install_text_input_guard', lambda _w: None):
            flt = gestures.install_gestures()
        self.assertEqual(self.registered(flt), {
            'MouseButtonPress', 'MouseButtonDblClick', 'MouseButtonRelease', 'MouseMove', 'Leave', 'Wheel',
            'KeyPress', 'ShortcutOverride'})
        ended = []
        flt._end_drag = lambda: ended.append(True)

        def scenario():
            del ended[:]
            taken, _event = self.key(self.QtCore.QEvent.KeyPress, self.QtCore.Qt.Key_Escape)
            return taken, len(ended)

        self.assertEqual(self.same_on_old_path(flt, scenario), (False, 2))  # its ShortcutOverride and the press

    def test_selection_gesture_takes_the_press(self):
        from Gui import input_context, statusbar
        body = self.QtWidgets.QWidget(self.window)
        body._foamcad_select_buttons = {}
        flt = statusbar._selection_gestures(body)
        self.assertEqual(self.registered(flt), {'MouseButtonPress', 'MouseMove', 'MouseButtonRelease'})
        canvas = self.QtWidgets.QWidget(self.window)
        Q = self.QtCore
        began = []

        def press():
            return self.QtGui.QMouseEvent(Q.QEvent.MouseButtonPress, Q.QPointF(5, 5), Q.QPointF(5, 5),
                                          Q.Qt.LeftButton, Q.Qt.LeftButton, Q.Qt.NoModifier)

        def scenario():
            del began[:]
            flt.mode = ''
            idle = self.deliver(canvas, press())  # no mode armed
            flt.mode = 'box'
            armed = self.deliver(canvas, press())
            flt.mode = ''
            return idle, armed, len(began)

        with mock.patch.object(input_context, 'is_model_viewport', lambda _w: True), \
                mock.patch.object(input_context, 'native_edit_active', lambda: False), \
                mock.patch.object(statusbar, 'begin_selection_gesture', lambda: began.append(True)):
            idle, armed, count = self.same_on_old_path(flt, scenario)
        self.assertEqual((idle, armed), (False, True))
        self.assertGreaterEqual(count, 1)

    def test_usability_session_records_pointer_events(self):
        from Gui import usability_session
        Q = self.QtCore
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(usability_session, '_SESSION', None):
            usability_session.start(folder, evidence_kind='synthetic_harness')
            session = usability_session._SESSION
            self.assertEqual(self.registered(session), {'MouseMove', 'MouseButtonPress', 'MouseButtonRelease'})
            canvas = self.QtWidgets.QWidget(self.window)

            def scenario():
                session.begin()
                session.last_event = None  # its de-duplication key: the same synthetic press twice is one event
                Q.QCoreApplication.sendEvent(canvas, self.QtGui.QMouseEvent(
                    Q.QEvent.MouseButtonPress, Q.QPointF(5, 5), Q.QPointF(5, 5), Q.Qt.LeftButton,
                    Q.Qt.LeftButton, Q.Qt.NoModifier))
                return session.metrics.clicks

            self.assertEqual(self.same_on_old_path(session, scenario), 1)
            event_dispatch.install(self.app, session, (Q.QEvent.MouseMove,))
            session.close()
            self.assertFalse(event_dispatch.installed(self.app, session))  # closing it unregisters it


class FaceFocusEscape(_StubbedGui):
    """BUG-2662 (CXX r12): face focus's Esc filter (commands_focus) is on the dispatcher, in Qt's newest-first order.

    On the old path it was an application filter by itself. Installed at session start after the dispatcher
    existed, Qt called it before the dispatcher, so it left focus on an Esc that a tool started later had
    already taken. On the dispatcher the tool's filter is newer and runs first; the focus filter never sees
    the consumed Esc.
    """

    def setUp(self):
        super().setUp()
        from Gui import commands_focus
        self.focus = commands_focus
        self.exited = []
        event_dispatch.registry(self.app)  # other FoamCAD filters are on the dispatcher before the session starts
        for patch in (mock.patch.object(commands_focus._EscapeFilter, '_instance', None),
                      mock.patch.object(commands_focus.face_focus, 'active', lambda: True),
                      mock.patch.object(commands_focus, '_escape_is_ours', lambda: True),
                      mock.patch.object(commands_focus, 'exit_focus', lambda: self.exited.append(True))):
            patch.start()
            self.addCleanup(patch.stop)
        commands_focus._EscapeFilter.install()
        self.flt = commands_focus._EscapeFilter._instance
        self.addCleanup(self.app.removeEventFilter, self.flt)  # the old path, if this code ever goes back to it
        self.addCleanup(event_dispatch.remove, self.app, self.flt)

    def escape(self):
        return self.key(self.QtCore.QEvent.KeyPress, self.QtCore.Qt.Key_Escape)[0]

    def test_it_registers_for_key_presses(self):
        self.assertEqual(self.registered(self.flt), {'KeyPress'})

    def test_escape_leaves_focus_when_nothing_takes_it(self):
        self.assertFalse(self.escape())
        self.assertEqual(self.exited, [True])

    def test_a_tool_that_takes_escape_keeps_focus(self):
        QtCore, taken = self.QtCore, []

        class ToolEscape(QtCore.QObject):
            def eventFilter(self, _obj, event):  # noqa: N802
                if event.type() == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape:
                    taken.append(True)
                    return True
                return False

        tool = ToolEscape()
        event_dispatch.install(self.app, tool, (QtCore.QEvent.KeyPress,))
        self.addCleanup(event_dispatch.remove, self.app, tool)
        self.assertTrue(self.escape())
        self.assertEqual(taken, [True])
        self.assertEqual(self.exited, [], 'face focus left on an Esc the tool had taken')
        event_dispatch.remove(self.app, tool)  # the tool ends: Esc leaves focus again
        self.assertFalse(self.escape())
        self.assertEqual(self.exited, [True])


class StaleWrapper(unittest.TestCase):
    """BUG-2675: PySide keeps a QLayout.itemAt() wrapper (QWidgetItem) after Qt deletes the item; a QObject later
    allocated at that address reached filters as the QWidgetItem. The dispatcher hands filters the real object."""

    def test_filters_get_the_real_object_not_a_stale_layout_item_wrapper(self):
        QtCore, _QtGui, QtWidgets, app = _application(self)
        import shiboken6
        seen, rewrapped = [], []
        real_rewrap = event_dispatch.rewrap

        def counting(watched, base):
            found = real_rewrap(watched, base)
            rewrapped.append((type(watched).__name__, type(found).__name__))
            return found

        class Shows(QtCore.QObject):
            def eventFilter(self, watched, event):  # noqa: N802
                seen.append(isinstance(watched, QtCore.QObject) and watched.metaObject().className())
                return False

        shows = Shows()
        event_dispatch.install(app, shows, (QtCore.QEvent.Show,))
        self.addCleanup(event_dispatch.remove, app, shows)
        host = QtWidgets.QWidget()
        with mock.patch.object(event_dispatch, 'rewrap', counting):
            for _ in range(300):
                holder = QtWidgets.QWidget(host)
                layout = QtWidgets.QVBoxLayout(holder)
                labels = [QtWidgets.QLabel('x', holder) for _ in range(4)]
                for label in labels:
                    layout.addWidget(label)
                [layout.itemAt(i).widget() for i in range(layout.count())]  # temporaries: wrappers stay mapped
                for label in labels:
                    shiboken6.delete(label)  # Qt deletes the QWidgetItems; PySide is not told
                for _ in range(6):
                    for cls in (QtWidgets.QMenu, QtWidgets.QLabel, QtWidgets.QFrame, QtWidgets.QWidget):
                        widget = cls(host)
                        widget.show()
                        app.processEvents()
                        widget.hide()
                        widget.deleteLater()
                app.processEvents()
                if rewrapped:
                    break
        host.deleteLater()
        app.processEvents()
        if not rewrapped:
            self.skipTest('this PySide build did not reuse a stale layout-item address within 300 rounds')
        self.assertEqual(rewrapped[0][0], 'QWidgetItem')
        self.assertNotIn(False, seen)  # every Show reached the filter as a QObject
        self.assertTrue(seen)

    def test_rewrap_leaves_a_live_object_alone_and_refuses_what_it_cannot_wrap(self):
        QtCore, _QtGui, _QtWidgets, _app = _application(self)
        obj = QtCore.QObject()
        self.assertIs(event_dispatch.rewrap(obj, QtCore.QObject), obj)
        self.assertIsNone(event_dispatch.rewrap(object(), QtCore.QObject))


if __name__ == '__main__':
    unittest.main()
