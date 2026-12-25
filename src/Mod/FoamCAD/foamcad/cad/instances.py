# SPDX-License-Identifier: LGPL-2.1-or-later
"""Every instance of an object in a document (BUG-2953): Select All Instances in the model tree, and the
``instances`` list document_inspect reports for the same object.

An instance is the object itself and every link (``App::Link``, an assembly occurrence) whose source is it. A
link names the same source: instances of a link are the instances of its source. Each instance comes with the
selection path the model tree gives it: the outermost geometry group it sits in (a Part, an assembly) and the
dotted path below it, so a selection made from the list lands on the same row and the same placed copy.
Read only.
"""

from __future__ import annotations

from typing import Any


def is_link(obj: Any) -> bool:
    derived = getattr(obj, "isDerivedFrom", None)
    try:
        return bool(derived is not None and derived("App::Link"))
    except Exception:  # noqa: BLE001 - a deleted object is not a link
        return False


def source_of(obj: Any) -> Any:
    """The object a link (or a chain of links) finally shows; any other object is its own source."""
    if not is_link(obj):
        return obj
    try:
        found = obj.getLinkedObject(True)
    except Exception:  # noqa: BLE001 - an unresolved link shows nothing else
        return obj
    return found if found is not None else obj


def selection_path(obj: Any) -> tuple[str, str]:
    """(top object name, sub-element path) of *obj* as the model tree selects it: inside geometry groups the
    outermost group is the top and the path names each group below it and the object, ending in a dot."""
    chain = []
    parent = obj.getParentGeoFeatureGroup() if hasattr(obj, "getParentGeoFeatureGroup") else None
    while parent is not None and parent not in chain:
        chain.insert(0, parent)
        parent = parent.getParentGeoFeatureGroup() if hasattr(parent, "getParentGeoFeatureGroup") else None
    if not chain:
        return obj.Name, ""
    return chain[0].Name, "".join(p.Name + "." for p in chain[1:]) + obj.Name + "."


def instances(document: Any, obj: Any) -> list[dict[str, str]]:
    """The instances of *obj* in *document*, in document order: ``{"object", "top", "subname"}`` each."""
    source = source_of(obj)
    found = []
    for candidate in getattr(document, "Objects", ()):
        if candidate is source or (is_link(candidate) and source_of(candidate) is source):
            top, sub = selection_path(candidate)
            found.append({"object": candidate.Name, "top": top, "subname": sub})
    return found


def instances_by_source(document: Any) -> dict[str, list[dict[str, str]]]:
    """{object name: `instances`} for every object of *document* with more than one instance: a source with links
    to it, and each of those links."""
    out: dict[str, list[dict[str, str]]] = {}
    for candidate in getattr(document, "Objects", ()):
        if candidate.Name in out or not is_link(candidate) or source_of(candidate) is candidate:
            continue
        listed = instances(document, candidate)
        if len(listed) > 1:
            for row in listed:
                out[row["object"]] = listed
    return out


def behind(document: Any) -> list[tuple]:
    """(link, result) for every link that shows a body as it was before `result` replaced it (PLAN-038 F-6-17: a file
    in which a hole or a boolean on a part left its occurrences as they were)."""
    from ..facade.result_names import BODY_LABEL, replaced  # noqa: PLC0415

    out = []
    for link in getattr(document, "Objects", ()) or ():
        if not is_link(link):
            continue
        source, seen = source_of(link), set()
        now = source if getattr(source, "Document", None) is document and source is not link else None
        while now is not None and now.Name not in seen:
            seen.add(now.Name)
            names = getattr(now, BODY_LABEL)[1:] if replaced(now) else [
                user.Name for user in now.InList if user.TypeId == "PartDesign::Body" and user.BaseFeature is now
                and not now.Visibility]
            after = document.getObject(names[0]) if len(names) == 1 else None  # several pieces: nobody can tell
            if after is None or link in after.OutListRecursive:
                break
            now = after
        if now is not None and now is not source:
            out.append((link, now))
    return out
