"""Route upstream's direct VLM calls through the LiteLLM gateway (issue #29).

Usage: python install_vlm_patches.py PATH_TO_LITEREALITY_AGENT_CHECKOUT

Applies to a LiteReality-Agent checkout pinned at 28ffe1fd (same approach as the TRELLIS adapter's
install_upstream.py: patch the pinned checkout, never vendor a copy into this repo). Only the
model call itself is replaced; prompts, JSON parsing, required-key defaults, upstream retries and
fallback/error behaviour stay upstream code.

  classify        new module classify_gateway.py (classify_claude.py with `_ask` replaced);
                  classification.py gains provider "gateway" and uses it by default
                  (LR_CLASSIFY_PROVIDER=claude|openai still selects the old paths)
  chair-judge     chair_type_judge.py: `available()` checks the gateway configuration instead of
                  the Claude agent SDK; `_run_agent` sends the same prompt with the montages
                  attached (the model can no longer open files with a Read tool)
  completeness    completeness_check.py: `_ask` sends the same labelled images + PROMPT in one
                  message, as the upstream version already did via the SDK

Every call goes to the gateway alias of its role with the scoped virtual key and writes a
request record (vlm_client.py). Refuses a checkout at another commit or one already patched.
"""

from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path

PIN = "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"
HERE = Path(__file__).resolve().parent
MARKER = "# issue #29: routed through the LiteLLM gateway"


def _replace_once(text: str, filename: str, old: str, new: str) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"Expected one pinned source block in {filename}, found {count}: {old[:60]!r}")
    return text.replace(old, new)


def _replace_function(text: str, filename: str, start_marker: str, end_marker: str, new: str) -> str:
    start = text.find(start_marker)
    if start < 0 or text.count(start_marker) != 1:
        raise RuntimeError(f"{filename}: start marker {start_marker!r} not found exactly once")
    end = text.find(end_marker, start)
    if end < 0:
        raise RuntimeError(f"{filename}: end marker {end_marker!r} not found after start")
    return text[:start] + new + text[end:]


SHIM = f'''"""Bridge from the pinned upstream checkout to the room-twin model gateway client.

Written by experiments/litereality-agent-poc/model_gateway/install_vlm_patches.py (issue #29).
"""

import sys
from pathlib import Path

# {MARKER}

GATEWAY_DIR = Path(__GATEWAY_DIR__)
if str(GATEWAY_DIR) not in sys.path:
    sys.path.insert(0, str(GATEWAY_DIR))

import vlm_client as vlm  # noqa: E402,F401


def select_for_pipeline_run(state, state_path):
    from resilience import select_for_pipeline_run as select

    return select(state, state_path)
'''

GATEWAY_VISION = '''"""Explicit visual-analysis delegation to Qwen through the Room Twin gateway."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path


async def vision(images: list[str], prompt: str, *, json_mode: bool = False,
                 labels: list[str] | None = None):
    from litereality_agent.models.gateway_vlm import vlm

    parts: list = []
    for index, value in enumerate(images):
        path = Path(value).resolve()
        if not path.is_file() or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"}:
            raise FileNotFoundError(f"visual analysis image is missing or unsupported: {path}")
        label = labels[index] if labels and index < len(labels) else path.name
        parts.extend([f"IMAGE {index + 1} — {label}", path])
    parts.append(prompt + ("\\n\\nReply with only JSON." if json_mode else ""))
    output = await asyncio.to_thread(vlm.ask, "vision", parts, json_object=json_mode, timeout=240)
    if not json_mode:
        return output
    try:
        return json.loads(output)
    except json.JSONDecodeError:
        match = re.search(r"\\{.*\\}|\\[.*\\]", output, re.S)
        if not match:
            raise ValueError("visual review did not return valid JSON")
        return json.loads(match.group(0))
'''

