# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2657: an agent's ``view_capture display="curvature"`` reads in a worker and never holds the GUI thread.

Run with ``Distribution/gui_evidence.py --script Test/bug2657_mcp_curvature_capture_gui_check.py``.

An MCP server process (the one agents launch, as in mcp_live_matrix_gui_check) creates a throwaway document in
this window through document_create with this process's pid, so it attaches only to the session this check
launched. The pavilion (`FOAMCAD_BLOCK_PAVILION`, default N:/FoamCAD/Pavilion_Handoff/Pavilion_Shell_vents50.step;
its curvatures held the GUI thread ~2 min before BUG-2653/2657) goes into it, and its view mesh is settled with no
curvature kept for it (a fresh mesh). Then:

1. GUI thread: the same capture through the document's SessionService, called on the GUI thread, is refused with
   "GUI thread" (it cannot wait for the worker reads it needs), writes no PNG and keeps no curvature.
2. MCP client: ``view_capture display="curvature"`` waits for the worker reads and returns a PNG that is coloured:
   against a ``display="shaded"`` capture of the same camera, the pixels that differ are mostly saturated, spread
   over at least two hues and vary in RGB (not only "the file exists"). The mesh's curvatures are kept afterwards.
3. Over both captures (1 and 2), a 25 ms GUI-thread heartbeat has no turn over 500 ms classed ``gui`` by
   `stall_monitor.classify_turn` (BUG-2637); a build without the classifier counts every turn over 500 ms as gui.
   ``FOAMCAD_2657_LIMIT_MS`` sets a lower bar (b9: 250, BUG-2668/2669).
4. BUG-2668: every CAD.CURVATURE task request header written to the worker wire is at most 4096 bytes (the
   vertices go in the binary payload, not through json.dumps on the calling thread), not counting the session's
   preferences, which every request carries since BUG-4766.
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
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _interpreter import python_interpreter  # noqa: E402

PAVILION = os.environ.get("FOAMCAD_BLOCK_PAVILION") or "N:/FoamCAD/Pavilion_Handoff/Pavilion_Shell_vents50.step"
DEADLINE_S = 480   # under gui_evidence's 570 s session limit, with room to report
LIMIT_MS = float(os.environ.get('FOAMCAD_2657_LIMIT_MS') or 500.0)
HEADER_MAX = 4096
BEAT_MS = 25
W, H = 960, 720
failed = []
passed = [0]
jobs = queue.Queue()
beats = []
headers = []   # (gui thread, kind, bytes, json ms, a CAD.CURVATURE request)
wall = time.time() - time.perf_counter()   # BUG-2637: perf_counter + wall = the watcher's epoch seconds


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)
    return ok


def on_gui(callback):
    """Run *callback* on the GUI thread (the loop in run() serves it) and return its value."""
    done = queue.Queue()
    jobs.put((callback, done))
    ok, value = done.get(timeout=600)
    if not ok:
        raise value
    return value


def foamcad_bin():
    home = Path(App.getHomePath())
    for candidate in (home / 'bin', home):
        if any(candidate.glob('FoamApp.pyd')) or any(candidate.glob('FoamApp.so')):
            return str(candidate.resolve())
    return str(home / 'bin')


class Client:
    """The stdio MCP server agents launch, spoken to over JSON-RPC (as in mcp_live_matrix_gui_check)."""

    def __init__(self, folder):
        bootstrap = (f"import sys; sys.path.insert(0,{foamcad_bin()!r}); import runpy,FoamApp; "
                     f"sys.path.insert(0,{str(MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        self.folder = folder
        self.log = (folder / 'server.log').open('w', encoding='utf-8')
        self.process = subprocess.Popen([python_interpreter(), '-c', bootstrap, '--checkpoints',
                                         str(folder / 'mcp-checkpoints')],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True)
        self.replies = queue.Queue()
        threading.Thread(target=lambda: [self.replies.put(line) for line in self.process.stdout], daemon=True).start()
        self.transcript = []
        self.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                'clientInfo': {'name': 'bug2657 capture', 'version': '1'}})

    def rpc(self, method, params):
        request = {'jsonrpc': '2.0', 'id': len(self.transcript) + 1, 'method': method, 'params': params}
        self.process.stdin.write(json.dumps(request) + '\n')
        self.process.stdin.flush()
        reply = json.loads(self.replies.get(timeout=600))
        self.transcript.append({'request': request, 'response': reply})
        return reply

    def tool(self, tool_name, /, **arguments):
        """(structuredContent, isError) of one tool call."""
        reply = self.rpc('tools/call', {'name': tool_name, 'arguments': arguments})
        if 'error' in reply:
            return reply['error'], True
        return reply['result']['structuredContent'], reply['result'].get('isError', False)

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=20)
        self.log.close()
        (self.folder / 'transcript.json').write_text(json.dumps(self.transcript, indent=1), encoding='utf-8')


