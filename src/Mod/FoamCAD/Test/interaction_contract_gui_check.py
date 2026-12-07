# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 0-D: the uniform interaction contract (plan section 3a), driven through the MCP input tools.

Run with ``Distribution/gui_evidence.py --script Test/interaction_contract_gui_check.py --timeout 1800`` (through
the slot runner). An MCP server is started with the input opt-in and attached to a throwaway document of this
window; every input is an ``input_pointer`` / ``input_keys`` call (Qt events), never a direct widget call. The GUI
thread is only read: undo count, the form's values, the preview state, the focus widget, the handle's position.

For each tool, every item of ``harness/contract.ITEMS`` is one CSV row (tool x item): what was observed, the
section 3a verdict (``contract``) and whether the outcome is the same as Pull's (``vs_pull``). Pull runs first and
is the reference. The tool list comes from ``Gui/ribbon_spec.py`` (``harness/contract.ribbon_tools``).

The Enter commit of each tool is also recorded by the panel field recorder (``harness/panel_fields``: every field,
its facade key, the value sent) and replayed over MCP in a fresh document, compared object by object with
``harness/route_diff``.

Environment:
  FOAMCAD_CONTRACT_OUT    folder for contract.csv, contract.json, fields_<tool>.json, screenshots (default: temp)
  FOAMCAD_CONTRACT_TOOLS  comma list of recipe names (default "Pull"), or "sweep" for every ribbon tool
  FOAMCAD_CONTRACT_RANGE  "start:end" slice of the sweep list
  FOAMCAD_CONTRACT_PULL   path of an earlier contract.json whose Pull rows are the reference (when Pull is not run)
"""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import FoamApp as App
from PySide6 import QtTest, QtWidgets

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from harness import contract, panel_fields, route_diff  # noqa: E402

MOD = Path(App.getHomePath()) / 'Mod' / 'FoamCAD'  # the build under test; the server runs its code
sys.path.insert(0, str(MOD / 'Test'))
from _interpreter import python_interpreter  # noqa: E402

ENV = 'FOAMCAD_MCP_INPUT'
OUT = Path(os.environ.get('FOAMCAD_CONTRACT_OUT') or tempfile.mkdtemp(prefix='contract-'))
OUT.mkdir(parents=True, exist_ok=True)
jobs = queue.Queue()
ROWS = []
EXTRA = {}
RECORDER = panel_fields.Recorder()
PANEL = [None]  # objectName of the recipe's panel when it is not the options dock (Sized Rectangle, Mate)


def log(text):
    print(text, flush=True)


def on_gui(callback, timeout=60):
    done = queue.Queue()
    jobs.put((callback, done))
    ok, value = done.get(timeout=timeout)
    if not ok:
        raise value
    return value


def canvas_trace():
    """The shared host's last empty-canvas click decisions (options_host.CANVAS_TRACE), newest last."""
    for name, module in list(sys.modules.items()):
        if name.endswith('options_host') and hasattr(module, 'CANVAS_TRACE'):
            return list(module.CANVAS_TRACE[-4:])
    return []


def foamcad_bin():
    home = Path(App.getHomePath())
    for candidate in (home / 'bin', home):
        if any(candidate.glob('FoamApp.pyd')) or any(candidate.glob('FoamApp.so')):
            return str(candidate.resolve())
    return str(home / 'bin')


class Client:
    def __init__(self, tag):
        boot = (f"import sys; sys.path.insert(0,{foamcad_bin()!r}); import runpy,FoamApp; "
                f"sys.path.insert(0,{str(MOD)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        env = dict(os.environ, **{ENV: '1'})
        self.log = (OUT / f'server-{tag}.log').open('w', encoding='utf-8')
        self.p = subprocess.Popen([python_interpreter(), '-c', boot, '--checkpoints', str(OUT / f'ckpt-{tag}')],
                                  env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.q, self.n = queue.Queue(), 0
        threading.Thread(target=lambda: [self.q.put(line) for line in self.p.stdout], daemon=True).start()
        self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                'clientInfo': {'name': 'contract', 'version': '1'}})

    def rpc(self, method, params):
        self.n += 1
        self.p.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': self.n, 'method': method, 'params': params}) + '\n')
        self.p.stdin.flush()
        return json.loads(self.q.get(timeout=600))

    def tool(self, name, /, **args):
        r = self.rpc('tools/call', {'name': name, 'arguments': args})
        if 'error' in r:
            return r['error'], True
        return r['result']['structuredContent'], r['result'].get('isError', False)

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=60)
        except Exception:  # noqa: BLE001
            self.p.terminate()
        self.log.close()


def short(value, n=240):
    return json.dumps(value, default=str)[:n]


def again(client, name, tries=4, **args):
    """BUG-3188: an input call the tools refused as undelivered (``retryable``: another session took the
    activation, a press was lifted) is made again, as p24_live does; any other answer is returned as it is."""
    value, err = None, True
    for _ in range(tries):
        value, err = client.tool(name, **args)
        if not (err and isinstance(value, dict) and value.get('retryable') is True):
            break
        time.sleep(0.3)
    return value, err


# ----------------------------------------------------------------------------------------------- GUI reads

def _dock():
    if PANEL[0]:
        return next((w for w in QtWidgets.QApplication.allWidgets()
                     if w.objectName() == PANEL[0] and w.isVisible()), None)
    from Gui.options_host import _find
    dock = _find()
    return dock if dock is not None and dock.isVisible() else None


def fkey(f):
    """A panel row's name: the form field, else the widget objectName (panels without a form)."""
    return f.get('field') or f.get('objectName')


def panel_values(dock):
    """The form's values; for a panel without ``_foamcad_values``, its spins, line edits and combos by name."""
    if callable(getattr(dock, '_foamcad_values', None)):
        return panel_fields.form_values(dock)
    out = {}
    for name, pair in (getattr(dock, '_foamcad_fields', None) or {}).items():
        widget = pair[0] if isinstance(pair, (tuple, list)) else pair
        if hasattr(widget, 'value'):
            out[name] = round(float(widget.value()), 9)
    for widget in dock.findChildren(QtWidgets.QWidget):
        name = widget.objectName()
        if not name or name in out or name.startswith('qt_'):
            continue
        if isinstance(widget, QtWidgets.QAbstractSpinBox) and hasattr(widget, 'value'):
            out[name] = round(float(widget.value()), 9)
        elif isinstance(widget, QtWidgets.QLineEdit) and not isinstance(widget.parentWidget(),
                                                                       QtWidgets.QAbstractSpinBox):
            out[name] = widget.text()
        elif isinstance(widget, QtWidgets.QComboBox):
            out[name] = widget.currentText()
    return out


