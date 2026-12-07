# SPDX-License-Identifier: LGPL-2.1-or-later
"""The content keys of the encrypted ``.foamcad`` document (FoamMesh hand-off, spec 4.0, F10).

A ``.foamcad`` saved by FoamCAD is one AES-256-GCM encrypted file, so archive tools and other CAD programs cannot
open, read or change it, and a changed file is refused. FoamMesh opens it too, so the same key is built into
FoamMesh (its ``content_keys.py`` gets this table under the kind ``foamcad``).

The limit, stated plainly: FoamCAD and FoamMesh are open source and the key has to be in them, so a programmer who
studies this file can recover it. The user accepted that limit on 2026-12-04 (Q9). The key keeps ordinary users and
other programs out and detects any change; it does not keep the content secret from someone who reads this code.

Rotating a key: add the new key under a new id, ship FoamCAD and FoamMesh, then make the new id the one written.
Old ids stay so old files still open. The C++ side (``src/App/Document.cpp``, ``FoamCadContainer``) carries the same
table; ``Test/test_fmh_b_container.py`` fails when the two differ.

The key is never written into a document, a log or evidence.
"""

from __future__ import annotations

import base64

#: File kind -> key id (the uint32 in the file's header) -> 256-bit key, base64.
CONTENT_KEYS = {
    "foamcad": {
        1: "+NTUvxfEHKXOs7SbeEnOYAUEpNALxBl2uBlHttBI2Zc=",
    },
}

#: The key id a newly written file of each kind uses.
WRITE_KEY_ID = {"foamcad": 1}


def content_keys(kind: str = "foamcad") -> dict[int, bytes]:
    """``{key id: raw 32-byte key}`` for files of *kind*."""
    return {key_id: base64.b64decode(text) for key_id, text in CONTENT_KEYS.get(kind, {}).items()}


def write_key_id(kind: str = "foamcad") -> int:
    return WRITE_KEY_ID[kind]
