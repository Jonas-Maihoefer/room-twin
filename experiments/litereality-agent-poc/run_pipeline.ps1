param(
    [Parameter(Mandatory = $true)]
    [string]$Scan,

    [Parameter(Mandatory = $true)]
    [string]$OutputRoot,

    [ValidateRange(1, 8)]
    [int]$AuthorRenderResolutionDiv = 2,

    [switch]$ContinueAfterSeedApproval,

    [switch]$StopBeforePublication,

    [string]$RoomPlanSource,

    [switch]$IngestOnly,

    [switch]$Polish,

    [switch]$ResumeMaterials,

    [switch]$InspectRecovery,

    [ValidateSet('author-review', 'quality-control', 'validation', 'rollback')]
    [string]$RecoveryAction = 'author-review',

    [string]$CandidateId,

    [switch]$RestoreCandidate,

    [switch]$ApplyCandidateRestore,

    [switch]$ResumeAuthorReview,

    [switch]$ResumeQualityControl,

    [switch]$ResumeValidation,

    [switch]$PublishAcceptedCandidate,

    [string]$ImageBudgetLedger
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $RoomPlanSource) { $RoomPlanSource = Join-Path $repoRoot 'backend\testdata' }
$pythonPath = if ($env:LR_PYTHON) {
    $env:LR_PYTHON
} else {
    Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw "Pipeline Python environment is missing: $pythonPath"
}
$python = (Resolve-Path -LiteralPath $pythonPath).Path
$runtimeSupervisor = Join-Path $PSScriptRoot 'runtime.py'
$blenderProxy = (Resolve-Path (Join-Path $PSScriptRoot 'docker-blender.cmd')).Path
$outputPath = (Resolve-Path $OutputRoot).Path
$scanName = Split-Path -Leaf $Scan
$scenePath = Join-Path $outputPath $scanName
$runRoot = Split-Path -Parent $outputPath
$upstreamRoot = if ($env:LR_UPSTREAM_ROOT) {
    (Resolve-Path -LiteralPath $env:LR_UPSTREAM_ROOT).Path
} else {
    Join-Path $env:LOCALAPPDATA 'Temp\room-twin-litereality-agent-28ffe1fd'
}
if (($RestoreCandidate -or $ResumeAuthorReview -or $ResumeQualityControl -or $ResumeValidation -or $PublishAcceptedCandidate) -and -not $CandidateId) {
    throw 'Candidate restore, review, validation and accepted-candidate publication require -CandidateId.'
}
$recoveryCount = 0
foreach ($enabled in @($InspectRecovery, $RestoreCandidate, $ResumeAuthorReview, $ResumeQualityControl, $ResumeValidation, $PublishAcceptedCandidate)) {
    if ($enabled) { $recoveryCount++ }
}
if ($StopBeforePublication -and (-not $ContinueAfterSeedApproval -or $IngestOnly -or $recoveryCount)) {
    throw '-StopBeforePublication requires standalone -ContinueAfterSeedApproval.'
}
if ($recoveryCount -gt 1) { throw 'Select exactly one recovery operation.' }
if ($ApplyCandidateRestore -and -not $RestoreCandidate) {
    throw '-ApplyCandidateRestore requires -RestoreCandidate.'
}
if (($InspectRecovery -or $RestoreCandidate -or $ResumeAuthorReview -or $ResumeQualityControl -or $ResumeValidation -or $PublishAcceptedCandidate) -and ($IngestOnly -or $ContinueAfterSeedApproval -or $Polish -or $ResumeMaterials)) {
    throw 'Candidate recovery and publication are standalone operations; do not combine them with authoring or pipeline continuation.'
}
if ($ResumeMaterials -and ($Polish -or -not $ContinueAfterSeedApproval)) {
    throw 'Use -ResumeMaterials with -ContinueAfterSeedApproval and without -Polish.'
}
$expectedRevision = '28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1'

