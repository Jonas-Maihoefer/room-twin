import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from install_upstream import _install_runtime_image_model_default


def test_image_model_cli_default_uses_selected_settings(tmp_path):
    paths = tmp_path / "pipeline" / "scene_init"
    paths.mkdir(parents=True)
    source = paths / "paths.py"
    source.write_text('from litereality_agent.settings import load_settings\nDEFAULT_IMAGE_MODEL = "gpt-image-2"\n')

    _install_runtime_image_model_default(tmp_path)
    first = source.read_text()
    _install_runtime_image_model_default(tmp_path)

    assert "DEFAULT_IMAGE_MODEL = load_settings().image_model" in first
    assert source.read_text() == first
