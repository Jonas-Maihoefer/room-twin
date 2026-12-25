"""The CI checkout is the exact upstream pin and has had the combined installer applied."""

from __future__ import annotations

import os
import sys
import subprocess
import importlib.util
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATEWAY = ROOT / "model_gateway"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(GATEWAY))


def test_combined_installation_contains_gateway_patches(monkeypatch, tmp_path):
    checkout_value = os.environ.get("LITEREALITY_UPSTREAM_CHECKOUT")
    if not checkout_value:
        pytest.fail("LITEREALITY_UPSTREAM_CHECKOUT is required for pinned install regression checks")
    checkout = tmp_path / "clean-pinned-upstream"
    git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")}
    # The pinned upstream has deeply nested skills; enable Windows long paths.
    subprocess.run(
        ["git", "-c", "core.longpaths=true", "clone", "-q", checkout_value, str(checkout)],
        check=True,
        env=git_env,
    )
    subprocess.run(["git", "-C", str(checkout), "checkout", "-q", "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"], check=True, env=git_env)
    from install_upstream import install
    install(checkout)
    install(checkout)  # clean install and idempotent repeat
    package = checkout / "src" / "litereality_agent"
    image_generation = (package / "pipeline" / "scene_init" / "ingest" / "references" / "image_gen.py")
    old_patch = image_generation.read_text(encoding="utf-8")
    old_patch = old_patch.replace("import threading\n", "", 1)
    old_patch = old_patch.replace("_IMAGE_CLIENT_LOCK = threading.Lock()\n", "", 1)
    old_patch = old_patch.replace("    with _IMAGE_CLIENT_LOCK:\n        if _IMAGE_CLIENT is None:",
                                  "    if _IMAGE_CLIENT is None:", 1)
    old_patch = old_patch.replace("def normalize_reference(",
                                  "def generate_reference(sheet_path, prompt, out_path):\n    return 'legacy provider'\n\n\n"
                                  "def normalize_reference(", 1)
    image_generation.write_text(old_patch, encoding="utf-8")
    install(checkout)  # migrate the older unlocked/duplicate FLUX patch set
    runner_path = package / "pipeline" / "runner.py"
    runner_text = runner_path.read_text(encoding="utf-8")
    previous_runner = "\n".join(line for line in runner_text.split("\n") if
                                "room-twin: locked coding model" not in line and
                                "selected_agent_model = select_for_pipeline_run" not in line)
    previous_runner = previous_runner.replace('"LR_SELECTED_AGENT_MODEL": selected_agent_model, ', "")
    runner_path.write_text(previous_runner, encoding="utf-8")
    install(checkout)  # migrate a pre-model-selection runner with existing run identities
    upgraded_runner = runner_path.read_text(encoding="utf-8")
    assert upgraded_runner.count("select_for_pipeline_run(state, context.state_path)") == 1
    assert "from litereality_agent.models.gateway_vlm import select_for_pipeline_run" in upgraded_runner
    assert '"LR_SELECTED_AGENT_MODEL": selected_agent_model' in upgraded_runner
    subprocess.run(
        [sys.executable, "-I", "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); "
         "from litereality_agent.models.gateway_vlm import select_for_pipeline_run; "
         "assert callable(select_for_pipeline_run)", str(checkout / "src")],
        check=True,
    )
    expected = {
        package / "models" / "gateway_vlm.py": "issue #29: routed through the litellm gateway",
        package / "agent" / "tools" / "_vlm.py": "issue #29: routed through the litellm gateway",
        package / "pipeline" / "scene_init" / "ingest" / "references" / "image_gen.py": "room-twin: openrouter flux",
        package / "pipeline" / "scene_init" / "reconstruct" / "classify" / "classify_complexity.py": "issue #29: routed through the litellm gateway",
        checkout / "models.env": "room-twin: explicit gateway and provider defaults",
    }
    for path, marker in expected.items():
        assert path.is_file()
        text = path.read_text(encoding="utf-8")
        assert marker in text.lower()
    assert 'LR_AGENT_PROVIDER:-deepagents' in (checkout / "models.env").read_text(encoding="utf-8")
    assert 'LR_IMAGE_PROVIDER:-openrouter' in (checkout / "models.env").read_text(encoding="utf-8")
    provider_registration = (package / "agent" / "providers" / "__init__.py").read_text(encoding="utf-8")
    assert "room-twin: activate the explicitly configured Deep Agents provider" in provider_registration
    assert "_room_twin_install(_room_twin_model_factory)" in provider_registration
    image_source = image_generation.read_text(encoding="utf-8")
    assert "_IMAGE_CLIENT_LOCK = threading.Lock()" in image_source
    assert "with _IMAGE_CLIENT_LOCK:" in image_source

    for relative in (
        "cli.py",
        "models/object_generation/generate.py",
        "pipeline/realism_authoring/author/entrypoint.py",
        "pipeline/realism_authoring/author/quality.py",
        "pipeline/realism_authoring/author/materials.py",
    ):
        cli_source = (package / relative).read_text(encoding="utf-8")
        assert 'choices=["claude", "codex", "deepagents"]' in cli_source

    chair_judge = (package / "pipeline" / "scene_init" / "ingest" / "references" / "chair_type_judge.py")
    assert "cost_usd~" in chair_judge.read_text(encoding="utf-8")

    assert image_source.count("def generate_reference(") == 1
    active_generator = image_source.split("def generate_reference(", 1)[1].split("def normalize_reference(", 1)[0]
    assert "client.ImageClient(" in active_generator
    assert "OPENAI_API_KEY" not in active_generator
    assert "OPENROUTER_API_KEY" not in (checkout / "models.env").read_text(encoding="utf-8")

    # Exercise simultaneous first use with a fake client; this must not issue paid requests.
    from PIL import Image
    import io
    import image_client

    png = io.BytesIO()
    Image.new("RGB", (8, 8), "blue").save(png, format="PNG")
    fake_png = png.getvalue()
    constructions = []

    class FakeImageClient:
        def __init__(self, **kwargs):
            constructions.append(kwargs)
            time.sleep(0.05)

        def generate(self, context, prompt, reference, models):
            return SimpleNamespace(png=fake_png, model="black-forest-labs/flux-3-image-klein",
                                   request_id="offline-fake", attempts=1, cost_usd=0.009,
                                   cost_unknown=False)

    monkeypatch.setattr(image_client, "load_key", lambda _path: "offline-placeholder")
    monkeypatch.setattr(image_client, "ImageClient", FakeImageClient)
    records = tmp_path / "concurrent-flux-records.jsonl"
    monkeypatch.setenv("LR_REQUEST_RECORDS", str(records))
    module_spec = importlib.util.spec_from_file_location("issue29_test_image_gen", image_generation)
    image_gen = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(image_gen)
    sheet = tmp_path / "evidence.png"
    sheet.write_bytes(fake_png)
    failures = []

    def generate(index):
        try:
            image_gen.generate_reference(sheet, f"object {index}", tmp_path / f"ref-{index}.png", force=True)
        except Exception as error:  # noqa: BLE001
            failures.append(error)

    threads = [threading.Thread(target=generate, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not failures
    assert all(not thread.is_alive() for thread in threads)
    assert len(constructions) == 1
    assert len(list(tmp_path.glob("ref-*.png"))) == 8
