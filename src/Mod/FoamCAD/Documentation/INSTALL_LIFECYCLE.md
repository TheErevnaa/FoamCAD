# FoamCAD install lifecycle

Application binaries and user data are different ownership domains.

- Application root: versioned, verified runtime slots and lifecycle evidence.
- User-data root: documents, preferences, recovery checkpoints, logs and user
  extensions. It must never be nested under the application root.
- Installer staging root: immutable candidate media covered by
  `bundle-manifest.json`.

`Distribution/lifecycle_windows.py` provides the normative state machine for
portable and installer deployments. Every candidate is completely hashed
before mutation. Installation copies to a new version slot, verifies the copy,
then atomically commits `install-state.json`. Upgrade retains the previous slot.
Rollback changes only the active state pointer. It never reconstructs old bytes
from a partial patch.

Every mutation writes a transaction journal before copying or deleting. On
startup, `recover` either completes an already committed state or returns to
the recorded pre-transaction state and removes an uncommitted slot. The local
matrix injects failure after validation, journal creation, copy, copy
verification and state commit.

Uninstall removes application slots and preserves user data by default. User
data is removed only when both `--purge-user-data` and the exact confirmation
token `PURGE-FOAMCAD-USER-DATA` are supplied. The NSIS uninstaller never
performs this purge.

Representative commands:

```text
python lifecycle_windows.py --application-root C:\ProgramData\FoamCAD-runtime \
  --user-data-root %APPDATA%\FoamCAD install D:\media\FoamCAD

python lifecycle_windows.py --application-root C:\ProgramData\FoamCAD-runtime \
  --user-data-root %APPDATA%\FoamCAD upgrade D:\media\FoamCAD-new

python lifecycle_windows.py --application-root C:\ProgramData\FoamCAD-runtime \
  --user-data-root %APPDATA%\FoamCAD rollback
```

The pure lifecycle matrix is evidence for transactional semantics, not a
substitute for supported-Windows installer VMs. Release still requires clean
install, launch, upgrade, rollback and uninstall under each supported OS and
privilege configuration.

Repair is a distinct lifecycle action: it verifies the active slot against
trusted candidate media and replaces a corrupt slot transactionally. Repair
refuses an intact installation and preserves user data. It is not a substitute
for upgrade, rollback, or recovery, and it must be exercised in the supported
Windows qualification matrix.
