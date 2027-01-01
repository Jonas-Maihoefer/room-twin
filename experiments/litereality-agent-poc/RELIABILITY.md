# Pipeline reliability and author recovery

## Candidate checkpoints

`reliability.py` stores candidate artifact bytes in a SHA-256 content store under
`<run>/.reliability/objects/`. A JSON manifest is published atomically only after each
listed artifact has been copied and verified. Manifests use run-relative paths and include
candidate ID, parent, stage, iteration, timestamp, artifact hashes and sizes, model IDs,
render provenance, review state and validation state. An integrity digest protects the
immutable manifest fields and artifact inventory while review and validation evidence can
be added later. Identical artifacts share one stored
blob. Source scene files and textures are never linked into the store, so later writes to a
working scene cannot change an existing checkpoint.

A candidate ID cannot be reused. A process stopped before manifest publication leaves no
completed candidate. `verify` checks manifest shape, identity, lineage, every blob and size.
Recovery planning also requires a completed compatible stage, a matching `scene.json` source
fingerprint, the same relevant configuration fingerprint, a Room.py recipe and captured
dependencies. These checks repeat under the run lock immediately before execution. Legacy
runs are inspected without being migrated or rewritten; deliberate import requires an
operator verified scene and an explicit capture with `--stage-status completed`.
Candidates created before immutable manifest digests were introduced fail closed; inspect the
legacy scene and explicitly capture a new candidate rather than copying old evidence into it.

For ordinary author continuation, the PowerShell launcher captures a pre-author checkpoint
before it starts the author/polish command. After the process exits it captures the current
room and previews with `stage_status` set to `completed` or `failed`. A failed attempt remains
selectable for review-only recovery but never advances `latest_completed`. Independent review
writes a before checkpoint and a new after checkpoint with the review result. Fresh review
builds regenerate the candidate preview. Review and spatial evidence name the candidate and
hash its authored room content; acceptance files are separate evidence and are never inferred
just because a file exists. Provider errors remain distinct from negative reviews and do not
replace a previous passing acceptance. Validation records against the reviewed candidate
only when its authored scene fingerprint still matches.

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

The plan verifies candidate blobs, stage status, source/configuration identity and required
dependencies. A `provider_error` state is not a failing quality verdict and cannot be promoted. `restore` also defaults to a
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
quality-control stages. The recovery command rebuilds fresh review previews and invokes no
object refinement, materials generation or authoring. Provider failure remains a provider
error, never a negative visual verdict. `-ResumeValidation` invokes the deterministic scene
validator and canonical Room Twin spatial gate without a model review. These options require
an explicit `-CandidateId` and restore that candidate under the run lock.

Publication uses a separate candidate-bound operation. It verifies the accepted pointer,
passing review and validation, the candidate-bound `author_acceptance.json`, source and
configuration fingerprints, and restored scene hashes. It invokes only the pinned upstream
`publish` stage and records the input candidate and output descendant in
`.reliability/publication.json`. Missing or mismatched evidence stops before publication;
this path never falls back to authoring or materials.
An identical repeat request reuses the recorded publication only while its published descendant,
export hash, final acceptance hash, and scene fingerprint still match. The launcher checks this
under the run lock before restoring the input candidate, so a valid published preview is retained.

The disposable process-boundary integration test uses the real PowerShell launcher and the pinned
upstream checkout. Its review build/render subprocesses, layout-checkpoint oracle, gateway model
selection probe, and outbound VLM call are replaced by deterministic fixture behavior. The final
publish export runs through the actual upstream build module and isolated Docker Blender proxy.
Candidate planning and identity checks, review orchestration, acceptance selection, Room Twin
spatial gate, the pinned `publish` stage, and publication lineage remain real.

Run the integration with the installed pinned checkout and an interpreter that has the test
dependencies:

```powershell
$env:LITEREALITY_UPSTREAM_CHECKOUT = Join-Path $env:TEMP 'room-twin-m1-upstream-20261228'
$python = Join-Path $env:TEMP 'room-twin-m1-venv-20261228\Scripts\python.exe'
& $python -m pytest -p no:cacheprovider --basetemp .m1-pytest-temp -q `
  experiments/litereality-agent-poc/tests/test_recovery_launcher_e2e.py -s
```

When using the established PowerShell launcher with its configured pipeline environment:

The launcher uses `experiments/litereality-agent-poc/.venv/Scripts/python.exe` by default.
Set `LR_PYTHON` to an explicit interpreter path to run an isolated test environment; the
launcher resolves and checks that executable before dispatch. Recovery and publication remain
explicit standalone commands and still require the pinned upstream checkout.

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
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -PublishAcceptedCandidate -CandidateId $candidate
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

If the review and spatial validation pass, publish the exact reported candidate:

```powershell
.\experiments\litereality-agent-poc\run_pipeline.ps1 -Scan $scan -OutputRoot $output `
  -PublishAcceptedCandidate -CandidateId $candidate
```

For a provider 502, the first `-ResumeAuthorReview` process exits with the provider error and
prints `checkpoint_candidate`. Start a fresh process with that exact ID. After successful
review, use its returned candidate ID for `-ResumeValidation` if the quality boundary did not
complete spatial validation, then use that same accepted ID with `-PublishAcceptedCandidate`.
Do not use `-ContinueAfterSeedApproval -ResumeMaterials` as the recovery command: that option
is retained for an operator who intentionally wants additional authoring.

The focused implementation and offline orchestration tests are tracked in [issue #57](https://github.com/Jonas-Maihoefer/room-twin/issues/57).
Historical Office Room verification is coordinated in [issue #58](https://github.com/Jonas-Maihoefer/room-twin/issues/58).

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

Supervisor progress identifies the Blender proxy executable; that label does not attest
whether the proxy used its Docker or native rendering backend. Review checkpoint render
hashes are taken from the specific acceptance attempt when its evidence is available. The
checkpoint explicitly marks the backend as unattested rather than inferring it from a path.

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

## Supervised stop before publication

For a prepared private run use PowerShell with the existing scan, output and
RoomPlan arguments plus `-ContinueAfterSeedApproval -Polish -StopBeforePublication`.
For a materials retry use `-ContinueAfterSeedApproval -ResumeMaterials -StopBeforePublication`.
Both select `--from author --through author --strict`. The pinned author stage
includes its requested passes, support and visual assessment. The runner applies
the spatial gate. Failure retains checkpoint evidence and never falls through to
publish. Office Room continuations enforce this stop even when the switch is
omitted. Other scans retain their previous default.

Inspect the completed checkpoint and observations under `.reliability`.
A completed checkpoint alone has no publication authority. Use the existing
candidate-bound review and validation workflow to establish `accepted.json`
and obtain human approval for that exact ID. Only a separate invocation with
`-PublishAcceptedCandidate -CandidateId <accepted-id>` may publish Office Room.
Do not combine it with continuation switches.

For Office Room, set `LR_RESTART_ROOT` to the prepared private root. Image
reservations default to `runtime/images.sqlite`. A supplied ledger, vision
cache or cancellation file must use an absolute path inside that root.
The launcher binds output, final, temporary, texture and TRELLIS log destinations
to the private run. OS exclusion uses a stable, unwritten `run.lock`.
`run.owner.json` records the last holder and can outlive a crash.
