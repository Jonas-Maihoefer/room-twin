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

For ordinary author continuation, the PowerShell launcher captures a pre-author checkpoint
before it starts the author/polish command. After the process exits it captures the current
room and previews with `stage_status` set to `completed` or `failed`. A failed attempt remains
selectable for review-only recovery but never advances `latest_completed`. Independent review
and validation write a before checkpoint and a new after checkpoint with the review or
validation result. Candidates retain their full artifact inventory and lineage.

Use the isolated experiment Python environment and the run's authoring root:

```powershell
$python = Resolve-Path experiments/litereality-agent-poc/.venv/Scripts/python.exe
$run = 'D:\room-twin\runs\office-room'
& $python experiments/litereality-agent-poc/reliability.py $run capture `
  --stage materials --stage-status completed `
  --artifact realism_authoring/room --artifact realism_authoring/room_preview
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

The upstream `author` stage combines authoring, optional refinement/materials, and final
acceptance. The launcher has explicit recovery commands that bypass authoring and restore the
selected candidate before running downstream checks. Recovery passes that same CandidateId to
the supervisor and review process. Before a review or validation starts, the review process
checks the working-candidate marker and hashes every restored artifact against that candidate's
manifest. It stops if the worktree does not match, even if another candidate is newer.

`-ResumeAuthorReview` and `-ResumeQualityControl` intentionally invoke the same pinned upstream
`acceptance.finish()` boundary: this upstream revision has no separate author-review and
quality-control stages. The recovery command performs a fresh strict build and capture
comparison. It does not rerun object refinement, materials generation or authoring. Provider
failure remains a provider error, never a negative visual verdict. `-ResumeValidation` invokes
the deterministic scene validator and canonical Room Twin spatial gate without a model review.
Neither operation by itself publishes a room. After review and spatial acceptance, continue
through the existing `publish` stage with the original accepted author options. The pipeline
runner reuses the completed author stage when its saved options and evidence still match; the
separate publish stage performs its final compile and acceptance checks.

When using the established PowerShell launcher with its configured pipeline environment:

```powershell
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -InspectRecovery -RecoveryAction author-review -CandidateId $candidate
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -RestoreCandidate -CandidateId $candidate
# Add -ApplyCandidateRestore only after inspecting the read-only list above.
```

These are supported inspection and restore commands. Review and validation continuation use:

```powershell
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -ResumeAuthorReview -CandidateId $candidate
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -ResumeQualityControl -CandidateId $candidate
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -ResumeValidation -CandidateId $candidate
```

`-ResumeAuthorReview` and `-ResumeQualityControl` both run the independent acceptance review
boundary; they are named for the recovery point the operator is resuming. `-ResumeValidation`
does not call a model. Each requires explicit candidate selection, checks candidate blobs first,
and restores the exact listed artifacts before running. A completed materials candidate can be
recovered after an HTTP 502 by using `-ResumeAuthorReview`; the 502 is not recorded as a negative
visual verdict. The command creates a new review/build attempt and keeps the selected candidate
and prior failure evidence.

Practical HTTP 502 recovery after a materials pass:

```powershell
$scan = 'D:\room-twin\scans\office-room'
$output = 'D:\room-twin\runs\office-room\output'
$scene = Join-Path $output (Split-Path -Leaf $scan)
$python = Resolve-Path experiments/litereality-agent-poc/.venv/Scripts/python.exe
& $python experiments/litereality-agent-poc/reliability.py $scene list
$candidate = 'author-publish-<id-from-list>'
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -ResumeAuthorReview -CandidateId $candidate
```

If the independent review passes, continue to publication with the same successful materials
options. The recovered author stage is recorded with those options so the normal runner reuses
it after rechecking acceptance and the strict spatial attestation:

```powershell
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -ContinueAfterSeedApproval -ResumeMaterials
```

For a historical Office Room-style materials pass without `.reliability/candidates`, first run
`-InspectRecovery` and confirm it reports legacy artifacts. After the other writer has stopped,
capture the existing `realism_authoring/room` and `room_preview` with the standalone `capture`
command above, then inspect and select that candidate. The migration and inspection commands
do not write candidate metadata into a historical run. This recovery is compatible only when
the room recipe and every referenced texture are present; missing dependencies are reported
and block review reuse.

## Runtime supervision, provider failures and budgets

The native launcher now runs each pipeline subprocess through `runtime.py`. The supervisor
records a run ID, owner PID, stage, start/end times, heartbeat, terminal status, duration,
exit code and timeout/cancellation reason under `<run>/.reliability/`. It holds an OS-backed
exclusive run lock, so another launcher cannot write the same run concurrently. A stale lock
file is reclaimable when its OS lock is no longer held. Set `LR_STAGE_TIMEOUT_SECONDS` and
`LR_HEARTBEAT_SECONDS` to tune bounds; `LR_CANCEL_FILE` names a file whose creation requests
graceful cancellation of the owned child. Defaults are 14,400 seconds per launcher operation
and 10 seconds per heartbeat. Heartbeats show liveness; `last_meaningful_progress_at` is
updated only at recorded operation boundaries.

Automatic launcher candidate captures use `runtime.py capture`, which takes the same run lock
before it reads and snapshots artifacts. The standalone `reliability.py capture` command remains
available for deliberate legacy migration; use it only after confirming that no pipeline writer
is active.

The supervisor does not detach itself from PowerShell, and timeout termination currently
targets the owned direct child process. Do not rely on it to survive termination of its own
launcher process or to reap arbitrary descendants. Blender/Docker renderer lifecycle
integration still needs an owned process-tree boundary before claiming those guarantees.

`runtime.py` provides reusable structured provider classifications (including HTTP 502,
quota exhaustion, authentication, context length, policy rejection, malformed/empty output,
timeouts and unsupported capabilities), bounded exponential backoff, persistent usage
accounting, and normalized operation-loop detection. `UsageBudget` preserves measured,
estimated or unavailable usage and can enforce request/token/iteration/runtime/cost limits;
monetary cost remains null unless a provider reports trustworthy usage. `LoopDetector`
ignores request IDs, timestamps and filenames and persists equivalent-operation/stall counts.
These APIs are deterministic and offline. They are not yet wired into every upstream
authoring/tool boundary, so they do not claim complete model-request or author-loop
enforcement in the pinned pipeline.

Set `LR_BUDGET_REQUESTS`, `LR_BUDGET_RETRY_REQUESTS`, `LR_BUDGET_INPUT_TOKENS`,
`LR_BUDGET_OUTPUT_TOKENS`, `LR_BUDGET_ITERATIONS`, `LR_BUDGET_RUNTIME_SECONDS`, and
`LR_BUDGET_COST_USD` to nonnegative limits. The launcher supervisor accounts measured wall
runtime across restarts and stops before starting a new operation after the overall limit is
exhausted. Request/token/iteration/cost counters are available through the persistent ledger
API but still need request-boundary wiring before those environment limits can be claimed as
enforced by every provider path.

The existing model gateway remains the request-path authority: it already bounds retries,
honors `Retry-After`, distinguishes explicit quota exhaustion, retains explicit role/model
selection and logs request/usage records. Its existing image client persists its own budget
reservations. The new runtime layer does not change model preference or reasoning settings.
