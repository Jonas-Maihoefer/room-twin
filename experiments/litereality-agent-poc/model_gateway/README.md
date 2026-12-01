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
| `classify` | direct VLM, JSON | `google/gemma-4-31b-it:free` | nemotron-3.5-super-vl, gemma-4-26b-a4b | 60 s | 1 | 1024 |
| `chair-judge` | direct VLM, JSON | `google/gemma-4-31b-it:free` | same | 120 s | 1 | 2048 |
| `completeness` | direct VLM, JSON | `google/gemma-4-31b-it:free` | same | 90 s | 1 | 1024 |
| `critic` (upstream `quality`) | VLM, JSON | `google/gemma-4-31b-it:free` | same | 120 s | 1 | 2048 |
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

Not yet tested: a real request (needs a real key), streaming, tool calls, vision, rate-limit
behaviour (429) and the budget stop.
