# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2721: crash isolation for the headless MCP server.

The stdio entry point (`mcp_entry.py`) runs this supervisor, which runs the real server
(`foamcad.agent.mcp`, with the CAD kernel) as a child process and passes every protocol line through
unchanged. A native kernel crash therefore ends the child, never the process the MCP client talks to.

When the child ends while a request is pending, the supervisor

1. answers the oldest pending request -- the one that was running -- with a structured ``KERNEL_CRASH``
   error (the child's exit code, the recipe step it was in when the child had named one, ``retryable``);
2. starts a new child, which opens the last recovery point (`foamcad/agent/recovery.py`: the document as
   it was after the last answered call) and replays the client's ``initialize``;
3. sends the requests that were queued behind the crashed one to the new child.

A child that ends while idle is replaced the same way, with nothing to report. Host code: `foamcad` may
not start processes. Standard library only, and no import of the `Host` package, so it loads fast.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid

CODE = "KERNEL_CRASH"  # foamcad.agent.errors.ErrorCode.KERNEL_CRASH; test_mcp_supervisor keeps them equal
PRIVATE = b'{"foamcad/'  # a line from the child to the supervisor, never forwarded
_REPLY = b'{"jsonrpc": "2.0", "id": '  # how every reply of the child starts (json.dumps of its dict)
_UNSUPERVISED = ("--recovery", "--session", "--unavailable", "--launcher", "--metadata-only", "-h", "--help")
_STEP = ("step_id", "step_index", "kind", "object")


def supervised(arguments):
    """Whether these server arguments host the kernel in the server process (so it needs isolating).

    Not when the server only relays to a FoamCAD window (``--session``, the launcher's ``-Gui``), has no
    kernel, or is itself the supervised child."""
    return not any(argument.split("=", 1)[0] in _UNSUPERVISED for argument in arguments)


def _not_json(name):
    raise ValueError(name)


def _key(identifier):
    return json.dumps(identifier, sort_keys=True)


def reply_key(line):
    """The pending-request key of a reply line, without parsing its (possibly many MB) result."""
    if line.startswith(_REPLY):
        try:
            return _key(json.JSONDecoder().raw_decode(line[len(_REPLY):len(_REPLY) + 4096].decode("utf-8"))[0])
        except ValueError:
            pass
    try:
        return _key(json.loads(line).get("id"))
    except (ValueError, AttributeError):
        return None


def crash_reply(request, exit_code, step, restarted, ready, live_session=False):
    """The JSON-RPC reply to *request*, which was running when the kernel process ended."""
    step = step or {}
    name = (request.get("params") or {}).get("name") if request.get("method") == "tools/call" else None
    where = f"tool {name}" if name else str(request.get("method"))
    if step.get("step_id") is not None:
        where += f", step {step['step_id']} ({step.get('kind')}" + (
            f", object {step['object']})" if step.get("object") else ")")
    shown = f"0x{exit_code & 0xFFFFFFFF:08X}" if isinstance(exit_code, int) else str(exit_code)
    ready = ready or {}
    if restarted:
        state = (f"It was restarted and document {ready.get('document')!r} is back at revision "
                 f"{ready.get('revision')}, its state after the last answered call; what this call had done is lost")
        hint = ("Read the revision again before the next call. The same call with the same inputs will most "
                "likely crash again: change the step's inputs, or try them first with workflow_run dry_run")
    else:
        state = "It could not be restarted; the next call tries again"
        hint = "Call again; if that fails too, restart the MCP server"
    if live_session:
        hint += ". The live session attached with session_attach was dropped: call session_attach again"
    message = f"The FoamCAD kernel process ended with exit code {shown} in {where}. {state}"
    payload = {
        "code": CODE, "message": message, "retryable": True,
        "details": {"exit_code": exit_code, "tool": name, "restarted": bool(restarted),
                    "restored": ({"document": ready.get("document"), "revision": ready.get("revision"),
                                  "from": "recovery point" if ready.get("recovered") else "server start"}
                                 if restarted else None),
                    "lost": "the changes of this call", "live_session_dropped": bool(live_session)},
        "error": {"code": CODE, **{key: step.get(key) for key in _STEP}, "inputs": [], "parameters": [],
                  "message": message, "kernel": f"process exit code {shown}", "hint": hint},
    }
    if name:
        result = {"content": [{"type": "text", "text": json.dumps(payload)}], "structuredContent": payload,
                  "isError": True}
        return {"jsonrpc": "2.0", "id": request.get("id"), "result": result}
    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32603, "message": message, "data": payload}}