def gui_state(doc_name, field=None):
    """Read-only snapshot on the GUI thread."""
    def read():
        from Gui import preview as preview_module
        doc = App.getDocument(doc_name)
        dock = _dock()
        focus = QtWidgets.QApplication.focusWidget()
        if focus is None:  # the window is not the active one: its own focus widget is still the one keys go to
            import FoamGui
            focus = FoamGui.getMainWindow().focusWidget()
        values = panel_values(dock) if dock is not None else {}
        state = None
        if dock is not None and callable(getattr(dock, '_foamcad_preview_state', None)):
            state = dock._foamcad_preview_state()
        status = dock._foamcad_status.text() if dock is not None and hasattr(dock, '_foamcad_status') else None
        tip = None
        if dock is not None and field and field in getattr(dock, '_foamcad_fields', {}):
            pair = dock._foamcad_fields[field]
            widget = pair[0] if isinstance(pair, (tuple, list)) else pair
            tip = widget.toolTip()
        note = None  # D9 C11: the reason beside the field (the host's error line under it)
        if dock is not None and field:
            label = dock.findChild(QtWidgets.QLabel, 'FoamCADFieldError_' + str(field))
            note = label.text() if label is not None and label.isVisible() else None
        import FoamGui
        return {'undo': doc.UndoCount, 'open': dock is not None,
                'tool_id': getattr(dock, '_foamcad_tool_id', None) if dock is not None else None,
                'task_dialog': bool(FoamGui.Control.activeDialog()),
                'values': values, 'preview_state': state, 'status': status, 'field_tooltip': tip,
                'overlay': preview_module._OVERLAY[0] is not None, 'field_note': note,
                'focus': (focus.objectName(), type(focus).__name__, '%x' % __import__('shiboken6').getCppPointer(focus)[0]) if focus is not None else None,
                'objects': len(doc.Objects)}
    return on_gui(read)


def number(value):
    return panel_fields._number(value)


def typed_focus(obs):
    return obs.get('focus_typed')


UNITS = {'mm', 'cm', 'm', 'in', 'ft', 'deg', 'rad', 'mm^2', 'mm2', 'mm^3', 'mm3', 'um', 'km'}


def unplain(value):
    """panel_fields.plain undone for quantities: [number, unit] -> Quantity, recursively."""
    from foamcad.facade import Quantity
    if isinstance(value, list):
        if len(value) == 2 and isinstance(value[0], (int, float)) and not isinstance(value[0], bool)                 and value[1] in UNITS:
            return Quantity(value[0], value[1])
        return [unplain(v) for v in value]
    if isinstance(value, dict):
        return {k: unplain(v) for k, v in value.items()}
    return value


# ----------------------------------------------------------------------------------------------- one tool

