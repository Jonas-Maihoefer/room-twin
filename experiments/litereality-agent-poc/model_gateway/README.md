# LiteReality model gateway

TUDA GPT text, vision and reference-image generation keep their separate routes; reference images
continue to use OpenRouter FLUX. The pipeline uses a scoped LiteLLM virtual key. Numbered
`TUDAGPT2_API_KEY_1..3` values are read only by the private `tuda-router` service and never reach
LiteLLM's model clients or Deep Agents. The old `TUDAGPT2_API_KEY` is used only when no numbered
key is set. Duplicate values are collapsed. `OPENROUTER_API_KEY` remains in the reference image
client and is never sent to LiteLLM.

## Model routing

| Alias / workload | Provider model |
|---|---|
| `coding`, `author`, `materials`, `refine`, `procedural` agent sessions | Model locked once per run by `TUDAGPT2_AGENT_MODEL`; default `auto` probes the ordered registry in `resilience.py` |
| `vision`, `vision-multi`, `classify`, `chair-judge`, `completeness`, direct visual critic calls | `gwdg/qwen3.5-397b-a17b` |
| `reference-image` | `black-forest-labs/flux-3-image-klein` via OpenRouter Images API |

Agent sessions use the coding model and call the explicit `analyze_images` tool for Qwen findings.
Image bytes never enter the coding model history. The `Read` tool returns guidance for image paths;
the visual tool applies the same `PathPolicy` roots and returns only text to DeepSeek. Image count
selects the `vision` alias for one image and `vision-multi` for two or more images. Both aliases
target Qwen3.5-397B. Each source image is attached individually, with its original ordering, label,
MIME type, and resolution. A live test returned distinct descriptions for the supplied Room Twin
scan and FLUX table reference. A 4,096-token output cap truncated that response; both vision aliases
therefore allow 8,192 output tokens. No provider or model fallbacks are configured.

## Setup

## Quota handling and model selection

