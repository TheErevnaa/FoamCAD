# Quarantined orphan corpus cases - 2026-07-18

These twelve case directories appeared under `corpus/param/` and
`corpus/publish/` during the 2026-07-18 closure tranche, duplicating
operations that were certified in the same session by
`corpus/param/authoring/author_bindings.py` and
`corpus/publish/authoring/author_publication.py`.

They are quarantined rather than deleted because this session did not
author them and does not own them.

## Why they cannot back a certification claim

**No authoring script emits them.** Every qualified corpus case must have
independent, construction-derived ground truth produced by a deterministic
authoring script (closure plan Phase 2, "Rules for every case"), so that a
golden can be regenerated and shown not to have been copied from the
implementation under test. A grep across `corpus/param/authoring/*.py` and
`corpus/publish/authoring/*.py` finds no generator for any of these twelve
directories, so their goldens have no demonstrable provenance.

**They break the certifying checks.** `param_corpus_check.py` and
`publish_corpus_check.py` each reported 6 failures of the form
"scenario <name> known" - the checks name, rather than silently skip, cases
they cannot execute, so these orphans held both checks red while the
authored cases passed 105/0 and 100/0 respectively.

## Restoring them

If these are wanted, they need an authoring script that regenerates their
`expected/truth.json` byte-identically from construction arithmetic, plus
certify functions in the two checks that understand their scenario schema.
At that point the duplicate coverage should be reconciled against the
authored cases rather than run alongside them.

## Second batch: `semantic/` (13 further directories)

The same pattern recurred in `corpus/semantic/{naming,review,validate}`:
thirteen directories duplicating operations certified in this session by
`corpus/semantic/authoring/author_cases.py`, none of them emitted by that
script or by any other, and none tracked in `HEAD`. They held
`semantic_corpus_check.py` at 139 pass / 18 fail; every one of those 18
failures named one of these directories. With them quarantined the check
passes, as does `semantic_safety_check.py` alongside it.

Quarantined: `naming/{add_member_exact_count, bulk_rename_find_replace,
bulk_rename_prefix, classify_invalid_refused, classify_volume_reroled,
merge_conflicting_roles_refused, merge_same_role_absorbs,
split_keeps_stable_ids, split_of_everything_refused}`,
`review/{resolve_accept_clears_queue, resolve_undoubted_refused}`,
`validate/{fully_named_publishable, under_named_blocks}`.

Note that `corpus/semantic/remap/` was NOT quarantined despite having no
entry in `author_cases.py`: it carries its own `remap/authoring/` script and
is tracked in `HEAD`, so it has provenance.