class ToolRun:
    """Drives one tool through the contract items in fresh documents of this window."""

    def __init__(self, client, recipe, pull_outcomes):
        self.c, self.r, self.pull = client, recipe, pull_outcomes
        self.name = recipe['tool']
        self.slug = ''.join(ch if ch.isalnum() else '_' for ch in self.name)
        self.doc = None
        self.field = None
        self.obs = {}
        self.counter = 0

    # -- documents and fixtures
    def fresh(self, tag):
        self.counter += 1
        made, err = self.c.tool('document_create', name=f'C{self.slug[:10]}{tag}{self.counter}', pid=os.getpid())
        if err:
            raise RuntimeError('document_create: %s' % short(made))
        self.doc = made['document']
        self.c.tool('session_attach', session_id=made['session_id'])
        on_gui(lambda: App.setActiveDocument(self.doc))
        self.ctx = self.r['fixture'](self)
        self.c.tool('view_set', camera='iso', fit='all')
        on_gui(self.activate)
        return self.ctx

    def activate(self):
        import FoamGui
        App.setActiveDocument(self.doc)
        FoamGui.setActiveDocument(self.doc)

    def execute(self, operation, **params):
        from foamcad.agent.codec import encode
        revision = self.c.tool('session_status')[0]['revision']
        value, err = self.c.tool('session_execute', operation_id=operation, expected_revision=revision,
                                 params=encode(params))
        if err or not value.get('ok'):
            raise RuntimeError('%s: %s' % (operation, short(value, 600)))
        return value

    def close_doc(self):
        if self.doc:
            name = self.doc
            self.c.tool('session_detach')
            on_gui(lambda: App.closeDocument(name) if name in App.listDocuments() else None)
            self.doc = None

    # -- the tool
    def click_ribbon(self, action, menu_of=''):
        tab = self.r.get('tab')
        if tab:
            self.c.tool('input_pointer', action='click', widget='FoamCADRibbonTabs', item=tab, wait_ms=500)
        name = 'FoamCADRibbon_' + action.replace(':', '_')
        if not menu_of:
            return self.c.tool('input_pointer', action='click', widget=name, point=[12, 12], wait_ms=1500)
        parent = 'FoamCADRibbon_' + self.r['parent_action'].replace(':', '_')
        for _ in range(4):
            geo = self.c.tool('input_probe', widget=parent)[0].get('widget') or {}
            w, h = (geo.get('geometry') or {}).get('width', 40), (geo.get('geometry') or {}).get('height', 40)
            self.c.tool('input_pointer', action='click', widget=parent, point=[w - 4, h - 6], wait_ms=300)
            value, err = self.c.tool('input_pointer', action='click', item=self.r['button'], wait_ms=1500)
            if not err and value.get('triggered') is not False:
                return value, err
        return value, err

    def open_tool(self):
        """Open the tool on the fixture; returns True when a panel (options dock) is open."""
        self.r['open'](self)
        for _ in range(30):
            st = gui_state(self.doc)
            if st['open'] or st['task_dialog']:
                return st
            time.sleep(0.1)
        return gui_state(self.doc)

    def panel(self):
        if self.r.get('panel'):
            return self.c.tool('ui_state', panel=self.r['panel'])[0].get('panel') or {}
        return self.c.tool('ui_state')[0].get('panel') or {}

    def stable_panel(self, seconds=4.0):
        """The panel once two reads 300 ms apart show the same fields at the same places (a form rebuilt after
        the pick moves its fields; a click on a stale rectangle lands on another field)."""
        shape = lambda p: [(fkey(f) or '', f['kind'], tuple(f.get('rect') or ()), f.get('visible'))  # noqa: E731
                           for f in p.get('fields', [])]
        last = self.panel()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(0.3)
            now = self.panel()
            if shape(now) == shape(last):
                return now
            last = now
        return last

    def primary_field(self, panel):
        want = self.r.get('field')
        fields = [f for f in panel.get('fields', []) if fkey(f) and f.get('visible') and f.get('enabled')]
        if want:
            found = next((f for f in fields if fkey(f) == want and f['kind'] == 'spin'), None)
        else:
            found = next((f for f in fields if f['kind'] == 'spin'), None)
        return dict(found, field=fkey(found)) if found else None

    def click_field(self, panel, f):
        x, y, w, h = f['rect']
        return self.c.tool('input_pointer', action='click', widget=panel['objectName'],
                           point=[x + min(w / 2, 30), y + h / 2], wait_ms=500)

    def type_value(self, panel, f, text):
        # BUG-3147/3135: the field must hold the keyboard focus when the text goes in. A click on a rectangle
        # read before the form re-laid out, or another window taking the activation, typed into a combo or
        # the 3D view; the field is found again and clicked again (at most three times).
        for _attempt in range(3):
            self.click_field(panel, f)
            self.c.tool('input_keys', keys=['Ctrl+A'], wait_ms=200)
            panel = self.panel()
            now = next((x for x in panel.get('fields', []) if fkey(x) == fkey(f) and x['kind'] == f['kind']), None)
            if now is None or now.get('focused') is not False:
                break
            EXTRA.setdefault('type_refocus', []).append([self.name, fkey(f)])
            f = dict(now, field=fkey(now))
        return self.c.tool('input_keys', text=text, wait_ms=600)

    def panel_label_point(self):
        """A point on a plain label of the open panel (panel pixels): clicking it is 'the panel background'."""
        def read():
            dock = _dock()
            if dock is None:
                return None
            best = None
            for label in dock.findChildren(QtWidgets.QLabel):
                if label.isVisible() and label.width() > 20 and label.height() > 8 and label.text().strip():
                    corner = label.mapTo(dock, label.rect().center())
                    if best is None or corner.y() < best[1]:
                        best = (corner.x(), corner.y(), label.text()[:40])
            return best
        return on_gui(read)

    def esc_until_closed(self, limit=5):
        presses = 0
        for _ in range(limit):
            st = gui_state(self.doc)
            if not st['open'] and not st['task_dialog'] and not self.c.tool('ui_state')[0]['active_tool'].get('armed'):
                break
            again(self.c, 'input_keys', keys=['Escape'], wait_ms=500)
            presses += 1
        else:
            if self.r.get('panel') and gui_state(self.doc)['open']:
                on_gui(lambda: _dock() and _dock().close())
                EXTRA.setdefault('harness_closed_panel', {}).setdefault(self.name, 0)
                EXTRA['harness_closed_panel'][self.name] += 1
        return presses

    def wait_undo(self, undo0, seconds=10.0):
        end = time.monotonic() + seconds
        st = gui_state(self.doc)
        while time.monotonic() < end and st['undo'] == undo0:
            time.sleep(0.25)
            st = gui_state(self.doc)
        time.sleep(0.5)  # a scheduled commit may still close the form
        return gui_state(self.doc)

    def wait_preview(self, seconds=6.0):
        t0 = time.monotonic()
        states = []
        while time.monotonic() - t0 < seconds:
            st = gui_state(self.doc)
            states.append((round((time.monotonic() - t0) * 1000), st['preview_state']))
            if st['preview_state'] == 'ready' or (st['preview_state'] is None and st['overlay']):
                return True, states
            time.sleep(0.05)
        return False, states

    # -- recording
    def row(self, key, obs, evidence='', note=''):
        item = next(i for i in contract.ITEMS if i.key == key)
        if key == 'C14_after_commit' and 'C14_after_commit' in self.pull and self.name != 'Pull':
            obs = dict(obs, reference=self.pull['C14_after_commit'])
        out = {'tool': self.name, 'tab': self.r.get('tab', ''), 'group': self.r.get('group', ''),
               'button': self.r.get('button', self.name), 'action': self.r.get('action', ''),
               'facade': self.r.get('facade', ''), 'item': key, 'row': item.row,
               'observed': json.dumps(obs, default=str, sort_keys=True), 'outcome': contract.outcome(key, obs),
               'contract': contract.judge(key, obs), 'vs_pull': contract.vs_pull(key, obs, self.pull),
               'evidence': evidence, 'note': note}
        if self.name == 'Pull':
            out['vs_pull'] = 'REFERENCE'
        ROWS.append(out)
        self.obs[key] = obs
        log('[ROW] %s %s %s | %s | %s' % (self.name, key, out['contract'], out['outcome'], short(obs, 400)))
        if out['contract'] == 'NOT-RUN':
            log('[FAIL] %s %s not driven: %s' % (self.name, key, short(obs.get('why') or obs.get('error'), 200)))
        else:
            log('[PASS] %s %s recorded (contract %s)' % (self.name, key, out['contract']))
        contract.write_csv(OUT / 'contract.csv', ROWS)

    def shot(self, label):
        path = OUT / f'{self.slug}_{label}.png'
        try:
            self.c.tool('ui_state', screenshot=str(path))
        except Exception:  # noqa: BLE001
            pass
        return path.name

    # -- items
    def start_item(self):
        """Fresh tool state in the current document: close whatever is open, open the tool, find the field."""
        self.esc_until_closed()
        st = self.open_tool()
        panel = self.stable_panel() if st['open'] or st['task_dialog'] else {}
        f = self.primary_field(panel) if panel else None
        return st, panel, f

    def typed_then(self, key, leave, test_value):
        st, panel, f = self.start_item()
        if not st['open']:
            return self.row(key, {'not_run': True, 'why': 'panel did not open', 'state': st})
        if f is None:
            return self.row(key, {'na': True, 'why': 'no numeric field'})
        before = gui_state(self.doc, f['field'])
        mark = RECORDER.mark()
        self.type_value(panel, f, test_value)
        typed = gui_state(self.doc, f['field'])
        detail = leave(panel, f)
        time.sleep(0.8)
        after = gui_state(self.doc, f['field'])
        ready, states = self.wait_preview(4.0)
        after = gui_state(self.doc, f['field'])
        target = number(test_value)
        got = number(after['values'].get(f['field']))
        previews = RECORDER.previews(mark)
        previewed = [number((p['params'] or {}).get(f['field'])) for p in previews]
        obs = {'field': f['field'], 'typed': test_value, 'before': before['values'].get(f['field']),
               'value_after_typing': typed['values'].get(f['field']),
               'accepted_before_leaving': number(typed['values'].get(f['field'])) == target,
               'value_after': after['values'].get(f['field']), 'accepted': got is not None and got == target,
               'previewed_value': target in previewed, 'preview_ready': ready,
               'committed': after['undo'] != before['undo'], 'undo_delta': after['undo'] - before['undo'],
               'tool_open': after['open'], 'focus_typed': typed['focus'], 'focus_after': after['focus'],
               'leave': detail,
               # BUG-3448: armed again counts as open, as C14 counts it
               'armed': bool((self.c.tool('ui_state')[0].get('active_tool') or {}).get('armed'))}
        return obs, after

    def item_click(self, key, how):
        def leave(panel, f):
            if how == 'field':
                others = [o for o in panel.get('fields', []) if fkey(o) and fkey(o) != f['field']
                          and o.get('visible') and o.get('enabled') and o['kind'] in ('spin', 'text')]
                if not others:
                    return {'na': 'no other spin/text field'}
                self.click_field(panel, others[0])
                return {'clicked': fkey(others[0])}
            if how == 'panel':
                point = self.panel_label_point()
                if point is None:
                    return {'na': 'no label in the panel'}
                self.c.tool('input_pointer', action='click', widget=panel['objectName'], point=list(point[:2]),
                            wait_ms=500)
                return {'clicked_label': point[2]}
            view = self.c.tool('ui_state')[0].get('view') or {}
            w, h = view.get('width', 600), view.get('height', 400)
            probes = []
            for point in ([40, h - 40], [w - 60, h - 40], [40, 60], [w // 2, h - 30]):
                hit = ((self.c.tool('input_probe', point=point)[0].get('view') or {}).get('hit'))
                probes.append({'pixel': point, 'hit': hit and hit.get('object')})
                if not hit:
                    self.c.tool('input_pointer', action='click', point=point, wait_ms=800)
                    return {'clicked_view_pixel': point, 'probe': 'empty', 'probes': probes,
                            'canvas_trace': on_gui(canvas_trace)}
            return {'na': 'no empty canvas pixel found', 'probes': probes}
        res = self.typed_then(key, leave, self.r.get('value_a', '12'))
        if res is None:
            return
        obs, _after = res
        if (obs.get('leave') or {}).get('na'):
            return self.row(key, {'na': True, 'why': obs['leave']['na']})
        self.row(key, obs, self.shot(key))

    def item_tab(self):
        res = self.typed_then('C04_tab', lambda p, f: self.c.tool('input_keys', keys=['Tab'], wait_ms=600) and
                              {'pressed': 'Tab'}, self.r.get('value_b', '13'))
        if res is None:
            return
        obs, after = res
        obs['focus_moved'] = after['focus'] is not None and after['focus'] != typed_focus(obs)
        self.row('C04_tab', obs)

    def item_drag(self):
        st, panel, f = self.start_item()
        if not st['open']:
            return self.row('C05_drag_handle', {'not_run': True, 'why': 'panel did not open'})

        def handle_info():
            dock = _dock()
            h = getattr(dock, '_foamcad_handle', None) if dock is not None else None
            if h is None or not hasattr(h, 'handle_point'):
                return None
            d = getattr(h, 'direction', None)
            if d is not None and hasattr(h, 'arrow_points'):  # BUG-3133: the arrow as drawn (moved into view)
                p = h.arrow_points()[0]
            else:
                p = h.handle_point()
            step = 0.0
            try:  # BUG-3133: zoomed in, a drag of a handle length moved less than one drag increment
                from Gui import manipulator
                step = float(manipulator.drag_increment(h.fields[h.name].kind) or 0.0)
            except Exception:  # noqa: BLE001 - no increment known: the handle length decides
                step = 0.0
            return {'point': [p.x, p.y, p.z], 'direction': [d.x, d.y, d.z] if d is not None else None,
                    'scale': float(getattr(h, 'scale', 5.0) or 5.0), 'name': getattr(h, 'name', None),
                    'handle_point': [h.handle_point().x, h.handle_point().y, h.handle_point().z],
                    'increment': step}
        info = on_gui(handle_info)
        if not info or not info['direction']:
            return self.row('C05_drag_handle', {'na': True, 'why': 'no in-canvas parameter handle', 'info': info})
        name = info['name'] or (f or {}).get('field')
        tries = []
        for frac in (0.75, 0.5, 0.9, 0.3):
            before = gui_state(self.doc, name)
            p, d, s = info['point'], info['direction'], info['scale']
            start = [p[i] + d[i] * s * frac for i in range(3)]
            travel = max(s * 0.8, 1.6 * info.get('increment', 0.0))  # past at least one increment step
            path = [start] + [[start[i] + d[i] * travel * k for i in range(3)] for k in (0.25, 0.625, 1.0)]
            mark = RECORDER.mark()
            value, err = self.c.tool('input_pointer', action='drag', path=path, steps=10, wait_ms=1200)
            time.sleep(0.8)
            after = gui_state(self.doc, name)
            previews = RECORDER.previews(mark)
            commits = RECORDER.commits(mark)
            dragged = [number((c['params'] or {}).get(name)) for c in previews + commits]
            dragged = [v for v in dragged if v is not None]
            committed = after['undo'] != before['undo']
            moved = bool(dragged) and any(abs(v - (number(before['values'].get(name)) or 0)) > 1e-6
                                          for v in dragged) or (
                not committed and number(after['values'].get(name)) != number(before['values'].get(name)))
            tries.append({'frac': frac, 'moved': moved, 'committed': committed, 'err': err and short(value),
                          'pressed': (value or {}).get('pressed') if isinstance(value, dict) else None,
                          'trace': on_gui(canvas_trace)[-3:]})  # BUG-3135: what the press reached
            if committed and not moved:  # the press missed the arrow and the click committed: start again
                self.close_doc()
                self.fresh('d')
                self.start_item()
                info = on_gui(handle_info) or info
                continue
            if moved:
                ready, states = self.wait_preview(4.0)
                after = gui_state(self.doc, name)
                shown = self.panel()
                shown_f = next((x for x in shown.get('fields', []) if fkey(x) == name and x['kind'] == 'spin'),
                               {})
                obs = {'field': name, 'tries': tries, 'moved': True,
                       'before': before['values'].get(name), 'after': after['values'].get(name),
                       'field_shows': shown_f.get('value'),
                       'accepted': number(shown_f.get('value')) is not None and
                       abs(number(shown_f.get('value')) - number(after['values'].get(name))) < 1e-3,
                       'previews_during_drag': len(previews), 'preview_ready': ready,
                       'dragged_values': dragged[:12],
                       'committed_value': number((commits[-1]['params'] or {}).get(name)) if commits else None,
                       'committed': committed, 'released_commits': bool(commits),
                       'tool_open': after['open'], 'canvas_trace': on_gui(canvas_trace)}
                if committed:  # the value the release applied is the accepted value
                    obs['accepted'] = obs['committed_value'] is not None and abs(
                        obs['committed_value'] - dragged[-1]) < 1e-6
                return self.row('C05_drag_handle', obs, self.shot('C05'))
        self.row('C05_drag_handle', {'moved': False, 'tries': tries, 'info': info,
                                     'why': 'no press point on the arrow moved the value'})

    def item_label(self):
        st, panel, f = self.start_item()
        if not st['open']:
            return self.row('C06_label_type', {'not_run': True, 'why': 'panel did not open'})

        def pill_point():
            dock = _dock()
            h = getattr(dock, '_foamcad_handle', None) if dock is not None else None
            pill = getattr(h, 'pill', None)
            if pill is None or pill.widget is None or not pill.widget.isVisible() or pill.line_edit is None:
                return None
            c = pill.line_edit.mapTo(pill.widget, pill.line_edit.rect().center())
            return [c.x(), c.y(), pill.line_edit.text()]
        point = on_gui(pill_point)
        if point is None:
            return self.row('C06_label_type', {'na': True, 'why': 'no in-canvas dimension label shown'})
        name = (f or {}).get('field') or self.r.get('field')
        before = gui_state(self.doc, name)
        mark = RECORDER.mark()
        self.c.tool('input_pointer', action='click', widget='FoamCADFloatingPill', point=point[:2], wait_ms=400)
        self.c.tool('input_keys', keys=['Ctrl+A'], wait_ms=200)
        value = self.r.get('value_c', '14')
        self.c.tool('input_keys', text=value, wait_ms=600)
        typed = gui_state(self.doc, name)
        lp = self.panel_label_point()
        if lp:
            self.c.tool('input_pointer', action='click', widget=panel['objectName'], point=list(lp[:2]), wait_ms=600)
        time.sleep(0.8)
        ready, _ = self.wait_preview(4.0)
        after = gui_state(self.doc, name)
        obs = {'field': name, 'label_text_before': point[2], 'typed': value,
               'value_after_typing': typed['values'].get(name), 'value_after': after['values'].get(name),
               'accepted': number(after['values'].get(name)) == number(value), 'preview_ready': ready,
               'previews': len(RECORDER.previews(mark)), 'committed': after['undo'] != before['undo'],
               'tool_open': after['open'], 'focus_after': after['focus'],
               'clicked': 'panel label %r' % (lp[2] if lp else None)}
        if not obs['accepted'] and f is not None:
            # A label takes no focus, so the label box keeps it; does a click that moves focus take the text?
            self.click_field(self.panel(), f)
            time.sleep(0.8)
            later = gui_state(self.doc, name)
            obs.update(value_after_field_click=later['values'].get(name),
                       accepted_on_field_click=number(later['values'].get(name)) == number(value),
                       committed_on_field_click=later['undo'] != before['undo'])
        self.row('C06_label_type', obs, self.shot('C06'))

    def item_invalid(self):
        st, panel, f = self.start_item()
        if not st['open']:
            return self.row('C11_invalid', {'not_run': True, 'why': 'panel did not open'})
        if f is None:
            return self.row('C11_invalid', {'na': True, 'why': 'no numeric field'})
        self.type_value(panel, f, self.r.get('value_a', '12'))
        lp = self.panel_label_point()
        if lp:
            self.c.tool('input_pointer', action='click', widget=panel['objectName'], point=list(lp[:2]), wait_ms=500)
        valid = gui_state(self.doc, f['field'])
        abc_keys = self.type_value(self.panel(), f, 'abc')
        shown_typed = next((x.get('value') for x in self.panel().get('fields', []) if fkey(x) == f['field']
                            and x['kind'] == 'spin'), None)
        if lp:
            self.c.tool('input_pointer', action='click', widget=panel['objectName'], point=list(lp[:2]), wait_ms=500)
        time.sleep(0.6)
        after = gui_state(self.doc, f['field'])
        shown = next((x.get('value') for x in self.panel().get('fields', []) if fkey(x) == f['field']
                      and x['kind'] == 'spin'), None)
        self.shot('C11')
        undo0 = after['undo']
        self.click_field(self.panel(), f)
        self.c.tool('input_keys', keys=['Return'], wait_ms=1500)
        final = self.wait_undo(undo0, 4.0)
        kept = number(after['values'].get(f['field'])) == number(valid['values'].get(f['field']))
        obs = {'field': f['field'], 'valid_value': valid['values'].get(f['field']), 'typed': 'abc',
               'shown_while_typed': shown_typed, 'shown_after_leaving': shown,
               'value_after': after['values'].get(f['field']), 'last_valid_kept': kept,
               'refused': kept, 'status': after['status'], 'tooltip': after['field_tooltip'],
               'preview_state': after['preview_state'],
               'field_note': after['field_note'], 'abc_keys': short(abc_keys, 300),
               'reason_shown': bool(after['preview_state'] == 'error' or after['field_note'] or
                                    (after['status'] and any(w in after['status'].lower()
                                                             for w in ('invalid', 'enter', 'not a', 'value')))),
               'enter_undo_delta': final['undo'] - undo0, 'enter_committed_last_valid': final['undo'] != undo0,
               'committed': False,  # a spin box cannot send 'abc'; Enter applies the last valid value
               'note': 'a spin box drops letters as they are typed; "refused" = the last valid value stayed'}
        self.row('C11_invalid', obs)
        if final['undo'] != undo0:  # never leave a commit behind for the next item
            self.close_doc()
            self.fresh('i')

    def item_buttons(self):
        st, panel, f = self.start_item()
        if not st['open'] and not st['task_dialog']:
            return self.row('C12_buttons', {'not_run': True, 'why': 'panel did not open'})
        buttons = [x.get('text') or x.get('label') for x in panel.get('fields', [])
                   if x['kind'] == 'button' and x.get('visible') and (x.get('text') or x.get('label'))]
        geo = [(x.get('text') or x.get('label'), x['rect']) for x in panel.get('fields', [])
               if x['kind'] == 'button' and x.get('visible')]
        words = [b for b in buttons if any(w in b.lower() for w in contract.COMMIT_WORDS + contract.CANCEL_WORDS)]
        self.row('C12_buttons', {'buttons': words, 'all_buttons': buttons[:20], 'geometry': geo[:20],
                                 'panel': panel.get('objectName'), 'title': panel.get('title')}, self.shot('C12'))

    def item_preview(self):
        st, panel, f = self.start_item()
        if not st['open']:
            return self.row('C13_preview', {'not_run': True, 'why': 'panel did not open'})
        if f is None:
            ready, states = self.wait_preview(3.0)
            return self.row('C13_preview', {'ready': ready, 'states': states[-5:], 'no_numeric_field': True,
                                            'status': gui_state(self.doc)['status']})
        self.type_value(panel, f, self.r.get('value_b', '13'))
        t0 = time.monotonic()
        ready, states = self.wait_preview(6.0)
        first = next((ms for ms, s in states if s == 'ready'), None)
        busy = sorted({s for _, s in states})
        self.row('C13_preview', {'ready': ready, 'ms_to_ready_after_typing': first, 'states_seen': busy,
                                 'status': gui_state(self.doc)['status'],
                                 'overlay': gui_state(self.doc)['overlay'],
                                 'polled_for_ms': round((time.monotonic() - t0) * 1000)})

    def item_esc(self):
        st, panel, f = self.start_item()
        if not st['open']:
            return self.row('C10_esc', {'not_run': True, 'why': 'panel did not open'})
        if f is not None:
            self.type_value(panel, f, self.r.get('value_a', '12'))
            self.wait_preview(3.0)
        before = gui_state(self.doc)
        layers = []
        for press in range(1, 6):
            again(self.c, 'input_keys', keys=['Escape'], wait_ms=600)
            st = gui_state(self.doc)
            armed = self.c.tool('ui_state')[0]['active_tool'].get('armed')
            layers.append({'press': press, 'open': st['open'], 'armed': bool(armed), 'overlay': st['overlay'],
                           'undo': st['undo']})
            if not st['open'] and not st['task_dialog'] and not armed:
                break
        last = layers[-1]
        self.row('C10_esc', {'typed_first': f is not None, 'presses': len(layers), 'layers': layers,
                             'closed': not last['open'] and not last['armed'], 'undo_delta': last['undo'] - before['undo'],
                             'preview_left': last['overlay'], 'overlay_before': before['overlay']})

    def item_enter(self, key, where):
        """Enter commits; in a fresh document. Also records the panel fields and replays the commit over MCP."""
        if self.doc:
            self.close_doc()
        self.fresh(key[1:3])
        doc_mark = RECORDER.mark()
        st, panel, f = self.start_item()
        if not st['open']:
            return self.row(key, {'not_run': True, 'why': 'panel did not open', 'state': st})
        value = self.r.get('value_a', '12')
        if f is not None:
            self.type_value(panel, f, value)
            self.wait_preview(4.0)
        if where == 'panel':
            lp = self.panel_label_point()
            if lp:
                self.c.tool('input_pointer', action='click', widget=panel['objectName'], point=list(lp[:2]),
                            wait_ms=500)
        names = lambda: on_gui(lambda: [o.Name for o in App.getDocument(self.doc).Objects])  # noqa: E731
        objects_before = names()
        fields_before = self.panel().get('fields', [])
        values_before = gui_state(self.doc)['values']
        before = gui_state(self.doc)
        mark = RECORDER.mark()
        if where == 'canvas':
            res = self.c.tool('input_keys', keys=['Return'], target='view', wait_ms=1500)
        else:
            res = self.c.tool('input_keys', keys=['Return'], wait_ms=1500)
        after = self.wait_undo(before['undo'], 10.0)
        commits = RECORDER.commits(mark)
        armed = self.c.tool('ui_state')[0]['active_tool']
        obs = {'where': where, 'typed': value if f else None, 'undo_delta': after['undo'] - before['undo'],
               'focus_before': before['focus'], 'commits_sent': [c['command_id'] for c in commits],
               'calls_since_enter': [[c['via'], c['command_id'], c['mode'], c['source']]
                                     for c in RECORDER.since(mark)][:12],
               'commits_before_enter': [[c['command_id'], c['params']] for c in RECORDER.commits(doc_mark)
                                        if c['seq'] < mark][:6],
               'objects_before': objects_before, 'objects_after': names(), 'status_after': after['status'],
               'sent': commits[0]['params'] if commits else None,
               'tool_open_after': after['open'], 'armed_after': bool(armed.get('armed')),
               'key_result': short(res[0], 200)}
        self.row(key, obs, self.shot(key))
        if key == 'C07_enter_field':
            self.row('C14_after_commit', {'committed': obs['undo_delta'] >= 1,
                                          'tool_open': after['open'] or bool(armed.get('armed')),
                                          'form_open': after['open'], 'armed': bool(armed.get('armed'))})
            if commits:
                report = panel_fields.field_report(fields_before, values_before, commits[0]['params'])
                report['command_id'] = commits[0]['command_id']
                (OUT / f'fields_{self.slug}.json').write_text(json.dumps(report, indent=1, default=str),
                                                              encoding='utf-8')
                (OUT / f'fields_{self.slug}.txt').write_text(panel_fields.format_table(report), encoding='utf-8')
                log('[FIELDS] %s %s\n%s' % (self.name, report['command_id'], panel_fields.format_table(report)))
                if obs['undo_delta'] == 1:
                    self.replay(commits[0])
        self.esc_until_closed()

    def replay(self, commit):
        """route_diff: the GUI document after the commit against an MCP replay of the same command."""
        gui_doc = self.doc
        gui_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc), undo_steps=1))
        self.close_doc()
        try:
            self.fresh('r')
            params = {k: unplain(v) for k, v in commit['params'].items()}
            hist0 = len(self.c.tool('workflow_state')[0].get('history', []))
            self.execute(commit['command_id'], **params)
            hist1 = len(self.c.tool('workflow_state')[0].get('history', []))
            mcp_doc = self.doc
            mcp_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(mcp_doc), gui=True,
                                                                 history_steps=hist1 - hist0))
            result = route_diff.compare(gui_cap, mcp_cap)
            EXTRA.setdefault('route_diff', {})[self.name] = {'command_id': commit['command_id'],
                                                            'summary': route_diff.summary(result), 'diff': result}
            log('[DIFF] %s %s %s' % (self.name, commit['command_id'], route_diff.summary(result)))
        except Exception as exc:  # noqa: BLE001
            EXTRA.setdefault('route_diff', {})[self.name] = {'error': repr(exc)}
            log('[DIFF] %s error %r' % (self.name, exc))

    def run(self):
        self.fresh('a')
        steps = [('C12_buttons', self.item_buttons),
                 ('C01_click_other_field', lambda: self.item_click('C01_click_other_field', 'field')),
                 ('C02_click_panel', lambda: self.item_click('C02_click_panel', 'panel')),
                 ('C03_click_canvas', lambda: self.item_click('C03_click_canvas', 'canvas')),
                 ('C04_tab', self.item_tab),
                 ('C05_drag_handle', self.item_drag),
                 ('C06_label_type', self.item_label),
                 ('C13_preview', self.item_preview),
                 ('C11_invalid', self.item_invalid),
                 ('C10_esc', self.item_esc),
                 ('C07_enter_field', lambda: self.item_enter('C07_enter_field', 'field')),
                 ('C08_enter_panel', lambda: self.item_enter('C08_enter_panel', 'panel')),
                 ('C09_enter_canvas', lambda: self.item_enter('C09_enter_canvas', 'canvas'))]
        for key, step in steps:
            try:
                if self.doc is None:
                    self.fresh('x')
                st = gui_state(self.doc)
                if st['undo'] != self.base_undo():
                    self.close_doc()
                    self.fresh('y')
                step()
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                self.row(key, {'error': repr(exc)})
                try:
                    self.esc_until_closed()
                    self.close_doc()
                except Exception:  # noqa: BLE001
                    pass
        try:
            self.esc_until_closed()
            self.close_doc()
        except Exception:  # noqa: BLE001
            pass
        return {k: contract.outcome(k, v) for k, v in self.obs.items()}

    def base_undo(self):
        return self.ctx.get('undo0', gui_state(self.doc)['undo']) if isinstance(self.ctx, dict) else 0


