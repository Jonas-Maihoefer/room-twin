# Office Room independent offline verification

**BLOCKED** on the tested revisions. The accepted seed is still a viable reference. No reconstruction, rendering, service startup, provider access, live review, repair, acceptance or publication took place. All write probes target temporary synthetic trees.

## Evidence and scope

- Verified remote main `bb8b4f038627cdfc8ad000ce1202d57164f1f0cd` includes the reliability work reviewed in #56. Test payload `21c75f3fa1e90c1a83877bd1ba07dd25ab42a0c4`.
- Detached #65 `5cf41c88f23f51ecfa23d190f97ecc51e292d39a` supplies the recorder, GLB reader and comparator changes. #66 `d1e26a355eab33bcf686a28f56c9c73c1bace35e` supplied restart findings only. No private restart tree was used.
- Separate installed adapter at upstream HEAD `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`, layout v3 stage SHA-256 `35ff4eac0faa7319ae0cbe5754980e744bcd8e0a31e66c4d24ea922a3b6b4a58`. The stage digest identifies local patches. HEAD alone cannot do that.
- No pushed `codex/final-pipeline-integration` was available at verification time. No integration SHA tested. This PR targets main as a draft. It requires the integrated diagnostics before full collection and intentionally exposes failures.

| Independent checks | Main pass / fail | #65 pass / fail |
| --- | --- | --- |
| Strict geometry, layout, identity and GLB | 22 / 8, GLB excluded | 29 / 2 |
| Procedural checkpoints, recovery, publication guard and containment | 11 / 1 | 11 / 1 |
| Real recorder, manual boundary calls | unavailable | 2 / 0 |
| Total | 33 / 9 | 42 / 3 |

Installed v3 predicate separately returned **1 pass / 3 failures**. No skips or expected-failure marks hide failing cases. Initial shared pytest temporary-directory setup failed across execution accounts. Fresh unique base directories resolved it.

### Findings and release decisions

| Priority | Reproducer and observed behavior | Required disposition |
| --- | --- | --- |
| P0 | `test_shared_lock_cannot_modify_historical_bytes`. A relocated scene contains a hard link from .reliability/run.lock to a separate synthetic historical lock. `runtime.py RunLock.acquire` opens and truncates it in place, replacing the original with new PID and run ID metadata. The launcher checks the scene root for reparse points, which cannot detect this. | Refuse the unsafe lock or isolate it safely before mutation. Verify independent writable file identities in the actual private tree. No evidence that this happened historically. |
| P0 | `test_two_distinct_objects_claim_one_source`. With two distinct object keys and no baseline UUIDs, a candidate claiming one UUID twice passes strict comparison. `spatial_fidelity/core.py _snapshot_evidence` checks IDs and `compare` checks changes only against known UUIDs. | Reject conflicting explicit source claims while allowing absent optional IDs. All seven historical B objects lack UUIDs. No duplicate claim was observed in the later author evidence. |
| P0 | `test_substitution_with_matching_basename`. Layout uses wrong/item.glb assigned to Seat as Desk. A later right/item.glb assigned to Desk suppresses the mismatch. Reversing the manifest exposes it. `core.py from_room_layout` indexes by basename. | Reject ambiguous or contradictory mappings in both orders. This proves an adapter false negative. Full publication bypass was not tested. |
| P0 on main, fixed in #65 | Changing explicit ID, source UUID or up axis passed on main. Duplicate rows and two alias orders retained one ambiguous measurement. | All six fail-open or ambiguous behaviors were eliminated in #65. Preserve these results in integration. |
| P1 | `adapter_probe.py` stamps an unchanged checkpoint, then mutates one file. Only objects.pkl invalidates v3. walls.pkl, wall_holes.pkl and floor.pkl still return current. See `install_upstream.py _install_layout_checkpoint_policy`. | Verify the installed replacement and seed compatibility. This predicate alone does not demonstrate final acceptance. |
| P1, critical to diagnosis | #65 requires explicit calls. The observed installed `author.run` dispatches modules and then `acceptance.finish`. A saved final preview cannot establish what a rejected edit did before restoration. | Verify automatic capture on the pushed candidate, including the inner proposal boundaries below. |
| P2 | Path-bound procedural references safely miss after relocation with a new reference. | Recompute when required. Portable reuse can wait. |

