# 3D mouse (SpaceMouse) navigation in FoamCAD

FoamCAD does not add a 3D-mouse driver. It uses upstream 1.1's native
3Dconnexion support, which this build compiles in (`FOAMCAD_3DCONNEXION_SUPPORT=Both`:
the 3DxWare NavLib interface and the legacy raw-input path). FoamCAD's 3D views
are FoamCAD's own `View3DInventor` windows, so whatever the native support does
in a stock FoamCAD view it does in a FoamCAD view.

## Using a SpaceMouse

1. Install 3Dconnexion's **3DxWare** driver (it provides `TDxNavlib.dll`, which
   FoamCAD loads at start-up). Restart FoamCAD afterwards.
2. Open a model. Pushing, pulling, twisting and tilting the cap pans, zooms and
   orbits the active 3D view; the NavLib interface also reads the model extents
   and the selection, so "fit" and pivot follow the scene.
3. Sensitivity, axis dominance and button mapping live in the 3Dconnexion
   driver's own panel. FoamCAD's **Edit > Preferences > Display > Navigation >
   Space Mouse** has one switch: *Enable support of legacy SpaceMouse devices*
   (`User parameter:BaseApp/Preferences/View`, key `LegacySpaceMouseDevices`,
   off by default). Leave it off for current devices (NavLib). Turn it on only
   for an old device the current driver no longer serves; this switches FoamCAD
   from NavLib to the raw-input path and needs a restart.
4. Spaceball button commands can be bound in FoamCAD's *Customize > Spaceball
   Buttons* page (legacy path only).

## Fallback and diagnostics (BUG-1010)

`Gui/spacemouse.py` adds what the native code lacks, none of it needing a device to test:

- **Start-up choice** (`apply_startup`, called from `InitGui.py`): if 3DxWare's `TDxNavlib.dll` is not installed but
  Windows has enumerated a 3D mouse (3Dconnexion vendor ids `256F`, and the `046D` product ids of the earlier
  devices), FoamCAD switches on `LegacySpaceMouseDevices` and says so in the Report view; restart for it to take
  effect. With the driver installed, or no device, nothing is changed.
- **Report** (`format_report(diagnose(...))`): the driver, the legacy switch, the devices seen, and the advice.
- **Motion model** (`MotionModel`): dead zone, axis dominance, glitch rejection, a stalled-stream flag and the
  sample -> pan / zoom / orbit step, applied to a live view through `CoinView`. The native paths do the real
  navigation; the model lets a check (or a future non-native source) drive a view with a `SimulatedDevice`.

`Test/test_spacemouse.py` covers these in plain CPython; `Test/spacemouse_gui_check.py` drives a live view with
the simulated device and reads the camera back.

## What FoamCAD checks

`Test/test_i18n.py` (class `SpaceMouseTests`) and `Test/c3_ux_platform_gui_check.py`
and the unit/GUI checks named above prove, without a device:

- the CMake cache has `FOAMCAD_3DCONNEXION_SUPPORT` set to `Both` (or `NavLib`);
- `FoamCADGui.dll` contains the NavLib and Spaceball code;
- the preference that selects NavLib or legacy is readable and defaults to NavLib;
- a live FoamCAD 3D view exists as a stock `View3DInventor` and the one
  application-wide event filter FoamCAD installs (`gestures.py`) handles mouse
  buttons and `Leave` only, so it cannot swallow a Spaceball motion event;
- whether 3DxWare is installed on the machine (`TDxNavlib.dll` on the path).

## What is not verified

The native paths were **not tested with a device**: no SpaceMouse was attached when the
checks ran, so nobody has seen a cap push move a FoamCAD view. Motion mapping,
speed, dead zone, the NavLib pivot and the legacy button events are
FoamCAD/3DxWare behaviour that FoamCAD neither changes nor tests. Before
claiming parity for a release, someone with a device must run the checklist:

- pan, zoom and orbit in a model with a body, with the cap;
- the same while the Direct Edit Pull tool is active and while a sketch is open;
- the same in a second 3D view and after closing the first;
- the device's buttons (fit, views) with 3DxWare's default profile;
- legacy mode: set `LegacySpaceMouseDevices`, restart, repeat the first item.

Record the result in `KNOWN_ISSUES.md` (BUG-1010).
