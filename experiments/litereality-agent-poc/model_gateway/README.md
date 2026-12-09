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
| `vision`, `classify`, `chair-judge`, `completeness`, direct visual critic calls | `hessian.ai/Qwen3.8-27B` |
| `reference-image` | `black-forest-labs/flux-3-image-klein` via OpenRouter Images API |

Agent sessions use the coding model and call the explicit `analyze_images` tool for Qwen findings.
Image bytes never enter the coding model history. The `Read` tool returns guidance for image paths;
the visual tool applies the same `PathPolicy` roots and returns only text to DeepSeek. When a VLM
request contains multiple images, the client preserves their labels and order in one contact sheet;
the live TUDA endpoint rejected multiple image attachments in one request. No provider or model
fallbacks are configured.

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

`create-key` stores a scoped virtual key in the ignored `model_gateway/.env.client`. Defaults are a
$2 budget, 30 requests per minute, 50,000 tokens per minute and four concurrent requests. Use
`update-limits` to apply the request/token/concurrency limits to an existing scoped key. The live
TUDA responses included token usage but no price, and LiteLLM recorded `$0.00`; that spend value is
unknown cost, so the dollar budget is not an effective TUDA cost cap. The request, token and
concurrency limits provide the enforced usage bounds. OpenRouter image generation retains its
separate $2 estimate budget. Model requests use bounded gateway retries; the LangChain client has
retries disabled to avoid multiplying attempts.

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
on command lines. Request records are written to `~/litereality-out/request_records.jsonl`; model
cost remains unknown when the gateway does not return a cost field.
