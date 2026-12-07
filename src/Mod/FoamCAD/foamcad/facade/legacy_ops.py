# SPDX-License-Identifier: LGPL-2.1-or-later
"""Operation ids that no longer exist (fix round 6, STALE-TOOLS decision D2).

A saved workflow, agent script or journal can still name an id this release
retired. Two cases, so nobody is left with "no handler registered":

* ``RENAMED``: the op lives on under a new id. The old id runs the new op for
  one release and the result says so.
* ``REMOVED``: the op was deleted. The request is refused as INVALID_INPUT
  with a message that says it was removed.
"""

from __future__ import annotations

RENAMED: dict[str, str] = {
    "PUB.PUBLISH_FOAMMESH": "PUB.PUBLISH_PACKAGE",
}

REMOVED: dict[str, str] = {
    "PUB.INGEST_MAPPING": (
        "removed: FoamCAD no longer reads a mesh mapping response; the package export "
        "(PUB.PUBLISH_PACKAGE) is unchanged"
    ),
    "QUERY.DOWNSTREAM_USAGE": (
        "removed: FoamCAD no longer tracks downstream package consumers"
    ),
    "PUB.GENERATE_HANDOFF": (
        "removed: FoamCAD no longer writes a downstream handoff document; the package export "
        "(PUB.PUBLISH_PACKAGE) is unchanged"
    ),
}


def deprecation_note(old: str) -> str:
    return (f"{old} is deprecated and will be removed next release; it ran "
            f"{RENAMED[old]}. Use {RENAMED[old]}.")


def removed_message(command_id: str) -> str:
    return f"operation {command_id!r} was {REMOVED[command_id]}"