if (-not (Test-Path -LiteralPath $Scan)) { throw "Scan path does not exist: $Scan" }
$reliabilityTool = Join-Path $PSScriptRoot 'reliability.py'
if ($InspectRecovery) {
    $recoveryArgs = @($scenePath, 'plan', $RecoveryAction)
    if ($CandidateId) { $recoveryArgs += @('--candidate', $CandidateId) }
    & $python $reliabilityTool @recoveryArgs
    exit $LASTEXITCODE
}
$env:LR_OBSERVE_SCENE = $scenePath
$env:LR_OBSERVE_ATTEMPT = [guid]::NewGuid().ToString('N')
$env:LR_OBSERVE_CANDIDATE = $CandidateId
$env:LR_OBSERVE_REVISION = (& git -C $PSScriptRoot rev-parse HEAD).Trim()
if ($runRoot -match 'office-room-supervised-20261214-01') { throw 'Historical run is read-only.' }
if ($scanName -eq 'office_room' -and ($ContinueAfterSeedApproval -or $recoveryCount -or $env:LR_RESTART_ROOT)) {
    # A materials retry must retain the Office review boundary even if
    # the operator omits the switch used on the original continuation.
    if ($ContinueAfterSeedApproval) { $StopBeforePublication = $true }
    if (-not $env:LR_RESTART_ROOT) { throw 'Set LR_RESTART_ROOT to the prepared private Office run.' }
    if ($ImageBudgetLedger) { $env:LR_IMAGE_BUDGET_LEDGER = $ImageBudgetLedger }
    if (-not $env:LR_IMAGE_BUDGET_LEDGER) { $env:LR_IMAGE_BUDGET_LEDGER = Join-Path $runRoot 'runtime/images.sqlite' }
    $env:LITEREALITY_OUTPUT = $outputPath
    $env:LITEREALITY_FINAL = $outputPath
    $env:TRELLIS_USAGE_LOG = Join-Path $runRoot 'runtime/trellis.jsonl'
    $guardMode = if ($ContinueAfterSeedApproval -and -not $ResumeMaterials) { 'fresh' } else { 'check' }
    & $python (Join-Path $PSScriptRoot 'restart_guard.py') $scenePath $env:LR_RESTART_ROOT $Scan $guardMode
    if ($LASTEXITCODE -ne 0) { throw 'Unsafe Office restart destinations.' }
    $env:LITEREALITY_TEXCACHE = Join-Path $runRoot 'runtime/texture-cache'
    $env:TEMP = Join-Path $runRoot "runtime/tmp/$env:LR_OBSERVE_ATTEMPT"
    $env:TMP = $env:TEMP
    $null = New-Item -ItemType Directory -Path $env:TEMP -Force
}
if ($RestoreCandidate) {
    if (-not (Test-Path -LiteralPath $scenePath -PathType Container)) {
        throw "Scene directory is missing: $scenePath"
    }
    $recoveryArgs = @($scenePath, 'restore', '--candidate', $CandidateId)
    if ($ApplyCandidateRestore) { $recoveryArgs += '--apply' }
    & $python $runtimeSupervisor @recoveryArgs
    exit $LASTEXITCODE
}
if (-not (Test-Path -LiteralPath $blenderProxy)) { throw "Docker Blender proxy is missing: $blenderProxy" }
if (-not (Test-Path -LiteralPath $upstreamRoot)) { throw "Pinned upstream checkout is missing: $upstreamRoot" }
$actualRevision = (& git -C $upstreamRoot rev-parse HEAD).Trim()
if ($actualRevision -ne $expectedRevision) {
    throw "Pinned upstream revision mismatch: expected $expectedRevision, found $actualRevision"
}
$env:LR_UPSTREAM_REVISION = $actualRevision

# Fail before invoking agents or model APIs when the Blender engine is unavailable.
# Use an empty CLI config path because this sandbox cannot read the user's Docker config;
# no registry credentials are needed to render from the already installed local image.
$dockerConfig = Join-Path $env:TEMP 'room-twin-docker-empty-config'
$dockerInfo = & docker --config $dockerConfig info --format '{{.ServerVersion}}' 2>&1
if ($LASTEXITCODE -ne 0 -or -not (($dockerInfo -join ' ').Trim())) {
    throw "Docker Engine preflight failed; start Docker Desktop and verify 'docker info'. $($dockerInfo -join ' ')"
}