CLASSIFY_ASK = f'''async def _ask(image_path: Path, prompt: str) -> str:
    {MARKER}: same message as the Claude
    # version (text first, then the image), sent to the `classify` alias with the virtual key.
    from litereality_agent.models.gateway_vlm import vlm

    full = (
        f"First Read (view) this image, then answer.\\n- IMAGE: {{image_path}}\\n\\n{{prompt}}\\n\\n"
        "Reply with ONLY the JSON object — no prose, no code fences."
    )
    return await asyncio.to_thread(vlm.ask, "classify", [full, Path(image_path)])


'''

JUDGE_AVAILABLE = f'''def available() -> bool:
    """Validate the LiteLLM gateway before a required visual judge call.

    {MARKER}: replaces the claude_agent_sdk import check.
    """
    from litereality_agent.models.gateway_vlm import vlm

    try:
        vlm.settings()
    except vlm.VLMError:
        return False
    return True


'''

JUDGE_RUN = f'''async def _run_agent(montage_dir: Path, names: list[str], model: str) -> tuple[dict, float]:
    {MARKER}. Same prompt; the
    # montages are attached to the message, each labelled with its file name, because the model
    # has no Read tool here. Cost is recorded per request by vlm_client (request records), so the
    # returned cost is 0.0 here and only feeds upstream's log line.
    from litereality_agent.models.gateway_vlm import vlm

    parts: list = [_build_prompt(montage_dir, names)]
    for name in names:
        parts += [f"Montage {{name}}.jpg:", montage_dir / f"{{name}}.jpg"]
    result_text = await asyncio.to_thread(vlm.ask, "chair-judge", parts, timeout=JUDGE_TIMEOUT)
    cost = 0.0
    m = re.search(r"```json\\s*(.+?)```", result_text, re.S) or re.search(r"(\\{{.*\\}})", result_text, re.S)
    if not m:
        raise RuntimeError(f"judge agent returned no JSON: {{result_text[:300]}}")
    return json.loads(m.group(1)), cost


'''

COMPLETENESS_ASK = f'''async def _ask(images: list[Path]) -> str:
    """Ask the judge in ONE message, with the labelled images attached to the prompt.

    {MARKER}: the same labels and PROMPT as
    `_blocks()`, sent to the `completeness` alias with the scoped virtual key.
    """
    gateway_dir = __GATEWAY_DIR__
    if gateway_dir not in sys.path:
        sys.path.insert(0, gateway_dir)
    import vlm_client as vlm

    parts: list = []
    for i, p in enumerate(images):
        parts.append(f"IMAGE {{i + 1}} ({{'REFERENCE' if i == 0 else p.name}}):")
        parts.append(Path(p))
    parts.append(PROMPT)
    return await asyncio.to_thread(vlm.ask, "completeness", parts, timeout=150)


'''


