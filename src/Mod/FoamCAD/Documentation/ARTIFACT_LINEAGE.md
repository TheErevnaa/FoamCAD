# Candidate Artifact Lineage

The release archive must answer where every published byte came from. A flat
file list establishes integrity but not derivation. FoamCAD therefore models
candidate provenance as a directed graph of content-addressed nodes and
recipe-bound derivations.

## Nodes

Each node records a stable identifier, artifact kind, SHA-256, candidate,
source revision, producer, creation time, and whether its origin is external.
Typical roots are frozen source, reviewed policy, pinned toolchain, and sealed
external product-family inputs. Typical outputs are runtime stages, ZIPs,
installers, SBOMs, notices, signatures, publication receipts, and the final
archive.

External does not mean trusted. It means the node was not produced inside the
candidate graph and must carry its own import and provenance evidence.

## Derivations

A derivation names all input nodes, one output node, its operation, the recipe
digest, and toolchain digest. An internal non-root artifact must have exactly
one producer. Multiple producers make provenance ambiguous even if their bytes
happen to agree.

The evaluator rejects missing inputs or outputs, cycles, multiple producers,
mixed candidates, mixed source revisions, and nodes disconnected from every
published artifact. These checks prevent an archive from accumulating
unexplained files that no release consumer actually uses.

## Recommended chain

1. Frozen source, policies, toolchain, and sealed external inputs form roots.
2. Configure and compile derivations produce profile-specific build outputs.
3. Test and install derivations bind copied-build qualification results.
4. Stage and package derivations produce reproducible unsigned distributions.
5. Inspect derivations bind native closure, SBOM, notices, and source material.
6. Sign and timestamp derivations produce the publishable artifact bytes.
7. Publish derivations bind immutable publication receipts.
8. Archive derives from every retained artifact and approval record.

The signed installer is not the same node as the unsigned installer. The
signature operation must be an explicit derivation because it changes bytes.
Likewise, an extracted or relocated runtime is a new observation target even
when its manifest proves content identity.

## Candidate assembly

Lineage evaluation is performed before final assembly. Its digest is then
included as a promotion input alongside the evidence catalog, schema inventory,
scope catalog, approval ledger, publication receipts, and archive manifest.
Changing any upstream node invalidates downstream derivations and requires a
new graph for the new candidate.

The packaged lineage template lists approved root kinds, operations, published
kinds, and invariant checks. It is a planning input only. A completed graph
must be generated from real candidate records and verified after the source
revision is frozen.
