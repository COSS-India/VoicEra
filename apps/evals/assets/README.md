# Assets

`manifest.yaml` lists the field-noise clips evals uses with each clip's source, licence, and SHA-256 checksum. Run `make evals-noise` from the repo root to fetch and verify them into `noise/`. No audio is committed to git.

A clip whose source or licence is not known must not be added (PRD S4-R2).

## Adding a clip

1. Confirm the clip's source (`origin`, `recorded_by`, optional `recorded_on`) and open licence (`name`, `reference`).
2. Host or pin the `.wav` file at a stable `https://` URL and compute its lower-case `sha256`.
3. Add an entry to `manifest.yaml` with `file: noise/<slug>.wav`, `kind: field_noise`, `url`, `source`, `licence`, and `sha256`.
4. Run `make evals-noise` to download the clip and verify its checksum.
