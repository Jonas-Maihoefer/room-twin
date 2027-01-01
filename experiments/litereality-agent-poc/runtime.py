"""Offline provider classification, persistent budgets, loop detection and supervision state."""

from __future__ import annotations

import hashlib
import argparse
import json
import os
import re
import signal
import stat
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from reliability import (RecoveryError, _atomic_json, capture_candidate, recovery_plan,
                         restore_candidate, verify_candidate)


class RuntimeStop(RuntimeError):
    """A configured operational guard stopped work safely."""


@dataclass(frozen=True)
class ProviderFailure:
    classification: str
    retryable: bool
    ambiguous: bool = False
    detail: str = ""


def validate_model_configuration(model_id: str | None, provider: str | None = None) -> str:
    if not isinstance(model_id, str) or not model_id.strip():
        raise RuntimeStop("Model identifier is empty; request was not sent")
    if provider is not None and not provider.strip():
        raise RuntimeStop("Provider identifier is empty; request was not sent")
    return model_id.strip()


def classify_provider_error(*, status: int | None = None, message: str = "", timed_out: bool = False,
                            connection_error: bool = False, empty_response: bool = False,
                            malformed_response: bool = False, invalid_output: bool = False,
                            unsupported_capability: bool = False) -> ProviderFailure:
    text = message.lower()
    if unsupported_capability:
        return ProviderFailure("unsupported_capability", False, detail=message)
    if any(term in text for term in ("content policy", "policy violation", "safety refusal", "request rejected by policy")):
        return ProviderFailure("policy_rejection", False, detail=message)
    if any(term in text for term in ("context length", "maximum context", "too many tokens", "context window")):
        return ProviderFailure("context_length", False, detail=message)
    if status in {401, 403}:
        return ProviderFailure("authentication" if status == 401 else "authorization", False, detail=message)
    if status == 429:
        quota = any(term in text for term in ("hourly quota", "quota exhausted", "quota exceeded", "insufficient quota"))
        return ProviderFailure("quota_exhausted" if quota else "rate_limited", not quota, detail=message)
    if status == 502:
        return ProviderFailure("gateway_502", True, ambiguous=True, detail=message)
    if status is not None and status >= 500:
        return ProviderFailure("provider_5xx", True, ambiguous=True, detail=message)
    if timed_out:
        return ProviderFailure("network_timeout", True, ambiguous=True, detail=message)
    if connection_error:
        return ProviderFailure("connection_failure", True, ambiguous=True, detail=message)
    if empty_response:
        return ProviderFailure("empty_response", True, ambiguous=True, detail=message)
    if malformed_response:
        return ProviderFailure("malformed_response", True, ambiguous=True, detail=message)
    if invalid_output:
        return ProviderFailure("invalid_structured_output", True, ambiguous=True, detail=message)
    if status is not None and 400 <= status < 500:
        return ProviderFailure("request_rejected", False, detail=message)
    return ProviderFailure("unknown_provider_error", False, detail=message)


def retry_delay(attempt: int, *, base_seconds: float = 1.0, cap_seconds: float = 30.0) -> float:
    if attempt < 1:
        raise ValueError("attempt must be at least one")
    return min(cap_seconds, base_seconds * (2 ** min(attempt - 1, 20)))


