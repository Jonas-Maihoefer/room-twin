# LiteReality upstream regression audit

## Verdict

**REMAINING REGRESSIONS** for the integrated Room Twin main snapshot relative to pinned upstream. **PR #56 introduces zero additional failing test identities** relative to Room Twin main in the measured run. This does not certify main as regression-free: 46 tests pass on pristine upstream and fail on both Room Twin main and PR #56. Environment setup explains a subset; intentional behavioral changes explain another subset; several layout, cache, console, concurrency and publication failures remain unresolved and need product-owner review before claiming a clean integration.

## Revisions and environment

| Environment | Source |
|---|---|
| A | LiteReality-Agent `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`, pristine |
| B | Same upstream plus Room Twin main `680721b65ce59fc06b15731264aab72d7478ef08` via `experiments/litereality-agent-poc/scripts/install_upstream.py` |
| C | Same upstream plus PR #56 snapshot `3f819b80b7a4462709befacb93690fc3d39c6558` via its installer |
| D | C replay checkout; no correction patch was applied, so D currently reproduces C |

All runs used Debian 13, CPython 3.12.16, uv 0.13.13, the upstream frozen lock (`uv sync --frozen --group dev`), and the same editable `deepagents_harness[test]` optional package. The harness resolved identical dependencies across the four containers. Runtime libraries included `libxcb1`, `libgl1`, `libglib2.0-0t64`, `libgomp1`, and Git. No Blender executable or live model credentials were supplied. Offline pytest command in each container was:

```sh
/opt/rt-regression-env/bin/python -m pytest -q --tb=short \
  --junitxml=/audit/results/<environment>-upstream-final.xml \
  -m 'not slow and not integration'
```

The saved XML and exact comparison are in the private run directory `.regression/results/`; generated logs and checkouts are intentionally excluded from the commit. Rebuild steps: clone the exact upstream SHA four times, install the same upstream frozen lock and harness test extra in each environment, install main into B and PR #56 into C/D with `install_upstream.py`, run the command above in each checkout, then invoke `compare_pytest.py --a A.xml --b B.xml --c C.xml --d D.xml --json comparison.json --summary comparison.md`. This workstation cannot launch a Python runtime directly; Docker was used to provide the common Linux runtime. A first run without the optional harness extra had seven collection errors in integrated environments and was discarded. A first pristine run without Git had one smoke-test failure and was also discarded.

## Counts and identity sets

| Environment | Passed | Failed | Skipped | XFailed | XPassed | Errors/collection errors | Not collected |
|---|---:|---:|---:|---:|---:|---:|---:|
| A pristine | 763 | 3 | 2 | 0 | 0 | 0 | 10 deselected by marker |
| B main | 717 | 49 | 2 | 0 | 0 | 0 | 10 deselected by marker |
| C PR #56 | 717 | 49 | 2 | 0 | 0 | 0 | 10 deselected by marker |
| D correction replay | 717 | 49 | 2 | 0 | 0 | 0 | 10 deselected by marker |

The 3 pristine failures persist in all integrated suites: `tests.test_agent_providers::test_claude_session_matches_the_pre_refactor_shape`, `tests.test_agent_providers::test_stdio_bridge_matches_the_registry`, and `tests.test_capability_tools::test_capability_server_exposes_prefixed_names`. They fail in the Claude SDK/MCP in-process server bridge (`Server` lacks `list_tools`, or the stdio connection closes) with the shared resolved MCP dependency. They are pre-existing in this controlled environment, not integration regressions.

Before interpreting the delta, PR #56 changed exactly these paths relative to its main base: `experiments/litereality-agent-poc/RELIABILITY.md`, `install_upstream.py`, `model_gateway/vlm_client.py`, `pipeline_inspector/artifacts.py`, `pipeline_inspector/tests/test_artifacts.py`, `publish_candidate.py`, `reliability.py`, `review_candidate.py`, `run_pipeline.ps1`, `runtime.py`, `tests/test_publish_candidate.py`, `tests/test_reliability.py`, `tests/test_review_candidate.py`, `tests/test_runtime.py`, and `tests/test_upstream_integration.py`. All remained read-only during this audit.

Newly failing on Room Twin main (and therefore present in C and D):

