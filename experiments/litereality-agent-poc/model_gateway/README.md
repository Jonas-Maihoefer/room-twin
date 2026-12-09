# Model gateway (issue #29, PoC D)

A local [LiteLLM](https://github.com/BerriAI/litellm) gateway between the LiteReality-Agent
pipeline and the model providers. The pipeline only ever talks to the gateway with a **scoped
virtual key**; the real provider key stays inside the gateway container. Every request lands in
the gateway's Postgres spend log.

Status (2026-12-01): gateway with eight role aliases, live-tested text/tool/vision calls,
upstream's direct VLM calls (classify, chair-judge, completeness) routed through the gateway,
request records reconciled with the gateway spend log, a separately keyed and reconciled
reference-image stage, and a preliminary benchmark of free models. **Not done here, joint with
C (#28):** the injectable LangChain model factory and a real Deep Agents session through the
gateway. **Open:** routing the image stage through the gateway itself, and reliable fallbacks
(the free alternatives were rate-limited upstream). Model choices are provisional; final
selection belongs to #18.

Provider (since 2026-12-09): **TUDaGPT**, the TU Darmstadt AI service, for all eight roles; needs the
TU network or the TU VPN (Cisco Secure Client) on the machine running the gateway. No charge to users.
Reference images: separate stage (OpenRouter key with a 1 USD cap; Pollinations and a local model are
being evaluated). The OpenRouter text setup of 2026-12-01 is in Git history.

## Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | LiteLLM proxy + Postgres, both pinned by tag and digest, bound to `127.0.0.1:4000` |
| `litellm_config.yaml` | the eight role aliases, candidate models, fallbacks, per-role timeout/retry/token limits |
| `.env.example` | names of the secrets the gateway needs (copy to `.env`) |
| `gateway_admin.py` | health check, create a scoped virtual key, list visible models, show spend (stdlib only) |
| `smoke_test.py` | live test through the gateway: text, tool call, vision (classify), vision (agent) |
| `records.py` | request-level records (one JSON line per attempt) and cost summaries |
| `image_client.py` | reference-image stage client: OpenRouter Images API, separate key, bounded retries/fallbacks, budget, cancellation, records |
| `image_bench.py` | image-model benchmark on upstream-style evidence sheets, with provider reconciliation |
| `vlm_client.py` | provider-neutral VLM call through the gateway (role alias, virtual key, request record) |
| `install_vlm_patches.py` | routes upstream's direct VLM calls (classify, chair-judge, completeness) through `vlm_client.py` in a pinned checkout |
| `reconcile_gateway.py` | matches request records with the gateway spend log (actual model, status, tokens, cost) |
| `bench_roles.py` | preliminary benchmark of the free candidates for all roles (fixed test set, fixed scoring) |
| `tests/` | offline contract tests (no network), see *Tests* below |
| `requirements-upstream-test.txt` | light upstream deps pinned from upstream's `uv.lock`, for testing the patched modules |
| `requirements.txt` | pinned Pillow and pytest for the local scripts (`py -3.12 -m venv .venv`, then `pip install -r requirements.txt`) |
| `results/` | sanitized results of live runs (no keys, no image data) |

## Setup (each person uses their own OpenRouter key)

Requirements: Docker Desktop running, Python 3.10+.

1. Create a free account on [openrouter.ai](https://openrouter.ai) and an API key.
2. In this folder, create the secrets file. `.env` is ignored by Git, never commit it:
   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```
   - `OPENROUTER_API_KEY`: your OpenRouter key
   - `LITELLM_MASTER_KEY`: any random string starting with `sk-`, e.g.
     `"sk-" + [guid]::NewGuid().ToString("N")`
   - `POSTGRES_PASSWORD`: any password (local only). Postgres stores it on first start; if you
     change it later, run `docker compose down -v` once (this deletes the local spend log).
3. Start the gateway:
   ```powershell
   docker compose --env-file .env up -d
   ```
   The first start pulls the images and runs the database migrations (about 20 s).

## Checks

```powershell
python gateway_admin.py health       # liveliness 200, readiness {"status": "healthy", "db": "connected"}
python gateway_admin.py create-key   # writes LITELLM_VIRTUAL_KEY to .env.client (ignored by Git)
python gateway_admin.py models       # the 8 aliases + 4 fallback models
python gateway_admin.py spend        # spend, budget and rate limit of the virtual key
```

The virtual key is limited to the role aliases and their fallback models, `max_budget` 0.01 USD
and 15 requests per minute (OpenRouter's free tier allows 20). The master key is only needed
for `health` and `create-key`; the pipeline gets the virtual key from `.env.client`.

Stop: `docker compose down` (keeps the spend log) or `docker compose down -v` (deletes it).

## Role aliases (provisional, 2026-12-01)

Picked from `GET https://openrouter.ai/api/v1/models` on 2026-12-01: `:free` models, price 0
per that list. Capabilities are as the list claims them; the benchmark still has to confirm.

| Alias | Kind | Default model | Fallbacks (in order) | Timeout | Retries | max_tokens |
|---|---|---|---|---|---|---|
| `classify` | direct VLM, JSON | `nvidia/nemotron-3.5-super-vl:free`, reasoning off | gemma-4-31b, gemma-4-26b-a4b | 60 s | 1 | 1024 |
| `chair-judge` | direct VLM, JSON | same | same | 120 s | 1 | 2048 |
| `completeness` | direct VLM, JSON | same | same | 90 s | 1 | 1024 |
| `critic` (upstream `quality`) | VLM, JSON | same | same | 120 s | 1 | 2048 |
| `author`, `materials`, `refine`, `procedural` | agentic, tools + vision | `nvidia/nemotron-3.5-super-vl:free` | gemma-4-31b, particle-1 | 180 s | 1 | 8192 |

## Dry run (2026-12-01, no provider calls billed)

Run with a placeholder provider key in a separate compose project, then removed with `down -v`:

- `docker compose config`: valid. Gateway healthy after about 18 s, DB connected, 220 migrations applied.
- Virtual key created; `/v1/models` shows exactly the allowed models; `/key/info` shows spend 0.0,
  budget 0.01, rpm 15.
- A `classify` request with the placeholder key returned 401 from OpenRouter as expected.
- Neither the provider key, the master key nor the virtual key appeared in the container logs.

Findings:

1. **Fallbacks need the key's permission.** With a key limited to the 8 aliases, LiteLLM skipped
   the fallbacks ("caller is not authorized to call them"). `create-key` therefore also allows
   the 4 fallback models; after that the fallback chain ran.
2. **The spend log shows only the first attempt.** Failed requests appear with the alias'
   default model, `status: failure`, `spend: 0.0`; the fallback attempts were not separate rows.
   Request-level records (step 5) must capture attempts and fallbacks themselves, and a
   failure's `0.0` must not be read as a confirmed cost.
3. Key aliases must be unique; `create-key` appends a UTC timestamp.

## Live smoke test (2026-12-01, free models, 0 USD)

`python smoke_test.py` with the scoped virtual key, test photo
`backend/testdata/test_frames/frame_0100.jpg`. Final run (`results/smoke_2026-12-01.json`):

| Case | Alias -> model | Result | Time | Tokens (in / out) |
|---|---|---|---|---|
| text | `author` -> nemotron-3.5-super-vl:free | PASS | 4.0 s | 29 / 242 |
| tool call | `author` -> nemotron-3.5-super-vl:free | PASS, `set_object_dimensions` with correct arguments | 1.4 s | 383 / 142 |
| vision, JSON | `classify` -> nemotron, reasoning off | PASS, valid JSON (cabinet, microwave, oven) | 3.2 s | 2754 / 63 |
| vision, JSON | `author` -> nemotron, reasoning on | PASS, valid JSON | 13.9 s | 2754 / 1398 |

Cost: OpenRouter reported `usage.cost: 0` on every response; gateway spend 0.0 over 15 logged
requests (14 success, 1 failure). The gateway's `x-litellm-response-cost` header was empty, so
cost must be taken from the provider's `usage.cost`, not from that header.
About 16 OpenRouter requests were used in total for the rounds below (free daily limit: 50).

Findings from the earlier rounds (`results/smoke_2026-12-01_round2.json`, `_round3.json`):

4. **Free models get rate-limited upstream.** `google/gemma-4-31b-it:free` answered 429
   "temporarily rate-limited upstream" (shared free capacity, not our limit). The gateway fell
   back to Nemotron. Gemma is now only a fallback.
5. **Reasoning can eat the whole output budget.** Nemotron reasons before answering. With
   600 max tokens it spent all 600 on reasoning, `finish_reason: length`, empty answer. Fixes:
   reasoning off for the direct VLM roles (`reasoning: {enabled: false}`, then 33-63 tokens,
   3-4 s), and 2000-4000+ output tokens for agent roles. A `length` finish counts as failure.
6. **The failed first attempt of a fallback is invisible in the spend log** (confirmed live):
   the 429 on Gemma does not appear, only the successful Nemotron request.

Not yet tested: streaming, LangChain client, rate-limit handling beyond one 429, budget stop,
image generation (paid only, see below).

## Image generation (separate stage, paid)

Upstream sends an evidence sheet (image) plus a prompt and expects one object image back
(OpenAI `images.edit`, Gemini `generate_content` with an image part). So the model needs
**image in and image out**; text-to-image alone is not enough.

**Not through the gateway (yet).** OpenRouter serves image-only models only on its Images API
(`POST /api/v1/images`, body field `input_references` for reference images, response
`data[].b64_json` and `usage.cost`). Via the gateway's chat endpoint the request failed with 404
"image generation model and cannot be used with the chat/completions endpoint" (not billed). The
pinned LiteLLM proxy does not route to that API, so `image_bench.py` calls OpenRouter directly
with the provider key from `.env`. Routing this stage through the gateway is an open item.

### Model survey (2026-12-01)

`GET /api/v1/images/models` lists 66 image models (the general `/models` list hides most of
them), **none free**; 63 accept reference images. Exact prices per endpoint from
`GET /api/v1/images/models/<id>/endpoints`; cheapest for a 1K output with one reference image:

| Model | Price on the endpoint | Measured cost per image |
|---|---|---|
| `tencent/hy-image-v3.5-preview` | 1.6e-6 USD per output token | **0.024 USD** (15,000 image tokens) |
| `black-forest-labs/flux-3-image-klein` | 0.009 USD per 1K image | **0.009 USD** |
| `meta/muse-image` | 0.01 USD per image | **0.010 USD** |
| `bytedance-seed/seedream-5-0-flash` | 0.018 USD per image | not tested |
| `bytedance-seed/seedream-5-5` | 0.02 USD + 0.008 USD per input image | not tested |
| `google/gemini-2.5-flash-image` (upstream default) | token-priced | not tested |

Token-priced models cannot be estimated from the list: the Tencent estimate (4096 tokens,
0.007 USD) was off by 3.6x.

### Benchmark (`image_bench.py`, 2026-12-01)

Three objects from `backend/testdata/test_frames` (table, refrigerator with a microwave on top,
stool with an air fryer on top), evidence sheets in upstream's layout, upstream's prompt.
9 requests, all HTTP 200, **total 0.129 USD** (budget 1 USD). Results, thumbnails and
`comparison.jpg` in `results/image_bench_2026-12-01/`; full-size images outside Git.

| Model | Table | Refrigerator | Stool | Time | Cost/image |
|---|---|---|---|---|---|
| Tencent HY Image 3.5 preview | good | **fail: drew the microwave too** | good | 17-22 s | 0.024 USD |
| FLUX 3 Image Klein | good | good, fridge only | good | 9-10 s | 0.009 USD |
| Meta Muse Image | good | good, fridge only | good | 14-22 s | 0.010 USD |

Quality judged visually by comparing with the photos (one sample per object, so a first
indication, not a statistic). Provisional choice for the reference-image stage: **default
`black-forest-labs/flux-3-image-klein`, fallback `meta/muse-image`**; Tencent dropped (most
expensive of the three and broke the "exactly one object" rule). About 0.18 USD for a room
with 20 objects at the default.

### Image stage: separate key, request records, reconciliation (2026-12-01)

The image stage uses its own OpenRouter key `OPENROUTER_IMAGE_API_KEY` (in `.env`), created with a
credit limit on OpenRouter (here 1 USD, weekly reset), so OpenRouter itself caps it; the main key
is not used for images. `image_client.py` writes one record per attempt (`records.py`, schema
`room-twin.request-record.v1`): run/session/stage/role, scan and object, request and attempt id,
fallback flag, model, endpoint, UTC start/end and duration, HTTP status, input/output/cached/image
tokens, images generated, cost with `cost_kind` (billed/estimated/none) and `cost_status`
(known/unknown/not_billed), pricing source and date, redacted error. Unknown cost is `null` and
`unknown`, never 0; failed generations are `not_billed` (OpenRouter does not bill them).
Limits: at most `1 + max_retries` attempts per model (429/5xx/timeouts only, `Retry-After`
honoured), then the next model; a budget check before every attempt; cancellation via an event;
after a success without a provider cost the client refuses further requests.

Offline tests: 12 passed (`tests/test_image_client.py`: routing, retry/fallback bounds, network
errors, budget stop, unknown cost, cancellation, missing credentials, redaction, aggregation).

Live check (`results/image_bench_2026-12-01_records/`): one FLUX request with the image key,
HTTP 200 in 9.9 s, 4175 image tokens, record cost 0.009 USD. OpenRouter's usage counter for the
key went from 0.000 to 0.009 USD: **difference 0.0**. The Images API response carries no
provider name, so `provider` stays `null` (unknown) rather than guessed.

## Direct VLM calls routed through the gateway (2026-12-01)

### Inventory of model calls in upstream @ 28ffe1fd

| Path | Role | Kind | Status |
|---|---|---|---|
| `reconstruct/classify/classify_claude.py` (via `classification.py`) | classify | direct, Claude agent SDK | **migrated**: new `classify_gateway.py`, default provider `gateway` |
| `reconstruct/classify/classify_openai.py` | classify | direct, OpenAI SDK | kept as opt-in (`LR_CLASSIFY_PROVIDER=openai`), not exercised |
| `ingest/references/chair_type_judge.py` | chair-judge | direct, Claude agent SDK | **migrated** (`available()`, `_run_agent`) |
| `.../scripts/completeness_check.py` (subprocess of `generate.py`) | completeness | direct, Claude agent SDK | **migrated** (`_ask`) |
| `ingest/references/image_gen.py` | reference images | direct, OpenAI/Gemini images | separate paid stage: `image_client.py` (OpenRouter Images API), not yet wired into upstream |
| `agent/tools/_vlm.py` -> critic tool, `acceptance.py` | critic | runs through the agent harness | agentic path, **C (#28)**; D supplies the `critic` alias |
| `agent/providers/claude.py`, `codex.py`, `generate.py`, `batch_glb.py`, `refine_objects.py` | author, materials, refine, procedural | agentic | **C (#28)** |
| `scene_init/layout/agent.py`, `agent_loop.py`, `evidence.py` | layout | `claude -p` CLI subprocess | excluded: only reached from `scripts/capture/layout_batch.py`, not from the pipeline |
| `sanity.py`, `artifacts.py` | - | config checks / metadata that still name `claude` | not model calls; left unchanged, noted |

### How the migration works

`python install_vlm_patches.py <pinned checkout>` patches a checkout at 28ffe1fd (refuses another
commit or an already patched one, writes nothing if any block does not match). Only the model
call is replaced; prompts, JSON parsing, required-key defaults, upstream retries and the
error/fallback behaviour (classify error -> caller defaults to trellis; judge error -> embedding
clustering; completeness error -> pass with a note) remain upstream code. A small module
`litereality_agent/models/gateway_vlm.py` points at this folder's `vlm_client.py`.

One intended difference: chair-judge and classify used to let Claude open the images with a
`Read` tool; now the images are attached to the message (completeness already did this). The
prompt text is unchanged.

Configuration at run time: `LITELLM_VIRTUAL_KEY` (or `.env.client`), optional `LITELLM_BASE_URL`,
`LR_REQUEST_RECORDS`, `LR_RUN_ID`, `LR_SCAN_ID`.

### Tests

```powershell
py -3.12 -m venv .venv-upstream
.venv-upstream\Scripts\python.exe -m pip install -r requirements-upstream-test.txt
$env:LR_UPSTREAM_CHECKOUT = "C:\path	o\LiteReality-Agent"   # at 28ffe1fd
.venv-upstream\Scripts\python.exe -m pytest tests -q
```

28 passed on 2026-12-01 (12 image client, 8 VLM client, 8 patched upstream paths against a fake
gateway: message order and alias, upstream parsing/defaults, upstream retries=3 without extra
client retries, judge fallback, completeness never hard-fails, old providers selectable, missing
key). Without `LR_UPSTREAM_CHECKOUT` the 8 upstream tests are reported as skipped, not passed.

### Live run (free models, 0 USD) — `results/vlm_live_2026-12-01/`

| Path | Input | Result | Time |
|---|---|---|---|
| classify | FLUX table render, upstream `PROMPT_TEMPLATE` + `ROUTE_SCHEMA` | `procedural`, low, not organic (matches upstream's prior for tables) | 4.0 s |
| classify | FLUX refrigerator render | `procedural`, low (upstream lists fridges as procedural) | 2.3 s |
| chair-judge | two views of the same stool as Chair0/Chair1 | one type: wood, no armrests, four-leg, medium confidence | 1.5 s |
| completeness | table reference vs two other table renders (subprocess, as `generate.py` runs it) | `pass: true`, nothing missing | 5.1 s |

5 request records, all `ok`, cost 0 (known). Findings: upstream's chair-judge log line prints
"≈" and crashes on a Windows cp1252 console (`UnicodeEncodeError`; works with
`PYTHONIOENCODING=utf-8`) — an upstream Windows issue, not the patch. The record's `model` is the
alias the gateway returns; the concrete model behind it is in the gateway spend log (next step).

## Request records for gateway calls, reconciled with the spend log (2026-12-01)

Every `vlm_client.ask` record stores the provider's generation id (OpenRouter `gen-...`), which
the gateway spend log keeps as its `request_id`. `reconcile_gateway.py RECORDS.jsonl --run RUN_ID`
reads the spend log with the master key and, per record, reports the concrete model behind the
alias and whether status, tokens and cost agree; `--apply` writes `resolved_model` back into the
records. Spend-log rows no record claims are listed separately. Unknown record cost is never
compared as 0.

Live (`results/reconcile_2026-12-01/`): 3 requests (`classify`, `completeness`, `critic`, each
with real images, free), **3 of 3 matched, all fields agree**, every alias resolved to
`openrouter/nvidia/nemotron-3.5-super-vl:free`, cost 0.0 in both. Limit: inner gateway
retries/fallbacks that failed are not rows in the spend log (finding 6); the client records the
gateway's attempted_retries/attempted_fallbacks headers instead.

Offline tests now 33 (5 for reconciliation).

## Preliminary role benchmark (2026-12-01, free models, 0 USD)

`bench_roles.py`: 11 fixed cases per model on real images from `backend/testdata`, each scored
0-3 (VLM: valid JSON + required keys + expected answer; agent: tool called + arguments valid +
arguments correct), including negative cases (completeness must notice a missing microwave, the
critic must fail a render recoloured blue, chair-judge must split a stool from a table). Prompts
are upstream's (classify, completeness, critic; chair-judge adapted to attached montages).
VLM cases run with reasoning off as the aliases are configured. 44 trials, all recorded
(`results/role_bench_2026-12-01/`: `trials.csv`, `records.jsonl`, `summary.md`).

| Role | nemotron-3.5-super-vl:free | gemma-4-31b:free | gemma-4-26b-a4b:free | particle-1:free |
|---|---|---|---|---|
| classify (3 cases) | **9/9**, 3.5 s | 429 | 429 | 429 |
| chair-judge (2) | **5/6**, 1.7 s | 429 | 429 | 429 |
| completeness (2) | **6/6**, 4.1 s | 429 | 429 | 429 |
| critic (2) | **6/6**, 1.8 s | 429 | 429 | 429 |
| agent tool calls (2) | **6/6**, 2.9 s | 429 | 429 | 429 |

All 33 trials of the other three models failed with HTTP 429 "temporarily rate-limited upstream"
(shared free capacity at the provider, not our key); a probe at 18:08 UTC still failed. They are
recorded as failed trials, their quality is unknown. Nemotron's one miss: it put a stool and a
table into one "chair type" with high confidence (wood, four legs), so the judge tends to merge.
The agent cases only show tool calling and vision+tools; real agent quality needs C's harness.

**Provisional defaults: every alias on `nvidia/nemotron-3.5-super-vl:free`** (reasoning off for
the direct VLM roles, on for agent roles with 2000-4000+ output tokens). **The free fallbacks give
no real redundancy right now**: when Nemotron is rate-limited, the configured fallbacks are
likely rate-limited too. Cheapest paid vision+tool models as possible fallbacks (list prices on
2026-12-01, not tested because the text budget is 0 EUR; about 0.0001 USD per typical VLM call of
3000 input / 200 output tokens): `qwen/qwen3.7-flash` (0.03/0.13 USD per M tokens),
`z-ai/glm-5.3-flash` (0.036/0.081), `deepseek/deepseek-v4.1-flash-1017` (0.02/0.20). Final
selection belongs to #18.

## Switch to TUDaGPT (2026-12-09)

All role aliases now route to TUDaGPT (`https://tudagpt2.hrz.tu-darmstadt.de/api`, Open WebUI,
OpenAI-compatible) with `TUDAGPT_API_KEY`. Default for all eight roles:
**`hessian.ai/Mistral-Medium-3.5-128B`**, fallbacks `hessian.ai/Ministral-3-14B-Instruct-2512`, then
`gwdg/glm-5.3-flash` (second operator). TUDaGPT sends token counts but no cost; the gateway prices
these models at 0, and `reconcile_gateway.py --apply` writes that 0 into the records as
`cost_kind: estimated` (source: gateway price table), never as a billed cost.

Verified on 2026-12-09 (TU VPN connected; the gateway container reaches TUDaGPT through it):
- Smoke test through the gateway, 4/4 pass with the final defaults (`results/smoke_tudagpt_2026-12-09_final.json`):
  text, tool call with correct arguments, image JSON for `classify` and `author` (stove, cabinet).
- Patched upstream paths live (`results/vlm_live_tudagpt_2026-12-09/`, run on the earlier Qwen default):
  classify table/fridge -> procedural; chair-judge grouped two views of one stool; completeness
  failed the fridge render that lacks the microwave (`missing: microwave on top`). Reconciliation
  4/4 matched the spend log; one completeness call was answered by the Ministral fallback.
- Offline tests: 34 passed.

Findings:
- `hessian.ai/Qwen3.8-27B` intermittently rejects images with HTTP 400 "At most 0 image(s) may be
  provided in one prompt" (7 of 11 benchmark trials): some of the TU's Qwen backends have no image
  input. Not used as a default.
- `hessian.ai/Ministral-3-14B` answered every request but, on the real kitchen photo, listed objects
  that are not there (lamp, TV, desk, office chair). Kept only as a fallback.
- gwdg models hit a shared TU-wide hourly limit ("3000 of 3000") and were slow (glm-5.3-flash up to
  95 s, gwdg Qwen up to 183 s).
- The gateway spend log is written with a delay of some seconds: run the reconciliation a minute
  after the calls, otherwise recent requests show as not found.
- TUDaGPT seems to cache identical requests (repeat calls returned in 0.1 s with identical usage).

**Not tested yet** (benchmark stopped at 50 of 55 trials, `results/role_bench_tudagpt_2026-12-09_partial/`):
- answer **quality** of all five TU candidates on the fixed benchmark cases (only availability was recorded);
- `tu/qwen3.8-27b-gwdg`: 5 of 11 cases not run;
- the upstream paths and the reconciliation with the **final** Mistral-Medium default (they ran on Qwen);
- `hessian.ai/gemma-4-31B-it` (no answer within 120 s in the probe) and the gwdg models that were
  rate-limited in the probe (`qwen3.6-35b-a3b`, `qwen3.5-397b-a17b`, `qwen3-omni-30b`, `deepseek-v4.1-flash`).
