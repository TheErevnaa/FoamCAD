# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2727: the foamcad MCP server of the -Gui route answers the handshake at once, then works on the window.

Run with ``Distribution/gui_evidence.py --script Test/bug2727_mcp_gui_launch_gui_check.py``.

Seen as "MCP server foamcad connection timed out after 30000ms" at the first Claude session after a boot: the
launcher chose the FoamCAD window (a helper Python) and started FoamCAD (WMI) before it started the server that
answers ``initialize``. The server now starts first and runs that part of the launcher in the background.

This window is the FoamCAD the route works on. An outside stdio client starts the configured command
(``powershell.exe -NoProfile -File Launch-FoamCAD-MCP.ps1 -Gui``, as in .mcp.json) twice:

1. with ``-ProcessId`` of this window (other FoamCAD windows on the machine are then never contacted):
   ``initialize`` is answered in under 5 s, tools/list is the list of a server started without the launcher, the
   first tool call attaches to a live document of this window, and a recipe run through it builds a box that is
   in the window's document (read on the GUI thread);
2. exactly as configured: ``initialize`` in under 5 s; the first tool call is attached to this window, or, when
   other FoamCAD windows are open, names them and this one ("Several FoamCAD windows are open") and
   session_list still answers.

Evidence (results, transcripts, server logs) goes to FOAMCAD_BUG2727_OUT, else a temporary folder.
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

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402
from mcp_journey_common import mm, step  # noqa: E402

lane = J.Lane('bug2727_mcp_gui_launch')
jobs = queue.Queue()
LAUNCHER = J.MODULE.parents[2] / 'Launch-FoamCAD-MCP.ps1'
if not (LAUNCHER.parent / '.pixi').is_dir():  # a test tree on a packaged build: the launcher beside its bin folder
    LAUNCHER = Path(App.getHomePath()) / LAUNCHER.name
CONFIGURED = ['powershell.exe', '-NoProfile', '-File', str(LAUNCHER), '-Gui']
LIMIT_S = 5.0


def on_gui(callback):
    """Run *callback* on the GUI thread (the loop in run() serves it) and return its value."""
    done = queue.Queue()
    jobs.put((callback, done))
    ok, value = done.get(timeout=300)
    if not ok:
        raise value
    return value


class Route(J.Client):
    """The stdio client of a server started by *command*; ``initialize_s`` is the time to its handshake reply."""

    def __init__(self, folder, command, reply_timeout=300):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.reply_timeout = folder, reply_timeout
        self.log = (folder / 'server.log').open('w', encoding='utf-8')
        started = time.monotonic()
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
                                        text=True)
        self.replies = queue.Queue()
        threading.Thread(target=lambda: [self.replies.put(line) for line in self.process.stdout], daemon=True).start()
        self.transcript, self.next_id = [], 0
        self.handshake = self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                                 'clientInfo': {'name': 'BUG-2727 check', 'version': '1'}})
        self.initialize_s = time.monotonic() - started

    def tools(self):
        return self.rpc('tools/list', {})['result']['tools']


def handshake(route, label):
    lane.check(route.handshake.get('result', {}).get('serverInfo', {}).get('name') == 'FoamCAD'
               and route.initialize_s < LIMIT_S,
               '%s: initialize answered in under %g s' % (label, LIMIT_S), '%.2f s' % route.initialize_s)