def pixels(path):
    """[(r, g, b)] of a PNG, every second pixel of every second row (read off the GUI thread: QImage, not QPixmap)."""
    image = QtGui.QImage(str(path)).convertToFormat(QtGui.QImage.Format.Format_RGB32)
    if image.isNull():
        return None, 0, 0
    width, height, stride = image.width(), image.height(), image.bytesPerLine()
    raw = bytes(image.constBits())[:stride * height]
    out = []
    for y in range(0, height, 2):
        row = y * stride
        for x in range(0, width, 2):
            b, g, r = raw[row + 4 * x], raw[row + 4 * x + 1], raw[row + 4 * x + 2]
            out.append((r, g, b))
    return out, width, height


def colour_stats(curvature_png, shaded_png):
    """Of the pixels where the curvature capture differs from the shaded one (same camera): their share of the
    image, the saturated share (HSV S > 0.35), the 30-degree hue buckets holding at least 2 % of them, and their
    mean per-channel RGB variance."""
    a, wa, ha = pixels(curvature_png)
    b, wb, hb = pixels(shaded_png)
    if a is None or b is None or (wa, ha) != (wb, hb):
        return None
    differ = [p for p, q in zip(a, b) if max(abs(p[0] - q[0]), abs(p[1] - q[1]), abs(p[2] - q[2])) > 40]
    if not differ:
        return {'differ': 0.0, 'saturated': 0.0, 'hues': 0, 'variance': 0.0}
    buckets = [0] * 12
    saturated = 0
    for r, g, b_ in differ:
        h, s, _v = QtGui.QColor(r, g, b_).getHsvF()[:3]
        if s > 0.35:
            saturated += 1
            if h >= 0:
                buckets[min(11, int(h * 12))] += 1
    variance = 0.0
    for c in range(3):
        values = [p[c] for p in differ]
        mean = sum(values) / len(values)
        variance += sum((v - mean) ** 2 for v in values) / len(values) / 3.0
    return {'differ': len(differ) / len(a), 'saturated': saturated / len(differ),
            'hues': sum(1 for n in buckets if n >= 0.02 * len(differ)), 'variance': variance}


def classes(spans):
    """BUG-2637: `stall_monitor.classify_turn` of each (start, end) perf_counter span; "gui" when this build has
    no classifier (the strict reading). Pumps (up to 3 s) until the watcher has written past the last span."""
    from Gui import stall_monitor
    read = getattr(stall_monitor, 'read_machine_samples', None)
    classify = getattr(stall_monitor, 'classify_turn', None)
    paths = [p for p in (stall_monitor._SHARED.get('machine_out'), stall_monitor._SHARED.get('py_out')) if p]
    if read is None or classify is None or not paths:
        return [{'class': 'gui', 'reasons': ['no classifier or watcher samples in this session (strict)']}
                for _span in spans]
    end = max(b for _a, b in spans) + wall
    until = time.perf_counter() + 3.0
    while time.perf_counter() < until and newest_at(paths[0]) < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)
    samples = [r for p in paths for r in read(p, min(a for a, _b in spans) + wall - 1.0, end + 1.0,
                                               kinds=('machine', 'python_stacks'))]
    return [classify(a + wall, b + wall, samples) for a, b in spans]


def newest_at(path):
    """The ``at`` of the last JSON line of *path*, or 0.0."""
    try:
        with open(path, 'rb') as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - 4096))
            lines = handle.read().decode('utf-8', 'replace').splitlines()
    except (OSError, TypeError):
        return 0.0
    for line in reversed(lines):
        try:
            return float(json.loads(line).get('at') or 0.0)
        except (ValueError, AttributeError, TypeError):
            continue
    return 0.0


