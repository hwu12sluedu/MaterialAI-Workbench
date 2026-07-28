# Random Periodic SVE Abaqus Validation, 2026-07-27

## Scope

This validation confirms the local software chain:

```text
random periodic geometry
-> explicit fiber/matrix voxel mesh
-> six strict-PBC Abaqus jobs
-> IVOL-weighted ODB extraction
-> 6x6 stiffness reconstruction
-> nine engineering constants
-> ML-ready dataset row
```

It is a method and software validation, not an experimental validation.

## Inputs

- Target fiber volume fraction: `0.30`
- Fiber count: `12`
- Random seed: `20260727`
- Solver mesh: `2 x 24 x 24`
- Element type: `C3D8R`
- Fiber: `E=230000 MPa`, `nu=0.20`
- Matrix: `E=3500 MPa`, `nu=0.35`
- Macro strain: `0.001`

## Execution

- Abaqus version: `2023`
- Load cases completed: `6/6`
- ODB extraction: completed
- Averaging method: `IVOL weighted`
- Constitutive material-card gate: passed

## Results

| Constant | Value |
|---|---:|
| E1 | 70782.52 MPa |
| E2 | 8212.40 MPa |
| E3 | 7368.35 MPa |
| nu12 | 0.28114 |
| nu13 | 0.29952 |
| nu23 | 0.45521 |
| G12 | 3319.87 MPa |
| G13 | 2535.07 MPa |
| G23 | 2365.70 MPa |

## Numerical quality

- Symmetry error ratio: `5.29e-9`
- Normal-shear coupling ratio: `0.00330`
- Stiffness condition number: `31.18`
- Minimum stiffness eigenvalue: `2364.82 MPa`
- Solver raster Vf: `0.296875`
- Target Vf absolute error: `0.003125`

## Evidence boundary

- `pilot_training_label_ready = true`
- `mesh_convergence_verified = false`
- `external_validation_available = false`
- `production_training_label_ready = false`

The next evidence step is a multi-resolution convergence study followed by a multi-seed statistical ensemble.