`tuda-router` uses numbered credentials in numerical order and shares cooldown/unusable state among
concurrent gateway requests. It retries the same request only after an upstream 429 that identifies
an API-key scope and an hourly/quota exhaustion message. It does not rotate on a user, account or
organization quota, an unscoped hourly error, a short-window rate limit, or a local LiteLLM
rejection. GWDG documents separate API-key, user-account and organization gates; the smallest
applicable limit wins, and `x-ratelimit-scope` identifies the gate that rejected a request. The
observed “user hourly request limit” is shared by keys and must be waited out. [GWDG request-limit
documentation](https://docs.ai.gwdg.de/en/user/basics/request/).

An upstream request is replayed only after a complete rejected HTTP response, before any response
bytes are returned. Network timeouts are treated as ambiguous and are never replayed. 503 and
short-term 429 responses receive at most two bounded retries. Provider retry/reset information is
used; long waits are returned to the caller. Credentials are never included in router logs. A
separate durable router `requests.jsonl` in the Compose volume records model, run/session/stage,
credential alias, status category, retry count, reset time and duration without prompts or secrets;
LiteLLM and application request ledgers continue to hold token usage.

At the start of each pipeline run, `TUDAGPT2_AGENT_MODEL=auto` probes the ordered registry in
`resilience.py` through the local LiteLLM gateway. A model must return final text containing the
correct answer `4`; reasoning-only and length-truncated responses fail. An explicit valid TUDA model
outside the preference list is registered through LiteLLM's management API and added to the scoped
key. The selected ID and probe
outcomes are saved in `.litereality/model-selection.json` and pipeline state before stages begin.
Resume reuses that ID. A second tool-call probe checks the Deep Agents/LiteLLM path. Probe timeout
defaults to 100 seconds and is a wall-clock deadline.

Changing `TUDAGPT2_AGENT_MODEL` to an explicit different ID intentionally re-probes and updates the
saved run lock. Existing stage checkpoints and agent artifacts may have been produced by the prior
model; start a fresh run when those outputs must not be mixed.

The selected model changes only coding-agent sessions routed through Deep Agents (author,
materials, quality, refine, procedural and layout). Qwen visual review, FLUX image generation,
DINO and TRELLIS.2 keep their independent model settings.

Use the existing `experiments/litereality-agent-poc/.env`. Add the variable names from
`../.env.example` if they are missing, keeping existing keys in place. Provider credentials are
`TUDAGPT2_API_KEY_1..3` and `OPENROUTER_API_KEY`; the legacy single TUDA key remains supported.
Set `TUDAGPT2_AGENT_MODEL=auto` for a fresh ordered selection, or an exact registered TUDA model ID
for explicit selection. Initialize local-only Postgres and
LiteLLM admin secrets once; the command appends only missing settings and does not print values.

From this directory, in PowerShell:

```powershell
py -3.12 ..\model_gateway\gateway_admin.py init-secrets --env ..\.env
docker compose --env-file ..\.env up -d
py -3.12 ..\model_gateway\gateway_admin.py health --env ..\.env
py -3.12 ..\model_gateway\gateway_admin.py create-key --env ..\.env
py -3.12 ..\model_gateway\gateway_admin.py update-limits --env ..\.env
py -3.12 ..\model_gateway\gateway_admin.py models --env ..\.env
```

`create-key` stores a scoped virtual key in the ignored `model_gateway/.env.client`. Defaults are no
monetary budget, 30 requests per minute, no virtual-key TPM cap, and four concurrent requests. Pass
`--tpm N` only when an explicit local cap is needed. The key RPM and concurrency limits are local
LiteLLM controls; they do not establish TUDA GPT provider limits or shared-account quotas.
`update-limits` also migrates an existing key: it adds `vision-multi`, removes the obsolete TUDA
dollar cap, explicitly clears any previously configured TPM limit, and verifies the effective key
configuration through `/key/info`. Pass `--tpm N` to retain or set an explicit local TPM cap. The
no-budget policy is specific to student access through TUDA GPT. OpenRouter image generation retains
its separate $2 estimate budget. LiteLLM retries are disabled; the coding client uses a bounded
retry count, while the VLM client honors `Retry-After` and provider-supplied retry delays. Retry
exhaustion remains visible in request records. TUDA provider rate limits and shared-account quotas
are separate from LiteLLM key and deployment limits; their current values are unknown here and
must be taken from provider documentation or observed error responses. Do not probe them with load
tests or retry indefinitely against an exhausted quota.

Install the pinned upstream and project integrations from the repository root:

```powershell
git clone https://github.com/LiteReality/LiteReality-Agent.git $env:TEMP\litereality-agent
git -C $env:TEMP\litereality-agent checkout 28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1
py -3.12 -m pip install -e "$env:TEMP\litereality-agent[modal]"
py -3.12 -m pip install -e experiments/litereality-agent-poc/deepagents_harness
py -3.12 -m pip install -r experiments/litereality-agent-poc/requirements-physics.txt
py -3.12 experiments/litereality-agent-poc/install_upstream.py $env:TEMP\litereality-agent
```

The installer combines the existing TRELLIS.2 and CPU DINO adapters with gateway VLM patches,
Qwen visual delegation, FLUX reference generation, Deep Agents registration, and provider defaults.
It refuses a different upstream commit. A repeat run recognizes the completed patch set.

The user `.env` must contain these provider choices for a full pipeline run:

```dotenv
LR_AGENT_PROVIDER=deepagents
LR_AUTHOR_PROVIDER=deepagents
LR_MATERIALS_PROVIDER=deepagents
LR_QUALITY_PROVIDER=deepagents
LR_REFINE_PROVIDER=deepagents
LR_PROCEDURAL_PROVIDER=deepagents
LR_CLASSIFY_PROVIDER=gateway
LR_IMAGE_PROVIDER=openrouter
LR_IMAGE_MODEL=black-forest-labs/flux-3-image-klein
```

Run offline checks from the repository root:

```powershell
py -3.12 -m pytest experiments/litereality-agent-poc/model_gateway/tests -q
py -3.12 -m pytest experiments/litereality-agent-poc/tests experiments/litereality-agent-poc/deepagents_harness/tests -q
py -3.12 -m compileall -q experiments/litereality-agent-poc
git diff --check
```

Live capability checks require the local gateway, the scoped virtual key, the existing provider
keys, and an actual Room Twin scan image. Do not copy provider keys into `.env.client` or pass them
on command lines. Request records are written to `~/litereality-out/request_records.jsonl`; input
and output token usage are recorded. TUDA requests are recorded at known $0 under the explicitly
configured student-access policy, even if LiteLLM omits its cost field. OpenRouter generation costs
come from gateway usage and continue to be checked against the existing local image budget. That
estimate and reservation are process-local; for the controlled PoC, configure a provider-side
OpenRouter spending cap as protection across processes and restarts. A provider-side cap was not
verified as part of this integration work.

Failed VLM requests append response-shape diagnostics to the same JSONL record before raising:
response ID/model/alias, semantic role, finish reason, token counts, message field names, final and
reasoning field types/lengths, image format/dimensions, thinking-mode setting, and run/session/stage/
scan/object identifiers. Reasoning text, image bytes, credentials, and full request payloads are
never recorded. Set `LR_REQUEST_RECORDS` to choose another durable path. The default file remains
available after an unsuccessful pipeline run.