```text
tests.test_agent_providers::test_settings_roles_inherit_the_global_provider
tests.test_architecture::test_layer_imports_only_point_inward
tests.test_console::test_a_half_written_object_does_not_count_as_built
tests.test_console::test_built_count_recognises_both_glb_layouts
tests.test_console::test_polish_reuses_a_recorded_run
tests.test_image_gen_backoff::test_backoff_is_capped
tests.test_image_gen_backoff::test_default_pool_covers_a_normal_room_in_one_wave
tests.test_image_gen_backoff::test_empty_balance_fails_on_the_first_attempt
tests.test_image_gen_backoff::test_no_sleep_after_the_final_attempt
tests.test_image_gen_backoff::test_pool_never_exceeds_the_batch
tests.test_image_gen_backoff::test_rate_limit_backoff_grows
tests.test_image_gen_backoff::test_rate_limit_waits_far_longer_than_a_transient_error
tests.test_image_gen_backoff::test_retry_after_is_capped_too
tests.test_image_gen_backoff::test_server_retry_after_is_honoured[headers0-30.5]
tests.test_image_gen_backoff::test_server_retry_after_is_honoured[headers1-45.5]
tests.test_image_gen_backoff::test_server_retry_after_is_honoured[headers2-20.0]
tests.test_layout_batch::test_agent_stream_is_saved_and_result_reaches_parser
tests.test_layout_converge::test_agent_can_improve_same_error_then_retry_to_zero
tests.test_layout_converge::test_no_progress_stops_without_claiming_success
tests.test_layout_converge::test_rejected_proposal_feedback_reaches_next_round
tests.test_layout_validation::test_cached_ingest_is_rechecked_after_geometry_changes
tests.test_main_ingest_dino::test_main_entry_reaches_layout_agent_and_modal[None-run]
tests.test_main_ingest_dino::test_main_entry_reaches_layout_agent_and_modal[None-stage]
tests.test_main_ingest_dino::test_main_entry_reaches_layout_agent_and_modal[dino_unavailable-run]
tests.test_main_ingest_dino::test_main_entry_reaches_layout_agent_and_modal[dino_unavailable-stage]
tests.test_main_ingest_dino::test_main_entry_reaches_layout_agent_and_modal[unresolved-run]
tests.test_main_ingest_dino::test_main_entry_reaches_layout_agent_and_modal[unresolved-stage]
tests.test_modal_trellis::test_registry_falls_back_to_local_trellis_without_a_profile
tests.test_modal_trellis::test_registry_never_implicitly_runs_trellis_locally
tests.test_modal_trellis::test_registry_prefers_modal_when_only_a_profile_is_set
tests.test_modal_trellis::test_registry_selects_modal_trellis
tests.test_module_paths::test_chair_repair_uses_hosted_trellis_when_configured
tests.test_module_paths::test_reconstruct_resolves_python_from_canonical_repo_root
tests.test_pipeline_runner::test_completed_stage_is_reused_when_artifacts_remain
tests.test_pipeline_runner::test_enabling_dino_invalidates_cached_ingest_and_consumers
tests.test_pipeline_runner::test_failed_prerequisite_is_not_resurrected_by_leftover_files
tests.test_pipeline_runner::test_force_is_forwarded_to_stage_and_invalidates_dependents
tests.test_pipeline_runner::test_optional_failure_does_not_stop_later_stages
tests.test_pipeline_runner::test_rebuilt_stale_input_invalidates_downstream_cache
tests.test_pipeline_runner::test_single_stage_discovers_existing_prerequisite_artifacts
tests.test_pipeline_runner::test_stage_receives_context_settings_without_leaking_environment
tests.test_pipeline_runner::test_strict_promotes_optional_failure_and_stops
tests.test_procedural_concurrency::test_qc_gates_do_not_block_other_jobs
tests.test_publish::test_complete_requires_fresh_acceptance
tests.test_support_first_acceptance::test_default_authoring_roles_are_pinned_to_gpt6
tests.test_support_first_acceptance::test_visual_critic_routes_through_quality_without_fallback
```

Newly failing specifically on PR #56 versus B: **none**. Previously failing but passing after integration: **none**. Added integration tests and tests no longer collected: **none** in the JUnit identity comparison. Skips and expected-failure statuses were unchanged. D currently contains no proposed fixes; its set is exactly C's set.

## Root-cause assessment

