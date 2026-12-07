"""Create all six benchmarks through the real stdio MCP boundary."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import FoamApp
for module in tuple(sys.modules):
    if module == 'foamcad' or module.startswith('foamcad.'):
        del sys.modules[module]
MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _interpreter import python_interpreter
from foamcad.agent.examples import qualification_corpus
from foamcad.agent.persistence import load_from_document

# The helper process must import FoamApp, and a bare interpreter does not have
# the binary directory on sys.path the way the embedding host does.
def _foamcad_bin():
    # FoamCAD is a builtin inside FoamCADCmd and carries no __file__ there.
    home = Path(FoamApp.getHomePath())
    for candidate in (home / 'bin', home):
        if any(candidate.glob('FoamApp.pyd')) or any(candidate.glob('FoamApp.so')):
            return str(candidate.resolve())
    return str(Path(getattr(FoamApp, '__file__', home / 'bin' / 'x')).resolve().parent)


FOAMCAD_BIN = _foamcad_bin()


def run(output, corpus=None, accept=None, reply_timeout=90):
    """Build each recipe; ``accept(name, inspection, results)`` replaces the
    one-valid-solid acceptance and returns (final object id, record fields).
    ``reply_timeout`` (s) bounds each MCP reply; a long recipe step may need more."""
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    for name, steps in (corpus if corpus is not None else qualification_corpus()).items():
        directory = output / name.replace(' ', '-')
        directory.mkdir()
        diagnostics = (directory / 'server.log').open('w', encoding='utf-8')
        bootstrap = (f"import sys; sys.path.insert(0,{FOAMCAD_BIN!r}); "
            "import runpy,FoamApp; "
            "[sys.modules.pop(n,None) for n in list(sys.modules) if n=='foamcad' or n.startswith('foamcad.')]; "
            f"sys.path.insert(0,{str(MODULE)!r}); runpy.run_module('foamcad.agent.mcp',run_name='__main__')")
        process = subprocess.Popen([python_interpreter(), '-c', bootstrap, '--checkpoints', str(directory / 'checkpoints')],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=diagnostics, text=True)
        messages = queue.Queue()
        def read_output(stream=process.stdout, target=messages):
            for line in stream:
                target.put(line)
        thread = threading.Thread(target=read_output, daemon=True)
        thread.start()
        transcript = []
        def call(method, params):
            request = {'jsonrpc': '2.0', 'id': len(transcript)+1, 'method': method, 'params': params}
            process.stdin.write(json.dumps(request)+'\n')
            process.stdin.flush()
            try:
                raw = messages.get(timeout=reply_timeout)
            except queue.Empty:
                diagnostics.flush()
                log = (directory / 'server.log').read_text(encoding='utf-8', errors='replace').strip()
                raise AssertionError(
                    'no reply to %s within %ss; server exit=%r; server stderr: %s'
                    % (method, reply_timeout, process.poll(), log[-2000:] or '<empty>'))
            reply = json.loads(raw)
            transcript.append({'request': request, 'response': reply})
            assert 'error' not in reply, reply
            assert not reply['result'].get('isError'), reply
            return reply['result']
        def tool(tool_name, **arguments):
            return call('tools/call', {'name': tool_name, 'arguments': arguments})['structuredContent']
        record = {'model': name, 'status': 'FAIL'}
        started = time.perf_counter()
        try:
            call('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                               'clientInfo': {'name': 'FoamCAD qualification', 'version': '1'}})
            revision = tool('workflow_state')['revision']
            tool('workflow_put', name=name, steps=[s.to_dict() for s in steps], expected_revision=revision)
            tool('execution_begin', name=name, expected_revision=revision)
            results = []
            for index, step in enumerate(steps):
                result = tool('execution_step', request_id=f'step-{index}', expected_revision=revision)
                assert result['result']['ok'], result
                # Lost reply simulation at every boundary: no second command may land.
                assert tool('execution_step', request_id=f'step-{index}', expected_revision=revision) == result
                revision = result['revision']
                results.append(result)
            assert result['status'] == 'completed'
            inspection = tool('document_inspect')
            if accept is None:
                final_id = result['result']['steps'][0]['created'][-1]['identifier']
                shape = next(o for o in inspection['objects'] if o['id'] == final_id)
                assert shape['valid'] and shape['solids'] == 1
                fields = {'volume_mm3': shape['volume_mm3']}
            else:
                final_id, fields = accept(name, inspection, results)
            tool('workflow_export', directory=str(directory / 'bundle'))
            doc = FoamApp.openDocument(str(directory / 'bundle/model.foamcad'))
            try:
                graph, journal = load_from_document(doc)
                assert len(journal) == len(steps), 'Duplicate or missing operation history'
                if accept is None:
                    assert abs(doc.getObject(final_id).Shape.Volume-shape['volume_mm3']) < 1e-6
                else:
                    reopened = doc.getObject(final_id)
                    assert reopened is not None and reopened.Shape.isValid(), 'final object lost on reopen'
            finally:
                FoamApp.closeDocument(doc.Name)
            record.update(status='PASS', steps=len(steps), retried_steps=len(steps),
                          history_entries=len(journal), **fields)
        except Exception as exc:
            record['error'] = str(exc)
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            thread.join(timeout=2)
            process.stdout.close()
            diagnostics.close()
            (directory / 'transcript.json').write_text(json.dumps(transcript, indent=2), encoding='utf-8')
        record['seconds'] = time.perf_counter()-started
        rows.append(record)
        (output / 'results.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
        print(json.dumps(record), flush=True)
        print('  %s %s built through the stdio MCP boundary'
              % ('[PASS]' if record['status'] == 'PASS' else '[FAIL]', name), flush=True)
    return all(row['status']=='PASS' for row in rows)


# Run when launched directly, including through the release runner's .FCMacro
# wrapper, which executes the file under its module stem rather than __main__.
# Keyed on argv[0] rather than __name__ because mcp_manipulation_check imports
# `run` from here and must not trigger a second corpus build on import.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    # argv[1] is an existing root; the corpus goes in its own fresh
    # subdirectory so run() keeps refusing to overwrite prior evidence.
    from _native import check_output_root  # BUG-3289
    sys.exit(0 if run(check_output_root() / 'mcp-six-models') else 1)
