# SPDX-License-Identifier: LGPL-2.1-or-later
"""Read-only product models exposed through the FoamCAD Facade (§15.9).

    Clients must not need to traverse arbitrary FoamCAD internals to build
    their UI or agent context.

Eleven versioned read models, one query dispatcher, and the registration that
makes them reachable the way commands are. Pure Python: nothing here imports
FoamApp or FoamGui, so the whole read side loads in the Worker build
(§19.5) and is testable in a bare interpreter.
"""

from .dispatch import ALL_ACTORS, QueryFacade, QuerySpec, ReadModel
from .envelope import (
    ENVELOPE_VERSION,
    Provenance,
    Query,
    QueryError,
    QueryResult,
    QueryStatus,
    Refusal,
    RefusalReason,
    Refused,
)
from .handlers import QUERIES, SPECS, query_facade, register_all
from .read_models import MODEL_VERSIONS, PROVIDER_NAMES, ReadModels

__all__ = [
    "ALL_ACTORS",
    "ENVELOPE_VERSION",
    "MODEL_VERSIONS",
    "PROVIDER_NAMES",
    "QUERIES",
    "Provenance",
    "Query",
    "QueryError",
    "QueryFacade",
    "QueryResult",
    "QuerySpec",
    "QueryStatus",
    "ReadModel",
    "ReadModels",
    "Refusal",
    "RefusalReason",
    "Refused",
    "SPECS",
    "query_facade",
    "register_all",
]