| Group | Tests | Finding and severity | Action |
|---|---|---|---|
| Explicit provider-role defaults | `test_settings_roles_inherit_the_global_provider`, `test_default_authoring_roles_are_pinned_to_gpt6` | Room Twin intentionally pins authoring roles to DeepAgents in configuration instead of inheriting the generic upstream provider. Existing Room Twin role override tests pass. Stale upstream expectations; low. | Keep behavior and add/retain explicit role-resolution coverage. |
| Provider-dependent runner and ingest fixtures | all 6 `test_main_ingest_dino` variants and 9 `test_pipeline_runner` cases | Fail before their fake stage assertions because Room Twin requires at least one configured TUDA key and probes configured model availability. A dummy key caused local provider discovery attempts and was stopped; do not use dummy values as an offline workaround. Fixture is incomplete for Room Twin. No safe fixture adaptation was verified. | Adapt tests to stub local availability checks and key selection, then rerun offline. |
| Image generation migration | all 11 `test_image_gen_backoff` cases | Room Twin replaces upstream OpenAI/Gemini generator with OpenRouter FLUX, uses a fixed two-worker pool, and leaves some legacy retry-helper tests referring to removed constants. Expectations test the superseded provider path. Two tests also use invalid image bytes for the new image decoder. Integration-specific API mismatch; medium if a legacy helper remains callable. | Add focused tests for the active OpenRouter provider, worker cap, and response validation. Remove or restore compatibility for dead public retry helpers only after call-site review. |
| TRELLIS policy and repair fixtures | all 4 `test_modal_trellis`, `test_chair_repair_uses_hosted_trellis_when_configured` | Room Twin routes through `TrellisRouterService` and disallows implicit local execution; upstream tests expect local fallback and concrete `ModalTrellisService`. The repair test also has a stale lambda signature. Intentional service selection / obsolete fixtures; medium. | Retain router-selection tests for local-disabled and configured remote cases; update fixture to the router protocol. |
| Python path fixture | `test_reconstruct_resolves_python_from_canonical_repo_root` | Our isolated env lives at `/opt/rt-regression-env`; upstream test expects `<checkout>/.venv/bin/python`. This test is environment-dependent, not a product defect. A proposed symlink adjustment was not validated in a completed rerun. | Use the same checkout-local venv path in all environments or explicitly configure the test. |
| Architecture layer check | `test_layer_imports_only_point_inward` | The added `agent/tools/_vlm.py` imports `agent -> models`, violating the upstream inward-layer policy. Integration-specific architecture violation; medium. | Move shared model dependency behind a lower-layer interface or explicitly revise/cover the dependency direction policy. |
| Console build/polish discovery | 3 `test_console` cases | `_built_count` no longer recognizes upstream fixture GLB locations; polish result does not provide legacy `reused` field. Could be stale fixture paths or an actual console regression. Evidence is insufficient to dismiss as intentional; medium. | Compare actual artifact layout and adjust producer/consumer or fixture with real integration artifacts. |
| Layout proposal and ingest cache | 5 `test_layout_*` cases | New reviewer failure path, proposal validation/convergence behavior and geometry invalidation differ from upstream. These touch spatial fidelity and cache validity, so they may affect reconstructed scene correctness. Current evidence cannot prove all are intentional. High until resolved. | Re-run with Room Twin layout fixtures; inspect validation/cache invalidation before merging integration changes. |
| Procedural concurrency | `test_qc_gates_do_not_block_other_jobs` | Both jobs fail rather than progress; the abbreviated trace does not establish whether this is a fixture-only missing runtime or shared-state defect. Medium. | Run alone and in suite with full traceback and inspect gate task state. |
| Publication freshness | `test_complete_requires_fresh_acceptance` | Fresh-acceptance completion predicate returns false for the upstream fixture. This could be the intentional acceptance gate, but is a publication contract change requiring fixture and producer audit. High until explained against candidate-bound acceptance requirements. | Validate with generated acceptance metadata and retain a regression proving stale acceptance is rejected and fresh acceptance is accepted. |
| Visual critic input fixture | `test_visual_critic_routes_through_quality_without_fallback` | Test references absent `/tmp/image.png`; environmental fixture issue. | Create a valid local image fixture and keep provider call stubbed. |

No PR #56-specific test failure or confirmed M1 production defect was found. This audit does not certify the M1 recovery behavior; the four full-suite node-ID comparison cannot establish candidate recovery correctness. A confirmed PR #56 failure should block merging; current evidence gives no such failure, but unresolved integration-main layout/cache/publication and architecture failures should block a claim of regression-free status.

## Fixes, proposals, and limitations

Committed compatibility fixes: **none**. Supplemental patches: **none**. D was an unmodified C replay, not a corrected build. The only regression infrastructure committed here is the JUnit identity comparison and its unit tests. That is deliberate: the candidate high-risk failures need an evidence-based fix in the recovery or layout ownership areas, and changes there were prohibited for this audit. No source production changes were made.

The initial environment correction (identical harness extra and system libraries) restored comparable collection and execution. Follow-up running provider-dependent tests with dummy TUDA credentials showed the integrations invoke provider availability discovery and fail for all configured model candidates. That attempt was stopped; no valid provider call was made with user credentials. The first 15 key-gated tests therefore remain unresolved due to unavailable safe offline stubs.

The machine-readable identity matrix with saved failure details is [comparison.json](comparison.json). It is generated by the committed comparison script from the four JUnit XML files. The temporary upstream checkouts and raw XML are not committed.

## Branch and integration order

Branch: `codex/upstream-regression-audit`, based on PR #56 commit `3f819b80b7a4462709befacb93690fc3d39c6558`.

Changed files: `experiments/litereality-agent-poc/diagnostics/regression/compare_pytest.py`, `experiments/litereality-agent-poc/diagnostics/regression/test_compare_pytest.py`, this report, and `experiments/litereality-agent-poc/docs/regression/comparison.json`.

Recommended consolidation order:

1. Keep PR #56's current result separate: no additional failures observed versus main.
2. Resolve high-risk layout/cache and fresh-acceptance test behavior against the intended Room Twin contracts.
3. Address the architecture import dependency and console artifact discovery.
4. Adapt provider/TRELLIS/image-generation fixtures to the explicit Room Twin behavior without enabling live providers.
5. Re-run all four immutable snapshots in equivalent environments and compare node identities again.

