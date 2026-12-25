# SPDX-License-Identifier: LGPL-2.1-or-later
"""Adapter from the public `foamcad.ribbon` descriptors to ribbon records.

Pure Python, like `ribbon_spec`: no Qt, so conversion, admission and the live
catalog are unit-tested headlessly. `ribbon.py` renders what `admitted_tabs`
returns; command search and the layout catalog read `iter_extension_buttons`.
The built-in `RIBBON_SPEC` and `iter_buttons()` are untouched (ADR-EXT-001).
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from foamcad import ribbon as public
from foamcad.capability.modes import ExtensionTrust

try:
    from .ribbon_spec import TAB_ORDER, RibbonButton, RibbonGroup, RibbonTab
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from ribbon_spec import TAB_ORDER, RibbonButton, RibbonGroup, RibbonTab  # type: ignore[no-redef]

UNVERIFIED = " (unverified)"


@dataclass(frozen=True)
class AdmittedTab:
    key: str
    extension_id: str
    version: str
    approved: bool
    tab: RibbonTab


def _icon_key(icon: str) -> str:
    """An absolute file path stays; a stock key the icon map does not know is drawn as no icon (BUG-2285)."""
    if not icon or os.path.isabs(icon):
        return icon
    try:
        from .icon_map import ICON_MAP
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from icon_map import ICON_MAP  # type: ignore[no-redef]
    return icon if icon in ICON_MAP else ""


def _button(spec: public.ButtonSpec) -> RibbonButton:
    return RibbonButton(spec.label, spec.command, _icon_key(spec.icon), status="wired",
                        facade=spec.operation, large=spec.large,
                        menu=tuple(_button(item) for item in spec.menu))


def to_ribbon_tab(spec: public.TabSpec, label: str | None = None) -> RibbonTab:
    """One public tab descriptor as the renderer's `RibbonTab` record."""
    return RibbonTab(
        label or spec.label, spec.workbench,
        tuple(RibbonGroup(group.label, tuple(_button(b) for b in group.buttons))
              for group in spec.groups),
    )


def current_policy():
    try:
        import FoamApp
    except ImportError:
        return None
    return getattr(FoamApp, "__foamcad_policy__", None)


#: Preferences > FoamCAD > "Disabled extensions" (ISSUE-27). `Init.py` reads
#: the same value before any add-on's InitGui.py runs.
DISABLED_GROUP = "User parameter:BaseApp/Preferences/Mod/FoamCAD/Extensions"
DISABLED_REASON = "disabled in Preferences > FoamCAD > Add-ons"


def parse_disabled(text: str) -> frozenset[str]:
    """Extension IDs / add-on folder names from the setting, lower case."""
    return frozenset(name.strip().lower() for name in str(text or "").replace(",", ";").split(";")
                     if name.strip())


def disabled_extensions() -> frozenset[str]:
    try:
        import FoamApp
        return parse_disabled(FoamApp.ParamGet(DISABLED_GROUP).GetString("Disabled", ""))
    except (ImportError, AttributeError):
        return frozenset()


def admitted_tabs(policy=None, disabled=None):
    """`(tabs, refusals)` for the live registry under `policy`.

    `refusals` is a tuple of `(extension_id, reason)`; refused contributions
    produce no tabs, so they never reach the ribbon, search or the catalog.
    `disabled` defaults to the "Disabled extensions" preference.
    """
    disabled = disabled_extensions() if disabled is None else disabled
    builtin = frozenset(TAB_ORDER)
    public.reserve_labels(builtin)
    try:  # BUG-2286: the signed approvals file, if the user approved add-ons; F-19-2: for the files that are there
        import FoamApp
        from foamcad.addons import refresh_trust
        refresh_trust(os.path.join(FoamApp.getUserAppDataDir(), "Mod"))
    except (ImportError, AttributeError):  # outside FoamCAD
        public.refresh_approvals()
    tabs, refusals = [], []
    for contribution in public.contributions():
        clash = [tab.label for tab in contribution.tabs if tab.label in builtin]
        if clash:
            refusals.append((contribution.extension_id,
                             f"tab label {clash[0]!r} belongs to a built-in tab"))  # i18n-ok: log-only
            continue
        if contribution.extension_id.lower() in disabled:
            refusals.append((contribution.extension_id, DISABLED_REASON))
            continue
        admitted, reason, extension = public.admit(contribution, policy)
        if not admitted:
            refusals.append((contribution.extension_id, reason))
            continue
        approved = extension.trust.value == ExtensionTrust.APPROVED.value
        for spec in contribution.tabs:
            label = spec.label if approved else spec.label + UNVERIFIED
            tabs.append(AdmittedTab(public.tab_key(contribution.extension_id, spec.tab_id),
                                    contribution.extension_id, contribution.version,
                                    approved, to_ribbon_tab(spec, label)))
    return tuple(tabs), tuple(refusals)


def plan_pages(existing, wanted):
    """ISSUE-27: what an extension-tab sync must change, so unchanged pages stay.

    `existing` is `[(key, AdmittedTab)]` for the pages shown, in tab order;
    `wanted` the `AdmittedTab`s to show, in order. Returns `(remove, build)`:
    keys whose page goes, and the wanted tabs that need a new page (new, or
    changed in content, label, version or trust). Pages that are neither are
    kept as they are; the caller then moves every page to its wanted position.
    """
    wanted_by_key = {tab.key: tab for tab in wanted}
    remove = [key for key, shown in existing if key not in wanted_by_key or wanted_by_key[key] != shown]
    kept = {key for key, _ in existing} - set(remove)
    return remove, [tab for tab in wanted if tab.key not in kept]


def extension_commands(policy=None) -> frozenset[str]:
    return frozenset(button.action for _, _, button in iter_extension_buttons(policy))


def iter_extension_buttons(policy=None):
    """`(tab, group, button)` for admitted extension tabs, menus included."""
    def walk(tab, group, buttons):
        for button in buttons:
            yield tab, group, button
            yield from walk(tab, group, button.menu)

    tabs, _ = admitted_tabs(current_policy() if policy is None else policy)
    for admitted in tabs:
        for group in admitted.tab.groups:
            yield from walk(admitted.tab, group, group.buttons)


__all__ = [
    "DISABLED_REASON", "UNVERIFIED", "AdmittedTab", "admitted_tabs", "current_policy",
    "disabled_extensions", "extension_commands", "iter_extension_buttons", "parse_disabled",
    "plan_pages", "to_ribbon_tab",
]
