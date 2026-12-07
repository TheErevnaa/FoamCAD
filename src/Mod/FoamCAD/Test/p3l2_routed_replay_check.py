# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P3 lane L2: run the DIRECT / PREP certification checks with every DIRECT.* and PREP.* command routed.

Each named check script is executed unchanged, but `Facade.execute` is wrapped: a DIRECT.* / PREP.* command issued
from the check goes through `Facade.submit` on a `Scheduler` with in-process `LoopbackExecutor` workers, so the
handler runs on a replica document and its change set is adopted into the check's document. The check's own
golden-value assertions then judge the routed path. Everything the scheduler itself runs (workers, instant ops,
adoption) calls the original `execute`.

Usage (FoamCADCmd):  p3l2_routed_replay_check.py [check_script ...]   (default: the four family checks)
Environment: P3L2_MODE=inline runs the same wrapper but calls execute directly (the baseline).
Output: [PASS]/[FAIL] lines of the checks, then one `ROUTE` summary per check.
"""
from __future__ import annotations

import collections
import os
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(HERE))

for _n in tuple(sys.modules):  # the build's copy of foamcad would shadow src/
    if _n == "foamcad" or _n.startswith("foamcad."):
        del sys.modules[_n]

import FoamApp  # noqa: E402

from foamcad.facade import Facade  # noqa: E402
from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
from foamcad.sched.executors import LoopbackExecutor  # noqa: E402
from foamcad.sched.scheduler import Scheduler  # noqa: E402

DEFAULT = ("direct_corpus_check.py", "prep_corpus_check.py", "fc4_direct_edit_check.py", "fc5_prepare_check.py")
FAMILIES = ("DIRECT.", "PREP.")
MODE = os.environ.get("P3L2_MODE", "routed")

_original = Facade.execute
_depth = [0]
stats = collections.Counter()
outcomes = collections.Counter()
problems: list = []


def _scheduler_for(facade):
    sch = facade.scheduler           # set by Scheduler.__init__; dies with the facade (an id() key could be reused)
    if sch is None:
        ex = LoopbackExecutor(FoamAppApi(FoamApp), workers=1, verify=True)
        sch = Scheduler(facade, ex)
    return sch


def _execute(self, command):
    if _depth[0] or MODE == "inline" or not command.command_id.startswith(FAMILIES):
        _depth[0] += 1
        try:
            return _original(self, command)
        finally:
            _depth[0] -= 1
    _depth[0] += 1
    try:
        if os.environ.get("P3L2_TRACE"):
            print("ROUTE>", command.command_id, flush=True)
        sch = _scheduler_for(self)
        receipt = sch.submit(command)
        if not receipt.done:
            problems.append("%s: receipt not done after synchronous loopback" % command.command_id)
            return _original(self, command)
        stats[command.command_id] += 1
        outcomes[(command.command_id, receipt.outcome)] += 1
        if receipt.result is None:
            problems.append("%s: no result (%s %s)" % (command.command_id, receipt.outcome, receipt.detail))
            return None
        return receipt.result
    finally:
        _depth[0] -= 1


Facade.execute = _execute

if os.environ.get("P3L2_SNAPFIX"):
    # Experiment for L0: ReplicaWorker._snapshot opens snap-<name>-<seq>.FCStd; a second snapshot at the same seq
    # reopens the same path, FoamApp returns the already open document, and closing "old" then closes "new".
    from foamcad.replica import worker as _worker

    def _snapshot(self, msg):
        if _worker._file_sha(msg.path) != msg.sha256:
            raise _worker.PayloadCorrupt("sha")
        old, self.doc = self.doc, None
        if old is not None:
            self.api.close(old)
        self.doc = self.api.open_snapshot(msg.path, self.name)
        self.api.adopt_seq(self.doc, msg.seq)
        self.snapshots += 1
        self.log.append(("snapshot", str(msg.seq)))
        return self._ack()

    _worker.ReplicaWorker._snapshot = _snapshot

if os.environ.get("P3L2_REBIND"):
    # Experiment for L0: re-assign obj.Proxy on every created/modified Python-proxied object after adoption.
    from foamcad.sched import adopt as _adopt

    def _rebind(facade, child, result):
        doc = facade._document
        for ref in (*result.created, *result.modified):
            obj = doc.getObject(ref.identifier) if ref.kind == "object" else None
            proxy = getattr(obj, "Proxy", None) if obj is not None else None
            if proxy is not None:
                obj.Proxy = proxy

    _adopt.POST_APPLY.append(_rebind)

if os.environ.get("P3L2_TRACE"):
    import faulthandler
    faulthandler.enable(file=sys.stdout)

if os.environ.get("P3L2_TRACE"):  # print the traceback of a dispatch failure, which the scheduler reduces to a string
    import traceback as _tb
    _start = LoopbackExecutor.start

    def _traced_start(self, task, threads):
        try:
            return _start(self, task, threads)
        except BaseException:
            _tb.print_exc(file=sys.stdout)
            raise

    LoopbackExecutor.start = _traced_start


def main(argv):
    # run_checks hands every check its output folder as argv[1]; only .py names are checks to replay.
    names = [a for a in argv if a.endswith(".py") and Path(a).name != Path(__file__).name] or list(DEFAULT)
    for name in names:
        before = sum(stats.values())
        path = Path(name) if Path(name).is_absolute() else HERE / name
        print("=== %s (mode=%s)" % (path.name, MODE), flush=True)
        try:
            runpy.run_path(str(path), run_name="__p3l2_check__")
        except SystemExit as exc:
            print("EXIT %s" % (exc.code,))
        except BaseException as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            problems.append("%s raised %r" % (path.name, exc))
        print("ROUTE %s: %d commands routed" % (path.name, sum(stats.values()) - before))
    print("ROUTE ops:", dict(sorted(stats.items())))
    print("ROUTE outcomes:", dict(sorted(outcomes.items())))
    for p in problems:
        print("[FAIL] route: " + p)
    print("[%s] p3l2 routed replay: %d problem(s)" % ("PASS" if not problems else "FAIL", len(problems)))
    if problems:
        raise SystemExit(1)


main(sys.argv[1:])
