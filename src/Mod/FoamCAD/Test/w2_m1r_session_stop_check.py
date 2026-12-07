# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 N9-M1R, BUG-1590: stopping a session server ends its accept thread.

A Windows named-pipe `Listener.accept()` is not woken by `Listener.close()`, so the "FoamCAD-SessionIPC" thread
used to outlive every closed document, holding the SessionServer, its service, the Facade and the whole revision
graph (airliner: +209 MiB, +1.3 threads, +12.6 handles per open/close cycle in the live GUI).

Run:  run.sh N9-M1R checks w2_m1r_session_stop <out>
"""
import gc
import sys
import threading
import time
import weakref
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import check, finish  # noqa: E402

from foamcad.agent.session import SessionServer  # noqa: E402


class Service:
    owner_mode = "test"
    revision = "r0"
    document_id = "Doc"

    def __init__(self, n):
        self.session_id = "m1r-stop-%d-%d" % (time.time_ns(), n)


def ipc_threads():
    return [t for t in threading.enumerate() if t.name == "FoamCAD-SessionIPC" and t.is_alive()]


print("[1] a stopped server leaves no thread and can be collected")
base = len(ipc_threads())
refs = []
for n in range(4):
    service = Service(n)
    server = SessionServer(service)
    server.start()
    time.sleep(0.2)  # let the thread reach accept()
    check(len(ipc_threads()) == base + 1, "cycle %d: one accept thread while running (%d)" % (n, len(ipc_threads()) - base))
    server.stop()
    deadline = time.time() + 5
    while len(ipc_threads()) > base and time.time() < deadline:
        time.sleep(0.05)
    check(len(ipc_threads()) == base, "cycle %d: the accept thread ended after stop (%d left)" % (n, len(ipc_threads()) - base))
    refs.append(weakref.ref(server))
    del server, service
gc.collect()
check(all(r() is None for r in refs), "no stopped server is still alive (%d alive)" % sum(r() is not None for r in refs))
finish("W2 M1R SESSION STOP CHECK")