$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$spatialRoot = (Resolve-Path $PSScriptRoot).Path
$env:LR_SPATIAL_FIDELITY_ROOT = $spatialRoot
$env:LR_SPATIAL_SOURCE_DIR = if ($env:LR_SPATIAL_SOURCE_DIR) {
    (Resolve-Path -LiteralPath $env:LR_SPATIAL_SOURCE_DIR).Path
} else {
    (Resolve-Path $RoomPlanSource).Path
}
$env:LR_SPATIAL_EVIDENCE_DIR = if ($env:LR_SPATIAL_EVIDENCE_DIR) {
    (Resolve-Path -LiteralPath $env:LR_SPATIAL_EVIDENCE_DIR).Path
} else {
    (Resolve-Path $Scan).Path
}
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$spatialRoot;$env:PYTHONPATH" } else { $spatialRoot }
$env:BLENDER_PATH = $blenderProxy
$env:LITEREALITY_BLENDER = $blenderProxy
$env:LR_BLENDER_RUN_ROOT = $runRoot
$env:LR_BLENDER_UPSTREAM_ROOT = $upstreamRoot
$env:LR_BLENDER_SCAN_ROOT = (Resolve-Path -LiteralPath $Scan).Path
$env:LR_REQUEST_RECORDS = Join-Path $runRoot 'request_records.jsonl'
$env:LR_DINO_USAGE_LOG = Join-Path $runRoot 'dino_usage.jsonl'
if ($PSBoundParameters.ContainsKey('AuthorRenderResolutionDiv')) {
    $env:LR_AUTHOR_RENDER_RES_DIV = [string]$AuthorRenderResolutionDiv
}
$resolvedDivisor = & $python (Join-Path $PSScriptRoot "native_render.py") --author-divisor
if ($LASTEXITCODE -ne 0) { throw 'Invalid renderer configuration' }
$AuthorRenderResolutionDiv = [int]$resolvedDivisor
$env:LR_AUTHOR_RENDER_RES_DIV = [string]$AuthorRenderResolutionDiv
if (-not $env:LR_DEEPSEEK_REASONING_EFFORT) { $env:LR_DEEPSEEK_REASONING_EFFORT = 'high' }
if (-not $env:LR_LAYOUT_DEEPSEEK_REASONING_EFFORT) { $env:LR_LAYOUT_DEEPSEEK_REASONING_EFFORT = 'high' }
if (-not $env:LR_GATEWAY_MAX_TOKENS) { $env:LR_GATEWAY_MAX_TOKENS = '16384' }
if (-not $env:LR_LAYOUT_GATEWAY_MAX_TOKENS) { $env:LR_LAYOUT_GATEWAY_MAX_TOKENS = $env:LR_GATEWAY_MAX_TOKENS }
$env:LR_RUN_ID = Split-Path -Leaf $runRoot
if ($ImageBudgetLedger) { $env:LR_IMAGE_BUDGET_LEDGER = $ImageBudgetLedger }
if ($IngestOnly -and $ContinueAfterSeedApproval) { throw 'Select only one stage boundary.' }

