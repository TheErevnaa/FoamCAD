# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Named Regions workspace (Master Plan FC7, §12).

FoamCAD's reason to exist. §1's promise -- downstream references a semantic
region ID and a revision, never a raw `Face17` -- is kept or broken here.

Almost nothing in this package is new logic. The identity model (§12.18), the
reconciliation ladder (§12.13), the name triple (§12.2) and the publication
gates (§12.16) were all built and tested in FC2-FC5; they simply had no
operations attached, so a user could not reach them and `semantics` stood at
0/14 in the capability matrix. This package is the wiring.

That is why it is thin, and why it stays pure: it imports no kernel. Where an
operation genuinely needs to know what faces exist -- only the partition checks
do -- it borrows the geometry adapter lazily, exactly as `facade/dispatch.py`
already does for signatures. The naming model itself has never needed a
document and does not acquire one here.
"""

from .handlers import HANDLERS, NamingError, register_all

__all__ = ["HANDLERS", "NamingError", "register_all"]
