"""Small live DeepSeek/LiteLLM protocol probe (bounded requests, no prompt logging).

Run with the project venv after the gateway and scoped key are available:
    python deepseek_probe.py --max-tokens 256
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from openai import OpenAI

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from gateway_admin import read_env  # noqa: E402
from records import RecordLog, RequestRecord, SCHEMA, new_id, redact, utc_now  # noqa: E402


TOOL = {
    "type": "function",
    "function": {
        "name": "write_marker",
        "description": "Write a marker string to the current job workspace.",
        "parameters": {"type": "object", "properties": {"value": {"type": "string"}},
                       "required": ["value"], "additionalProperties": False},
    },
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--records", type=Path, default=Path.home() / "litereality-out" / "request_records.jsonl")
    args = parser.parse_args()
    env_file = Path(os.environ.get("LITELLM_CLIENT_ENV", HERE / ".env.client"))
    saved = read_env(env_file)
    base = (os.environ.get("LITELLM_BASE_URL") or saved.get("LITELLM_BASE_URL") or "http://127.0.0.1:4000").rstrip("/")
    key = os.environ.get("LITELLM_VIRTUAL_KEY") or saved.get("LITELLM_VIRTUAL_KEY") or ""
    if not key:
        print("missing scoped LiteLLM key", file=sys.stderr)
        return 2
    client = OpenAI(base_url=f"{base}/v1", api_key=key, timeout=180, max_retries=0)
    records = RecordLog(args.records)
    run_id = f"deepseek-probe-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    session_id = run_id
    model_turn = 0

    def request(label, messages, *, tools=None, stream=False, thinking=None,
                reasoning_effort=None, max_tokens=None):
        nonlocal model_turn
        model_turn += 1
        started = utc_now()
        tick = time.monotonic()
        body = {"model": "coding", "messages": messages, "max_tokens": max_tokens or args.max_tokens,
                "stream": stream}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if reasoning_effort is not None:
            body["reasoning_effort"] = reasoning_effort
        if thinking is not None:
            body["extra_body"] = {"thinking": thinking}
        status, error, response_id = None, None, None
        input_tokens = output_tokens = reasoning_tokens = None
        finish_reason = None
        valid_calls = invalid_calls = 0
        try:
            response = client.chat.completions.create(**body)
            if stream:
                content_len = reasoning_len = 0
                names: dict[int, str] = {}
                ids: dict[int, str] = {}
                for chunk in response:
                    response_id = response_id or chunk.id
                    if not chunk.choices:
                        if chunk.usage:
                            input_tokens = chunk.usage.prompt_tokens
                            output_tokens = chunk.usage.completion_tokens
                            details = getattr(chunk.usage, "completion_tokens_details", None)
                            reasoning_tokens = getattr(details, "reasoning_tokens", None)
                        continue
                    choice = chunk.choices[0]
                    finish_reason = choice.finish_reason or finish_reason
                    delta = choice.delta
                    content_len += len(delta.content or "")
                    reasoning_len += len(getattr(delta, "reasoning_content", None) or "")
                    for tc in getattr(delta, "tool_calls", None) or []:
                        if tc.function and tc.function.name:
                            names[tc.index] = names.get(tc.index, "") + tc.function.name
                        if tc.id:
                            ids[tc.index] = ids.get(tc.index, "") + tc.id
                valid_calls = sum(bool(names.get(i) and ids.get(i)) for i in set(names) | set(ids))
                summary = {"content_chars": content_len, "reasoning_chars": reasoning_len,
                           "tool_names": list(names.values())}
                status = 200
            else:
                choice = response.choices[0]
                msg = choice.message
                finish_reason = choice.finish_reason
                response_id = response.id
                valid_calls = len(msg.tool_calls or [])
                content = msg.content or ""
                reasoning = getattr(msg, "reasoning_content", None) or ""
                summary = {"content_chars": len(content), "reasoning_chars": len(reasoning),
                           "tool_names": [t.function.name for t in (msg.tool_calls or [])]}
                input_tokens = response.usage.prompt_tokens if response.usage else None
                output_tokens = response.usage.completion_tokens if response.usage else None
                details = getattr(response.usage, "completion_tokens_details", None) if response.usage else None
                reasoning_tokens = getattr(details, "reasoning_tokens", None)
                status = 200
            if not stream:
                return response, summary
            return None, summary
        except Exception as exc:  # noqa: BLE001
            error = redact(exc)
            status = getattr(getattr(exc, "response", None), "status_code", None)
            print(f"{label}: error ({type(exc).__name__}; HTTP {status}): {error}")
            summary = {"error": error}
            return None, summary
        finally:
            records.append(RequestRecord(
                schema=SCHEMA, run_id=run_id, session_id=session_id, stage="live_probe", role="coding_probe",
                scan_id=None, object_name=None, request_id=new_id("req"), attempt_id=new_id("att"),
                attempt=1, is_fallback=False, alias="coding", provider="tudagpt2",
                model="gwdg/deepseek-v4-flash-0731", endpoint="gateway:/v1/chat/completions",
                started_utc=started, finished_utc=utc_now(), duration_s=round(time.monotonic() - tick, 3),
                status="ok" if status == 200 else "error", http_status=status,
                input_tokens=input_tokens, output_tokens=output_tokens, cached_tokens=None, image_tokens=None,
                images_generated=0, cost_usd=0.0 if status == 200 else None,
                cost_kind="none", cost_status="known" if status == 200 else "not_billed",
                pricing_source="TUDA GPT student-access policy (user-configured)", pricing_date=utc_now()[:10],
                error=error, provider_request_id=response_id,
                model_turn=model_turn,
                requested_output_tokens=max_tokens or args.max_tokens,
                reasoning_tokens=reasoning_tokens, finish_reason=finish_reason,
                valid_tool_calls=valid_calls, invalid_tool_calls=invalid_calls,
                diagnostics={"probe_case": label, "streaming": stream, "reasoning_effort": reasoning_effort,
                             "thinking_control": thinking, **summary},
            ))

    cases = []
    text_response, summary = request("normal_text", [{"role": "user", "content": "Reply with the word ready."}])
    cases.append(("normal_text", summary))
    time.sleep(2.1)

    tool_messages = [{"role": "user", "content": "Call write_marker exactly once with value 'smoke'."}]
    tool_response, summary = request("tool_call", tool_messages, tools=[TOOL], reasoning_effort="low")
    cases.append(("tool_call", summary))
    time.sleep(2.1)

    _, summary = request("streaming_tool_call", tool_messages, tools=[TOOL], stream=True,
                         reasoning_effort="low")
    cases.append(("streaming_tool_call", summary))
    time.sleep(2.1)

    followup = [{"role": "user", "content": "Call write_marker exactly once with value 'first'."}]
    first, first_summary = request("tool_result_turn_1", followup, tools=[TOOL], reasoning_effort="low")
    if first is not None and first.choices[0].message.tool_calls:
        message = first.choices[0].message
        followup.append(message)
        for call in message.tool_calls:
            followup.append({"role": "tool", "tool_call_id": call.id, "content": "marker written"})
        followup.append({"role": "user", "content": "Now call write_marker exactly once with value 'second'."})
        time.sleep(2.1)
        second, second_summary = request("tool_result_turn_2", followup, tools=[TOOL], reasoning_effort="low")
        if second is not None and second.choices[0].message.tool_calls:
            followup.append(second.choices[0].message)
            for call in second.choices[0].message.tool_calls:
                followup.append({"role": "tool", "tool_call_id": call.id, "content": "second marker written"})
            followup.append({"role": "user", "content": "Confirm both calls completed in one short sentence."})
            time.sleep(2.1)
            _, third_summary = request("tool_result_turn_3", followup, tools=[TOOL], reasoning_effort="low")
        else:
            third_summary = {"skipped": "model did not generate the second tool call"}
    else:
        second_summary = third_summary = {"skipped": "model did not generate the first tool call"}
    cases.append(("consecutive_tool_calls", {"first": first_summary, "second": second_summary,
                                               "followup": third_summary}))

    for label, kwargs in [
        ("thinking_disabled", {"reasoning_effort": "none"}),
        ("thinking_low", {"reasoning_effort": "low"}),
    ]:
        time.sleep(2.1)
        _, summary = request(label, [{"role": "user", "content": "What is 19 plus 23? Reply briefly."}],
                             **kwargs)
        cases.append((label, summary))

    for label, summary in cases:
        print(f"{label}: {summary}")
    print(f"request_records: {args.records}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