def load_pavilion(name):
    """Test fixture only: the pavilion in the attached document, its view mesh settled (same stamp 1 s apart)."""
    import FoamGui as Gui
    import Part
    from Gui import curvature_map
    doc = App.getDocument(name)
    body = doc.addObject('Part::Feature', 'Pavilion')
    body.Shape = Part.read(PAVILION)
    doc.recompute()
    Gui.getDocument(name).activeView().viewAxonometric()
    previous, end = None, time.monotonic() + 120
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        Gui.updateGui()
        QtTest.QTest.qWait(1000)
        where = curvature_map.site(body)
        stamp = where.stamp if where is not None else None
        if stamp is not None and stamp == previous:
            return {'faces': len(body.Shape.Faces), 'vertices': where.count, 'fresh': where.principal() is None}
        previous = stamp
    return None


def kept(name):
    from Gui import curvature_map
    where = curvature_map.site(App.getDocument(name).getObject('Pavilion'))
    return where is not None and where.principal() is not None


def on_gui_thread_capture(name, png):
    """Case 1, on the GUI thread: the capture through the document's SessionService."""
    from foamcad.agent.errors import CadApiError
    from Gui import agent_session
    service = agent_session._LIVE[name].service
    began = time.perf_counter()
    try:
        reply = service.capture({'path': str(png), 'display': 'curvature', 'view': 'iso', 'width': W, 'height': H})
        outcome = ('returned', str(reply)[:200])
    except CadApiError as exc:
        outcome = ('refused', getattr(getattr(exc, 'code', None), 'name', str(getattr(exc, 'code', ''))), str(exc))
    return outcome, round((time.perf_counter() - began) * 1000.0, 1)


def watch_headers():
    """BUG-2668: record every wire header the replica spool writes (size, time, writing thread)."""
    from foamcad.replica import messages
    plain, gui = messages.header_json, threading.get_ident()

    def header_json(header):
        began = time.perf_counter()
        text = plain(header)
        ms = (time.perf_counter() - began) * 1000.0
        preferences = (header.get('body') or {}).get('preferences')   # BUG-4766: the same in every request
        size = len(text) - (len(plain(preferences)) if preferences else 0)
        headers.append((threading.get_ident() == gui, header.get('kind'), size, ms, 'CAD.CURVATURE' in text))
        return text

    messages.header_json = header_json


def heartbeat(start):
    """The 25 ms GUI-thread heartbeat (start/stop on the GUI thread)."""
    if start:
        timer = QtCore.QTimer()
        timer.setInterval(BEAT_MS)
        timer.timeout.connect(lambda: beats.append(time.perf_counter()))
        timer.start()
        heartbeat.timer = timer
        return time.perf_counter()
    heartbeat.timer.stop()
    return time.perf_counter()