Other passing controls cover matching checkpoints, GLB, Python recipe, texture, preview and reference changes, corrupt checkpoint JSON, altered candidate identity and blob, review rejection, missing review, interrupted newest candidate, changed scene source, explicit rollback, retained rejection reason and publication marker/byte checks. Concurrent temporary roots reuse a candidate name with distinct recipes. Atomic restore breaks a hard link without changing the source. External capture is refused. A legacy absolute scene field stays inert in registry operations. These tests do not certify every upstream writer. The synthetic accepted pointer tests preservation only. Actual State B is a separate spatial baseline.

## Spatial measurements and historical evidence

Strict limits came from Policy.strict(). At 99%, 100% and 101% the expected outcomes were pass, pass and fail for 5 mm horizontal, vertical and endpoint displacement, 0.5% dimension change, 0.25 degree rotation and 150 mm attachment clearance. A 37-degree desk moves by (-0.6d, 0.8d), giving distance d. Width 2(1-d) gives relative change -d. Face clearance subtracts 400 mm half-depth and 50 mm half-wall thickness. A 200 mm floor plus 40 mm sill plus half a 2 m door gives 1.24 m. The direct GLB node/primitive reader measured a 21 mm parent translation in world bounds. No new Blender extraction or binary round trip was performed.

The read-only script independently serialized and hashed the unsigned reconciled baseline, then checked recorded hashes of each blend, layout and manifest before strict comparison of saved evaluated snapshots. B matched `58b3aea22386a8872f8764e2da0c420030b65d37d83bf86db583c4d33f99cac2`. Seed blend `0e4b62c6ce0d` passed with zero blockers. Twelve downstream observations represent nine distinct blend hashes. Labels below are shortened backup names, not an asserted timeline.

| Evidence | Blend SHA-256 prefixes | Blockers per observation |
| --- | --- | --- |
| Full copy, run-named backup, selected checkpoint | 6fc985f47291 | 40 |
| Author provider 404, author3 before materials, authored room before materials retry | 158a6457ecc5, 061d37aa6cfc, 734e894e7ed3 | 40 |
| Materials attempt and partial run | 6a36c973e56a | 43 |
| Materials continuation 01 | missing compiled evidence | unknown |
| Materials continuation 02 and selector failure | dc6c4659b348, 230d7c6eb76c | 40 |
| Partial QC and later author preview | 80be5ae0b131, 78f83ed28805 | 40 |

The 40 include nine shear, nine wall endpoint, nine wall thickness, three horizontal, two sill and two wall-offset findings plus one each for invalid floor polygon, vertical position, dimension, floor elevation, ceiling elevation and floor surface. The 43 include three additional shear findings. Counts are rule violations, not unique objects. A backup labeled before materials already shows the problem. Neither labels nor equivalent counts prove ancestry. The first corrupting edit between clean seed and failed observations remains unknown.

## Capture coverage and remaining gates

Every row needs the run, attempt and candidate identity, actual parent, previous snapshot digest, immutable B fingerprint and SHA-256 of every contributing input and output listed. Compare to B and the actual predecessor separately. Before B exists retain the source and defer B comparison. Preserve rejected bytes, decision and reason before rollback. For extraction failure retain available bytes, hashes and error, explicitly mark the missing measurement and interval, and leave the last valid predecessor intact. A diagnostic pass cannot promote a candidate.

| Production boundary | Inputs → outputs to retain and hash | Parent and previous comparison | Rejection or gap |
| --- | --- | --- | --- |
| Scene init layout stage | extracted, pre-layout, objects, walls, holes, floor, baseline → report maps, accepted shell, reconciled JSON | source → invocation → raw proposal → repaired → final | retain rejected maps, flag unavailable architecture |
| Seed and author entry | B, seed Room.py and dependencies → layout, manifest, blend, compiled evidence, GLB and working copy | B → verified seed → copied input | missing copy or stale binding breaks attribution |
| Author entrypoint | working recipe and assets → each saved edit and compiled preview | seed copy or last retained edit → proposal | retain failed budget exit and pre-restore recipe |
| refine_objects | room, object inputs and parent matrices → refined assets, recipe and evaluated preview | actual author result → each object attempt | preserve failed child and parent state |
| materials | room, textures and dependencies → proposed recipe, assets and preview | actual input, including skipped refinement → proposal | record before discard, sibling uses restored parent |
| quality and acceptance.finish | current room → QC edits, compiled preview, review pairs, decision and strict validation | retained materials or author → QC → reviewed candidate | bind negative review and extraction errors to that attempt |
| runtime recovery and review_candidate | manifest, blobs, working tree → pre-restore checkpoint, restored room and retry | selected verified candidate → restored bytes → retry | retain interrupted branch separately |
| publish_candidate and room_qc.publish | explicit accepted scene → compiled blend, GLB and publication lineage | accepted ID → exported descendant | retain failed export, no success from observations |

