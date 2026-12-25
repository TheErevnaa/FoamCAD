# SPDX-License-Identifier: LGPL-2.1-or-later
"""Launch the installed/source-adjacent governed MCP implementation.

BUG-2721: a server that hosts the CAD kernel runs as a child of `mcp_supervisor.py`, so a native kernel
crash in a tool call does not end the process the client talks to. The child is this script again, with
``--recovery``; a server that only relays to a FoamCAD window (``--session``) runs directly, as before.
"""
import sys
if sys.path and sys.path[0].replace('\\', '/').rstrip('/').endswith('/Host'):
    sys.path.pop(0)  # Host/operator.py must not shadow the stdlib operator module.
import json
import os
import subprocess
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run_launcher(script, document=None, pid=None, timeout=180):
    """BUG-2727: ``Launch-FoamCAD-MCP.ps1 -Gui -Resolve``; its answer as a dict of server arguments.

    The launcher chooses the FoamCAD window or starts FoamCAD, as it did before it started this server.
    Its messages go to stderr; it gets the environment the launcher itself was started with.
    """
    # BUG-4576: a release unpacked from a downloaded zip carries the mark of the web, which blocks an unsigned
    # script under the default RemoteSigned policy; this process only runs the launcher it was started from.
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Gui", "-Resolve"]
    command += (["-Document", document] if document else []) + (["-ProcessId", str(pid)] if pid else [])
    environment = dict(os.environ)
    if "FOAMCAD_LAUNCH_PATH" in environment:
        environment["PATH"] = environment.pop("FOAMCAD_LAUNCH_PATH")
        environment.pop("PYTHONPATH", None)
        if environment.get("FOAMCAD_LAUNCH_PYTHONPATH"):
            environment["PYTHONPATH"] = environment["FOAMCAD_LAUNCH_PYTHONPATH"]
    environment.pop("FOAMCAD_LAUNCH_PYTHONPATH", None)
    done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, env=environment,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    lines = done.stdout.strip().splitlines()
    if not lines:
        raise RuntimeError(f"no answer, exit code {done.returncode}")
    words = json.loads(lines[-1])
    return dict(zip(words[::2], words[1::2]))


def main():
    from importlib import util
    # Loaded by path: importing the Host package would load the whole worker host for one module.
    spec = util.spec_from_file_location("foamcad_mcp_supervisor", Path(__file__).with_name("mcp_supervisor.py"))
    supervisor = util.module_from_spec(spec)
    spec.loader.exec_module(supervisor)
    if supervisor.supervised(sys.argv[1:]):
        sys.exit(supervisor.main(Path(__file__).resolve(), sys.argv[1:]))
    from foamcad.agent.mcp import main as serve
    serve(run_launcher)


if __name__ == "__main__":
    main()
