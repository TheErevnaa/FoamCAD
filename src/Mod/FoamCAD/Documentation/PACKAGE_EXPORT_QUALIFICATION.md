# Package export qualification

Gate H is "package export validated": the runtime package FoamCAD writes
(`geometry.step`, `geometry.stl`, `manifest.json`, `package.json`) is complete,
digest-consistent, free of authoring history and free of topological tokens,
and an unpublishable model is refused without writing anything. FoamCAD is an
independent CFD preprocessor; qualification does not depend on any other
product being installed.

## Journeys

Three journeys are required, each executed in both the GUI and the worker
context (`Distribution/package_export.py` validates the records):

1. `package-export-complete` - a valid model exports a complete package
   (outcome `written`).
2. `package-export-refused` - an unpublishable model is refused and nothing is
   written (outcome `refused`).
3. `package-export-confidential` - the exported package carries no authoring
   history and no `FaceN` token (outcome `written`).

The reference journey contracts live in `foamcad/release/integration.py`
(`reference_journeys()`), together with a governed-agent journey that uses
capability discovery, typed Facade commands, proposal/dry run, confirmation for
high-impact operations, structured progress, cancellation, and isolated
execution.

## Journey record

A `foamcad.package-export-journey` record names the journey, context, outcome
and the runtime package (publication ID, SHA-256, schema version, authoring
history excluded, confidentiality reviewed). A `written` outcome attaches the
package index, manifest, geometry and the export log; a `refused` outcome
attaches the export log only. Every attachment is digest- and size-bound. The
validator detects missing and modified evidence; the package index may name
only files that were attached.

## Request and response binding

Every step request commits to journey and step IDs, contract version and
digest, environment ID, exact input artifact names and SHA-256 digests, a
nonce and a timestamp. The request digest binds the response; a response
carries the request digest, the environment record, the exact output set, the
exact assertion set, start and finish times, and a logs digest. Missing or
extra outputs and assertions fail validation.

## Test doubles

Test doubles remain useful for local contract regression. Their environment
record sets `test_double=true` or `production_like=false`; the response
decision is blocked for Gate H even when assertions pass.

## Campaign

`Distribution/package_export.py --journey <file> ... --output <file>` assesses
the submitted journeys and writes a `foamcad.package-export-campaign` record.
It passes only when all three journeys pass, both contexts are covered, and
both the `written` and `refused` outcomes were observed.

## Stop conditions

Stop when a package is written for an unpublishable model, the manifest carries
a `FaceN` token, the package index names a file that was not written, authoring
history appears in the runtime package, or a record identifies a test double.