# ----------------------------------------------------------------------------------------------- recipes

def fx_box(run, name='CBox'):
    from foamcad.facade import Quantity
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731
    run.execute('CAD.PRIMITIVE.CREATE', kind='box', name=name, length=mm(40), width=mm(20), height=mm(10))
    doc = run.doc
    top = on_gui(lambda: next(list(f.CenterOfMass) for f in App.getDocument(doc).getObject(name).Shape.Faces
                              if f.normalAt(0, 0).z > 0.9))
    return {'top': top, 'undo0': gui_state(doc)['undo'], 'object': name}


def fx_none(run):
    return {'undo0': gui_state(run.doc)['undo']}


def fx_hole(run):
    from foamcad.facade import Quantity
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731
    ctx = fx_box(run)
    value = run.execute('CAD.HOLE', base='CBox', face='Face6', diameter=mm(6), end_condition='through_all',
                        position=[mm(10), mm(10), mm(10)])
    doc = run.doc

    def wall():
        d = App.getDocument(doc)
        for obj in reversed(d.Objects):
            shape = getattr(obj, 'Shape', None)
            if shape is None or shape.isNull() or not obj.Visibility:
                continue
            for i, face in enumerate(shape.Faces, 1):
                if type(face.Surface).__name__ == 'Cylinder':
                    return obj.Name, i, list(face.CenterOfMass), list(face.Surface.Center)
        return None
    found = on_gui(wall)
    ctx.update(hole=found, undo0=gui_state(doc)['undo'], created=short(value, 200))
    return ctx


