# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD operations for the Model workspace (Master Plan FC3, 5.1).

The geometry adapter layer (3.2): the thin boundary between FoamCAD's governed
model and the Open CASCADE kernel. This is the only part of `foamcad` that
imports FoamCAD, and it does so lazily so the package stays importable in a
bare interpreter.
"""

from .browser import FeatureNode, FeatureTree, Parameter, build as build_feature_tree
from .features import FEATURE_HANDLERS
from .handlers import HANDLERS, GeometryError, _all_handlers
from .handlers import register_all as _register_cad
from .feature_repair import register_repair
from .edge_select import register as register_edge_select
from .replay_feature import register_records
from .history import HISTORY_OPS, register_history
from .units import UnitError, deg, mm, to_deg, to_mm, to_scalar


def register_all(facade) -> list[str]:
    """Register every FC3 CAD handler plus the feature-history operations (PM-1/2/3). Returns the IDs bound."""
    bound = sorted([*_register_cad(facade), *register_history(facade)])
    register_repair(facade)  # BUG-1920: wraps CAD.FEATURE.EDIT / SUPPRESS / FILLET / CHAMFER; binds no new id
    register_edge_select(facade)  # BUG-2516: CAD.FILLET / CAD.CHAMFER select= (edges by rules, kept on the feature)
    register_records(facade)  # A2-07/A4-11: loose results store Operation + Params; binds no new id
    return bound


__all__ = [
    "FEATURE_HANDLERS",
    "FeatureNode",
    "FeatureTree",
    "Parameter",
    "build_feature_tree",
    "HANDLERS",
    "HISTORY_OPS",
    "GeometryError",
    "UnitError",
    "deg",
    "mm",
    "register_all",
    "to_deg",
    "to_mm",
    "to_scalar",
]