**Executed at recorder level only.** Repeated stage names use distinct attempts. Seed and +3 mm pass. A +12 mm proposal first reports a new blocker with a 9 mm predecessor delta. After a corrupt input the sibling at -1 mm measures 4 mm from the retained +3 mm parent. The rejected snapshot survives source overwrite and output reuse is refused. Missing geometry has no zero measurement. Different valid B chains cannot be joined. The caller selected the predecessor, marked the gap and chose output names. Automatic selection, capture timing, raw artifact retention, subprocess interruption and unchanged acceptance with hooks enabled remain unverified. Run these scenarios through the published hooks offline before recommending restart. Verify a fresh independent runtime preflight against the same SHA and unchanged B.

## Repeat in PowerShell

From a repository root with this test commit available, use the installed offline Python environment. For #65 use the pinned SHA below. For integration replace the first assignment with the fetch block that follows. The disposable checkout receives only the tests. The adapter probe is separate because its result belongs to the installed upstream tree. Supply an independently installed pinned adapter matching the integration revision for that run. Never point it at a restart tree.

```powershell
$sha = '5cf41c88f23f51ecfa23d190f97ecc51e292d39a'
$tests = '21c75f3fa1e90c1a83877bd1ba07dd25ab42a0c4'
$py = "$env:TEMP/room-twin-m1-venv-20261228/Scripts/python.exe"
$up = "$env:TEMP/room-twin-m1-upstream-20261228" # historical v3 probe only
$d = 'experiments/litereality-agent-poc'
$suite = 'tests/final_spatial_verification'
$work = "$env:TEMP/rt-c-$([guid]::NewGuid())"
git worktree add --detach $work $sha
if ($LASTEXITCODE) { throw 'Worktree creation failed' }
git -C $work restore --source=$tests --worktree -- "$d/$suite"
if ($LASTEXITCODE) { throw 'Test overlay failed' }
Set-Location "$work/$d"
git rev-parse HEAD
$env:PYTHONPATH = "$PWD"
& $py -B -m pytest -p no:cacheprovider --confcutdir=$suite --basetemp="$env:TEMP/c-$([guid]::NewGuid())" -q $suite
$coreStatus = $LASTEXITCODE
if ((git -C $up rev-parse HEAD) -ne '28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1') { throw 'Wrong upstream' }
Get-FileHash "$up/src/litereality_agent/pipeline/scene_init/layout/stage.py"
$env:PYTHONPATH = "$PWD;$up/src"
& $py -B -m pytest -p no:cacheprovider --confcutdir=$suite --basetemp="$env:TEMP/c-$([guid]::NewGuid())" -q "$suite/adapter_probe.py"
if ($coreStatus -or $LASTEXITCODE) { throw 'Independent verification failed' }
```

Integration pin, once pushed, and independent adapter path override after assigning $up above.

```powershell
git fetch origin refs/heads/codex/final-pipeline-integration
if ($LASTEXITCODE) { throw 'Integration unavailable' }
$sha = git rev-parse FETCH_HEAD
Write-Output $sha
# Replace the historical $up assignment with this line
$up = (Resolve-Path $env:LITEREALITY_UPSTREAM_CHECKOUT).Path
```

For the older main comparison use the main SHA above and replace the core pytest selection with the following. Omit the separate adapter run when comparing only repository code.

```powershell
& $py -B -m pytest -p no:cacheprovider --confcutdir=$suite --basetemp="$env:TEMP/c-$([guid]::NewGuid())" -q "$suite/test_geometry.py" "$suite/test_reuse.py" -k 'not parent_translation'
```

Optional private read-only history command from the #65 experiment directory.

```powershell
$env:PYTHONPATH = "$PWD"
$repo = "$HOME/code-repos/room-twin"
& $py -B "$suite/history.py" "$repo/$d/runs/office-room-supervised-20261214-01/output/office_room" "$repo/.office-room-checkpoint-backup"
```
