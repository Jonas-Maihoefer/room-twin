import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def isolate_experiment_dotenv(monkeypatch):
    # Tests must never inherit secrets or mode from a developer's real experiment .env.
    import trellis_service

    monkeypatch.setattr(trellis_service, "ENV_CONFIG", {})
