# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 §3.3: a Body or Component filter promotes a sub-element pick.

Pure rule, no FoamCAD and no Qt, so it is unit-tested on a bare interpreter
(`Test/test_filter_promotion.py`). ``statusbar`` feeds it the picked sub-name
and a ``kind_at`` callback that classifies the object at a path prefix.

Face, Edge and Vertex filters never promote: they keep rejecting picks of the
wrong kind. A pick that already passes the filter is not promoted either.
"""

from __future__ import annotations

import re
from typing import Callable, NamedTuple, Optional
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

_ELEMENT = re.compile(r"^(Face|Edge|Vertex)\d+$")

#: TypeIds that count as a component for the Component filter. ``Body`` is
#: anything else. `toolmode.kind_of_pick` keeps App::Link only; the component
#: factory (CAD.COMPONENT.CREATE) makes App::Part, so both are components here.
COMPONENT_TYPES = ("App::Link", "App::LinkGroup", "Assembly::AssemblyLink", "App::Part")


class Promotion(NamedTuple):
    sub: str       # sub-name to select on the root object ("" = the root itself)
    kind: str      # "Body" or "Component"
    name: str      # label of the promoted object, for the prompt


def split_pick(subelement: str):
    """``'Lnk.Box.Face3'`` -> ``(['Lnk', 'Box'], 'Face3')``; no element -> ``(path, '')``."""
    tokens = [t for t in str(subelement or "").split(".")]
    element = ""
    if tokens and _ELEMENT.match(tokens[-1]):
        element = tokens.pop()
    return [t for t in tokens if t], element


def _sub_for(path) -> str:
    return ".".join(path) + "." if path else ""


def promote_pick(modes, root_name: str, subelement: str,
                 kind_at: Callable[[tuple], str]) -> Optional[Promotion]:
    """The whole object a rejected sub-element pick should become, or None.

    *modes* is the parsed filter. *kind_at(path_tuple)* returns ``"Component"``
    or ``"Body"`` for the object reached through *path_tuple* from the root
    (the empty tuple is the root). Component wins over Body when both are
    ticked and a component owns the pick; the nearest owner is chosen.
    """
    modes = tuple(modes)
    path, element = split_pick(subelement)
    if not element or "Smart" in modes:
        return None
    if any(element.startswith(m) for m in modes if m in ("Face", "Edge", "Vertex")):
        return None  # already acceptable as it is
    if "Component" in modes:
        for depth in range(len(path), -1, -1):
            if kind_at(tuple(path[:depth])) == "Component":
                name = path[depth - 1] if depth else root_name
                return Promotion(_sub_for(path[:depth]), "Component", name)
    if "Body" in modes:
        name = path[-1] if path else root_name
        return Promotion(_sub_for(path), "Body", name)
    return None


def promotion_prompt(promotion: Promotion) -> str:
    return tr("{kind} filter: selected {name}").format(kind=promotion.kind, name=promotion.name)