def fx_round(run):
    """CBox with its four vertical edges rounded (r 3 mm): Fill removes one round, a single visible face."""
    from foamcad.facade import Quantity
    ctx = fx_box(run)
    doc = run.doc
    edges = on_gui(lambda: [i for i, e in enumerate(App.getDocument(doc).getObject('CBox').Shape.Edges, 1)
                            if e.BoundBox.XLength < 1e-6 and e.BoundBox.YLength < 1e-6])
    run.execute('CAD.FILLET', base='CBox', edges=edges, radius=Quantity(3, 'mm'), name='CRound')

    def rounds():
        obj = App.getDocument(doc).getObject('CRound')
        out = []
        for i, face in enumerate(obj.Shape.Faces, 1):
            if type(face.Surface).__name__ == 'Cylinder':
                u0, u1, v0, v1 = face.ParameterRange
                out.append(['CRound', 'Face%d' % i, list(face.valueAt((u0 + u1) / 2, (v0 + v1) / 2))])
        return out
    ctx.update(rounds=on_gui(rounds), undo0=gui_state(doc)['undo'])
    return ctx


def open_fill_round(run):
    """Pick the first round face the view actually shows there (input_probe), then Fill."""
    chosen = None
    for obj, face, point in run.ctx.get('rounds') or []:
        hit = (run.c.tool('input_probe', point=point)[0].get('view') or {}).get('hit') or {}
        if hit.get('object') == obj and hit.get('sub_element') == face:
            chosen = point
            break
    run.ctx['picked_round'] = chosen
    if chosen:
        run.c.tool('input_pointer', action='click', point=chosen, wait_ms=800)
    run.click_ribbon(run.r['action'])


