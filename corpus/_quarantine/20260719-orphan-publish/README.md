# Quarantined orphan corpus cases - `publish/` - 2026-07-19

Six case directories under `corpus/publish/{mapping,handoff}` that no
authoring script emits. They are the last of the schema-drift orphans; the
same reasoning as `20260718-orphan-param-publish/` applies and is not
repeated here.

They stayed dark longer than the others for a mechanical reason worth
recording: `publish_corpus_check.py` names its unexecuted cases with
different wording from every other check ("truth.json does not carry [...];
not executed by this check" rather than "not certified by this section"), so
the grep that found the rest of the drift missed these.

## What was superseded, and what was not

Five duplicate coverage that authored cases already carry:

| Quarantined | Superseded by |
|---|---|
| `mapping/exact_accepted` | `mapping/exact_response_is_accepted` |
| `mapping/omitted_refused` | `mapping/omitted_region_is_refused` |
| `mapping/split_accepted` | `mapping/split_response_is_preserved` |
| `handoff/with_mapping` | `handoff/handoff_carries_mapped_mesh_entities` |
| `handoff/without_mapping` | `handoff/handoff_without_mapping_has_no_mesh_entities` |

**`mapping/merged_accepted` was not a duplicate.** No authored case exercised
a `merged` response, so quarantining it alone would have removed real
coverage of a status MP 17.4 explicitly requires. It was re-authored from the
contract instead, as `mapping/merged_response_is_preserved`, and the
replacement is in place before this quarantine takes effect.

Re-authored rather than adopted, deliberately. Its expectation could not come
from running `PUB.INGEST_MAPPING` and recording the answer - that is the one
thing a certification golden may never do - and `_mutate` had no merge
mutation to produce the response in the first place. Both were derived from
MP 17.4, which lists `merged` beside `split` as supported and requires merge
lineage: two published surfaces answered by one mesh patch, accepted, with
both identities preserved. The volume is deliberately left `exact`, so the
case also proves statuses are counted per region rather than stamped across
the response.
