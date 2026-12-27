# Pipeline reliability and author recovery

## Candidate checkpoints

`reliability.py` stores candidate artifact bytes in a SHA-256 content store under
`<run>/.reliability/objects/`. A JSON manifest is published atomically only after each
listed artifact has been copied and verified. Manifests use run-relative paths and include
candidate ID, parent, stage, iteration, timestamp, artifact hashes and sizes, model IDs,
render provenance, review state and validation state. Identical artifacts share one stored
blob. Source scene files and textures are never linked into the store, so later writes to a
working scene cannot change an existing checkpoint.

A candidate ID cannot be reused. A process stopped before manifest publication leaves no
completed candidate. `verify` checks every blob before recovery. Missing textures, corrupt
blobs, unsafe paths and unsupported metadata fail closed. Legacy runs are inspected without
being migrated or rewritten; a recovery plan reports that metadata is absent.

Use the isolated experiment Python environment and the run's authoring root:

```powershell
$python = Resolve-Path experiments/litereality-agent-poc/.venv/Scripts/python.exe
$run = 'D:\room-twin\runs\office-room'
& $python experiments/litereality-agent-poc/reliability.py $run capture `
  --stage materials --artifact realism_authoring/room --artifact realism_authoring/room_preview
& $python experiments/litereality-agent-poc/reliability.py $run list
& $python experiments/litereality-agent-poc/reliability.py $run verify materials-<candidate-id>
```

Candidate artifacts should be captured at authoring boundaries and before a potentially
destructive edit. Include the scene recipe and all referenced textures. Add the preview
directory only when its files belong to that same scene; previews from another candidate
must not be included. `--parent` and `--iteration` preserve the candidate lineage.

## Review failure and recovery inspection

Provider errors are represented separately from a completed negative review. For a materials
candidate whose visual review returned HTTP 502, first inspect the candidate and proposed
recovery without making changes:

```powershell
& $python experiments/litereality-agent-poc/reliability.py $run plan author-review --candidate materials-<candidate-id>
```

The plan verifies candidate blobs and tells whether review can reuse them. A `provider_error`
state is not a failing quality verdict and cannot be promoted. `restore` also defaults to a
read-only file list. Applying it restores only the listed files through per-file atomic
replacements, while retaining every candidate and its failure evidence:

```powershell
& $python experiments/litereality-agent-poc/reliability.py $run restore materials-<candidate-id>
& $python experiments/litereality-agent-poc/reliability.py $run restore materials-<candidate-id> --apply
```

The command above is a supported checkpoint inspection and restore interface. It does not
call a model provider or start a pipeline stage. An old run without candidate metadata is
reported as legacy and is not changed. Before capturing from a legacy run, verify the scene,
texture references and render ownership manually.

## Promotion and rollback

`latest_completed` may point to a complete candidate. `best_reviewed` requires a passed
review. If a best-reviewed candidate already exists, replacing it requires numeric review
scores and a strictly higher score. `accepted` requires both a passed review and passed
spatial validation. The module does not calculate visual scores or spatial evidence; it
enforces gates using recorded results. A newer candidate never replaces a best-reviewed
pointer just by being newer. Rollback uses `restore` and leaves rejected/interrupted evidence
in the registry.

The current native launcher resumes the upstream `author` stage as a unit. It does not yet
provide an independently executable quality-control-only or validation-only pipeline
boundary. `run_pipeline.ps1 -InspectRecovery` is a read-only plan command; it does not resume
review. Do not treat the inspection plan as evidence that those stages ran, and do not run a
full author continuation when only review is intended.

When using the established PowerShell launcher with its configured pipeline environment:

```powershell
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -InspectRecovery -RecoveryAction author-review -CandidateId $candidate
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -RestoreCandidate -CandidateId $candidate
# Add -ApplyCandidateRestore only after inspecting the read-only list above.
```

These are supported inspection and restore commands, not quality-review execution commands.
The standalone Python command remains useful when the normal pipeline environment is
unavailable because the reliability module has no third-party dependencies.