def open_pick_face(point_key='top'):
    def open_(run):
        run.click_ribbon(run.r['action'], run.r.get('menu_of', ''))
        run.c.tool('input_pointer', action='click', point=run.ctx[point_key], wait_ms=1500)
    return open_


def open_select_then_button(run):
    """Generic: select the box's top face with a click, then press the button."""
    if isinstance(run.ctx, dict) and run.ctx.get('top'):
        run.c.tool('input_pointer', action='click', point=run.ctx['top'], wait_ms=800)
    run.click_ribbon(run.r['action'], run.r.get('menu_of', ''))


def open_fill(run):
    hole = run.ctx.get('hole')
    if hole:
        run.c.tool('input_pointer', action='click', point=hole[2], wait_ms=800)
    run.click_ribbon(run.r['action'])


def open_button(run):
    run.click_ribbon(run.r['action'], run.r.get('menu_of', ''))


def fx_asm(run):
    """L5's fixture: two 10 mm boxes inserted in Asm, LB placed away, LA grounded."""
    from foamcad.facade import Quantity
    mm = lambda v: Quantity(v, 'mm')  # noqa: E731
    run.execute('CAD.PRIMITIVE.CREATE', kind='box', name='PartA', length=mm(10), width=mm(10), height=mm(10))
    run.execute('CAD.PRIMITIVE.CREATE', kind='box', name='PartB', length=mm(10), width=mm(10), height=mm(10))
    run.execute('CAD.ASSEMBLY.CREATE', name='Asm')
    run.execute('CAD.ASSEMBLY.INSERT', assembly='Asm', source='PartA', name='LA')
    run.execute('CAD.ASSEMBLY.INSERT', assembly='Asm', source='PartB', name='LB')
    run.execute('CAD.ASSEMBLY.PLACE', target='LB', position=[mm(37), mm(12), mm(4)])
    run.execute('CAD.ASSEMBLY.GROUND', assembly='Asm', target='LA')
    return {'undo0': gui_state(run.doc)['undo']}


