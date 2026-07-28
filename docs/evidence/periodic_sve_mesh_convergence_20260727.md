# Random Periodic SVE Mesh Convergence, 2026-07-27

## Scope

One random periodic 12-fiber SVE was solved at four transverse voxel resolutions. Geometry, constituent properties, macro strain, extrusion mesh and PBC implementation were held constant.

## Mesh levels

| Resolution | Elements | Solver Vf | E1 | E2 | E3 | G12 | G13 | G23 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 16 | 512 | 0.312500 | 74328.12 | 8858.29 | 8289.55 | 3311.89 | 2829.96 | 2397.46 |
| 24 | 1152 | 0.296875 | 70782.52 | 8212.40 | 7368.35 | 3319.87 | 2535.07 | 2365.70 |
| 32 | 2048 | 0.301758 | 71883.10 | 7891.92 | 7316.02 | 3032.51 | 2470.44 | 2309.62 |
| 48 | 4608 | 0.302083 | 71959.61 | 7772.20 | 7353.30 | 3067.29 | 2567.87 | 2387.32 |

Values are in MPa.

## Predeclared fine-pair criteria

The `32 -> 48` pair was evaluated against:

- Modulus relative difference: `<= 5%`
- Poisson-ratio absolute difference: `<= 0.02`
- Solver Vf absolute difference: `<= 0.01`

## Fine-pair results

| Metric | Difference |
|---|---:|
| E1 | 0.106% |
| E2 | 1.540% |
| E3 | 0.507% |
| G12 | 1.134% |
| G13 | 3.794% |
| G23 | 3.255% |
| max Poisson absolute difference | 0.004532 |
| Vf absolute difference | 0.000326 |

## Verdict

- All four levels produced quality-gated FE labels.
- All predeclared fine-pair criteria passed.
- `mesh_convergence_verified = true`
- `external_validation_available = false`
- `production_training_label_ready = false`

This evidence addresses mesh sensitivity for one SVE. It does not address statistical SVE convergence or experimental accuracy.
