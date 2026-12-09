"""Admin checks for the local LiteLLM gateway (issue #29). Standard library only.

    python gateway_admin.py health          # is the gateway up, are the DB and config loaded
    python gateway_admin.py models          # which aliases the virtual key may use
    python gateway_admin.py create-key      # create a scoped virtual key -> .env.client
    python gateway_admin.py spend           # spend of the virtual key from the gateway DB

The master key is read from `.env` and never printed. The virtual key is written to
`.env.client` (ignored by Git) and printed only as a short prefix.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:4000"

# The eight stable role aliases (issue #29).
ROLE_ALIASES = ["author", "materials", "critic", "refine", "procedural", "classify", "chair-judge", "completeness"]
# Candidate models from litellm_config.yaml (fallback targets and benchmark candidates). The key
# must be allowed to call them too: LiteLLM checks fallbacks against the key's model list and
# otherwise SKIPS them ("caller is not authorized"), found in the dry run on 2026-12-01.
FALLBACK_MODELS = ["tu/qwen3.8-27b", "tu/ministral-3-14b", "tu/mistral-medium-3.5", "tu/glm-5.3-flash",
                   "tu/qwen3.8-27b-gwdg"]
KEY_MODELS = ROLE_ALIASES + FALLBACK_MODELS


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def redact(text: str, secrets: list[str]) -> str:
    for s in secrets:
        if s and len(s) >= 8:
            text = text.replace(s, s[:6] + "...redacted")
    return text


def call(method: str, path: str, key: str, body: dict | None = None, secrets: list[str] | None = None) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {key}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode()
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        status = e.code
    except urllib.error.URLError as e:
        return 0, f"gateway not reachable at {BASE}: {e.reason}"
    try:
        payload: object = json.loads(raw)
    except json.JSONDecodeError:
        payload = raw
    if secrets:
        payload = json.loads(redact(json.dumps(payload), secrets)) if not isinstance(payload, str) else redact(payload, secrets)
    return status, payload


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["health", "models", "create-key", "spend"])
    ap.add_argument("--env", default=str(HERE / ".env"), help="gateway secrets file (default: .env)")
    ap.add_argument("--client-env", default=str(HERE / ".env.client"), help="where the virtual key is stored")
    ap.add_argument("--max-budget", type=float, default=0.01,
                    help="USD hard cap of the virtual key (TUDaGPT models are priced 0; the cap stops paid surprises)")
    ap.add_argument("--rpm", type=int, default=15, help="requests per minute (keep low: TUDaGPT's gwdg limit is shared across TU users)")
    args = ap.parse_args()

    env = read_env(Path(args.env))
    master = env.get("LITELLM_MASTER_KEY", "")
    client = read_env(Path(args.client_env))
    virtual = client.get("LITELLM_VIRTUAL_KEY", "")
    secrets = [master, virtual, env.get("TUDAGPT_API_KEY", ""), env.get("OPENROUTER_API_KEY", ""), env.get("POSTGRES_PASSWORD", "")]

    if args.command == "health":
        if not master:
            print("LITELLM_MASTER_KEY missing in", args.env); return 2
        status, payload = call("GET", "/health/liveliness", master, secrets=secrets)
        print("liveliness:", status, payload)
        status, payload = call("GET", "/health/readiness", master, secrets=secrets)
        print("readiness: ", status, json.dumps(payload, indent=1) if not isinstance(payload, str) else payload)
        return 0 if status == 200 else 1

    if args.command == "create-key":
        if not master:
            print("LITELLM_MASTER_KEY missing in", args.env); return 2
        body = {"models": KEY_MODELS, "max_budget": args.max_budget, "rpm_limit": args.rpm,
                "key_alias": "litereality-poc-local-" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ"), "metadata": {"issue": "29"}}
        status, payload = call("POST", "/key/generate", master, body, secrets=[master])
        if status != 200 or not isinstance(payload, dict) or "key" not in payload:
            print("create-key failed:", status, payload); return 1
        key = payload["key"]
        Path(args.client_env).write_text(
            "# Scoped virtual key for the pipeline (issue #29). Ignored by Git.\n"
            f"LITELLM_BASE_URL={BASE}\nLITELLM_VIRTUAL_KEY={key}\n", encoding="utf-8")
        print(f"virtual key {key[:6]}... written to {args.client_env}")
        print(f"models={KEY_MODELS} max_budget={args.max_budget} USD rpm={args.rpm}")
        return 0

    if not virtual:
        print("no LITELLM_VIRTUAL_KEY in", args.client_env, "- run create-key first"); return 2

    if args.command == "models":
        status, payload = call("GET", "/v1/models", virtual, secrets=secrets)
        names = sorted(m["id"] for m in payload.get("data", [])) if isinstance(payload, dict) else payload
        print("models visible to the virtual key:", status, names)
        return 0 if status == 200 else 1

    if args.command == "spend":
        status, payload = call("GET", "/key/info", virtual, secrets=secrets)
        info = payload.get("info", {}) if isinstance(payload, dict) else {}
        print("key/info:", status, {k: info.get(k) for k in ("key_alias", "spend", "max_budget", "rpm_limit", "models")})
        return 0 if status == 200 else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
