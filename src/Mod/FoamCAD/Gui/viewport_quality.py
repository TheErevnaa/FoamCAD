# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (R5-m67): viewport quality knobs, written to FoamCAD's own View parameters.

Anti-aliasing, the transparency render pass and the render cache already exist
in FoamCAD's 3D-view preferences; FoamCAD's page shows them with the rest of
the viewport settings. They live under `Preferences/View`, so FoamCAD's own page
and this one never disagree. The transparency type and cache apply at once (the
3D settings observer re-reads them); anti-aliasing applies to views opened
afterwards.
"""

from __future__ import annotations

from dataclasses import dataclass
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

GROUP = "User parameter:BaseApp/Preferences/View"


@dataclass(frozen=True)
class Knob:
    stock_key: str
    label: str
    choices: tuple
    values: tuple  # FoamCAD's integer for each choice
    needs_new_view: bool
    tip: str

    def stock_value(self, choice) -> int:
        if choice not in self.choices:
            raise ValueError(tr("{label}: {choice!r} is not one of {choices}").format(
                                 label=self.label, choice=choice, choices=self.choices))
        return self.values[self.choices.index(choice)]

    def choice_for(self, value) -> str:
        return self.choices[self.values.index(value)] if value in self.values else self.choices[0]


KNOBS = (
    Knob("AntiAliasing", "Anti-aliasing", ("Off", "MSAA 2x", "MSAA 4x", "MSAA 8x"), (0, 2, 3, 4), True,
         "Smooths jagged edges using multisampling. Applies to 3D views opened after the change"),
    Knob("TransparentObjectRenderType", "Transparency", ("One pass", "Backface pass"), (0, 1), False,
         "One pass is fastest; backface pass draws the inside of transparent solids correctly"),
    Knob("RenderCache", "Render cache", ("Auto", "On", "Off"), (0, 1, 2), False,
         "Auto lets Coin decide; Off can help models that redraw while editing"),
)


def knob(key: str) -> Knob:
    for item in KNOBS:
        if item.stock_key == key:
            return item
    raise ValueError(tr("unknown viewport knob {key!r}; expected {value}").format(
                         key=key, value=[k.stock_key for k in KNOBS]))


def load(params) -> dict:
    """``{stock key: choice}`` as the View parameters hold them now."""
    return {k.stock_key: k.choice_for(params.GetInt(k.stock_key, k.values[0])) for k in KNOBS}


def save(params, choices) -> list:
    """Write *choices* (``{stock key: choice}``); the keys whose value changed."""
    changed = []
    for key, choice in choices.items():
        item = knob(key)
        value = item.stock_value(choice)
        if params.GetInt(key, item.values[0]) != value:
            params.SetInt(key, value)
            changed.append(key)
    return changed


def group():  # pragma: no cover - GUI host
    import FoamApp

    return FoamApp.ParamGet(GROUP)
