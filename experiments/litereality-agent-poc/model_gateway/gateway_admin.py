"""Admin checks for the local LiteLLM gateway (issue #29). Standard library only.

    python gateway_admin.py health          # is the gateway up, are the DB and config loaded
    python gateway_admin.py models          # which aliases the virtual key may use
    python gateway_admin.py create-key      # create a scoped virtual key -> .env.client
    python gateway_admin.py spend           # spend of the virtual key from the gateway DB

The master key is read from `.env` and never printed. The virtual key is written to
`.env.client` (ignored by Git); key material is never printed.
"""

from __future__ import annotations

import argparse
import datetime
import json
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:4000"

# Scoped stable aliases and the ordered agent model candidates.
from resilience import MODELS

ROLE_ALIASES = ["coding", "vision", "vision-multi", "author", "materials", "critic", "refine",
                "procedural", "classify", "chair-judge", "completeness", *MODELS]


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


def ensure_local_secrets(path: Path) -> list[str]:
    """Append only missing local gateway secrets, preserving every existing .env value."""
    values = read_env(path)
    additions = []
    if not values.get("LITELLM_MASTER_KEY"):
        additions.append("LITELLM_MASTER_KEY=sk-" + secrets.token_hex(32))
    if not values.get("POSTGRES_PASSWORD"):
        additions.append("POSTGRES_PASSWORD=" + secrets.token_urlsafe(32))
    if additions:
        prefix = "" if not path.exists() or path.read_bytes().endswith(b"\n") else "\n"
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(prefix + "\n# Local-only secrets for the LiteLLM gateway.\n")
            stream.write("\n".join(additions) + "\n")
    return [line.split("=", 1)[0] for line in additions]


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
    ap.add_argument("command", choices=["init-secrets", "health", "models", "create-key", "update-limits", "spend"])
    ap.add_argument("--env", default=str(HERE.parent / ".env"), help="experiment secrets file")
    ap.add_argument("--client-env", default=str(HERE / ".env.client"), help="where the virtual key is stored")
    ap.add_argument("--rpm", type=int, default=30, help="requests per minute for the scoped key")
    ap.add_argument("--tpm", type=int, default=None,
                    help="optional tokens-per-minute limit (omitted by default)")
    ap.add_argument("--max-parallel-requests", type=int, default=4,
                    help="maximum concurrent requests for the scoped key")
    args = ap.parse_args()

    env = read_env(Path(args.env))
    if args.command == "init-secrets":
        names = ensure_local_secrets(Path(args.env))
        print("initialized missing local gateway settings:" if names else "local gateway settings already exist",
              ", ".join(names))
        return 0
    master = env.get("LITELLM_MASTER_KEY", "")
    client = read_env(Path(args.client_env))
    virtual = client.get("LITELLM_VIRTUAL_KEY", "")
    secrets = [master, virtual, env.get("OPENROUTER_API_KEY", ""), env.get("POSTGRES_PASSWORD", "")]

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
        body = {"models": ROLE_ALIASES, "rpm_limit": args.rpm,
                "max_parallel_requests": args.max_parallel_requests,
                "key_alias": "litereality-poc-local-" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ"), "metadata": {"issue": "29"}}
        if args.tpm is not None:
            body["tpm_limit"] = args.tpm
        status, payload = call("POST", "/key/generate", master, body, secrets=[master])
        if status != 200 or not isinstance(payload, dict) or "key" not in payload:
            print("create-key failed:", status, payload); return 1
        key = payload["key"]
        Path(args.client_env).write_text(
            "# Scoped virtual key for the pipeline (issue #29). Ignored by Git.\n"
            f"LITELLM_BASE_URL={BASE}\nLITELLM_VIRTUAL_KEY={key}\n", encoding="utf-8")
        print(f"scoped virtual key written to {args.client_env}")
        print(f"models={ROLE_ALIASES} max_budget=unlimited rpm={args.rpm} "
              f"tpm={args.tpm if args.tpm is not None else 'unlimited'} "
              f"max_parallel_requests={args.max_parallel_requests}")
        return 0

    if args.command == "update-limits":
        if not master:
            print("LITELLM_MASTER_KEY missing in", args.env); return 2
        if not virtual:
            print("no LITELLM_VIRTUAL_KEY in", args.client_env, "- run create-key first"); return 2
        # LiteLLM treats omission as "leave unchanged". Explicit null migrates old keys by
        # clearing their former TPM limit; a numeric --tpm opts back into a local cap.
        body = {"key": virtual, "models": ROLE_ALIASES, "max_budget": None,
                "rpm_limit": args.rpm, "tpm_limit": args.tpm,
                "max_parallel_requests": args.max_parallel_requests}
        status, payload = call("POST", "/key/update", master, body, secrets=secrets)
        if status != 200:
            print("update-limits failed:", status, payload); return 1
        status, payload = call("GET", "/key/info", virtual, secrets=secrets)
        info = payload.get("info", {}) if isinstance(payload, dict) else {}
        if status != 200:
            print("update-limits applied but effective limits could not be verified:", status, payload)
            return 1
        expected_tpm = args.tpm
        if info.get("tpm_limit") != expected_tpm:
            print("update-limits verification failed: effective tpm_limit is",
                  info.get("tpm_limit"), "expected", expected_tpm)
            return 1
        if info.get("rpm_limit") != args.rpm or info.get("max_parallel_requests") != args.max_parallel_requests:
            print("update-limits verification failed: request-rate or concurrency limit changed unexpectedly",
                  {k: info.get(k) for k in ("rpm_limit", "max_parallel_requests")})
            return 1
        print(f"updated scoped key limits rpm={args.rpm} "
              f"tpm={args.tpm if args.tpm is not None else 'unlimited'} "
              f"max_parallel_requests={args.max_parallel_requests}; verified effective configuration")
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
        print("key/info:", status, {k: info.get(k) for k in (
            "key_alias", "spend", "max_budget", "rpm_limit", "tpm_limit",
            "max_parallel_requests", "models")})
        return 0 if status == 200 else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