def provider_usage(path: Path | None, *, run_id: str | None, scan_id: str | None) -> dict[str, Any]:
    """Aggregate safe numeric usage from append-only records without exposing prompts/errors."""
    unavailable = {"status": "unavailable", "requests": None, "attempts": None,
                   "retry_requests": None, "input_tokens": None, "output_tokens": None,
                   "cost_usd": None, "unknown_cost_attempts": None}
    if path is None or not path.is_file() or path.is_symlink():
        return unavailable
    try:
        if path.stat().st_size > 100 * 1024 * 1024:
            return {**unavailable, "status": "too_large"}
        request_ids: set[str] = set()
        attempts = 0
        retries = 0
        input_tokens = output_tokens = 0
        input_measured = output_measured = 0
        cost = 0.0
        cost_unknown = 0
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if run_id and record.get("run_id") != run_id:
                    continue
                if scan_id and record.get("scan_id") not in (None, scan_id):
                    continue
                attempts += 1
                request_ids.add(str(record.get("request_id", f"attempt-{attempts}")))
                if int(record.get("attempt", 1) or 1) > 1:
                    retries += 1
                if isinstance(record.get("input_tokens"), int) and not isinstance(record.get("input_tokens"), bool):
                    input_tokens += record["input_tokens"]
                    input_measured += 1
                if isinstance(record.get("output_tokens"), int) and not isinstance(record.get("output_tokens"), bool):
                    output_tokens += record["output_tokens"]
                    output_measured += 1
                if record.get("cost_status") == "known" and isinstance(record.get("cost_usd"), (int, float)):
                    cost += float(record["cost_usd"])
                elif record.get("cost_status") == "unknown":
                    cost_unknown += 1
        return {"status": "measured", "requests": len(request_ids), "attempts": attempts,
                "retry_requests": retries,
                "input_tokens": input_tokens if input_measured else None,
                "output_tokens": output_tokens if output_measured else None,
                "cost_usd": round(cost, 8) if attempts and not cost_unknown else None,
                "unknown_cost_attempts": cost_unknown,
                "input_token_records": input_measured, "output_token_records": output_measured,
                "token_measurement": "measured" if input_measured or output_measured else "unavailable",
                "cost_measurement": "measured" if attempts and not cost_unknown else "unavailable"}
    except (OSError, UnicodeError, ValueError):
        return {**unavailable, "status": "unreadable"}


