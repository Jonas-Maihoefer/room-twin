"""Run a single-object TRELLIS generation through the production provider router."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import trellis_service as university
import trellis_modal_service as router_module

_CLI_OVERRIDES: dict[str, str] = {}


def _overrides(backend: str | None, mode: str | None, usage_log: str | None) -> None:
    # CLI overrides take precedence for this process only. Neither .env nor the shell
    # environment is modified, and both adapters see the same effective configuration.
    values = {key: value for key, value in {
        "TRELLIS_BACKEND": backend, "TRELLIS_MODE": mode,
        "TRELLIS_USAGE_LOG": usage_log,
    }.items() if value is not None}
    _CLI_OVERRIDES.update(values)
    for module in (university, router_module):
        module.ENV_CONFIG = {**module.ENV_CONFIG, **values}


def _registry_selection() -> tuple[dict[str, str] | None, object | None]:
    try:
        if _CLI_OVERRIDES:
            from litereality_agent.models.trellis import remote_service, modal_service
            remote_service.ENV_CONFIG = {**remote_service.ENV_CONFIG, **_CLI_OVERRIDES}
            modal_service.ENV_CONFIG = {**modal_service.ENV_CONFIG, **_CLI_OVERRIDES}
        from litereality_agent.models.registry import gen3d_from_settings
        service = gen3d_from_settings()
    except ImportError:
        return None, None
    selection = {"name": getattr(service, "name", type(service).__name__),
            "backend": getattr(service, "backend", "unknown"),
            "mode": getattr(service, "mode", "unknown")}
    return selection, service


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, nargs="?", help="Single-object JPG or PNG")
    parser.add_argument("--output", type=Path, default=Path("trellis-smoke-output"))
    parser.add_argument("--asset-id", default="smoke")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--backend", choices=("university", "modal", "auto"),
                        help="Process-only override; takes precedence over .env")
    parser.add_argument("--mode", choices=("fast", "normal"),
                        help="Process-only quality override; takes precedence over .env")
    parser.add_argument("--usage-log", type=Path,
                        help="Process-only usage-log override; use an absolute path for external smoke artifacts")
    parser.add_argument("--preflight", action="store_true",
                        help="Validate installed registry and configured provider(s), without generation")
    args = parser.parse_args(argv)
    _overrides(args.backend, args.mode, str(args.usage_log) if args.usage_log else None)
    selected = router_module.configured_backend()
    registry, production_service = _registry_selection()
    if registry is not None and (registry["backend"] != selected or registry["name"] != "trellis-router"):
        raise RuntimeError(f"Production registry mismatch: {registry}; expected trellis-router/{selected}.")
    if args.preflight:
        result = router_module.validate_configuration(selected)
        result["production_registry"] = registry
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    if args.image is None:
        parser.error("image is required unless --preflight is selected")
    service = production_service or router_module.TrellisRouterService()
    started = time.monotonic()
    result = service.reconstruct([args.image], out_dir=str(args.output), asset_id=args.asset_id, seed=args.seed)
    elapsed = round(time.monotonic() - started, 3)
    asset = service.last_report.get("assets", [{}])[-1]
    provider_call = asset.get("provider_call", {})
    metadata = args.output / f"{args.asset_id}.trellis.json"
    glb = Path(result)
    cost = {key: provider_call.get(key) for key in (
        "actual_cost_usd", "estimated_gpu_cost_usd", "pricing_basis", "actual_cost_status")
        if key in provider_call}
    print(json.dumps({
        "configured_backend": selected,
        "actual_provider": asset.get("actual_backend"),
        "fallback_occurred": bool(asset.get("fallback_reason")),
        "fallback_reason": asset.get("fallback_reason"),
        "mode": service.mode,
        "elapsed_s": elapsed,
        "cost": cost or {"actual_cost_usd": None, "estimated_gpu_cost_usd": None,
                         "status": "consult durable TRELLIS usage report"},
        "glb_path": str(glb.resolve()),
        "metadata_path": str(metadata.resolve()),
        "function_call_id": provider_call.get("function_call_id") or asset.get("function_call_id"),
        "cache_reused": asset.get("cache_reused", False),
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
