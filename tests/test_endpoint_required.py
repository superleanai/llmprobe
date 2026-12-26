"""No server is contacted unless the command line names one."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_inference as pi


@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(pi, "ENDPOINT", pi.ENDPOINT)
    monkeypatch.setattr(pi, "MODEL", pi.MODEL)

    def main(*argv):
        monkeypatch.setattr(sys, "argv", ["probe", *argv])
        pi.main()

    return main


@pytest.mark.parametrize("flags", [[], ["--strict-only"], ["--cors-only"], ["--render-md"]])
def test_missing_endpoint_is_an_error(run, tmp_path, flags):
    with pytest.raises(SystemExit) as e:
        run("--model", "m", *flags)
    assert "--endpoint" in str(e.value)
    assert not list(tmp_path.iterdir())  # refused before creating anything


def test_render_needs_only_the_report(run, tmp_path):
    report = tmp_path / "r.json"
    report.write_text(json.dumps({"model": "m"}))
    run("--model", "m", "--render-md", "--output", str(report))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["r.json", "r.md"]


def test_render_by_server(run, tmp_path):
    d = tmp_path / "reports" / "x.example" / "m"
    d.mkdir(parents=True)
    (d / "capabilities_m.json").write_text(json.dumps({"model": "m"}))
    run("--model", "m", "--render-md", "--server", "x.example")
    assert (d / "capabilities_m.md").exists()


def test_quick_summary_needs_no_endpoint(run):
    run("--quick-summary")
