# LiteReality model gateway

This PoC routes all non-visual model requests to TUDA GPT DeepSeek, all visual analysis to TUDA GPT
Qwen, and reference-image generation directly to OpenRouter FLUX. The pipeline uses a scoped
LiteLLM virtual key. `TUDAGPT2_API_KEY` is injected only into the local gateway container; the
pipeline and Deep Agents package never receive it. `OPENROUTER_API_KEY` is read by the reference
image client from the existing experiment `.env` and is never sent to LiteLLM.

## Model routing

| Alias / workload | Provider model |
|---|---|
| `coding`, `author`, `materials`, `refine`, `procedural` agent sessions | `gwdg/deepseek-v4-flash-0731` |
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

Use the existing `experiments/litereality-agent-poc/.env`. Add the variable names from
`../.env.example` if they are missing, keeping existing keys in place. The only provider
credentials are `TUDAGPT2_API_KEY` and `OPENROUTER_API_KEY`. Initialize local-only Postgres and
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
monetary budget, 30 requests per minute, 50,000 tokens per minute and four concurrent requests.
`update-limits` also migrates an existing key: it adds `vision-multi`, removes the obsolete TUDA
dollar cap, and reapplies request/token/concurrency limits. The no-budget policy is specific to
student access through TUDA GPT. OpenRouter image generation retains its separate $2 estimate
budget. The gateway has retries disabled; transient response retries are bounded in the VLM client
so retries are recorded and are not multiplied by LiteLLM or the upstream classifier. The client
paces starts at 2.1 seconds to stay under the 30 RPM scoped-key limit and allows at most three in-flight requests. TUDA reported a 3,000
requests/hour account cap during live checks; therefore a shared-account hourly 429 can still stop
a run even when the local key's 30 RPM and four-concurrent limits are respected. The client honors
`Retry-After` and the provider's retry-delay message, then fails clearly when bounded retries end.

Install the pinned upstream and project integrations from the repository root:

```powershell
git clone https://github.com/LiteReality/LiteReality-Agent.git $env:TEMP\litereality-agent
git -C $env:TEMP\litereality-agent checkout 28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1
py -3.12 -m pip install -e "$env:TEMP\litereality-agent[modal]"
py -3.12 -m pip install -e experiments/litereality-agent-poc/deepagents_harness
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
