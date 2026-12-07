# SPDX-License-Identifier: LGPL-2.1-or-later
"""Worker-side strategies measured by the Boolean parallelism research (milestone G).

`Plan/artifacts/boolean-parallel-research-20261017/REPORT.md` section 8: a worker's OCCT thread count
should follow the operation (a heavy perforation scales to 16 threads, a small cut saturates at 2-4 and a
big pool only burns CPU); PLAN-019 replaced that rule by the core budget. A many-operand union is faster as a 4-ary tree than as one multi-argument
fuse or a chain. Only these two are integrated; planar region splitting failed correctness on a swept
ring and bounding-box grouping lost by 15-90x, so neither is here.
"""

from __future__ import annotations

import os

from ..compute import budget

#: Environment: an explicit thread count wins over the budget (FOAMCAD_OFFLOAD_OCCT_THREADS, applied
#: by the worker entry); ``FOAMCAD_OFFLOAD_WORKERS`` is how many tasks share the core budget.
WORKERS_ENV = "FOAMCAD_OFFLOAD_WORKERS"
#: Off until verified on the user's own models: a union of at least this many operands runs as a tree.
FUSE_TREE_ENV = "FOAMCAD_OFFLOAD_FUSE_TREE"
FUSE_TREE_MIN_OPERANDS = 100
FUSE_TREE_ARITY = 4


def worker_threads(base, tools, operation: str, share: int | None = None) -> int:
    """OCCT pool size for this Boolean: the core budget divided by the tasks sharing it (PLAN-019 4.5).

    A task running alone gets the whole budget. The old 16/4 split by operation size is gone: the research
    that chose it measured a 32-core pool, and the budget now bounds every operation the same way."""
    if share is None:
        try:
            share = int(os.environ.get(WORKERS_ENV, "1") or 1)
        except ValueError:
            share = 1
    return budget.threads_for(share)


def fuse_tree_enabled(operand_count: int) -> bool:
    flag = os.environ.get(FUSE_TREE_ENV, "").strip().lower()
    return flag not in ("", "0", "false", "no", "off") and operand_count >= FUSE_TREE_MIN_OPERANDS


def fuse_tree(operands, gap_mm: float):
    """Fuse `operands` in groups of four, level by level; the caller refines the final shape."""
    level = list(operands)
    while len(level) > 1:
        merged = []
        for start in range(0, len(level), FUSE_TREE_ARITY):
            group = level[start:start + FUSE_TREE_ARITY]
            merged.append(group[0] if len(group) == 1 else group[0].fuse(group[1:], gap_mm))
        level = merged
    return level[0]
