"""The temperature sent must be one the endpoint accepts for the model."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_inference as pi


@pytest.mark.parametrize("endpoint, model, expected", [
    ("https://api.mistral.ai/v1", "mistral-5-flash", 1),
    ("https://api.mistral.ai/v1", "mistral-large-4", 0),
    ("https://api.kimi.com/coding/v1", "k3", 1),
    ("https://openrouter.ai/api/v1", "mistral-5-flash", 0),
])
def test_probe_temperature(monkeypatch, endpoint, model, expected):
    monkeypatch.setattr(pi, "ENDPOINT", endpoint)
    monkeypatch.setattr(pi, "MODEL", model)
    assert pi._probe_temperature() == expected
