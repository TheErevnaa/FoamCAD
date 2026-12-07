# Query Facade and read models

The Master Plan §15.9 query surface is implemented by
`foamcad.query.ReadModels` and exposed from every `Facade`. It is read-only and
available in Standard, Full, and Worker profiles. Clients do not inspect
`Document.Objects`, semantic-table dictionaries, revision internals, or worker
databases directly.

## Common envelope

Every result is detached JSON-compatible data with these fields:

```json
{
  "format": "foamcad.read-model.document-inventory",
  "version": 1,
  "revision": "rev_...",
  "document": "Model",
  "summary": {},
  "data": []
}
```

`revision` makes the snapshot's concurrency boundary explicit. A caller that
plans a mutation must still put its expected revision in the Facade command;
the query does not reserve or lock the revision.

## Models

| Facade method | Data returned |
|---|---|
| `document_inventory()` | Stable object names, labels, types, recompute state and dependency names |
| `geometry_properties(target=None)` | Shape validity, closure, topology counts, SI-labelled kernel measures and bounds |
| `current_selection()` | Document/object/subelement tokens from the injected GUI adapter |
| `semantic_regions(revision=None)` | Stable region identity plus revision-local memberships |
| `dependencies_and_stale_state()` | Object graph, recompute state, revision validity and membership states |
| `validation_read_model(revision=None)` | The same publication-gate findings used by the mutation/publication path |
| `capability_discovery(release_class=None)` | Full assurance rows, availability, disclosure, corpus and fallbacks |
| `revision_comparison(left, right)` | Typed revision field changes, common ancestor and relevant journal entries |
| `downstream_usage()` | Product-owned usage records supplied by a downstream adapter |
| `publication_status()` | Publication service records, or immutable graph bindings when no service is attached |
| `job_status()` | Worker/job provider records with state counts |

`facade.read_models().catalog()` enumerates the eleven versioned model names.

## Provider boundary

Selection, downstream usage, publications, and jobs live outside the pure App
layer. They are injected into the Facade constructor through
`query_providers` using only the names `selection`, `downstream`,
`publications`, and `jobs`. A provider may be a callable, an object with
`snapshot()`, an object with `to_dict()`, or already-detached data.

The GUI binds `selection` in `Gui/commands.py`. This is deliberately one-way:
the headless-safe query package never imports `FoamGui`. Worker schedulers
can bind their durable store in the same way without making the App layer own
process or database policy.

An absent provider returns an empty model with `provider_bound=false`; it does
not invent external state. Diagnostic fixtures must label themselves and never
serve as Gate H evidence.

## Safety and compatibility rules

- Results contain no live FoamCAD, Qt, database, or service objects.
- Mappings are key-sorted; sets are sorted; dataclasses and enums are detached.
- Non-finite floats are represented textually rather than emitted as invalid
  JSON numbers.
- Unknown provider names fail immediately.
- Unknown geometry targets fail explicitly instead of returning an empty row.
- Query results do not mutate, recompute, lock, validate by side effect, or
  advance the revision head.
- Additive fields may appear within version 1. A breaking rename, changed unit,
  or changed semantic meaning requires a model-version increment.

## Verification

`Test/test_query.py` verifies all models without FoamCAD, including provider
detachment and JSON serialization. `Test/query_facade_check.py` binds the
public Facade to a real FoamCAD document and OCCT bored solid, checks all eleven
families, confirms 104 V1 operations and zero V1 target assurance fields, and
serializes every result across the process boundary.

The downstream rows in that live check are explicitly contract fixtures. They
do not replace the package-export campaign required for Gate H.
