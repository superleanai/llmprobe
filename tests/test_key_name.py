"""The API key is read from INFERENCE_API_KEY unless --key-name says otherwise."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_inference as pi


def test_default_key_name(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["probe"])
    monkeypatch.setenv("INFERENCE_API_KEY", "k")
    assert pi.parse_args().key_name == "INFERENCE_API_KEY"
    assert pi.get_api_key() == "k"


def test_key_name_can_be_overridden(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["probe", "--key-name", "OTHER_KEY"])
    assert pi.parse_args().key_name == "OTHER_KEY"
