# TUDA GPT2 live model selection

- Tested: 2026-12-14 19:16–19:41 UTC (20:16–20:41 Europe/Berlin).
- Route: pipeline scoped LiteLLM virtual key → local LiteLLM proxy → private TUDA router → TUDA GPT2.
- Selection mode: automatic; preference order from `resilience.py`.
- Selected model: `gwdg/deepseek-v4.1-flash-1017`.
- Usable assistant content: yes, final response contained the correct answer `4` (`finish_reason=stop`).
- Deep Agents tool call: passed after raising the smoke graph recursion limit to 12. The in-memory
  `report_sum(2, 2)` tool ran once. A prior smoke attempt reached the initial recursion cap after
  the model had returned its tool call and final answer; it was retried with a larger harness cap.
- Credential alias: `TUDAGPT2_API_KEY_1`.
- Credential failover: none.
- Availability model probes: 2, both selected the first preference and stopped there. Total
  external model inference requests, including tool smoke attempts: 9. Those requests used 17,406
  input tokens and 274 output tokens, from provider usage responses and the existing request
  ledger. The final successful availability probe used 40 input and 14 output tokens and took
  1.125 seconds. The other availability probe took 1.563 seconds and used the same token counts.
- Cost: TUDA use is recorded as $0.00 under the existing user-configured student-access policy;
  no separate provider billing statement was queried.

| Preference rank | Model | Status | Response time | Reason if unavailable |
|---:|---|---|---:|---|
| 1 | `gwdg/deepseek-v4.1-flash-1017` | Available | 1.125 s | — |
| 2 | `gwdg/glm-5.3` | Not tested — higher-preference model available | — | — |
| 3 | `gwdg/mistral-large-4-1t-a52b` | Not tested — higher-preference model available | — | — |
| 4 | `gwdg/deepseek-v4-flash-0731` | Not tested — higher-preference model available | — | — |
| 5 | `gwdg/glm-5.3-flash` | Not tested — higher-preference model available | — | — |
| 6 | `hessian.ai/GLM-5.2-AWQ-INT4` | Not tested — higher-preference model available | — | — |
| 7 | `gwdg/qwen3.8-27b` | Not tested — higher-preference model available | — | — |
| 8 | `hessian.ai/Qwen3.8-27B` | Not tested — higher-preference model available | — | — |
| 9 | `hessian.ai/Mistral-Medium-3.5-128B` | Not tested — higher-preference model available | — | — |
| 10 | `gwdg/qwen3.6-35b-a3b` | Not tested — higher-preference model available | — | — |
| 11 | `gwdg/qwen3-coder-next` | Not tested — higher-preference model available | — | — |
| 12 | `gwdg/qwen3.5-397b-a17b` | Not tested — higher-preference model available | — | — |
| 13 | `gwdg/gemma-4-31b-it` | Not tested — higher-preference model available | — | — |
| 14 | `hessian.ai/gemma-4-31B-it` | Not tested — higher-preference model available | — | — |