def scenario(folder, record):
    pid = os.getpid()
    lane.check(LAUNCHER.is_file(), 'the launcher of .mcp.json is there', LAUNCHER)
    before = on_gui(lambda: sorted(App.listDocuments()))

    # ------------------------------------------------ 1. the configured route on this window
    plain = J.Client(folder / 'plain', checkpoints=False, entry=J.MODULE / 'Host' / 'mcp_entry.py',
                     extra_args=['--metadata-only'])
    expected = plain.rpc('tools/list', {})['result']['tools']
    plain.close()
    route = Route(folder / 'named', CONFIGURED + ['-ProcessId', str(pid)])
    try:
        handshake(route, 'route with -ProcessId')
        listed = route.tools()
        lane.check(listed == expected and len(listed) > 0,
                   'tools/list is the list of a server started without the launcher (%d tools)' % len(expected),
                   sorted({t['name'] for t in listed} ^ {t['name'] for t in expected}))
        started = time.monotonic()
        status, error = route.tool('session_status')
        first_call = time.monotonic() - started
        lane.check(not error and status.get('attached') is True and status.get('owner_mode') != 'headless',
                   'the first tool call attaches to a live document of this window', str(status)[:300])
        sessions = route.tool('session_list')[0].get('sessions', [])
        mine = [s for s in sessions if s.get('session_id') == status.get('session_id')]
        lane.check(len(mine) == 1 and mine[0].get('pid') == pid, 'the attached session is one of this process',
                   [(s.get('pid'), s.get('document_id')) for s in sessions])
        J.run_recipe(route, 'bug2727', [step('CAD.PRIMITIVE.CREATE', 'B2727', kind='box', name='B2727',
                                             length=mm(10), width=mm(20), height=mm(30))],
                     lane, 'a recipe through the route')

        def box():
            found = [o for name in App.listDocuments() for o in App.getDocument(name).Objects if o.Name == 'B2727']
            return [round(o.Shape.Volume, 6) for o in found]
        lane.check(on_gui(box) == [6000.0], 'the box is in the document of this window (volume 6000 mm3)', on_gui(box))
        record['named'] = {'initialize_s': round(route.initialize_s, 3), 'first_tool_call_s': round(first_call, 3),
                           'tools': len(listed), 'status': status}
    finally:
        route.close()
    lane.check(route.process.returncode == 0, 'the server ends with exit code 0 when the client closes stdin',
               route.process.returncode)

    # ------------------------------------------------ 2. exactly as configured
    route = Route(folder / 'configured', CONFIGURED)
    try:
        handshake(route, 'route as configured')
        status, error = route.tool('session_status')
        several = 'Several FoamCAD windows are open' in str(status)
        if several:
            lane.check(str(pid) in str(status), 'with other FoamCAD windows open the tool call names them and this one',
                       str(status)[:300])
            listing, error = route.tool('session_list')
            lane.check(not error and 'sessions' in listing, 'session_list still answers')
        else:
            lane.check(not error and status.get('attached') is True, 'the first tool call is attached to this window',
                       str(status)[:300])
        record['configured'] = {'initialize_s': round(route.initialize_s, 3), 'several_windows': several}
    finally:
        route.close()

    def tidy():
        for name in sorted(set(App.listDocuments()) - set(before)):
            App.closeDocument(name)
    on_gui(tidy)


def run():
    from Gui import agent_session
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    folder = Path(os.environ.get('FOAMCAD_BUG2727_OUT') or tempfile.mkdtemp(prefix='bug2727-'))
    folder.mkdir(parents=True, exist_ok=True)
    print('FOLDER: ' + str(folder), flush=True)
    errors, record = [], {}
    worker = threading.Thread(target=lambda: _guard(errors, scenario, folder, record), daemon=True)
    worker.start()
    deadline = time.monotonic() + 600
    while worker.is_alive() and time.monotonic() < deadline:
        try:
            callback, done = jobs.get_nowait()
            try:
                done.put((True, callback()))
            except Exception as exc:
                done.put((False, exc))
        except queue.Empty:
            pass
        QtWidgets.QApplication.processEvents()
        QtTest.QTest.qWait(20)
    lane.check(not worker.is_alive(), 'the scenario finished within 600 s')
    for error in errors:
        lane.check(False, 'the scenario raised %r' % error)
    lane.check(Gui.getMainWindow().isVisible(), 'the main window is still up')
    print('TIMES: ' + json.dumps(record, default=str), flush=True)
    (folder / 'times.json').write_text(json.dumps(record, indent=1, default=str), encoding='utf-8')
    lane.finish(folder)


def _guard(errors, function, *args):
    try:
        function(*args)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        errors.append(exc)


run()
