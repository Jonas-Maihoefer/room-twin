# Role benchmark on TUDaGPT, 2026-12-09 — STOPPED, PARTIAL

Stopped after 50 of 55 trials on request. Only `records.jsonl` exists: it shows whether a model
answered (HTTP status, time, tokens), **not whether the answer was correct** (scoring is written at
the end of a run). Treat the counts below as availability, not quality.

| model | answered (HTTP 200) | avg s | max s | main failure |
|---|---|---|---|---|
| tu/qwen3.8-27b | 4/11 | 4.4 | 19.3 | HTTP 400 "At most 0 image(s) may be provided" (some backends without image input) |
| tu/ministral-3-14b | 11/11 | 2.0 | 3.2 | - |
| tu/mistral-medium-3.5 | 11/11 | 3.3 | 5.2 | - |
| tu/glm-5.3-flash | 7/11 | 28.0 | 95.2 | HTTP 429 shared TU hourly limit, HTTP 503 |
| tu/qwen3.8-27b-gwdg | 6/6 | 60.4 | 183.1 | only 6 of 11 cases ran (slow, up to 183 s) |