function Invoke-SupervisedPipelineCommand {
    param([Parameter(Mandatory = $true)][string]$Stage,
          [string]$Provider,
          [string]$Renderer,
          [Parameter(Mandatory = $true)][string[]]$Command)
    if (-not (Test-Path -LiteralPath $scenePath)) {
        $null = New-Item -ItemType Directory -Path $scenePath
    }
    $sceneItem = Get-Item -LiteralPath $scenePath -Force
    if ($sceneItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw "Refusing to supervise a scene path that is a symlink or junction: $scenePath"
    }
    $timeoutSeconds = if ($env:LR_STAGE_TIMEOUT_SECONDS) { $env:LR_STAGE_TIMEOUT_SECONDS } else { '14400' }
    $heartbeatSeconds = if ($env:LR_HEARTBEAT_SECONDS) { $env:LR_HEARTBEAT_SECONDS } else { '10' }
    $supervisorArgs = @($scenePath, 'run', '--stage', $Stage,
        '--timeout-seconds', $timeoutSeconds, '--heartbeat-seconds', $heartbeatSeconds)
    if ($Provider) { $supervisorArgs += @('--provider', $Provider) }
    if ($Renderer) { $supervisorArgs += @('--renderer', $Renderer) }
    if ($env:LR_CANCEL_FILE) { $supervisorArgs += @('--cancel-file', $env:LR_CANCEL_FILE) }
    $supervisorArgs += '--'
    $supervisorArgs += $Command
    $supervisorOutput = & $python $runtimeSupervisor @supervisorArgs
    foreach ($line in $supervisorOutput) { Write-Host $line }
    return [int]$LASTEXITCODE
}

function Capture-AuthorCandidate {
    param([Parameter(Mandatory = $true)][string]$Stage,
          [ValidateSet('checkpoint', 'completed', 'failed', 'interrupted')]
          [string]$StageStatus = 'completed')
    $room = Join-Path $scenePath 'realism_authoring\room'
    if (-not (Test-Path -LiteralPath $room -PathType Container)) { return $null }
    $captureArgs = @($scenePath, 'capture', '--stage', $Stage,
        '--stage-status', $StageStatus, '--artifact', 'realism_authoring/room')
    $latestCandidatePath = Join-Path $scenePath '.reliability\latest_completed.json'
    if (Test-Path -LiteralPath $latestCandidatePath) {
        try {
            $latestCandidate = Get-Content -LiteralPath $latestCandidatePath -Raw | ConvertFrom-Json
            if ($latestCandidate.candidate_id) { $captureArgs += @('--parent', $latestCandidate.candidate_id) }
        }
        catch { Write-Warning "Prior candidate lineage is unreadable; preserving candidate without a parent." }
    }
    if (Test-Path -LiteralPath (Join-Path $scenePath 'realism_authoring\room_preview') -PathType Container) {
        $captureArgs += @('--artifact', 'realism_authoring/room_preview')
    }
    $authorAttestation = Join-Path $scenePath '.litereality\spatial_fidelity\author.json'
    if (Test-Path -LiteralPath $authorAttestation -PathType Leaf) {
        $captureArgs += @('--artifact', '.litereality/spatial_fidelity/author.json')
    }
    $captureOutput = & $python $runtimeSupervisor @captureArgs
    if ($LASTEXITCODE -ne 0) { throw "Could not persist the $Stage author candidate under the run lock; pipeline stage was not started or was not checkpointed." }
    return (($captureOutput -join "`n") | ConvertFrom-Json).candidate_id
}

if ($ResumeAuthorReview -or $ResumeQualityControl -or $ResumeValidation -or $PublishAcceptedCandidate) {
    $action = if ($PublishAcceptedCandidate) { 'publication' } elseif ($ResumeValidation) { 'validation' } else { 'quality-control' }
    $planAction = if ($PublishAcceptedCandidate) { 'publication' } elseif ($ResumeValidation) { 'validation' } elseif ($ResumeQualityControl) { 'quality-control' } else { 'author-review' }
    $recoveryScript = if ($PublishAcceptedCandidate) { Join-Path $PSScriptRoot 'publish_candidate.py' } else { Join-Path $PSScriptRoot 'review_candidate.py' }
    $providerLabel = if ($action -eq 'quality-control') { 'configured-quality-provider' } else { $null }
    $timeoutSeconds = if ($env:LR_STAGE_TIMEOUT_SECONDS) { $env:LR_STAGE_TIMEOUT_SECONDS } else { '14400' }
    $heartbeatSeconds = if ($env:LR_HEARTBEAT_SECONDS) { $env:LR_HEARTBEAT_SECONDS } else { '10' }
    $recoveryArgs = @($scenePath, 'recover', '--action', $planAction,
        '--candidate', $CandidateId, '--stage', "recovery-$action",
        '--timeout-seconds', $timeoutSeconds, '--heartbeat-seconds', $heartbeatSeconds,
        '--renderer', 'docker-blender-proxy')
    if ($providerLabel) { $recoveryArgs += @('--provider', $providerLabel) }
    if ($env:LR_CANCEL_FILE) { $recoveryArgs += @('--cancel-file', $env:LR_CANCEL_FILE) }
    if ($PublishAcceptedCandidate) {
        $recoveryArgs += @('--', $python, $recoveryScript, $scenePath, '--candidate', $CandidateId)
    }
    else {
        $recoveryArgs += @('--', $python, $recoveryScript, $scenePath,
            '--action', $action, '--parent-candidate', $CandidateId)
    }
    & $python $runtimeSupervisor @recoveryArgs
    exit $LASTEXITCODE
}

