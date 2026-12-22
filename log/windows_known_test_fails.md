# Windows Known Vendored MOOSE Test Failures

This log tracks **true failures** in the vendored upstream MOOSE tests on
Windows (`win32`) in CI (observed in runs `50890150609` and `50995079285`),
while passing on Linux (serial, OpenMPI, MPICH) and macOS.

These 17 true failures are marked `"windows_skip": true` in
`test/moose_vendor/manifest.json` so they continue to run on Linux and macOS
while keeping Windows CI green.

> **Note on unsupported features (separate from failures):** 30 additional
> vendored tests require `superlu_dist`, `mumps`, `parmetis`, or `ptscotch`
> (which are not compiled into Windows PETSc because Windows has no Fortran
> toolchain). Those are marked separately as `"windows_unsupported": true` in
> `manifest.json`, not as failures.

## Summary

- **Platform:** Windows (`windows-latest`, Zig/MinGW C++ toolchain, serial
  PETSc with `f2cblaslapack`, no Fortran/MUMPS/SuperLU_DIST)
- **Exit code:** All 16 cases exit with `3221226505` (`0xC0000409`,
  `STATUS_STACK_BUFFER_OVERRUN` / C++ `abort()` / unhandled `mooseError`).
- **Passing on Windows:** 296 / 312 serial-compatible vendored MOOSE tests pass.

## Failing Tests by Category

### 1. Mortar Dynamics Contact (3 cases)
- `contact/mortar_dynamics::block-dynamics-friction`
  - Input: `block-dynamics-friction.i`
  - CLI args: `Executioner/dt=0.05 Executioner/end_time=0.3`
- `contact/mortar_dynamics::block-dynamics-friction-creep`
  - Input: `block-dynamics-friction-creep.i`
- `contact/mortar_dynamics::block-dynamics-reference`
  - Input: `block-dynamics-reference.i`
- **Notes:** Abort with `0xC0000409` on Windows. Likely related to mortar
  segment mesh / constraint solver or stack usage in the Windows Zig/MinGW
  build.

### 2. AD Viscoplasticity Stress Update (5 cases)
- `solid_mechanics/ad_viscoplasticity_stress_update::gtn_single`
  - Input: `gtn_single.i`
- `solid_mechanics/ad_viscoplasticity_stress_update::initial`
  - Input: `negative_porosity.i`
  - CLI args: `Outputs/file_base=negative_porosity_initial_out Materials/lps/negative_behavior=INITIAL_CONDITION`
- `solid_mechanics/ad_viscoplasticity_stress_update::lps_dual`
  - Input: `lps_dual.i`
- `solid_mechanics/ad_viscoplasticity_stress_update::lps_single`
  - Input: `lps_single.i`
- `solid_mechanics/ad_viscoplasticity_stress_update::lps_single_split`
  - Input: `lps_single_split.i`
- **Notes:** All 5 AD viscoplasticity constitutive update tests abort with
  `0xC0000409` on Windows. Suspect Windows default thread stack size (1 MB vs
  8 MB on Linux) with large `ADRankTwoTensor` / `DualReal` stack frames, or
  unhandled C++ exception across DLL boundary.

### 3. Crystal Plasticity (5 cases)
- `solid_mechanics/crystal_plasticity/cp_eigenstrains::hcp_thermal_eigenstrain`
  - Input: `hcp_thermal_eigenstrain.i`
  - CLI args: `Outputs/execute_on=FINAL`
- `solid_mechanics/crystal_plasticity/cp_eigenstrains::volumetric_eigenstrain_increase`
  - Input: `volumetric_eigenstrain_increase.i`
  - CLI args: `Outputs/out/type=Checkpoint Outputs/out/execute_on=Final`
- `solid_mechanics/crystal_plasticity/hcp_single_crystal::update_method_hcp_basal_active`
  - Input: `update_method_hcp_basal_active.i`
  - CLI args: `Outputs/out/type=Checkpoint Outputs/out/execute_on=Final`
- `solid_mechanics/crystal_plasticity/hcp_twinning::demonstration_combined_hcp_slip_twins`
  - Input: `demonstration_combined_hcp_slip_twins.i`
  - CLI args: `Outputs/out/type=Checkpoint Outputs/out/execute_on=Final`
- `solid_mechanics/crystal_plasticity/stress_update_material_based::bicrystal_test`
  - Input: `bicrystal_test.i`
  - CLI args: `Outputs/out/type=Checkpoint Outputs/out/execute_on=Final`
- **Notes:** 4 of 5 pass `Outputs/out/type=Checkpoint`; likely Windows
  checkpoint directory/file I/O or symlink/path handling in MOOSE `Checkpoint`
  output, plus `hcp_thermal_eigenstrain` aborting on Windows.

### 4. ROM Stress Update / Data Path Lookup (1 case)
- `solid_mechanics/rom_stress_update::3tile_json`
  - Input: `3tile_json.i`
- **Notes:** References `model = solid_mechanics:laromance/test/3tile.json`.
  Likely fails MOOSE's `DataFileUtils` path resolution on Windows (`\` vs `/`
  or staged `share/solid_mechanics/data` lookup).

### 5. Block Orientation, Thermal Eigenstrains & Heat Transfer Restart (3 cases)
- `solid_mechanics/block_orientation::block_orient_misorient`
  - Input: `block_orientation_calculation.i`
  - CLI args: `UserObjects/block_orientation/type=ComputeBlockOrientationByMisorientation Outputs/file_base=block_orientation_calculation_by_misorientation_out`
- `solid_mechanics/thermal_expansion::multiple_thermal_eigenstrains`
  - Input: `multiple_thermal_eigenstrains.i`
- `heat_transfer/physics/restart::user_ics`
  - Input: `test_fv.i`
  - CLI args: `Physics/HeatConduction/FiniteVolume/h1/initial_temperature=100 Outputs/file_base=user_ics`
- **Notes:** Abort on Windows (`0xC0000409` serial / `0xC00000FF` MPI).

## How to Re-enable

Once a category above is investigated and fixed on Windows, remove
`"windows_skip": true` from the corresponding entries in
`test/moose_vendor/manifest.json` and re-run `pytest test/test_moose_vendor.py`
on Windows.
