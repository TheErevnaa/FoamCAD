# Certification corpus and duration soak

The final release requires two complementary forms of repetition. The complete
certification corpus runs three times to expose deterministic functional
differences. The release-duration soak repeats a real kernel journey for the
declared duration while enforcing resource and crash limits.

## Three-pass corpus campaign

Every repetition uses the same installed FoamCADCmd bytes, source revision,
branch, and pinned environment. The consolidated runner executes all runtime
checks and the unit suite. Required corpus checks cover assembly, CAD, CFD,
complex geometry, direct edit, documents, parameters, preparation, publication,
semantics, and unit systems.

The campaign compares check names, pass/fail counts, return codes, timeout
flags, and unit-test count. Output timing is normalized, but behavioral counts
are not. A different count is flakiness even when every repetition reports
overall success.

Dirty provenance blocks the production campaign. Three copies of the same old
evidence do not qualify: each record is independently hashed and retains its
runner command record.

## Release-duration soak

The default policy requires eight hours and at least fifty cycles. Each cycle
launches a new isolated real FoamCADCmd workspace, runs the OCCT/Facade probe,
and produces BREP and JSON artifacts. Zero failures are allowed.

The orchestrator samples working set, handle count, and child count, bounds
stdout/stderr capture, applies a per-cycle timeout, kills a failed process tree,
and records output and artifact hashes. An admitted cycle receives its complete
timeout even when the campaign duration boundary is crossed.

The checkpoint is rewritten atomically after each cycle. `--resume` may continue
the same policy and output root after operator interruption. Do not resume after
changing executable, probe, environment, policy, or source revision; start a new
campaign instead.

## Determinism

Artifact-set determinism compares relative names, sizes, and SHA-256 hashes.
Expected and forbidden output markers catch swallowed exceptions. Resource
limits detect leaks or runaway child processes but do not replace OS-level
worker containment evidence.

The earlier three-run deterministic floor remains useful local evidence. It is
not the release-duration soak and must not be presented as such.

## Failure triage

Preserve the failing cycle workspace, command, process metrics, bounded output,
artifact hashes, policy digest, and checkpoint. Classify crashes, timeouts,
resource violations, marker failures, artifact mismatches, and nondeterminism
separately. Rerun the failing seed or cycle as diagnosis, then repeat the entire
duration campaign for release qualification.