# Migrate legacy layout semantics only for normal PipelineRunner entry. Independent candidate
# review and validation recovery do not rewrite historical layout state.
$migrationScript = Join-Path $PSScriptRoot 'migrate_layout_checkpoint.py'
$migrationResult = Invoke-SupervisedPipelineCommand -Stage 'layout-migration' -Command @(
    $python, $migrationScript, $scenePath, '--scan', $scanName, '--upstream-root', $upstreamRoot)
if ($migrationResult -ne 0) {
    throw "Layout checkpoint migration failed; pipeline resume was blocked."
}

$authoringRoot = Join-Path $scenePath 'realism_authoring'
$acceptancePath = Join-Path $authoringRoot 'room_preview\author_acceptance.json'
$resumeSummaryPath = Join-Path $authoringRoot 'room\author_resume_summary.md'
$authorProfile = 'open'
if ($ContinueAfterSeedApproval -and (Test-Path -LiteralPath $acceptancePath)) {
    $authorProfile = 'resume'
    try {
        $acceptance = Get-Content -LiteralPath $acceptancePath -Raw | ConvertFrom-Json
        $review = $null
        $reviewUnavailable = $false
        if ($acceptance.review -and (Test-Path -LiteralPath $acceptance.review)) {
            try {
                $review = Get-Content -LiteralPath $acceptance.review -Raw | ConvertFrom-Json
            }
            catch {
                $reviewUnavailable = $true
                Write-Warning "Saved visual review cannot be read; the resume prompt will block evidence-free edits. $($_.Exception.Message)"
            }
        }
        else {
            $reviewUnavailable = $true
        }
        $reviewIssues = @($review.issues | ForEach-Object {
            $issueId = if ($_.object_id) { $_.object_id } else { $_.id }
            [pscustomobject]@{ id = $issueId; issue = $_.issue }
        })
        $summary = [System.Collections.Generic.List[string]]::new()
        $summary.Add('# Saved author checkpoint')
        $summary.Add('')
        $summary.Add('Continue the existing room. Ingest, reconstruction, seed and build are persisted. Preserve Room.py, assets, materials and scene identities.')
        $summary.Add('')
        $summary.Add('## Last strict acceptance')
        $summary.Add('')
        $summary.Add("- Status: $($acceptance.status); round $($acceptance.round).")
        $summary.Add("- Support pass: $($acceptance.support_pass). Visual pass: $($acceptance.visual_pass).")
        if ($review) {
            $summary.Add("- Visual score: $($review.score)/10; passed: $($review.pass).")
        }
        else {
            $summary.Add('- Saved visual review is unreadable; its score and individual findings are unavailable.')
        }
        $summary.Add('')
        if ($acceptance.validation -and (Test-Path -LiteralPath $acceptance.validation)) {
            try {
                $validation = Get-Content -LiteralPath $acceptance.validation -Raw | ConvertFrom-Json
                $summary.Add('## Strict validation blockers')
                $summary.Add('')
                $summary.Add("- Overall geometry/physics pass: $($validation.pass). Support audit pass: $($validation.finite_support.pass).")
                foreach ($finding in $validation.failing) {
                    $summary.Add("- $($finding.id): $($finding.kind) $($finding.detail)")
                }
                foreach ($finding in $validation.finite_support.support_findings) {
                    $summary.Add("- Support $($finding.id): $($finding.reason)")
                }
                $summary.Add('Resolve every strict blocker from the existing geometry and evidence. Do not remove object identities, alter manifests, substitute placeholders, or weaken checks to hide a failure.')
                $summary.Add('')
            }
            catch {
                $summary.Add('- Linked strict validation file is unreadable; do not infer geometry findings from an older summary.')
                $summary.Add('')
            }
        }
        $summary.Add('## Saved visual findings')
        $summary.Add('')
        if ($review) {
            foreach ($issue in $reviewIssues) {
                $summary.Add("- $($issue.id): $($issue.issue)")
            }
        }
        else {
            $summary.Add('- Unavailable because the linked review cannot be read.')
        }
        $summary.Add('')
        if ($reviewUnavailable) {
            $summary.Add('The saved visual review is unavailable. Do not make a room or asset edit from prior summary text. Preserve Room.py and all assets; wait until the acceptance artifact is readable before making a visual repair.')
        }
        else {
            $summary.Add('Resolve only evidence-supported findings above. Keep strict geometry, support and physics checks. Compile each edit, save before a preview, and use existing captures only for unresolved details.')
        }
        $summary.Add("Author previews use a $($AuthorRenderResolutionDiv)x resolution divisor. Acceptance uses its own 8x divisor and retains all six views, fast EEVEE comparisons use 4 samples with ray tracing and shadows disabled, and validation thresholds are unchanged.")
        $temporarySummaryPath = "$resumeSummaryPath.tmp"
        Set-Content -LiteralPath $temporarySummaryPath -Value $summary -Encoding utf8
        Move-Item -LiteralPath $temporarySummaryPath -Destination $resumeSummaryPath -Force
    }
    catch {
        if (-not (Test-Path -LiteralPath $resumeSummaryPath)) {
            throw "Could not prepare the readable author checkpoint from $acceptancePath; no existing summary is available. $($_.Exception.Message)"
        }
        Write-Warning "Could not refresh the author checkpoint; preserving the existing summary. $($_.Exception.Message)"
    }
}

