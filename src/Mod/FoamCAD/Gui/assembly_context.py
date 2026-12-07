# SPDX-License-Identifier: LGPL-2.1-or-later
"""Identity and destination rules shared by FoamCAD assembly GUI commands.

This module deliberately does not change the native tree or document.  An
assembly is inferred only from the selected object or an explicit native edit
context; otherwise the caller must present a choice to the user.
"""

from __future__ import annotations


def is_assembly(obj):
    return bool(obj is not None and getattr(obj, "isDerivedFrom", lambda *_: False)(
        "Assembly::AssemblyObject"))


def _parents(obj):
    seen = set()
    pending = list(getattr(obj, "InList", ()) or ())
    while pending:
        parent = pending.pop(0)
        identity = id(parent)
        if identity in seen:
            continue
        seen.add(identity)
        yield parent
        pending.extend(getattr(parent, "InList", ()) or ())


def owning_assembly(obj):
    """Return the nearest native assembly owner of an occurrence or joint."""
    if is_assembly(obj):
        return obj
    return next((parent for parent in _parents(obj) if is_assembly(parent)), None)


def parent_assembly(obj):
    """Return the enclosing assembly, including for a nested assembly node."""
    return next((parent for parent in _parents(obj) if is_assembly(parent)), None)


def assemblies(document):
    return [obj for obj in getattr(document, "Objects", ()) if is_assembly(obj)]


def selected_destination(selection):
    """A selection is unambiguous only if it points to exactly one assembly."""
    owners = {obj.Name: obj for item in selection
              if (obj := owning_assembly(item)) is not None}
    return next(iter(owners.values())) if len(owners) == 1 else None


def identity(obj):
    doc = getattr(obj, "Document", None)
    return (getattr(doc, "Name", ""), getattr(obj, "Name", ""))


def display_name(obj):
    doc, name = identity(obj)
    label = getattr(obj, "Label", name)
    return f"{label}  [{doc}:{name}]" if doc else f"{label}  [{name}]"


def link_source(obj):
    source = getattr(obj, "LinkedObject", None)
    return source if source is not None else obj


def is_occurrence(obj):
    return getattr(obj, "TypeId", "") in ("App::Link", "Assembly::AssemblyLink")


def is_joint(obj):
    return bool(hasattr(obj, "JointType") or getattr(obj, "TypeId", "") == "Assembly::JointGroup")