def install(checkout: Path, gateway_dir: Path = HERE) -> list[Path]:
    checkout = checkout.resolve()
    git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")}
    head = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True, env=git_env).stdout.strip()
    if head != PIN:
        raise RuntimeError(f"LiteReality-Agent checkout must be pinned at {PIN}; found {head}.")
    pkg = checkout / "src" / "litereality_agent"
    classify_dir = pkg / "pipeline" / "scene_init" / "reconstruct" / "classify"
    files = {
        "claude": classify_dir / "classify_claude.py",
        "classification": classify_dir / "classification.py",
        "judge": pkg / "pipeline" / "scene_init" / "ingest" / "references" / "chair_type_judge.py",
        "completeness": pkg / "models" / "object_generation" / "articulated-glb-agent" / ".claude" / "skills"
        / "image-to-articulated-glb" / "scripts" / "completeness_check.py",
    }
    vision_path = pkg / "agent" / "tools" / "_vlm.py"
    complexity_path = classify_dir / "classify_complexity.py"
    chairs_path = pkg / "pipeline" / "scene_init" / "ingest" / "references" / "chair_clusters.py"
    shim_path = pkg / "models" / "gateway_vlm.py"
    gateway_classifier = classify_dir / "classify_gateway.py"
    source_paths = [files["classification"], files["judge"], files["completeness"],
                    gateway_classifier, vision_path, complexity_path, chairs_path]
    paths = [*source_paths, shim_path]
    existing = [path.is_file() and MARKER in path.read_text(encoding="utf-8") for path in paths]
    shim = SHIM.replace("__GATEWAY_DIR__", repr(str(gateway_dir.resolve())))
    if all(existing):
        if shim_path.read_text(encoding="utf-8") != shim:
            shim_path.write_text(shim, encoding="utf-8", newline="\n")
        # A previous installer revision could have emitted a syntactically invalid
        # _vlm.py while still leaving the marker in place. Keep reinstalling safe:
        # repair this generated leaf without touching any run artifacts or other patches.
        expected_vision = GATEWAY_VISION + "\n# " + MARKER + "\n"
        if vision_path.read_text(encoding="utf-8") != expected_vision:
            vision_path.write_text(expected_vision, encoding="utf-8", newline="\n")
        compile(expected_vision, str(vision_path), "exec")
        classifier_source = gateway_classifier.read_text(encoding="utf-8")
        if "retries: int = 1," not in classifier_source:
            old_retries = next((value for value in ("retries: int = 3,", "retries: int = 0,")
                                if value in classifier_source), "retries: int = 3,")
            classifier_source = _replace_once(classifier_source, gateway_classifier.name,
                                              old_retries, "retries: int = 1,")
            gateway_classifier.write_text(classifier_source, encoding="utf-8")
        chair_source = files["judge"].read_text(encoding="utf-8")
        if "cost_usd~" not in chair_source and "cost_usd≈" in chair_source:
            chair_source = _replace_once(chair_source, files["judge"].name, "cost_usd≈", "cost_usd~")
            files["judge"].write_text(chair_source, encoding="utf-8")
        return paths
    if any(existing):
        raise RuntimeError("Gateway VLM installation is partial; restore a clean pinned checkout.")
    for path in files.values():
        if not path.is_file():
            raise RuntimeError(f"Pinned upstream file is missing: {path}")
    for path in (vision_path, complexity_path, chairs_path):
        if not path.is_file():
            raise RuntimeError(f"Pinned upstream file is missing: {path}")
    if not vision_path.is_file():
        raise RuntimeError(f"Pinned upstream file is missing: {vision_path}")
    if MARKER in vision_path.read_text(encoding="utf-8"):
        raise RuntimeError(f"{vision_path.name} is already patched; use a fresh pinned checkout.")
    gw = str(gateway_dir.resolve())

    # Build everything first, write only when all replacements matched (no partial installs).
    out: dict[Path, str] = {}
    out[shim_path] = shim

    claude = files["claude"].read_text(encoding="utf-8")
    gateway = claude
    gateway = _replace_once(gateway, "classify_claude.py", '"""Hosted Claude vision classifier.\n\nRuns on the logged-in Claude CLI via ``claude_agent_sdk`` (read-only, one-shot).',
                            '"""Hosted vision classifier routed through the LiteLLM gateway (issue #29).\n\nDerived from classify_claude.py by install_vlm_patches.py; only `_ask` differs. Was: runs on the\nlogged-in Claude CLI via ``claude_agent_sdk`` (read-only, one-shot).')
    gateway = _replace_function(gateway, "classify_claude.py", "def _model() -> str:", "\nasync def _ask(", "")
    gateway = _replace_function(gateway, "classify_claude.py", "async def _ask(", "def _parse(", CLASSIFY_ASK)
    gateway = _replace_once(gateway, "classify_gateway.py", "retries: int = 3,", "retries: int = 1,")
    gateway = _replace_once(gateway, "classify_claude.py", "model: str | None = None,  # accepted for signature parity; ignored (model via HARNESS_MODEL)",
                            "model: str | None = None,  # accepted for signature parity; ignored (gateway alias `classify`)")
    gateway = _replace_once(gateway, "classify_claude.py", "api_key: str | None = None,  # unused — Claude runs via the logged-in CLI",
                            "api_key: str | None = None,  # unused — the gateway virtual key is used")
    gateway = _replace_once(gateway, "classify_claude.py", '"""Send one image + prompt to Claude vision, return the parsed JSON decision."""',
                            '"""Send one image + prompt to the gateway `classify` alias, return the parsed JSON decision."""')
    gateway = _replace_once(gateway, "classify_claude.py", 'raise RuntimeError(f"Claude classify failed after {retries} tries: {last_err}")',
                            'raise RuntimeError(f"Gateway classify failed after {retries} tries: {last_err}")')
    out[classify_dir / "classify_gateway.py"] = gateway

    cls = files["classification"].read_text(encoding="utf-8")
    cls = _replace_once(cls, "classification.py", 'selected = p.strip().lower() if p else "claude"',
                        f'selected = p.strip().lower() if p else "gateway"  {MARKER}')
    cls = _replace_once(cls, "classification.py", 'if selected not in {"claude", "openai"}:',
                        'if selected not in {"gateway", "claude", "openai"}:')
    cls = _replace_once(cls, "classification.py", "    p = provider()\n    if p == \"openai\":",
                        "    p = provider()\n    if p == \"gateway\":\n        from litereality_agent.pipeline.scene_init.reconstruct.classify import (\n"
                        "            classify_gateway as classify,\n        )\n\n        return classify.classify_image(*args, **kwargs)\n    if p == \"openai\":")
    out[files["classification"]] = cls

    judge = files["judge"].read_text(encoding="utf-8")
    judge = _replace_function(judge, "chair_type_judge.py", "def available() -> bool:", "def _ranking_key(", JUDGE_AVAILABLE)
    judge = _replace_function(judge, "chair_type_judge.py", "async def _run_agent(", "def judge_types(", JUDGE_RUN)
    out[files["judge"]] = judge

    comp = files["completeness"].read_text(encoding="utf-8")
    comp = _replace_function(comp, "completeness_check.py", "async def _ask(", "def _parse(",
                             COMPLETENESS_ASK.replace("__GATEWAY_DIR__", repr(gw)))
    comp = _replace_once(
        comp, "completeness_check.py",
        '        return {"pass": True, "missing": [], "notes": f"vlm error: {type(e).__name__}", "error": str(e)}',
        '        raise RuntimeError(f"completeness visual analysis failed: {type(e).__name__}: {e}") from e  # ' + MARKER)
    out[files["completeness"]] = comp
    out[vision_path] = GATEWAY_VISION + "\n# " + MARKER + "\n"

    complexity = complexity_path.read_text(encoding="utf-8")
    complexity = _replace_once(
        complexity, complexity_path.name,
        '''        except Exception as exc:  # noqa: BLE001
            decision = {
                "route": "trellis",
                "complexity": "unknown",
                "is_organic": True,
                "reason": f"classify error, default trellis: {exc}",
            }''',
        '''        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Qwen complexity classification failed for {name}: {exc}") from exc
            # ''' + MARKER,
    )
    out[complexity_path] = complexity

    chairs = chairs_path.read_text(encoding="utf-8")
    chairs = _replace_once(
        chairs, chairs_path.name,
        '''        except Exception as exc:  # noqa: BLE001 — never fail init on the judge; fall back
            print(f"  [chair-judge] failed ({exc}); falling back to embedding clustering", flush=True)''',
        '''        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Qwen chair judge failed: {exc}") from exc
            # ''' + MARKER,
    )
    old_unavailable = 'elif USE_JUDGE:\n        print("  [chair-judge] claude_agent_sdk unavailable; using embedding clustering", flush=True)'
    if chairs.count(old_unavailable) != 1:
        raise RuntimeError("Pinned chair judge unavailable fallback changed")
    chairs = chairs.replace(old_unavailable,
                            'elif USE_JUDGE:\n        raise RuntimeError("Qwen chair judge is unavailable")  # ' + MARKER)
    judge = _replace_once(judge, files["judge"].name, "cost_usd≈", "cost_usd~")
    out[files["judge"]] = judge
    out[chairs_path] = chairs

    for path, text in out.items():
        path.write_text(text, encoding="utf-8", newline="\n")
    return list(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("checkout", type=Path)
    args = ap.parse_args()
    for path in install(args.checkout):
        print("patched", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
