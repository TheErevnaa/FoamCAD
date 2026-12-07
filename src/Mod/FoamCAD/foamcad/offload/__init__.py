# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offloaded (out-of-process) geometry execution -- App side.

This package holds the supervisor-owned job state and the service that snapshots inputs, hands a staged workspace to an
injected launcher, and commits the validated result through the Facade. It
never creates a process or imports FoamCAD (`Test/test_security.py`) and never imports `Gui/`;
the process half is `Host/offload_launcher.py`, the owner-thread half is
`Gui/offload_host.py`. The parts that touch the kernel (task description,
the compute a worker runs, the installable result) are adapters and live in
`foamcad/cad/offload_{tasks,compute,result}.py` (3.2 adapter boundary).

See Plan/artifacts/responsive-execution-AB-20261017/REPORT.md for the
ownership, cancellation and parity definitions this implements.
"""

from .states import JobOutcome, JobRecord, JobState  # noqa: F401