def open_mate(run):
    """Mate with nothing selected, then the two references typed into the card and the type set to Distance
    (the type with a value field), all by input events."""
    # BUG-3188: under concurrent sessions an input call can be refused as undelivered (retried) and the card can
    # take longer than 2 s to open (the ribbon click is made again once after 6 s)
    for attempt in range(2):
        again(run.c, 'input_pointer', action='click', widget='FoamCADRibbonTabs', item=run.r['tab'], wait_ms=500)
        again(run.c, 'input_pointer', action='click', widget='FoamCADRibbon_' + run.r['action'], point=[12, 12],
              wait_ms=1500)
        for _ in range(60):
            if gui_state(run.doc)['open']:
                break
            time.sleep(0.1)
        if gui_state(run.doc)['open']:
            break
        EXTRA.setdefault('open_errors', []).append(['Mate card not open after 6 s', attempt])
    for widget, text in (('FoamCADMateRef1', 'Asm.LA.Face2'), ('FoamCADMateRef2', 'Asm.LB.Face1')):
        for _ in range(3):  # the reference must hold the typed text (a typed text lost to another window is retyped)
            again(run.c, 'input_pointer', action='click', widget=widget, point=[20, 8], wait_ms=200)
            again(run.c, 'input_keys', keys=['Ctrl+A'], wait_ms=100)
            again(run.c, 'input_keys', text=text, wait_ms=300)
            held = on_gui(lambda w=widget: next((x.text() for x in QtWidgets.QApplication.allWidgets()
                                                 if x.objectName() == w and x.isVisible()), None))
            if held == text:
                break
        else:
            EXTRA.setdefault('open_errors', []).append(['Mate reference not typed', widget, held])
    # BUG-3188 (lane VC, live/mate-diag2): under concurrent sessions the type list can close before its entry is
    # picked (another window takes the foreground); the Escape sent then to close it reached the card instead and
    # closed it (D9: one Esc closes the card), so the next item found no panel. The pick is retried, and Escape
    # is sent only while a list is really open.
    mate_type = lambda: on_gui(lambda: next((x.currentData() for x in QtWidgets.QApplication.allWidgets()  # noqa: E731
                                             if x.objectName() == 'FoamCADMateType' and x.isVisible()), None))
    for _ in range(3):
        again(run.c, 'input_pointer', action='click', widget='FoamCADMateType', point=[20, 8], wait_ms=400)
        value, err = again(run.c, 'input_pointer', action='click', item='Distance', wait_ms=800)
        if not err and mate_type() == 'Distance':
            break
        EXTRA.setdefault('open_errors', []).append(['Mate type Distance', short(value, 300)])
        if on_gui(lambda: QtWidgets.QApplication.activePopupWidget() is not None):
            again(run.c, 'input_keys', keys=['Escape'], wait_ms=200)


