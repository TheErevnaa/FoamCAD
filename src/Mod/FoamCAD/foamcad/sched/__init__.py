# SPDX-License-Identifier: LGPL-2.1-or-later
"""Scheduler for every facade operation (PLAN-019 wave P3).

Pure Python: no Qt, no process creation (that is `Host/worker_pool.py`), no Gui import. The pieces:

  tasks          `Task`, `Receipt` (what `Facade.submit` returns)
  scheduler      queue, conflict-aware admission, D2 replacement, rebase, cancel, ordering
  state_mirror   the Python-side state a worker facade needs, and the outcome it hands back
  worker_facade  the worker side: replica sync messages plus `TaskRequest` -> full `Facade.execute` -> `TaskReport`
  adopt          the master side: install a worker's result through the facade's own commit tail
  executors      `LoopbackExecutor` (in process, tests) and `PoolExecutor` (subprocess workers)
"""

from .tasks import Priority, Receipt, Task  # noqa: F401