class Supervisor:
    """Proxies newline-delimited JSON-RPC between *source*/*target* (binary streams) and a kernel child.

    *spawn()* starts a child and returns an object with binary ``stdin``/``stdout``, ``poll()`` and ``wait()``."""

    def __init__(self, spawn, source, target, log=None):
        self.spawn, self.source, self.target = spawn, source, target
        self.log = log if log is not None else sys.stderr
        self.state = threading.Condition()  # guards everything below
        self.child = self.pump = self.ready = self.step = self.initialize = None
        self.pending = {}  # reply key -> (line, request), oldest first
        self.replayed = "foamcad-supervisor-" + uuid.uuid4().hex  # id of a replayed initialize
        self.live_session = False  # a session_attach went through and no session_detach since
        self.closing = False
        self.crashes = 0
        self.exit_code = 0

    def _write(self, reply):
        self.target.write((json.dumps(reply) + os.linesep).encode("utf-8"))
        self.target.flush()

    def _send(self, line):
        try:
            self.child.stdin.write(line)
            self.child.stdin.flush()
        except (OSError, ValueError):
            pass  # the child is gone: its pump reports the pending request and restarts

    def _start(self):
        """Start a child and wait until it serves. False when it ended first (exit code in ``exit_code``)."""
        child = self.spawn()
        ready = next((json.loads(line)["foamcad/ready"] for line in iter(child.stdout.readline, b"")
                      if line.startswith(PRIVATE + b'ready"')), None)
        if ready is None:
            self.exit_code = child.wait()
            self.child = None
            return False
        self.child, self.ready, self.step = child, ready, None
        self.pump = threading.Thread(target=self._pump, args=(child,), daemon=True, name="FoamCAD-MCP-kernel")
        self.pump.start()
        if self.initialize is not None:
            self._send(json.dumps({**self.initialize, "id": self.replayed}).encode("utf-8") + b"\n")
        return True

    def _pump(self, child):
        for line in iter(child.stdout.readline, b""):
            with self.state:
                if line.startswith(PRIVATE):
                    if line.startswith(PRIVATE + b'step"'):
                        self.step = json.loads(line)["foamcad/step"]
                    continue
                key = reply_key(line)
                if key == _key(self.replayed):
                    continue
                if key in self.pending:
                    # The server answers in order: anything older got a reply without its id (a parse error).
                    for older in list(self.pending):
                        del self.pending[older]
                        if older == key:
                            break
                self.step = None
                self.target.write(line)
                self.target.flush()
        code = child.wait()
        with self.state:
            self._ended(code)
            self.state.notify_all()

    def _ended(self, code):
        self.exit_code = code
        if self.closing and not self.pending:
            self.child = None
            return
        self.crashes += 1
        crashed = self.pending.pop(next(iter(self.pending)))[1] if self.pending else None
        step, live_session, self.live_session = self.step, self.live_session, False
        restarted = self._start()
        what = f"in {crashed.get('method')}" if crashed else "while idle"
        print(f"[FoamCAD MCP] kernel process ended with exit code {code} {what}; "
              + (f"restarted at revision {self.ready.get('revision')}" if restarted else "restart failed"),
              file=self.log, flush=True)
        if crashed is not None:
            self._write(crash_reply(crashed, code, step, restarted, self.ready, live_session))
        queued, self.pending = list(self.pending.values()), ({} if not restarted else self.pending)
        for line, request in queued:
            if restarted:
                self._send(line)
            else:
                self._write(crash_reply(request, code, None, False, None))
        if restarted and self.closing:
            self.child.stdin.close()

    def forward(self, line):
        """One line from the client."""
        try:
            request = json.loads(line, parse_constant=_not_json)  # as the server: NaN is a parse error, no id
        except ValueError:
            request = None
        tracked = (isinstance(request, dict) and request.get("id") is not None
                   and isinstance(request.get("method"), str))
        with self.state:
            while self.child is not None and self.child.poll() is not None:
                self.state.wait()  # it just ended: its pump restarts it
            if self.child is None and not self._start():
                if tracked:
                    self._write(crash_reply(request, self.exit_code, None, False, None))
                return
            if tracked:
                if request["method"] == "initialize":
                    self.initialize = request
                elif request["method"] == "tools/call" and isinstance(request.get("params"), dict):
                    name = request["params"].get("name")
                    if name in ("session_attach", "session_detach"):
                        self.live_session = name == "session_attach"
                self.pending[_key(request["id"])] = (line, request)
            self._send(line)

    def run(self):
        """Serve until the client closes its end; returns the process exit code."""
        with self.state:
            if not self._start():
                return self.exit_code  # as before supervision: a server that cannot start ends with its code
        for line in iter(self.source.readline, b""):
            self.forward(line)
        with self.state:
            self.closing = True
            if self.child is not None:
                try:
                    self.child.stdin.close()
                except OSError:
                    pass
            while self.child is not None:  # a crash with requests still queued is handled to the end
                self.state.wait()
        return self.exit_code


def main(entry, arguments):
    """Run the server at *entry* (``mcp_entry.py``) with *arguments* as a supervised child; returns the exit code."""
    if sys.platform == "win32":
        import ctypes
        # No "has stopped working" dialog for a crashed child (it inherits the mode): it must end at once.
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002)  # SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX
    recovery = tempfile.mkdtemp(prefix="foamcad-mcp-recovery-")
    command = [sys.executable, str(entry), *arguments, "--recovery", recovery]
    try:
        return Supervisor(lambda: subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE),
                          sys.stdin.buffer, sys.stdout.buffer).run()
    finally:
        shutil.rmtree(recovery, ignore_errors=True)
