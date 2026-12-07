# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4455 / BUG-1591 / BUG-1742: pivy leaks a Python object for every str it turns into an SbName.

pivy 0.6.11 converts a Python str argument into a Coin ``SbName`` through an intermediate bytes object it never
releases. Every field read or write by attribute (``node.translation``, ``light.on = True``: both go through
``SoFieldContainer.getField``), ``setName``, ``SoType.fromName`` and ``SoNode.getByName`` with a str leaked one
bytes object of about 45 bytes (measured: +10000 blocks per 10000 calls). A GUI cycle makes hundreds of such calls;
each leaked block lands in whichever pymalloc pool is free at that moment, so during an airliner cycle it pins a
1 MiB arena that would otherwise be returned to the system (the census's python314.dll regions).

An ``SbName`` argument is passed through without that conversion (no leak). ``install`` wraps those entry points
so a str argument is replaced by a cached ``SbName`` first; everything else is passed on unchanged.
``SoSFEnum.setValue`` with a str leaks the same way but its overload check refuses an SbName, so it is left
alone (FoamCAD writes enums as ints).
"""

from __future__ import annotations

#: str -> SbName; Coin interns every name for the life of the process anyway, so caching the wrapper costs little.
_NAMES: dict = {}
_LIMIT = 8192
_STATE = {"installed": False}


def _sbname(coin, value):
    if type(value) is not str:
        return value
    name = _NAMES.get(value)
    if name is None:
        name = coin.SbName(value)
        if len(_NAMES) < _LIMIT:
            _NAMES[value] = name
    return name


def _method(coin, original):
    def wrapper(self, name, *args):
        return original(self, _sbname(coin, name), *args)

    wrapper.__name__ = getattr(original, "__name__", "wrapper")
    wrapper.__doc__ = getattr(original, "__doc__", None)
    wrapper._foamcad_sbname = original
    return wrapper


def _static(coin, original):
    def wrapper(name, *args):
        return original(_sbname(coin, name), *args)

    wrapper.__name__ = getattr(original, "__name__", "wrapper")
    wrapper.__doc__ = getattr(original, "__doc__", None)
    wrapper._foamcad_sbname = original
    return staticmethod(wrapper)


#: (class, method) whose first argument is an SbName; the per-call hot paths of FoamCAD and the stock modules.
METHODS = (("SoFieldContainer", "getField"), ("SoFieldContainer", "getEventIn"), ("SoFieldContainer", "getEventOut"),
           ("SoBase", "setName"), ("SoBaseKit", "getPart"), ("SoBaseKit", "setPart"), ("SoEngine", "getOutput"))
STATICS = (("SoType", "fromName"), ("SoNode", "getByName"))


def install(coin=None) -> bool:
    """Wrap the SbName entry points of pivy's coin module once; whether they are wrapped."""
    if _STATE["installed"]:
        return True
    if coin is None:
        from pivy import coin  # noqa: PLC0415
    for cls_name, attr in METHODS:
        cls = getattr(coin, cls_name, None)
        original = cls.__dict__.get(attr) if cls is not None else None
        if original is not None and not hasattr(original, "_foamcad_sbname"):
            setattr(cls, attr, _method(coin, original))
    for cls_name, attr in STATICS:
        cls = getattr(coin, cls_name, None)
        original = cls.__dict__.get(attr) if cls is not None else None
        if isinstance(original, staticmethod) and not hasattr(original.__func__, "_foamcad_sbname"):
            setattr(cls, attr, _static(coin, original.__func__))
    _STATE["installed"] = True
    return True
