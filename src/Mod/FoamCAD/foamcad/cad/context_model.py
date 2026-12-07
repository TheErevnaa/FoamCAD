# SPDX-License-Identifier: LGPL-2.1-or-later
"""B8 / AS-10: in-context (top-down) editing, the pure half (no FoamCAD import).

A part edited in place inside its assembly may look at the geometry of a sibling
occurrence. It never reads that geometry directly: a *context reference* takes a
copy of it (a datum plane from a sibling face, a sibling datum plane, a set of
sibling edges) into the host part and records where it came from, the version
it holds, and an update mode (automatic / manual / frozen). Same contract as
the master layout (CR-07, ``layout_model``), whose digests and decision table
are reused here; the difference is that the source is a sibling occurrence in
the same assembly, expressed in the host part's own frame.

Rows are stored on the host part's *definition* (one hidden string property), so
every occurrence of the part shares them and they save with the document.
"""

from __future__ import annotations

import math
import re

from . import layout_model as L
from .layout_model import MODES, decide, digest, find_cycle, rounded  # noqa: F401  (re-exported)

KINDS = ("face_plane", "datum_plane", "edge_set")
REPAIR_ACTIONS = ("repoint", "break")
STATES = L.STATES
STORE_PROPERTY = "FoamCADContextRefs"
AREA_RTOL = 1e-6
NORMAL_TOL = 1e-6

_FACE = re.compile(r"^Face[1-9][0-9]*$")
_EDGE = re.compile(r"^Edge[1-9][0-9]*$")


class ContextRefusal(ValueError):
    """A context operation was refused; the message says what to change."""


check_mode = L.check_mode


def check_kind(value) -> str:
    text = str(value).strip().lower()
    if text not in KINDS:
        raise ContextRefusal(f"context reference kind {value!r} is not supported; use one of {', '.join(KINDS)}")
    return text


def _as_names(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return [str(v).strip() for v in value if str(v).strip()]


def check_subelements(kind, value) -> list[str]:
    """The validated subelement names for *kind* (face_plane: one FaceN; edge_set: EdgeN...; datum_plane: none)."""
    names = _as_names(value)
    if kind == "datum_plane":
        if names:
            raise ContextRefusal(f"a datum_plane reference takes the whole datum object, not {', '.join(names)}")
        return []
    if kind == "face_plane":
        if len(names) != 1 or not _FACE.match(names[0]):
            raise ContextRefusal(f"a face_plane reference needs exactly one face (Face3), got {value!r}; pick one planar "
                                 f"face of the sibling")
        return names
    if not names or any(not _EDGE.match(n) for n in names):
        raise ContextRefusal(f"an edge_set reference needs one or more edges (Edge1,Edge2), got {value!r}")
    return names


def parse_pick(path) -> tuple[str, str, str]:
    """(occurrence, object, subelement) from a hierarchical selection path such as ``LB.BoxB.Face3``.

    The first token is the occurrence in the assembly; the last token is the sub-element when it is a
    FaceN/EdgeN/VertexN; the token before that (if any) is the object inside the sibling's part.
    """
    tokens = [t for t in str(path or "").split(".") if t]
    if not tokens:
        raise ContextRefusal("no sibling pick: select a face of another occurrence in the 3D view")
    occurrence = tokens[0]
    rest = tokens[1:]
    sub = ""
    if rest and re.match(r"^(Face|Edge|Vertex)[1-9][0-9]*$", rest[-1]):
        sub = rest.pop()
    obj = rest[-1] if rest else ""
    return occurrence, obj, sub


# ------------------------------------------------------------------ face identity


def fingerprint_matches(held, now) -> bool:
    """The same planar face by identity evidence: surface kind, normal and area (relative 1e-6)."""
    if held.get("surface") != now.get("surface"):
        return False
    n1, n2 = held.get("normal"), now.get("normal")
    if n1 is None or n2 is None:
        return False
    dot = sum(a * b for a, b in zip(n1, n2))
    if 1.0 - dot > NORMAL_TOL:
        return False
    a1, a2 = float(held.get("area", 0.0)), float(now.get("area", 0.0))
    return abs(a1 - a2) <= AREA_RTOL * max(abs(a1), 1e-12)


def _same_orientation(held, now) -> bool:
    if held.get("surface") != now.get("surface") or held.get("normal") is None or now.get("normal") is None:
        return False
    return 1.0 - sum(a * b for a, b in zip(held["normal"], now["normal"])) <= NORMAL_TOL


def choose_face(held, index, faces) -> dict:
    """Which face of the sibling the reference points at now. Never moves to a different face silently.

    *faces* maps face index -> fingerprint now. Returns {"index", "remapped", "note"}; index is None when
    the reference cannot be kept (the host then keeps its last geometry and flags the link missing).
    """
    here = faces.get(index)
    if here is not None and _same_orientation(held, here):
        note = ""
        if not fingerprint_matches(held, here):
            note = (f"Face{index} changed size (area {held.get('area', 0):.6g} -> {here.get('area', 0):.6g}); "
                    f"the reference follows it")
        return {"index": index, "remapped": False, "note": note}
    exact = [i for i, fp in sorted(faces.items()) if fingerprint_matches(held, fp)]
    if len(exact) == 1:
        return {"index": exact[0], "remapped": True,
                "note": f"Face{index} is no longer that face; the reference moved to Face{exact[0]}, the only exact match"}
    if len(exact) > 1:
        return {"index": None, "remapped": False,
                "note": f"Face{index} is no longer that face and more than one face matches "
                        f"({', '.join('Face%d' % i for i in exact)}); repoint the link to say which"}
    return {"index": None, "remapped": False,
            "note": f"Face{index} of the sibling is no longer a matching planar face; repoint the link or break it"}


# ------------------------------------------------------------------ cycles


def cycle_between(host_def, sibling_def, edges_of):
    """The chain [sibling_def, ..., host_def] when *host_def* referencing *sibling_def* would close a cycle.

    *edges_of(definition)* lists the definitions that definition already references. Same definition counts.
    """
    if host_def == sibling_def:
        return [host_def]
    return find_cycle(sibling_def, host_def, edges_of)


def cycle_message(host_def, chain, sibling="") -> str:
    which = f" of {sibling}" if sibling else ""
    return (f"referencing geometry{which} would make a reference cycle: {' -> '.join([host_def] + list(chain))}. "
            f"A part cannot depend on itself through sibling references; reference a part that does not "
            f"reference this one, or break one link in the chain")


# ------------------------------------------------------------------ store and where-used


dumps_store = L.dumps_store
loads_store = L.loads_store


def used_by(rows_by_definition) -> dict:
    """{sibling occurrence: [{"host_definition", "link", "state"}]} from {definition: {link: row}}."""
    out: dict[str, list] = {}
    for definition in sorted(rows_by_definition):
        for local, row in sorted(rows_by_definition[definition].items()):
            out.setdefault(row.get("sibling", ""), []).append(
                {"host_definition": definition, "link": local, "state": row.get("state", "")})
    return out


def angle_between(n1, n2) -> float:
    dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(n1, n2))))
    return math.degrees(math.acos(dot))
