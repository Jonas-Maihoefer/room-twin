# Spatial stage observations

This standalone diagnostic uses the production strict comparator. It observes proposals as well as completed stages and never changes pipeline evidence or authorizes acceptance. A validated reconciled State B file is required; its integrity fingerprint is checked, but this tool does not independently revalidate its upstream provenance. Confirm the authoritative fingerprint separately.

From `experiments/litereality-agent-poc`, set `PYTHONPATH` to that directory. Use a separate diagnostic output directory. Commands below are PowerShell examples:

```powershell
$env:PYTHONPATH = (Get-Location).Path
python -m diagnostics.spatial_stages.stages record --reference <reconciled_layout.json> --input <input.json> --format canonical --stage accepted-state-b --candidate-id <id> --output <diagnostics/01.json>
python -m diagnostics.spatial_stages.stages record --reference <reconciled_layout.json> --input <next.json> --format canonical --stage object-refinement-input --candidate-id <id> --previous <diagnostics/01.json> --output <diagnostics/02.json>
python -m diagnostics.spatial_stages.stages report --stage <diagnostics/01.json> --stage <diagnostics/02.json> --output <diagnostics/report.html>
```

Repeat the second command with a fresh output and the immediately preceding snapshot for object-refinement-output, materials-authoring-input, materials-authoring-output, quality-control, publication-candidate and final-export. Preserve every snapshot. `--format shell` accepts a saved shell JSON, `recipe` a static Room.py SHELL literal, `layout` a room_layout.json (optional `--manifest` and `--entity-map`), and `canonical` a production canonical snapshot. Inputs must represent the actual stage, not merely an unchanged recipe. Record a stage at each boundary, including failed/intermediate proposals. Use `--previous` to retain chronology; missing stages cannot be reconstructed retrospectively. Snapshot creation refuses to overwrite an existing file.

This version cannot directly extract `.blend` or `.glb` files; use a separately measured canonical snapshot, and do not claim those serialization boundaries were tested without real extraction. Layout AABBs lack orientation and local dimensions, so strict coverage may be incomplete. The report's rectangles are axis-aligned approximations, not measured oriented outlines. JSON contains the full production results, evidence gaps, geometry, source hashes and blocker changes. Blocker transitions are keyed by identity and rule, so multiple same-rule violations for one entity are grouped; consult full reports for details. Correspondence is exact identity, never inferred. Missing, merged or ambiguous identities must be investigated using production evidence. Hashes detect later changes but do not authenticate who produced an input. Record snapshots in trusted storage.

Generate the synthetic demonstration with `python diagnostics/spatial_stages/demo.py`. It creates synthetic files under `diagnostics/spatial_stages/demo/`; the reference is fabricated for demonstration and must never be used for a real run. No Blender or GLB round-trip is demonstrated.
