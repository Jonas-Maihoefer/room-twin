"""Install the OpenRouter Images API adapter into the exact pinned upstream checkout."""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

PIN = "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"
MARKER = "# room-twin: OpenRouter FLUX reference generation"
HERE = Path(__file__).resolve().parent


def _replace_function(source: str, filename: str, start: str, end: str, new: str) -> str:
    if source.count(start) != 1:
        raise RuntimeError(f"{filename}: expected one {start!r} block")
    begin = source.index(start)
    finish = source.find(end, begin)
    if finish < 0:
        raise RuntimeError(f"{filename}: missing end boundary {end!r}")
    return source[:begin] + new + source[finish:]


PROVIDER_HELPERS = '''def resolve_provider(model: str | None = None) -> str:
    """The PoC uses OpenRouter exclusively for reference images."""
    if model and model != FLUX_MODEL:
        raise ValueError(f"image model is pinned to {FLUX_MODEL}; got {model}")
    return "openrouter"


MAX_IMAGE_WORKERS = 2


def image_workers(n_items: int) -> int:
    return max(1, min(n_items, MAX_IMAGE_WORKERS))


'''


GENERATE_REFERENCE = '''def generate_reference(
    sheet_path,
    prompt,
    out_path,
    *,
    model=None,
    api_key=None,
    timeout=180,
    retries=3,
    force=False,
    response_dir=None,
):
    """Call the shared FLUX client; failures always abort this reference."""
    import hashlib
    import sys
    import threading
    from pathlib import Path
    from litereality_agent import telemetry

    if model and model != FLUX_MODEL:
        raise ValueError(f"image model is pinned to {FLUX_MODEL}; got {model}")
    if api_key:
        raise ValueError("pass no per-call key; OpenRouter credentials are read from the experiment .env")
    started = time.time()
    sheet_path, out_path = Path(sheet_path), Path(out_path)
    gateway = Path(GATEWAY_DIR)
    if str(gateway) not in sys.path:
        sys.path.insert(0, str(gateway))
    import image_client as client
    from records import RecordLog, RunContext

    sheet_png = client.as_png(sheet_path.read_bytes())
    source_hash = hashlib.sha256(sheet_png).hexdigest()
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    metadata_path = out_path.with_name(out_path.name + ".flux.json")
    if out_path.is_file() and metadata_path.is_file() and not force:
        try:
            old = json.loads(metadata_path.read_text(encoding="utf-8"))
            valid = (old.get("model") == FLUX_MODEL and old.get("source_sha256") == source_hash
                     and old.get("prompt_sha256") == prompt_hash
                     and old.get("output_sha256") == hashlib.sha256(out_path.read_bytes()).hexdigest())
            if valid:
                telemetry.on_image_generation(prompt, sheet_path, out_path, "skipped_exists", model=FLUX_MODEL)
                return None
        except Exception:
            pass

    global _IMAGE_CLIENT
    with _IMAGE_CLIENT_LOCK:
        if _IMAGE_CLIENT is None:
            key = client.load_key(Path(GATEWAY_DIR).parent / ".env")
            records = RecordLog(os.environ.get("LR_REQUEST_RECORDS", str(Path.home() / "litereality-out" / "request_records.jsonl")))
            _IMAGE_CLIENT = client.ImageClient(
                key=key, log=records,
                budget_usd=float(os.environ.get("LR_IMAGE_BUDGET_USD", "2.0")),
                max_retries=1, timeout_s=float(timeout),
            )
    context = RunContext(
        run_id=os.environ.get("LR_RUN_ID", "run-image-stage"),
        session_id=os.environ.get("LR_SESSION_ID"), stage="reference_image",
        scan_id=os.environ.get("LR_SCAN_ID"), object_name=out_path.parent.name,
    )
    try:
        result = _IMAGE_CLIENT.generate(context, prompt, sheet_png, [FLUX_MODEL])
        if not result.png:
            raise RuntimeError("FLUX returned no generated image")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = out_path.with_name(out_path.name + ".part")
        temporary.write_bytes(result.png)
        # Decode once more before publication; only valid PNGs can replace the cached output.
        from PIL import Image
        with Image.open(temporary) as image:
            image.verify()
        temporary.replace(out_path)
        payload = {
            "model": result.model, "source_sha256": source_hash, "prompt_sha256": prompt_hash,
            "output_sha256": hashlib.sha256(result.png).hexdigest(),
            "request_id": result.request_id, "attempts": result.attempts,
            "cost_usd": result.cost_usd, "cost_unknown": result.cost_unknown,
        }
        metadata_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        if response_dir is not None:
            response_dir.mkdir(parents=True, exist_ok=True)
            (response_dir / "openrouter_flux_response.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        telemetry.on_image_generation(prompt, sheet_path, out_path, "ok", model=FLUX_MODEL,
                                      elapsed_sec=round(time.time() - started, 3), attempt=result.attempts)
        return {"status": "ok", "model": FLUX_MODEL, "attempt": result.attempts,
                "output": str(out_path), "elapsed_sec": round(time.time() - started, 3),
                "cost_usd": result.cost_usd, "cost_unknown": result.cost_unknown}
    except Exception as error:
        telemetry.on_image_generation(prompt, sheet_path, out_path, "error", model=FLUX_MODEL,
                                      elapsed_sec=round(time.time() - started, 3),
                                      error=f"{type(error).__name__}: {error}"[:400])
        raise


'''


