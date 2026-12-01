# Model gateway (issue #29, PoC D)

A local [LiteLLM](https://github.com/BerriAI/litellm) gateway between the LiteReality-Agent
pipeline and the model providers. The pipeline only ever talks to the gateway with a **scoped
virtual key**; the real provider key stays inside the gateway container. Every request lands in
the gateway's Postgres spend log.

Status: **step 2 of #29**, the gateway itself. The model factory for C (#28), request records,
the migration of direct VLM calls and the benchmark come next. Model choices are
**provisional and not benchmarked** (see `litellm_config.yaml`).

Budget policy for now: **free OpenRouter models only, 0 EUR**, no reference-image generation.

## Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | LiteLLM proxy + Postgres, both pinned by tag and digest, bound to `127.0.0.1:4000` |
| `litellm_config.yaml` | the eight role aliases, candidate models, fallbacks, per-role timeout/retry/token limits |
| `.env.example` | names of the secrets the gateway needs (copy to `.env`) |
| `gateway_admin.py` | health check, create a scoped virtual key, list visible models, show spend (stdlib only) |
| `smoke_test.py` | live test through the gateway: text, tool call, vision (classify), vision (agent) |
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

## Image generation (separate stage, not configured yet)

Upstream sends an evidence sheet (image) plus a prompt and expects one object image back
(OpenAI `images.edit`, Gemini `generate_content` with an image part). So the model needs
**image in and image out**; text-to-image alone is not enough. On 2026-12-01 OpenRouter listed
69 image-output models (`GET /api/v1/models?output_modalities=image`; the default list hides
most of them) and **none is free**. Cheapest candidates with image input, by list price:
`tencent/hy-image-v3.5-preview` (1.60 USD per M image tokens), `black-forest-labs/flux-3-image-klein`
(1.92), `meta/muse-image` (2.40); upstream's Gemini default `google/gemini-2.5-flash-image`
costs 30 USD per M output tokens. Per-image cost is still an estimate until a real request
returns its usage. Needs a budget decision before testing.