Push-Location $repoRoot
try {
    if ($IngestOnly) {
        $resultCode = Invoke-SupervisedPipelineCommand -Stage 'ingest' -Command @(
            $python, '-m', 'litereality_agent.cli', 'run', $Scan, '--use-dino', '--strict',
            '--through', 'ingest', '--output-root', $outputPath)
    }
    elseif ($ContinueAfterSeedApproval) {
        $null = Capture-AuthorCandidate -Stage 'before-author' -StageStatus 'checkpoint'
        $polishArgs = if ($ResumeMaterials) { @('--materials', '--quality-pass') } elseif ($Polish) { @('--polish', '--quality-pass') } else { @() }
        $through = if ($StopBeforePublication) { 'author' } else { 'publish' }
        $stage = if ($StopBeforePublication) { 'author' } else { 'author-publish' }
        $authorCommand = @(
            $python, (Join-Path $PSScriptRoot 'native_render.py'), $python, '-m',
            'litereality_agent.cli', 'run', $scenePath, '--from', 'author', '--through',
            $through, '--strict', '--author-provider', 'deepagents', '--author-profile',
            $authorProfile, '--output-root', $outputPath)
        $authorCommand += $polishArgs
        $resultCode = Invoke-SupervisedPipelineCommand -Stage $stage -Provider 'deepagents' -Renderer 'docker-blender-proxy' -Command $authorCommand
    }
    else {
        $resultCode = Invoke-SupervisedPipelineCommand -Stage 'seed' -Command @(
            $python, '-m', 'litereality_agent.cli', 'run', $Scan, '--use-dino', '--strict',
            '--through', 'seed', '--output-root', $outputPath)
    }
    if ($ContinueAfterSeedApproval) {
        $candidateStatus = if ($resultCode -eq 0) { 'completed' } else { 'failed' }
        $null = Capture-AuthorCandidate -Stage $stage -StageStatus $candidateStatus
    }
    exit $resultCode
}
finally {
    Pop-Location
}