def install(checkout: Path) -> list[Path]:
    checkout = checkout.resolve()
    git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")}
    head = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True, env=git_env).stdout.strip()
    if head != PIN:
        raise RuntimeError(f"LiteReality-Agent checkout must be pinned at {PIN}; found {head}")
    root = checkout / "src" / "litereality_agent"
    source_path = root / "pipeline" / "scene_init" / "ingest" / "references" / "image_gen.py"
    for path in (source_path, root / "pipeline" / "scene_init" / "ingest" / "references" / "object_references.py",
                 root / "pipeline" / "scene_init" / "ingest" / "references" / "opening_references.py",
                 root / "pipeline" / "scene_init" / "ingest" / "references" / "chair_clusters.py"):
        if not path.is_file():
            raise RuntimeError(f"Pinned upstream source is missing: {path}")

    source = source_path.read_text(encoding="utf-8")
    if MARKER in source:
        object_text = (root / "pipeline" / "scene_init" / "ingest" / "references" / "object_references.py").read_text(encoding="utf-8")
        opening_text = (root / "pipeline" / "scene_init" / "ingest" / "references" / "opening_references.py").read_text(encoding="utf-8")
        chair_text = (root / "pipeline" / "scene_init" / "ingest" / "references" / "chair_clusters.py").read_text(encoding="utf-8")
        if all(MARKER in text for text in (object_text, opening_text, chair_text)):
            if "with _IMAGE_CLIENT_LOCK:" not in source:
                module_header = source.split("def generate_reference(", 1)[0]
                if "import threading\n" not in module_header:
                    source = source.replace("import time\n", "import time\nimport threading\n", 1)
                if "_IMAGE_CLIENT_LOCK = threading.Lock()" not in source:
                    source = source.replace("_IMAGE_CLIENT = None", "_IMAGE_CLIENT = None\n_IMAGE_CLIENT_LOCK = threading.Lock()", 1)
                # An earlier patch could leave the pinned OpenAI/Gemini generator after our FLUX
                # function, where Python would redefine it at import time. Remove that stale
                # definition before rewriting the sole active generator with the locked client.
                starts = []
                offset = 0
                while True:
                    found = source.find("def generate_reference(", offset)
                    if found < 0:
                        break
                    starts.append(found)
                    offset = found + 1
                if len(starts) > 1:
                    normalize = source.find("def normalize_reference(", starts[-1])
                    if normalize < 0:
                        raise RuntimeError(f"{source_path.name}: legacy generator has no normalization boundary")
                    source = source[:starts[-1]] + source[normalize:]
                if source.count("def generate_reference(") != 1:
                    raise RuntimeError(f"{source_path.name}: could not isolate the FLUX generator for migration")
                begin = source.find("def generate_reference(")
                retry_helper = source.find("def _retry_after_seconds(", begin)
                normalize = source.find("def normalize_reference(", begin)
                end = "def _retry_after_seconds(" if 0 <= retry_helper < normalize else "def normalize_reference("
                source = _replace_function(source, source_path.name, "def generate_reference(", end,
                                           GENERATE_REFERENCE)
                source_path.write_text(source, encoding="utf-8", newline="\n")
            return [source_path]
        raise RuntimeError("FLUX installation is partial; restore a clean pinned checkout.")
    source = source.replace("import time\n", "import time\nimport threading\n", 1)
    source = source.replace("DEFAULT_IMAGE_MODEL = \"gpt-image-1\"", f"DEFAULT_IMAGE_MODEL = \"black-forest-labs/flux-3-image-klein\"\nFLUX_MODEL = DEFAULT_IMAGE_MODEL\nGATEWAY_DIR = {str(HERE)!r}\n_IMAGE_CLIENT = None\n_IMAGE_CLIENT_LOCK = threading.Lock()\n{MARKER}")
    if "FLUX_MODEL = DEFAULT_IMAGE_MODEL" not in source:
        raise RuntimeError("Pinned image-generation model declaration changed")
    source = _replace_function(source, source_path.name, "def resolve_provider(",
                               "def _retry_after_seconds(", PROVIDER_HELPERS)
    source = _replace_function(source, source_path.name, "def generate_reference(",
                               "def normalize_reference(", GENERATE_REFERENCE)

    # Keep upstream outputs and normalization. Remove success-shaped fallback records for failed
    # requests so ingest/reconstruction cannot proceed with a placeholder reference.
    patches: dict[Path, str] = {source_path: source}
    object_refs = root / "pipeline" / "scene_init" / "ingest" / "references" / "object_references.py"
    text = object_refs.read_text(encoding="utf-8")
    old = '''            except Exception as exc:  # noqa: BLE001
                status = "error_fallback"
                error = str(exc)
                make_skip_image_generation_reference(input_sheet, normalized)'''
    if old not in text:
        raise RuntimeError("Pinned object-reference failure handler changed")
    patches[object_refs] = text.replace(old, '''            except Exception as exc:  # noqa: BLE001
                # room-twin: OpenRouter FLUX reference generation
                raise RuntimeError(f"reference generation failed for {name}: {exc}") from exc''')

    openings = root / "pipeline" / "scene_init" / "ingest" / "references" / "opening_references.py"
    text = openings.read_text(encoding="utf-8")
    old = '''                    except Exception as exc:  # noqa: BLE001
                        status, error = "error", str(exc)'''
    if old not in text:
        raise RuntimeError("Pinned opening-reference failure handler changed")
    patches[openings] = text.replace(old, '''                    except Exception as exc:  # noqa: BLE001
                        # room-twin: OpenRouter FLUX reference generation
                        raise RuntimeError(f"reference generation failed for {name}: {exc}") from exc''')

    chairs = root / "pipeline" / "scene_init" / "ingest" / "references" / "chair_clusters.py"
    text = chairs.read_text(encoding="utf-8")
    old = '''        with ThreadPoolExecutor(max_workers=image_model.image_workers(len(clusters))) as pool:
            list(pool.map(
                lambda c: generate_for_cluster(scan, c, output_root, model, force_image_generation),
                clusters,
            ))

    scan_dir = output_root / scan'''
    if old not in text:
        raise RuntimeError("Pinned chair-reference generation block changed")
    patches[chairs] = text.replace(old, '''        with ThreadPoolExecutor(max_workers=image_model.image_workers(len(clusters))) as pool:
            list(pool.map(
                lambda c: generate_for_cluster(scan, c, output_root, model, force_image_generation),
                clusters,
            ))
        failed = [c["cluster_id"] for c in clusters if c.get("reference_status") != "ok"]
        if failed:
            raise RuntimeError(f"FLUX reference generation failed for chair clusters: {failed}")

    # room-twin: OpenRouter FLUX reference generation
    scan_dir = output_root / scan''')

    for path, text in patches.items():
        path.write_text(text, encoding="utf-8", newline="\n")
    return list(patches)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    for path in install(parser.parse_args().checkout):
        print("patched", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