RECIPES = {
    'Pull': dict(tool='Pull', tab='Design', group='Edit', button='Pull', action='FoamCAD_Pull',
                 facade='DIRECT.PULL.PLANAR', fixture=fx_box, open=open_pick_face(), field='distance'),
    'Move': dict(tool='Move', tab='Design', group='Edit', button='Move', action='FoamCAD_MoveFace',
                 facade='DIRECT.MOVE.FACE', fixture=fx_box, open=open_pick_face()),
    'Fill': dict(tool='Fill', tab='Design', group='Edit', button='Fill', action='FoamCAD_Fill',
                 facade='DIRECT.FILL.FACE_SET', fixture=fx_round, open=open_fill_round),
    'Sized Rectangle': dict(tool='Sized Rectangle', tab='Sketch', button='Sized Rectangle',
                            action='FoamCAD_SketchConstrain', facade='CAD.SKETCH.CONSTRAIN', fixture=fx_none,
                            open=open_button, field='width'),  # BUG-2744 (W1-A): now the Options form
    'Mate': dict(tool='Mate', tab='Assembly', button='Mate…', action='FoamCAD_AssemblyMate',
                 facade='CAD.ASSEMBLY.MATE.CREATE', fixture=fx_asm, open=open_mate,
                 panel='FoamCADAssemblyMateCard', field='FoamCADMateDistance'),
    'Camera': dict(tool='Camera', tab='Display', button='Camera', action='FoamCAD_Camera', facade='CAD.CAMERA.SET',
                   fixture=fx_box, open=open_button),
}


def sweep_recipes():
    from Gui import ribbon_spec
    tools = contract.ribbon_tools(ribbon_spec.RIBBON_SPEC)
    out = []
    by_action = {r['action']: r for r in RECIPES.values()}
    for t in tools:
        if t['status'] == 'native' or t['action'].startswith('ui:'):
            continue
        if t['action'] in by_action:
            out.append(dict(by_action[t['action']], group=t['group']))
            continue
        parent = next((x['action'] for x in tools if x['button'] == t['menu_of'] and x['tab'] == t['tab']), '') \
            if t['menu_of'] else ''
        out.append(dict(tool=t['button'], tab=t['tab'], group=t['group'], button=t['button'], action=t['action'],
                        facade=t['facade'], menu_of=t['menu_of'], parent_action=parent, fixture=fx_box,
                        open=open_select_then_button))
    return out


def scenario():
    names = [n.strip() for n in (os.environ.get('FOAMCAD_CONTRACT_TOOLS') or 'Pull').split(',') if n.strip()]
    if names == ['sweep']:
        recipes = sweep_recipes()
        lo, _, hi = (os.environ.get('FOAMCAD_CONTRACT_RANGE') or '0:').partition(':')
        recipes = recipes[int(lo or 0): int(hi) if hi else None]
    else:
        recipes = [RECIPES[n] for n in names]
    pull = {}
    ref = os.environ.get('FOAMCAD_CONTRACT_PULL')
    if ref and Path(ref).exists():
        pull = json.loads(Path(ref).read_text(encoding='utf-8')).get('pull_outcomes', {})
    client = Client('contract')
    try:
        log('[INFO] input tools: %s' % short(client.tool('capabilities')[0].get('input_tools')))
        for recipe in recipes:
            t0 = time.monotonic()
            log('[TOOL] %s (%s)' % (recipe['tool'], recipe['action']))
            PANEL[0] = recipe.get('panel')
            run = ToolRun(client, recipe, pull)
            outcomes = run.run()
            if recipe['tool'] == 'Pull':
                pull.update(outcomes)
            EXTRA.setdefault('seconds', {})[recipe['tool']] = round(time.monotonic() - t0, 1)
            dump(pull)
    finally:
        client.close()
    dump(pull)


def dump(pull):
    gaps = contract.gap(ROWS)
    calls = [{k: c.get(k) for k in ('seq', 't', 'via', 'command_id', 'mode', 'source')} for c in RECORDER.calls]
    (OUT / 'contract.json').write_text(json.dumps({'rows': ROWS, 'pull_outcomes': pull, 'gap': gaps,
                                                   'extra': EXTRA, 'calls': calls}, indent=1, default=str),
                                       encoding='utf-8')


def run():
    import FoamGui
    from Gui import agent_session
    os.environ[ENV] = '1'
    FoamGui.activateWorkbench('FoamCADModel')
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    RECORDER.install()
    log('OUT: ' + str(OUT))
    errors = []

    def guard():
        try:
            scenario()
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            errors.append(exc)
    worker = threading.Thread(target=guard, daemon=True)
    worker.start()
    deadline = time.monotonic() + float(os.environ.get('FOAMCAD_CONTRACT_SECONDS') or 1700)
    try:
        while worker.is_alive() and time.monotonic() < deadline:
            try:
                callback, done = jobs.get_nowait()
                try:
                    done.put((True, callback()))
                except Exception as exc:  # noqa: BLE001
                    done.put((False, exc))
            except queue.Empty:
                pass
            QtWidgets.QApplication.processEvents()
            QtTest.QTest.qWait(20)
    finally:
        RECORDER.uninstall()
    gaps = contract.gap(ROWS)
    log('[GAP] ' + json.dumps(gaps))
    log('SUMMARY: %d rows, %s, worker finished=%s, errors=%s' % (
        len(ROWS), {k: sum(1 for r in ROWS if r['contract'] == k) for k in ('PASS', 'FAIL', 'N/A', 'NOT-RUN')},
        not worker.is_alive(), [repr(e) for e in errors]))


run()
