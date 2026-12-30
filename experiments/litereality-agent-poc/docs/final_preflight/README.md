# Offline Office Room restart check

Use Python 3.12 with the experiment dependencies, a disposable independent copy of the
accepted seed and its trusted private restart-inventory.json. Keep the approved copy
outside the test tree. The inventory must bind the disposable file IDs and paths after
checking every source hash. Relocate only scene.json output, final, scans and capture
source. Preserve the two baselines, reconciled layout, source snapshot and attestations.
Do not regenerate evidence or introduce a pipeline state, authoring directory or candidate.

Pin the reviewer-selected full SHA in a detached worktree. Keep the source and both
upstream checkouts on the same volume. The installer uses os.path.relpath for the
gateway and service imports. Use sibling upstream directories so both generated
relative imports should match. With all commits already available locally, set
$repo, $revision, $root (new private test directory containing run and inventory),
$upstream (clean local Git source), $python, $blender and $tool (this PR's verify.py).
Use a fresh shell with no shared environment overrides or editable upstream imports.

~~~powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true  # PowerShell 7.4+
$pin = '28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1'
git -C $repo worktree add --detach "$root/source" $revision
if ((git -C "$root/source" rev-parse HEAD) -ne $revision) { throw 'Wrong revision' }
git -C $repo worktree add --detach "$root/checks" d1e26a355eab33bcf686a28f56c9c73c1bace35e
$x = 'experiments/litereality-agent-poc'
$m = "$root/source/$x"
$s = "$root/run/output/office_room"
$v = "$s/scene_init/scene_stage/room_init/room_preview"
$env:TEMP = $env:TMP = (New-Item "$root/tmp" -ItemType Directory).FullName
$env:PYTHONDONTWRITEBYTECODE = '1'
foreach ($name in 'pin','parity') {
    git clone --no-hardlinks --no-checkout $upstream "$root/$name"
    git -C "$root/$name" checkout --detach $pin
    & $python "$m/install_upstream.py" "$root/$name"
}
$env:PYTHONPATH = "$m;$root/pin/src;$m/deepagents_harness/src"
$env:LR_UPSTREAM_REVISION = $pin
$env:LR_UPSTREAM_ROOT = "$root/pin"
$env:LR_SPATIAL_FIDELITY_ROOT = $m
$env:LR_SPATIAL_SOURCE_DIR = "$s/capture/office_room"
$env:LR_SPATIAL_EVIDENCE_DIR = "$root/run/evidence/source-snapshot/office_room"
$env:TRELLIS_MODE = 'fast'
$env:TRELLIS_BACKEND = 'modal'
if (Test-Path "$root/fresh.json") { throw 'Use an unused extraction destination' }
& $blender -b --factory-startup --disable-autoexec "$v/Room.blend" --python-exit-code 17 -P "$m/spatial_fidelity/blender_export.py" -- "$v/Room.blend" "$v/room_layout.json" "$v/manifest.json" "$root/fresh.json"
& $python $tool $s "$root/fresh.json" "$root/pin" "$root/parity"
$PSNativeCommandUseErrorActionPreference = $false
& $python "$root/checks/$x/docs/restart_preflight/check.py" $s
$seedExit = $LASTEXITCODE
& $python "$m/reliability.py" $s plan author-review
Write-Host "Seed exit $seedExit, candidate plan exit $LASTEXITCODE"
~~~

The verifier compares installed files against an independent clean install, excluding
Git metadata and Python bytecode directories. It checks the imported runner location,
parsed extraction equality (Windows line endings can differ), compiled input digests
and strict State B geometry. It cannot certify installer correctness by itself.

Require seed_current and seed_prerequisite_met, ingest and seed complete, author and
publish incomplete, selection author through publish. The old adapter exits 1 because
reconstruct is false despite all 89 matching procedural hashes. Investigate any
nonzero exit, including a missing candidate. The expected seed-only plan diagnostic
says no valid candidate or legacy authoring artifacts were found. Never select a
downstream fallback. Inspect the final launcher's migration and capture sequence,
resolved write paths, cache reader behavior and publication boundary separately.

For changed render code repeat a dedicated four-view probe, with network disabled,
read-only run and upstream mounts, private output and a unique worker directory.
Require the native device log, frame IDs, digest, valid new PNGs and clean shutdown.
The baseline relay watchdog covers 1800 seconds including compilation. The native
300 second timer begins after transfer. A 10 second stage heartbeat reports status
and does not extend the stage deadline. No provider or pipeline invocation belongs
in this procedure.
