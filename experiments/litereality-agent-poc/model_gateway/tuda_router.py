"""Minimal OpenAI-compatible upstream bridge with provider-scope-aware credential failover.

Runs behind LiteLLM on the private Compose network. It only retries rejected upstream HTTP
responses before returning response bytes to LiteLLM; a partial stream is never replayed.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import json
import os
import threading
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

UPSTREAM = "https://tudagpt2.hrz.tu-darmstadt.de/api"
PORT = int(os.environ.get("TUDA_ROUTER_PORT", "8001"))
INTERNAL_TOKEN = os.environ.get("LITELLM_MASTER_KEY", "")
LEDGER = Path(os.environ.get("TUDA_ROUTER_LEDGER", "/var/lib/tuda-router/requests.jsonl"))
LOCK = threading.RLock()
LEDGER_LOCK = threading.Lock()
KEYS: list[tuple[str, str]] = []
UNAVAILABLE: dict[str, tuple[float | None, str]] = {}
for _i in range(1, 4):
    _alias, _key = f"TUDAGPT2_API_KEY_{_i}", os.environ.get(f"TUDAGPT2_API_KEY_{_i}", "").strip()
    if _key and all(existing != _key for _, existing in KEYS):
        KEYS.append((_alias, _key))
if not KEYS:
    _legacy = os.environ.get("TUDAGPT2_API_KEY", "").strip()
    if _legacy:
        KEYS.append(("TUDAGPT2_API_KEY", _legacy))


def _message(payload: bytes) -> str:
    try:
        value = json.loads(payload)
        while isinstance(value, dict):
            if isinstance(value.get("message"), str):
                return value["message"]
            if isinstance(value.get("error"), dict):
                value = value["error"]
            else:
                break
    except (ValueError, UnicodeDecodeError):
        pass
    return payload.decode("utf-8", errors="replace")[:2000]


def _reset_at(headers, message: str, now: float) -> float | None:
    for name in ("x-ratelimit-reset", "ratelimit-reset", "retry-after"):
        value = headers.get(name)
        if not value:
            continue
        try:
            seconds = float(value)
            # Reset headers are often epoch seconds; Retry-After is a relative delay.
            return seconds if seconds > now else now + max(0, seconds)
        except ValueError:
            try:
                return email.utils.parsedate_to_datetime(value).timestamp()
            except (TypeError, ValueError, OverflowError):
                continue
    if "hourly" in message.lower() or "per hour" in message.lower():
        return now + 3600
    return None


def _key_quota(status: int, headers, message: str) -> bool:
    scope = (headers.get("x-ratelimit-scope") or "").strip().lower().replace("-", " ").replace("_", " ")
    msg = message.lower()
    short_window = any(marker in msg for marker in ("10-second", "10 seconds", "per 10s", "requests per minute", "rpm"))
    explicit_hourly_quota = any(marker in msg for marker in (
        "hourly", "per hour", "quota exhausted", "quota exceeded"))
    return (status == 429 and not short_window
            and scope in {"key", "api key", "apikey"}
            and explicit_hourly_quota)


def _choose() -> tuple[str, str] | None:
    now = time.time()
    with LOCK:
        for alias, credential in KEYS:
            unavailable = UNAVAILABLE.get(alias)
            if unavailable is None:
                return alias, credential
            reset, reason = unavailable
            if reset is not None and reset <= now and reason != "invalid credential":
                UNAVAILABLE.pop(alias, None)
                return alias, credential
        return None


def _block(alias: str, until: float | None, reason: str) -> float | None:
    with LOCK:
        UNAVAILABLE[alias] = (until, reason)
        resets = [reset for reset, why in UNAVAILABLE.values() if reset is not None and why != "invalid credential"]
        return min(resets) if resets else None


def _scope(headers) -> str:
    return (headers.get("x-ratelimit-scope") or "unknown").strip().lower().replace("-", " ").replace("_", " ")


def _provider_request(body: bytes, credential: str, accept: str = "application/json") -> Request:
    """Keep every inference argument byte-for-byte identical across a safe key failover."""
    return Request(UPSTREAM + "/v1/chat/completions", data=body, method="POST", headers={
        "Authorization": f"Bearer {credential}", "Content-Type": "application/json", "Accept": accept,
    })


def _record(event: dict) -> None:
    """Append route diagnostics without prompts, response text, or credentials."""
    try:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        with LEDGER_LOCK, LEDGER.open("a", encoding="utf-8") as log:
            log.write(json.dumps(event, sort_keys=True) + "\n")
    except OSError as exc:
        print(f"router_ledger_error={type(exc).__name__}", flush=True)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Never log request bodies, authorization headers, or provider credentials.
        print(f"tuda-router {self.address_string()} {fmt % args}", flush=True)

    def do_GET(self):
        if self.path == "/health":
            self.send_response(200 if KEYS and INTERNAL_TOKEN else 503)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        if not KEYS or not INTERNAL_TOKEN:
            self._json(503, {"error": {"message": "TUDA router is missing credentials or internal authorization."}})
            return
        if self.headers.get("Authorization", "") != f"Bearer {INTERNAL_TOKEN}":
            self._json(401, {"error": {"message": "Unauthorized LiteLLM gateway request."}})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 64 * 1024 * 1024:
                self._json(413, {"error": {"message": "Request body must be between 1 byte and 64 MiB."}})
                return
            body = self.rfile.read(length)
            json.loads(body)
        except (ValueError, json.JSONDecodeError):
            self._json(400, {"error": {"message": "Invalid JSON request body."}})
            return

        tried: set[str] = set()
        transient_retries = 0
        attempt = 0
        try:
            request_metadata = json.loads(body).get("metadata") or {}
        except (ValueError, AttributeError):
            request_metadata = {}
        request_model = json.loads(body).get("model")
        while True:
            choice = _choose()
            if choice is None or choice[0] in tried:
                resets = [reset for reset, reason in UNAVAILABLE.values() if reset is not None]
                earliest = min(resets) if resets else None
                message = "No eligible TUDA GPT2 credential remains."
                if earliest is not None:
                    message += " Earliest known reset: " + dt.datetime.fromtimestamp(earliest, dt.timezone.utc).isoformat()
                else:
                    message += " Check invalid credential configuration or the shared user/organization quota."
                _record({"event": "credential_pool_exhausted", "run_id": request_metadata.get("run_id"),
                         "session_id": request_metadata.get("session_id"), "stage": request_metadata.get("stage"),
                         "model": request_model, "http_status": 429,
                         "rate_limit_category": "credential_pool_exhausted", "retry_count": attempt - 1,
                         "earliest_reset_epoch": earliest})
                self._json(429, {"error": {"message": message, "type": "credential_pool_exhausted"}},
                           {"x-ratelimit-scope": "key"})
                return
            alias, credential = choice
            tried.add(alias)
            attempt += 1
            started = time.monotonic()
            req = _provider_request(body, credential, self.headers.get("Accept", "application/json"))
            try:
                upstream = urlopen(req, timeout=240)
            except HTTPError as exc:
                payload = exc.read()
                status, headers = exc.code, exc.headers
                msg = _message(payload)
                scope = _scope(headers)
                if _key_quota(status, headers, msg):
                    reset = _reset_at(headers, msg, time.time())
                    earliest = _block(alias, reset, "key hourly quota")
                    print(f"credential_failover alias={alias} category=key_hourly_quota scope={scope} reset={reset}", flush=True)
                    _record({"event": "credential_failover", "run_id": request_metadata.get("run_id"),
                             "session_id": request_metadata.get("session_id"), "stage": request_metadata.get("stage"),
                             "model": request_model, "credential_alias": alias, "http_status": status,
                             "rate_limit_category": "credential_hourly_quota", "quota_scope": scope,
                             "retry_count": attempt - 1, "reset_epoch": reset,
                             "duration_s": round(time.monotonic() - started, 3)})
                    continue
                if status == 401:
                    _block(alias, None, "invalid credential")
                    print(f"credential_unusable alias={alias} category=invalid_credential", flush=True)
                    _record({"event": "credential_unusable", "run_id": request_metadata.get("run_id"),
                             "session_id": request_metadata.get("session_id"), "stage": request_metadata.get("stage"),
                             "model": request_model, "credential_alias": alias, "http_status": status,
                             "rate_limit_category": "invalid_credential", "retry_count": attempt - 1,
                             "duration_s": round(time.monotonic() - started, 3)})
                    continue
                if status in {429, 502, 503, 504} and transient_retries < 2:
                    retry_after = _reset_at(headers, msg, time.time())
                    delay = max(0, retry_after - time.time()) if retry_after is not None else min(2 ** transient_retries, 4)
                    if delay <= 4:
                        transient_retries += 1
                        time.sleep(delay)
                        tried.discard(alias)
                        continue
                # User/org quotas, short-term limits beyond the small local retry budget, and
                # all other errors are returned without trying another credential.
                category = ("shared_quota" if scope in {"user", "user account", "account", "organization", "organisation", "org"}
                            else "short_term_rate_limit" if status == 429 else "transient_or_provider_error")
                _record({"event": "upstream_rejection", "run_id": request_metadata.get("run_id"),
                         "session_id": request_metadata.get("session_id"), "stage": request_metadata.get("stage"),
                         "model": request_model, "credential_alias": alias, "http_status": status,
                         "rate_limit_category": category, "quota_scope": scope, "retry_count": attempt - 1,
                         "retry_after": headers.get("retry-after"),
                         "duration_s": round(time.monotonic() - started, 3)})
                self._send_response(status, payload, headers, alias)
                return
            except (TimeoutError, URLError, OSError) as exc:
                # The provider may have accepted the request before the connection failed. Do not
                # replay on another key: that could duplicate cost, tool calls, or mutations.
                self._json(502, {"error": {"message": f"TUDA upstream outcome is ambiguous ({type(exc).__name__}); request not replayed."}},
                           {"x-room-twin-credential-alias": alias})
                _record({"event": "ambiguous_network_outcome", "run_id": request_metadata.get("run_id"),
                         "session_id": request_metadata.get("session_id"), "stage": request_metadata.get("stage"),
                         "model": request_model, "credential_alias": alias, "http_status": 502,
                         "rate_limit_category": "network_timeout_ambiguous", "retry_count": 0,
                         "duration_s": round(time.monotonic() - started, 3)})
                return

            self.send_response(upstream.status)
            self._copy_headers(upstream.headers, alias)
            self.end_headers()
            try:
                response_bytes = None if upstream.headers.get("Content-Type", "").lower().startswith("text/event-stream") else 0
                while True:
                    chunk = upstream.read(64 * 1024)
                    if not chunk:
                        break
                    if response_bytes is not None:
                        response_bytes += len(chunk)
                    self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii") + chunk + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                upstream.close()
            _record({"event": "upstream_success", "run_id": request_metadata.get("run_id"),
                     "session_id": request_metadata.get("session_id"), "stage": request_metadata.get("stage"),
                     "model": request_model, "credential_alias": alias, "http_status": upstream.status,
                     "rate_limit_category": "none", "retry_count": attempt - 1,
                     "response_bytes": response_bytes,
                     "duration_s": round(time.monotonic() - started, 3)})
            return

    def _send_response(self, status, payload: bytes, headers, alias):
        self.send_response(status)
        self._copy_headers(headers, alias, len(payload))
        self.end_headers()
        self.wfile.write(payload)

    def _copy_headers(self, headers, alias, length=None):
        skip = {"connection", "transfer-encoding", "content-length", "server", "date"}
        for name, value in headers.items():
            if name.lower() not in skip:
                self.send_header(name, value)
        if length is None:
            self.send_header("Transfer-Encoding", "chunked")
        else:
            self.send_header("Content-Length", str(length))
        self.send_header("X-Room-Twin-Credential-Alias", alias)

    def _json(self, status, value, headers=None):
        payload = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"tuda-router ready credential_aliases={[alias for alias, _ in KEYS]}", flush=True)
    server.serve_forever()