def scenario(folder):
    client = Client(folder)
    pid = os.getpid()
    name = None
    try:
        created, error = client.tool('document_create', name='Curv2657', pid=pid)
        if not check(not error and created.get('session_id'),
                     'document_create (pid %d, this session only) returns a live session (%s)'
                     % (pid, str(created)[:160])):
            return
        name = created['document']
        attached, error = client.tool('session_attach', session_id=created['session_id'])
        check(not error, 'session_attach to the check\'s own document (%s)' % str(attached)[:120])

        mesh = on_gui(lambda: load_pavilion(name))
        if not check(mesh is not None and mesh['fresh'],
                     'the pavilion\'s view mesh is settled with no curvature kept: a fresh mesh (%s)' % mesh):
            return

        # 1. On the GUI thread: refused, nothing written, nothing kept. The heartbeat runs from here to the end of 2.
        b0 = len(beats)
        t0 = on_gui(lambda: heartbeat(True))
        png1 = folder / 'gui_thread.png'
        outcome, ms = on_gui(lambda: on_gui_thread_capture(name, png1))
        check(outcome[0] == 'refused' and outcome[1] == 'UNSUPPORTED_OPERATION' and 'GUI thread' in outcome[2],
              'GUI thread: the curvature capture through SessionService is refused with "GUI thread" (%s, %.0f ms)'
              % (outcome, ms))
        fresh = not on_gui(lambda: kept(name))
        check(not png1.exists() and fresh,
              'GUI thread: the refused capture wrote no PNG (%s) and kept no curvature (mesh still fresh: %s)'
              % (png1.exists(), fresh))

        # 2 and 3. The MCP client: waits for the worker reads, the heartbeat over it.
        png2 = folder / 'curvature.png'
        began = time.perf_counter()
        shot, error = client.tool('view_capture', path=str(png2), display='curvature', view='iso', width=W, height=H)
        waited = time.perf_counter() - began
        t1 = on_gui(lambda: heartbeat(False))
        kept_after = on_gui(lambda: kept(name))
        check(not error and png2.is_file() and kept_after,
              'MCP client: view_capture display="curvature" on the fresh mesh waited %.1f s for the worker reads, '
              'wrote %s and kept the mesh\'s curvatures (%s; %s)'
              % (waited, png2.name if png2.is_file() else 'no PNG', kept_after, str(shot)[:160]))

        png3 = folder / 'shaded.png'
        _shot, error3 = client.tool('view_capture', path=str(png3), display='shaded', view='iso', width=W, height=H)
        stats = colour_stats(png2, png3) if png2.is_file() and png3.is_file() and not error3 else None
        check(stats is not None and stats['differ'] >= 0.05 and stats['saturated'] >= 0.5 and stats['hues'] >= 2
              and stats['variance'] >= 200.0,
              'MCP client: the PNG is coloured: against the shaded capture %s'
              % ('(no stats)' if stats is None else
                 '%.1f %% of pixels differ (>= 5), %.0f %% of them saturated (>= 50), %d hues (>= 2), '
                 'RGB variance %.0f (>= 200)' % (100 * stats['differ'], 100 * stats['saturated'], stats['hues'],
                                                  stats['variance'])))

        ticks = [t0] + beats[b0:] + [t1]
        spans = [(a, b) for a, b in zip(ticks, ticks[1:])]
        longest = max(((b - a) * 1000.0 - BEAT_MS for a, b in spans), default=0.0)
        over = [(a, b) for a, b in spans if (b - a) * 1000.0 - BEAT_MS > LIMIT_MS]
        labels = on_gui(lambda: classes(over)) if over else []
        gui_turns = [(round((b - a) * 1000.0 - BEAT_MS), c.get('reasons')) for (a, b), c in zip(over, labels)
                     if c.get('class') == 'gui']
        machine = [round((b - a) * 1000.0 - BEAT_MS) for (a, b), c in zip(over, labels) if c.get('class') != 'gui']
        check(not gui_turns and len(ticks) > 2,
              'heartbeat over the GUI-thread and MCP captures: %d beats in %.1f s, longest turn %.0f ms; turns over %.0f ms: gui %s, '
              'machine %s' % (len(ticks) - 2, t1 - t0, longest, LIMIT_MS, gui_turns, machine))
        if machine and not gui_turns:
            print('[INCONCLUSIVE] turns over the bar classed machine: %s (rerun)' % machine, flush=True)
        curvature = [h for h in headers if h[1] == 'taskrequest' and h[4]]
        check(curvature and max(h[2] for h in curvature) <= HEADER_MAX,
              'BUG-2668: %d CAD.CURVATURE request headers (%d on the GUI thread), largest %s bytes (<= %d), '
              'longest json.dumps %.2f ms' % (len(curvature), sum(1 for h in curvature if h[0]),
                                             max((h[2] for h in curvature), default=None), HEADER_MAX,
                                             max((h[3] for h in curvature), default=0.0)))
    finally:
        if name is not None:
            client.tool('document_close', discard_unsaved=True)
        client.close()


def run():
    import FoamGui as Gui
    from Gui import agent_session
    # The harness starts on the empty workbench; the product starts on FoamCADModel (branding StartWorkbench).
    Gui.activateWorkbench('FoamCADModel')
    if agent_session._ENDPOINT[0] is None:
        agent_session.apply_agent_access()
    watch_headers()
    folder = Path(tempfile.mkdtemp(prefix='bug2657-'))
    print('FOLDER: ' + str(folder), flush=True)
    errors = []
    worker = threading.Thread(target=lambda: _guard(errors, scenario, folder), daemon=True)
    worker.start()
    deadline = time.monotonic() + DEADLINE_S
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
    check(not worker.is_alive(), 'the scenario finished within %d s' % DEADLINE_S)
    for error in errors:
        check(False, 'the scenario raised %r' % error)
    for leftover in [d for d in App.listDocuments() if d.startswith('Curv2657')]:
        App.closeDocument(leftover)
    print('SUMMARY: %d passed, %d failed' % (passed[0], len(failed)), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


def _guard(errors, function, *args):
    try:
        function(*args)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        errors.append(exc)


run()