class UsageBudget:
    """Atomic persistent usage accounting. Unknown measurements stay null."""

    def __init__(self, path: Path, limits: dict[str, int | float | None] | None = None):
        self.path = Path(path)
        self.limits = limits or {}

    @classmethod
    def from_environment(cls, path: Path) -> "UsageBudget":
        names = {"requests": "LR_BUDGET_REQUESTS", "retry_requests": "LR_BUDGET_RETRY_REQUESTS",
                 "input_tokens": "LR_BUDGET_INPUT_TOKENS", "output_tokens": "LR_BUDGET_OUTPUT_TOKENS",
                 "iterations": "LR_BUDGET_ITERATIONS", "runtime_seconds": "LR_BUDGET_RUNTIME_SECONDS",
                 "cost_usd": "LR_BUDGET_COST_USD"}
        limits: dict[str, int | float | None] = {}
        for metric, variable in names.items():
            raw = os.environ.get(variable)
            if raw is None or not raw.strip():
                continue
            try:
                limits[metric] = float(raw) if metric == "cost_usd" else int(raw)
            except ValueError as exc:
                raise RuntimeStop(f"{variable} must be a nonnegative number") from exc
            if limits[metric] < 0:
                raise RuntimeStop(f"{variable} must be nonnegative")
        return cls(path, limits)

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": 1, "usage": {"requests": 0, "retry_requests": 0,
                    "input_tokens": 0, "output_tokens": 0, "iterations": 0,
                    "runtime_seconds": 0.0, "cost_usd": None}, "measurements": {}}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeStop(f"Usage ledger is unreadable: {exc}") from exc
        if value.get("schema_version") != 1 or not isinstance(value.get("usage"), dict):
            raise RuntimeStop("Usage ledger uses an unsupported schema")
        return value

    def record(self, *, enforce_limits: bool = True, **increments: int | float | None) -> dict[str, Any]:
        value = self._read()
        usage = value["usage"]
        for key, amount in increments.items():
            if key not in usage:
                raise RuntimeStop(f"Unknown usage metric: {key}")
            if amount is None:
                value.setdefault("measurements", {})[key] = "unavailable"
                continue
            if amount < 0:
                raise RuntimeStop(f"Negative usage is invalid: {key}")
            proposed = usage[key] + amount
            limit = self.limits.get(key)
            if enforce_limits and limit is not None and proposed > limit:
                raise RuntimeStop(f"Budget reached for {key}: {proposed} exceeds configured limit {limit}; latest candidate remains recoverable")
            usage[key] = proposed
            value.setdefault("measurements", {})[key] = "measured"
        value["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _atomic_json(self.path, value)
        return value

    def snapshot(self) -> dict[str, Any]:
        return self._read()


class LoopDetector:
    """Persist normalized attempt signatures so a resume cannot reset loop limits."""

    VOLATILE = {"timestamp", "created_at", "request_id", "filename", "file_name", "iteration_id"}

    def __init__(self, path: Path, *, repeated_limit: int = 3, stalled_limit: int = 4):
        self.path = Path(path)
        self.repeated_limit = max(1, repeated_limit)
        self.stalled_limit = max(1, stalled_limit)

    @classmethod
    def fingerprint(cls, operation: dict[str, Any]) -> str:
        normalized = {key: value for key, value in operation.items() if key.lower() not in cls.VOLATILE}
        payload = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def observe(self, operation: dict[str, Any], *, improvement: float | None = None,
                failure_class: str | None = None, repeated_limit: int | None = None) -> dict[str, Any]:
        state = {"counts": {}, "stalled": 0, "attempts": 0}
        if self.path.exists():
            try:
                state.update(json.loads(self.path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError) as exc:
                raise RuntimeStop(f"Loop history is unreadable: {exc}") from exc
        signature = self.fingerprint(operation)
        counts = state.setdefault("counts", {})
        if improvement is not None and improvement > 0:
            # A real measured gain makes a repeated selector a new productive attempt.
            counts[signature] = 1
        else:
            counts[signature] = int(counts.get(signature, 0)) + 1
        state["attempts"] = int(state.get("attempts", 0)) + 1
        state["last_signature"] = signature
        state["last_failure_class"] = failure_class
        if improvement is None or improvement <= 0:
            state["stalled"] = int(state.get("stalled", 0)) + 1
        else:
            state["stalled"] = 0
            state["last_improvement"] = improvement
        _atomic_json(self.path, state)
        limit = self.repeated_limit if repeated_limit is None else repeated_limit
        if counts[signature] >= limit:
            raise RuntimeStop(f"Repeated equivalent operation reached limit {limit}; best candidate preserved")
        if state["stalled"] >= self.stalled_limit:
            raise RuntimeStop(f"No measurable improvement for {state['stalled']} attempts; best candidate preserved")
        return state


class RunLock:
    """Exclusive run lock with durable owner metadata; stale locks are reclaimed by OS lock."""

    def __init__(self, run_root: Path, *, run_id: str | None = None):
        self.run_root = Path(run_root)
        self.run_id = run_id or uuid.uuid4().hex
        self.path = self.run_root / ".reliability" / "run.lock"
        self.stream = None

    def acquire(self) -> None:
        if self.stream is not None:
            raise RuntimeStop("Run already has an active writer")
        if self.path.parent.resolve() != self.path.parent.absolute():
            raise RuntimeStop(f"Redirected run lock directory: {self.path.parent}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for directory in (self.run_root, self.path.parent):
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise RuntimeStop(f"Unsafe lock directory: {directory}")

        # Keep a stable inode across crashes and competing opens. Both flock and
        # Windows byte-range locks work past EOF. Never write even a sentinel
        # to this handle, including if another hard link appears after fstat.
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        if self.path.is_symlink() or self.path.is_junction():
            raise RuntimeStop(f"Redirected run lock: {self.path}")
        fd = os.open(self.path, flags, 0o600)
        stream = os.fdopen(fd, "r+b", buffering=0)
        try:
            info = os.fstat(stream.fileno())
            entry = self.path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or not os.path.samestat(info, entry)
                    or getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise RuntimeStop(f"Unsafe run lock: {self.path}")
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise RuntimeStop(f"Run already has an active writer: {self.path}") from exc
            _atomic_json(self.path.with_name("run.owner.json"), {
                "pid": os.getpid(), "run_id": self.run_id,
                "started_at": datetime.now(timezone.utc).isoformat(),
            })
        except BaseException:
            stream.close()
            raise
        self.stream = stream

    def release(self) -> None:
        if self.stream is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.stream.seek(0)
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream.fileno(), fcntl.LOCK_UN)
        finally:
            self.stream.close()
            self.stream = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_exc):
        self.release()


class ProgressState:
    def __init__(self, run_root: Path, *, run_id: str):
        self.path = Path(run_root) / ".reliability" / "progress.json"
        self.run_id = run_id

    def update(self, *, status: str, stage: str, substage: str | None = None,
               candidate_id: str | None = None, worker_pid: int | None = None,
               provider: str | None = None, renderer: str | None = None,
               operation_started_at: str | None = None, last_error: dict[str, Any] | None = None,
               stop_reason: str | None = None, meaningful: bool = False,
               usage: dict[str, Any] | None = None) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        state = {"schema_version": 1, "run_id": self.run_id, "status": status,
                 "stage": stage, "substage": substage, "candidate_id": candidate_id,
                 "worker_pid": worker_pid, "provider": provider, "renderer": renderer,
                 "operation_started_at": operation_started_at, "heartbeat_at": now,
                 "last_meaningful_progress_at": now if meaningful else None,
                 "usage": usage or {}, "last_error": last_error, "stop_reason": stop_reason}
        if not meaningful and self.path.exists():
            try:
                old = json.loads(self.path.read_text(encoding="utf-8"))
                state["last_meaningful_progress_at"] = old.get("last_meaningful_progress_at")
                state["last_successful_operation"] = old.get("last_successful_operation")
            except (OSError, json.JSONDecodeError):
                pass
        if meaningful:
            state["last_successful_operation"] = {"stage": stage, "substage": substage, "at": now}
        _atomic_json(self.path, state)
        return state


def supervise_process(run_root: Path, command: Iterable[str], *, stage: str,
                      timeout_seconds: float | None = None, provider: str | None = None,
                      renderer: str | None = None, heartbeat_seconds: float = 5.0,
                      cancel_file: Path | None = None, run_id: str | None = None,
                      candidate_id: str | None = None) -> dict[str, Any]:
    """Run one owned child, emit durable heartbeat/status, and cancel only that child."""
    root = Path(run_root).resolve(strict=True)
    budget = UsageBudget.from_environment(root / ".reliability" / "usage.json")
    usage = budget.snapshot()["usage"]
    runtime_limit = budget.limits.get("runtime_seconds")
    if runtime_limit is not None:
        remaining = float(runtime_limit) - float(usage.get("runtime_seconds", 0))
        if remaining <= 0:
            raise RuntimeStop(f"Overall runtime budget exhausted; latest candidate remains recoverable")
        timeout_seconds = remaining if timeout_seconds is None else min(timeout_seconds, remaining)
    run_id = run_id or uuid.uuid4().hex
    progress = ProgressState(root, run_id=run_id)
    started_wall = datetime.now(timezone.utc).isoformat(timespec="seconds")
    started = time.monotonic()
    command = list(command)
    progress.update(status="starting", stage=stage, provider=provider, renderer=renderer,
                    operation_started_at=started_wall, candidate_id=candidate_id, meaningful=True)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    try:
        process = subprocess.Popen(command, cwd=root, creationflags=flags)
    except Exception as exc:
        result = {"run_id": run_id, "stage": stage, "status": "crashed",
                  "started_at": started_wall, "ended_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "duration_seconds": time.monotonic() - started,
                  "error_classification": type(exc).__name__}
        _atomic_json(root / ".reliability" / "last_process.json", result)
        progress.update(status="crashed", stage=stage, provider=provider, renderer=renderer,
                        operation_started_at=started_wall,
                        last_error={"classification": "worker_start_failure"},
                        stop_reason="worker failed to start")
        raise RuntimeStop(f"Could not start supervised worker ({type(exc).__name__})") from exc
    progress.update(status="running", stage=stage, worker_pid=process.pid, provider=provider,
                    renderer=renderer, operation_started_at=started_wall)
    timed_out = False
    cancelled = False
    try:
        while process.poll() is None:
            duration = time.monotonic() - started
            if cancel_file and cancel_file.exists():
                cancelled = True
                break
            if timeout_seconds is not None and duration >= timeout_seconds:
                timed_out = True
                break
            progress.update(status="running", stage=stage, worker_pid=process.pid,
                            provider=provider, renderer=renderer,
                            operation_started_at=started_wall)
            delay = max(0.1, heartbeat_seconds)
            if timeout_seconds is not None:
                delay = min(delay, max(0.1, timeout_seconds - duration))
            time.sleep(delay)
        if cancelled or timed_out:
            if os.name == "nt":
                try:
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                except (OSError, ValueError):
                    process.terminate()
            else:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    except BaseException:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        raise
    code = process.returncode
    duration = time.monotonic() - started
    windows_exception = os.name == "nt" and isinstance(code, int) and code >= 0xC0000000
    status = "cancelled" if cancelled else "timed_out" if timed_out else "succeeded" if code == 0 else "crashed" if code < 0 or windows_exception else "failed"
    result = {"run_id": run_id, "pid": process.pid, "stage": stage, "status": status,
              "exit_code": code, "started_at": started_wall,
              "ended_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "duration_seconds": duration, "command": _redact_command(command)}
    _atomic_json(root / ".reliability" / "last_process.json", result)
    budget.record(enforce_limits=False, runtime_seconds=duration)
    classification = "timeout" if timed_out else "cancelled" if cancelled else "worker_exit"
    if stage == "recovery-quality-control":
        try:
            candidate = verify_candidate(root, candidate_id)
            review_status = candidate.get("review", {}).get("status")
            if review_status == "provider_error":
                classification = candidate["review"].get("result", {}).get("classification", "provider_error")
            elif review_status == "failed":
                classification = "quality_review_failed"
            elif candidate.get("validation", {}).get("status") == "failed":
                classification = "validation_failed"
        except (OSError, KeyError, TypeError, ValueError, RecoveryError):
            classification = "recovery_candidate_unavailable"
    progress.update(status=status, stage=stage, worker_pid=process.pid, provider=provider,
                    renderer=renderer, operation_started_at=started_wall,
                    candidate_id=candidate_id,
                    last_error=None if code == 0 else {"classification": classification, "exit_code": code},
                    stop_reason="timeout" if timed_out else "user cancellation" if cancelled else None,
                    meaningful=code == 0, usage=budget.snapshot()["usage"])
    return result


def _redact_command(command: list[str]) -> list[str]:
    output = []
    hide_next = False
    for argument in command:
        value = str(argument)
        if hide_next:
            output.append("<redacted>")
            hide_next = False
            continue
        if re.search(r"(?:api[-_]?key|token|password|secret|authorization|credential)", value, re.IGNORECASE):
            if "=" in value:
                output.append(value.split("=", 1)[0] + "=<redacted>")
            else:
                output.append(value)
                hide_next = True
        else:
            output.append(re.sub(r"(?i)bearer\s+\S+", "Bearer <redacted>", value))
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_root", type=Path)
    sub = parser.add_subparsers(dest="command_kind", required=True)
    run = sub.add_parser("run", help="run one owned pipeline subprocess with heartbeat and timeout")
    run.add_argument("--stage", required=True)
    run.add_argument("--timeout-seconds", type=float, default=None)
    run.add_argument("--heartbeat-seconds", type=float, default=10.0)
    run.add_argument("--provider")
    run.add_argument("--renderer")
    run.add_argument("--cancel-file", type=Path)
    run.add_argument("--run-id", default=os.environ.get("LR_RUN_ID"))
    run.add_argument("command", nargs=argparse.REMAINDER)
    recover = sub.add_parser("recover", help="verify, restore and resume a candidate under one run lock")
    recover.add_argument("--action", dest="recovery_action",
                         choices=["author-review", "quality-control", "validation", "rollback", "publication"], required=True)
    recover.add_argument("--candidate", required=True)
    recover.add_argument("--stage", required=True)
    recover.add_argument("--timeout-seconds", type=float, default=None)
    recover.add_argument("--heartbeat-seconds", type=float, default=10.0)
    recover.add_argument("--provider")
    recover.add_argument("--renderer")
    recover.add_argument("--cancel-file", type=Path)
    recover.add_argument("--run-id", default=os.environ.get("LR_RUN_ID"))
    recover.add_argument("command", nargs=argparse.REMAINDER)
    capture = sub.add_parser("capture", help="capture immutable artifacts under the run lock")
    capture.add_argument("--stage", required=True)
    capture.add_argument("--artifact", action="append", required=True)
    capture.add_argument("--iteration", type=int, default=0)
    capture.add_argument("--parent")
    capture.add_argument("--candidate")
    capture.add_argument("--stage-status", choices=["checkpoint", "completed", "failed", "interrupted"], default="completed")
    capture.add_argument("--run-id", default=os.environ.get("LR_RUN_ID"))
    restore = sub.add_parser("restore", help="inspect or atomically restore a candidate under the run lock")
    restore.add_argument("--candidate", required=True)
    restore.add_argument("--apply", action="store_true")
    restore.add_argument("--run-id", default=os.environ.get("LR_RUN_ID"))
    args = parser.parse_args(argv)
    try:
        with RunLock(args.run_root, run_id=args.run_id):
            if args.command_kind == "recover":
                command = args.command[1:] if args.command and args.command[0] == "--" else args.command
                if not command:
                    parser.error("recover requires a command after --")
                plan = recovery_plan(args.run_root, args.recovery_action, args.candidate)
                if plan.get("safe_to_run") is not True:
                    gaps = "; ".join(plan.get("missing_evidence", []))
                    raise RecoveryError(f"Candidate {args.candidate} is not safe for {args.recovery_action}: {gaps}")
                # Preserve an exact, verified publication before dispatch. Restoring its
                # accepted input would overwrite the published preview and force a duplicate
                # upstream export on repeated requests.
                current_publication = None
                if args.recovery_action == "publication":
                    from publish_candidate import current_publication as get_current_publication
                    current_publication = get_current_publication(args.run_root, args.candidate)
                restored = [] if current_publication else restore_candidate(
                    args.run_root, args.candidate, dry_run=False)
                # The run lock prevents cooperative writers; repeat the full check after
                # restoration so changed metadata or dependencies cannot race launch.
                confirmed = recovery_plan(args.run_root, args.recovery_action, args.candidate)
                if (confirmed.get("safe_to_run") is not True
                        or confirmed.get("candidate") != plan.get("candidate")
                        or confirmed.get("candidate_integrity_sha256") != plan.get("candidate_integrity_sha256")):
                    gaps = "; ".join(confirmed.get("missing_evidence", []))
                    raise RecoveryError(f"Candidate changed before execution: {gaps or 'identity mismatch'}")
                print(json.dumps({"recovery_plan": plan, "restored_artifacts": restored}, indent=2, sort_keys=True))
                result = supervise_process(args.run_root, command, stage=args.stage,
                                           timeout_seconds=args.timeout_seconds,
                                           provider=args.provider, renderer=args.renderer,
                                           heartbeat_seconds=args.heartbeat_seconds,
                                           cancel_file=args.cancel_file, run_id=args.run_id,
                                           candidate_id=args.candidate)
            elif args.command_kind == "capture":
                result = capture_candidate(
                    args.run_root, [Path(item) for item in args.artifact], stage=args.stage,
                    iteration=args.iteration, parent=args.parent, candidate_id=args.candidate,
                    stage_status=args.stage_status)
            elif args.command_kind == "restore":
                restored = restore_candidate(args.run_root, args.candidate, dry_run=not args.apply)
                result = {"candidate_id": args.candidate, "applied": args.apply, "artifacts": restored}
            else:
                command = args.command[1:] if args.command and args.command[0] == "--" else args.command
                if not command:
                    parser.error("run requires a command after --")
                result = supervise_process(args.run_root, command, stage=args.stage,
                                           timeout_seconds=args.timeout_seconds,
                                           provider=args.provider, renderer=args.renderer,
                                           heartbeat_seconds=args.heartbeat_seconds,
                                           cancel_file=args.cancel_file, run_id=args.run_id)
        print(json.dumps(result, indent=2, sort_keys=True))
        if args.command_kind in {"restore", "capture"}:
            return 0
        return int(result["exit_code"] or 0) if result["status"] == "succeeded" else 124 if result["status"] == "timed_out" else 130 if result["status"] == "cancelled" else int(result["exit_code"] or 1)
    except (RuntimeStop, RecoveryError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
