"""Live smoke test through the local gateway (issue #29, step 4). Standard library only.

    python smoke_test.py [--image PATH] [--out results/smoke_<date>.json]

Four requests with the scoped virtual key from `.env.client`:
  text    author alias, plain text answer
  tool    author alias, must answer with a tool call
  vision  classify alias, real scan photo, JSON answer
  vision  author alias, same photo (agents need vision too)

Each request is sent once (no client retries); the gateway's own retries/fallbacks apply.
The agent alias reasons before answering, so its cases get 2000-4000 output tokens; a case
that ends with finish_reason "length" counts as failed.
The result file holds no keys and no image data, only model ids, status, timing, token usage
and the cost the gateway reports. Unknown cost stays null, never 0.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DEFAULT_IMAGE = REPO / "backend" / "testdata" / "test_frames" / "frame_0100.jpg"


def read_env(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def post(base: str, key: str, body: dict, timeout: int = 240) -> dict:
    req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(), method="POST")
    req.add_header("Authorization", f"Bearer {key}")
    req.add_header("Content-Type", "application/json")
    t0 = time.monotonic()
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, headers, raw = resp.status, dict(resp.headers), resp.read().decode()
    except urllib.error.HTTPError as e:
        status, headers, raw = e.code, dict(e.headers), e.read().decode(errors="replace")
    except Exception as e:  # noqa: BLE001 - recorded as a failed attempt
        return {"status": None, "error": f"{type(e).__name__}: {e}", "started_utc": started,
                "seconds": round(time.monotonic() - t0, 2)}
    rec = {"status": status, "started_utc": started, "seconds": round(time.monotonic() - t0, 2)}
    h = {k.lower(): v for k, v in headers.items()}
    cost = h.get("x-litellm-response-cost")
    rec["gateway_cost_usd"] = float(cost) if cost not in (None, "", "None") else None  # unknown != 0
    rec["gateway_model_id"] = h.get("x-litellm-model-id")
    rec["gateway_call_id"] = h.get("x-litellm-call-id")
    rec["attempted_fallbacks"] = h.get("x-litellm-attempted-fallbacks")
    rec["attempted_retries"] = h.get("x-litellm-attempted-retries")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        rec["error"] = raw[:400]
        return rec
    if status != 200:
        err = data.get("error", data)
        rec["error"] = str(err.get("message", err) if isinstance(err, dict) else err)[:600]
        return rec
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    rec["model"] = data.get("model")
    rec["provider"] = data.get("provider")
    rec["finish_reason"] = choice.get("finish_reason")
    rec["usage"] = data.get("usage")
    rec["content"] = (msg.get("content") or "")[:800]
    rec["tool_calls"] = [
        {"name": tc.get("function", {}).get("name"), "arguments": tc.get("function", {}).get("arguments")}
        for tc in (msg.get("tool_calls") or [])
    ]
    return rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default=str(DEFAULT_IMAGE))
    ap.add_argument("--out", default=str(HERE / "results" / f"smoke_{dt.date.today().isoformat()}.json"))
    args = ap.parse_args()

    client = read_env(HERE / ".env.client")
    base, key = client["LITELLM_BASE_URL"], client["LITELLM_VIRTUAL_KEY"]
    image = Path(args.image)
    data_uri = "data:image/jpeg;base64," + base64.b64encode(image.read_bytes()).decode()

    tool = {"type": "function", "function": {
        "name": "set_object_dimensions",
        "description": "Record the measured size of one object in the room.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string"}, "width_m": {"type": "number"},
            "depth_m": {"type": "number"}, "height_m": {"type": "number"}},
            "required": ["name", "width_m", "depth_m", "height_m"]}}}
    vision_prompt = ("List the furniture you can see in this photo. Reply with only JSON of the form "
                     '{"objects": [{"category": "...", "confidence": 0.0}]}')
    cases = [
        ("text", {"model": "author", "max_tokens": 2000,
                  "messages": [{"role": "user", "content": "In one sentence: what is a digital twin of a room?"}]}),
        ("tool", {"model": "author", "max_tokens": 2000, "tools": [tool], "tool_choice": "auto",
                  "messages": [{"role": "user", "content":
                                "A desk was measured at 1.40 m wide, 0.70 m deep and 0.75 m high. Record it with the tool."}]}),
        ("vision-classify", {"model": "classify", "max_tokens": 600,
                             "messages": [{"role": "user", "content": [
                                 {"type": "text", "text": vision_prompt},
                                 {"type": "image_url", "image_url": {"url": data_uri}}]}]}),
        ("vision-author", {"model": "author", "max_tokens": 4000,
                           "messages": [{"role": "user", "content": [
                               {"type": "text", "text": vision_prompt},
                               {"type": "image_url", "image_url": {"url": data_uri}}]}]}),
    ]

    results = []
    for name, body in cases:
        rec = post(base, key, body)
        rec = {"case": name, "alias": body["model"], **rec}
        # A reasoning model can spend the whole budget thinking: then finish_reason is "length"
        # and the answer is empty. That is a failure, not a pass.
        ok = rec.get("status") == 200 and rec.get("finish_reason") != "length"
        if name == "text":
            ok = ok and bool(rec.get("content", "").strip())
        if name == "tool":
            ok = ok and bool(rec.get("tool_calls"))
        if name.startswith("vision") and ok:
            try:
                txt = rec["content"].strip().removeprefix("```json").removeprefix("```").removesuffix("```")
                rec["parsed_json"] = json.loads(txt)
            except Exception:  # noqa: BLE001
                rec["parsed_json"] = None
                ok = False
        rec["pass"] = ok
        results.append(rec)
        print(f"{name:16s} {'PASS' if ok else 'FAIL'}  status={rec.get('status')} model={rec.get('model')} "
              f"{rec.get('seconds')}s usage={rec.get('usage', {}) and {k: rec['usage'].get(k) for k in ('prompt_tokens', 'completion_tokens')}} "
              f"cost={rec.get('gateway_cost_usd')}")
        if not ok:
            print("   ", (rec.get("error") or rec.get("content") or "")[:300])
        time.sleep(4)  # stay far below 20 requests/minute

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "run_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "image": str(image.relative_to(REPO)) if image.is_relative_to(REPO) else image.name,
        "results": results}, indent=2), encoding="utf-8")
    print("written", out)
    return 0 if all(r["pass"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
