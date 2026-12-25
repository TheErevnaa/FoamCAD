# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-7: the BIM tab's link to FoamCAD's own BIM/Arch commands.

The tab's stock buttons (Levels & Views, Axis, Axis System and the IFC property tools) are stock
commands: ``BIM_Views``, ``Arch_Axis`` and so on. Loading them takes a few seconds and a lot of
modules, so they are registered once the window is up (BUG-2876: before, only when the BIM tab was
first opened, and until then the buttons were disabled with a generic tooltip), and again on demand
when the tab opens. The commands are registered exactly as the BIM workbench registers them; nothing
here wraps or changes them.

``attach_arch_views`` (BUG-2874) gives a BIM element a worker created the stock view provider Arch
gives it in process.
"""

from __future__ import annotations

import FoamApp

try:
    import FoamGui
except ImportError:  # pragma: no cover - static checks without a GUI
    FoamGui = None

#: The stock command families the BIM tab surfaces.
STOCK_PREFIXES = ("Arch_", "BIM_", "IFC_")

_STATE = {"loaded": False}


def tab_commands() -> tuple[str, ...]:
    """The stock BIM/Arch command names on the ribbon's BIM tab."""
    try:
        from .ribbon_spec import TAB_BY_LABEL  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        from ribbon_spec import TAB_BY_LABEL  # type: ignore  # noqa: PLC0415

    tab = TAB_BY_LABEL.get("BIM")
    names = []

    def walk(buttons):
        for button in buttons:
            if button.action.startswith(STOCK_PREFIXES) and button.action not in names:
                names.append(button.action)
            walk(button.menu)

    for group in tab.groups if tab is not None else ():
        walk(group.buttons)
    return tuple(names)


def missing_commands() -> list[str]:
    """Stock commands of the tab that FoamCAD has not registered (yet)."""
    out = []
    for name in tab_commands():
        try:
            registered = FoamGui.Command.get(name) is not None
        except Exception:  # noqa: BLE001 - an unknown name raises in some builds
            registered = False
        if not registered:
            out.append(name)
    return out


def ensure_bim_commands() -> list[str]:
    """Register the stock BIM/Arch commands once. Returns the tab's commands still missing afterwards."""
    if FoamGui is None:
        return list(tab_commands())
    if not _STATE["loaded"]:
        import time  # noqa: PLC0415

        started = time.perf_counter()
        try:
            import DraftTools  # noqa: F401, PLC0415 - Arch's interactive commands use Draft's tracker and snapper
            from .commands_drafting import install_draft_helpers  # noqa: PLC0415 - BUG-2746: lifecycle first
            install_draft_helpers()
            import bimcommands  # noqa: F401, PLC0415
            from nativeifc import ifc_commands  # noqa: F401, PLC0415
        except Exception as exc:  # noqa: BLE001 - keep the rest of the ribbon live
            FoamApp.Console.PrintWarning(f"[FoamCAD] BIM commands unavailable: {exc}\n")
            return list(tab_commands())
        _STATE["loaded"] = True
        # BUG-3177: the load now runs at start-up (BUG-2876), so the BIM tab's first open is free; keep what the
        # load itself cost on the GUI thread for the non-facade gate's NF-055 measurement
        _STATE["load_ms"] = round((time.perf_counter() - started) * 1000.0, 1)
    missing = missing_commands()
    if missing:
        FoamApp.Console.PrintWarning("[FoamCAD] BIM commands not registered by FoamCAD: %s\n" % ", ".join(missing))
    return missing


def load_soon() -> bool:
    """BUG-2876: register the stock BIM/Arch commands once the window can be used (BUG-4908), so the BIM tab's
    stock buttons are live, with their own tooltips, before the tab is first opened. Returns whether it was queued."""
    if FoamGui is None or _STATE["loaded"] or _STATE.get("queued"):
        return False
    try:
        from PySide6 import QtCore  # noqa: PLC0415
    except ImportError:  # pragma: no cover - static checks without Qt
        return False
    if QtCore.QCoreApplication.instance() is None:
        return False
    from .startup_turns import when_usable  # noqa: PLC0415

    _STATE["queued"] = True
    when_usable(ensure_bim_commands)  # BUG-4908: ~250 ms of imports
    return True


#: Arch elements whose view provider reads ``ViewObject.DiffuseColor`` on every update (``_ViewProviderWall``
#: .updateData). This build's Part view objects have no such attribute, so attached they print a traceback per
#: update; they keep the plain view object until it is back (proposed row P24-W1F-004).
_NEEDS_DIFFUSE_COLOR = {"Wall"}


def arch_view_provider(obj):
    """The view provider class Arch gives *obj* in process (``Arch._initializeArchObject``), or None: the class
    ``_ViewProvider<Name>`` (or ``ViewProvider<Name>``) beside the object's proxy class ``_<Name>`` in its Arch
    module."""
    proxy = getattr(obj, "Proxy", None)
    module_name = getattr(type(proxy), "__module__", "") or ""
    if not module_name.startswith("Arch"):
        return None
    if type(proxy).__name__.lstrip("_") in _NEEDS_DIFFUSE_COLOR and \
            not hasattr(getattr(obj, "ViewObject", None), "DiffuseColor"):
        return None
    import importlib  # noqa: PLC0415

    try:
        module = importlib.import_module(module_name)
    except ImportError:
        return None
    name = type(proxy).__name__.lstrip("_")
    for candidate in ("_ViewProvider" + name, "ViewProvider" + name):
        cls = getattr(module, candidate, None)
        if isinstance(cls, type):
            return cls
    return None


def attach_arch_views(facade, child, result):
    """``foamcad.sched.adopt.POST_APPLY`` hook (BUG-2874): a worker has no view objects, so a BIM element it created
    reached the window with view Proxy 0 instead of its Arch view provider. A Site then raised in its deferred
    ``restoreConstraints`` as it was made and, saved and reopened, failed its recompute. Returns the names given one."""
    document = getattr(facade, "_document", None)
    if document is None:
        return []
    attached = []
    for ref in (*getattr(result, "created", ()), *getattr(result, "modified", ())):
        obj = document.getObject(ref.identifier) if getattr(ref, "kind", "object") == "object" else None
        view = getattr(obj, "ViewObject", None) if obj is not None else None
        provider = arch_view_provider(obj) if view is not None else None
        if provider is None or isinstance(getattr(view, "Proxy", None), provider):
            continue
        try:
            # In process ``vobj.Proxy = self`` calls attach before the provider adds its view properties (whose
            # onChanged reads what attach built). Over Proxy 0 that assignment does not call attach (BUG-2350), so
            # attach comes first here, by hand, in the same order.
            proxy = provider.__new__(provider)
            if callable(getattr(proxy, "attach", None)):
                proxy.attach(view)
            provider.__init__(proxy, view)  # sets view.Proxy and the view properties, as Arch does in process
        except Exception as exc:  # noqa: BLE001 - a view provider is cosmetic; the element stands
            FoamApp.Console.PrintWarning(f"[FoamCAD] {obj.Name}: no BIM view provider: {exc}\n")
            continue
        attached.append(obj.Name)
    return attached


def install() -> None:
    """At start-up (``commands_bim`` import): the adopted-view hook, and the stock commands once the window is up."""
    try:
        from foamcad.sched.adopt import POST_APPLY  # noqa: PLC0415
    except ImportError:  # pragma: no cover - a build without the scheduler
        POST_APPLY = None
    if POST_APPLY is not None and not any(getattr(h, "__name__", "") == "attach_arch_views" for h in POST_APPLY):
        POST_APPLY.append(attach_arch_views)
    load_soon()
