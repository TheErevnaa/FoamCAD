# Document and package migration

FoamCAD documents remain ordinary `.FCStd` files. Semantic metadata is stored
in the hidden `FoamCADMetadata` document property with an integer schema
version.

Before migration:

1. Keep the original document unchanged.
2. Create and verify a recovery checkpoint.
3. Open the copy with the newer FoamCAD build.
4. Let the registered one-version-at-a-time migrations run.
5. Validate semantic regions and resolve review items before publication.
6. Save to a new filename and confirm save/reopen before replacing any working
   copy.

Schema 0 to 1 adds exporter profile, publication intent, review state, owner,
description, tags, colour, lock state, membership status, and signature
containers. Missing intent is derived only from the semantic ID kind. Missing
review evidence becomes `unreviewed`; migration never invents acceptance.

Unknown, schema-less, or future-version payloads fail loudly. Use the FoamCAD
version that authored a future payload or a newer supported migration tool.

Migration never overwrites the source or silently discards user data. Keep a
verified backup outside the migration workspace until the migrated copy has
passed validation and save/reopen. If upgrade or migration fails, follow the
documented rollback procedure, reopen the preserved source with its original
supported build, and retain the failed migration evidence for diagnosis.
