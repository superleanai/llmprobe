"""TPUT: output tokens per second, measured on a streamed reply."""
import json
import shutil
import sys
from pathlib import Path

import openai
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_inference as pi


class _Clock:
    """A monotonic clock that only moves when a chunk is delivered."""

    def __init__(self, gap=0.1):
        self.now = 0.0
        self.gap = gap

    def monotonic(self):
        return self.now


def _chunk(content=None, thinking=None, finish=None, usage=None):
    delta = {}
    if content is not None:
        delta["content"] = content
    if thinking is not None:
        delta["thinking"] = thinking
    body = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage is not None:
        body["usage"] = usage
    return openai.types.chat.ChatCompletionChunk.model_validate(body)


def _serve(monkeypatch, chunks, gap=0.1, fail=None):
    """Replace the client with one that streams `chunks`, one every `gap` seconds."""
    clock = _Clock(gap)
    monkeypatch.setattr(pi, "time", type("T", (), {"monotonic": staticmethod(clock.monotonic)}))
    seen = []

    def create(**kwargs):
        seen.append(kwargs)
        if fail:
            raise fail
        clock.now += 0.5  # time to first chunk

        def gen():
            for c in chunks:
                clock.now += gap
                yield c
        return gen()

    client = type("C", (), {})()
    client.chat = type("Chat", (), {})()
    client.chat.completions = type("Completions", (), {})()
    client.chat.completions.create = create
    return client, seen


def _usage(completion_tokens, reasoning_tokens=0):
    return {"prompt_tokens": 5, "completion_tokens": completion_tokens,
            "total_tokens": 5 + completion_tokens,
            "completion_tokens_details": {"reasoning_tokens": reasoning_tokens}}


def test_tokens_per_second_from_reported_usage(monkeypatch):
    """Known positive: 100 tokens over the 0.9s between first and last token.

    Ten chunks 0.1s apart span 0.9s (nine gaps), so the rate is 100 / 0.9.
    """
    chunks = [_chunk(content="a") for _ in range(10)] + [_chunk(finish="stop"),
                                                         _chunk(usage=_usage(100))]
    client, seen = _serve(monkeypatch, chunks)
    result = pi.throughput_test_round(client)
    r = result["throughput_results"]["basic"]
    assert r["completion_tokens"] == 100
    assert r["generation_seconds"] == pytest.approx(0.9)
    assert r["output_tokens_per_second"] == 111.1
    assert r["time_to_first_token_seconds"] == pytest.approx(0.6)
    assert r["total_seconds"] == pytest.approx(1.7)
    assert r["pass"] is True
    assert seen[0]["stream_options"] == {"include_usage": True}
    assert result["throughput_passed"] == 1


def test_no_usage_gives_no_rate(monkeypatch):
    """Known negative: without a token count there is no rate, only timings."""
    chunks = [_chunk(content="a") for _ in range(10)] + [_chunk(finish="stop")]
    client, _ = _serve(monkeypatch, chunks)
    r = pi.throughput_test_round(client)["throughput_results"]["basic"]
    assert r["completion_tokens"] is None
    assert r["output_tokens_per_second"] is None
    assert r["pass"] is False
    assert "no token count" in r["error"]


def test_single_chunk_is_not_a_rate(monkeypatch):
    """Boundary: one chunk carries no interval to divide by."""
    client, _ = _serve(monkeypatch, [_chunk(content="a", finish="stop", usage=_usage(50))])
    r = pi.throughput_test_round(client)["throughput_results"]["basic"]
    assert r["output_tokens_per_second"] is None
    assert r["pass"] is False


def test_rate_excludes_time_to_first_token(monkeypatch):
    """The rate is tokens over generation time, not over total request time."""
    chunks = [_chunk(content="a") for _ in range(5)] + [_chunk(finish="stop"), _chunk(usage=_usage(100))]
    client, _ = _serve(monkeypatch, chunks, gap=0.2)
    r = pi.throughput_test_round(client)["throughput_results"]["basic"]
    assert r["generation_seconds"] == pytest.approx(0.8)
    assert r["output_tokens_per_second"] == 125.0
    assert r["total_seconds"] == pytest.approx(1.9)


def test_reasoning_tokens_count_as_output(monkeypatch):
    """A reasoning model's thinking is generated output and is counted."""
    chunks = [_chunk(thinking="t") for _ in range(5)] + [_chunk(content="a") for _ in range(5)]
    chunks += [_chunk(finish="stop"), _chunk(usage=_usage(100, reasoning_tokens=80))]
    client, _ = _serve(monkeypatch, chunks)
    r = pi.throughput_test_round(client)["throughput_results"]["basic"]
    assert r["completion_tokens"] == 100
    assert r["reasoning_tokens"] == 80
    assert r["output_tokens_per_second"] == 111.1


def test_request_failure_is_reported_not_raised(monkeypatch):
    client, _ = _serve(monkeypatch, [], fail=RuntimeError("boom"))
    result = pi.throughput_test_round(client)
    assert "boom" in result["throughput_results"]["basic"]["error"]
    assert result["throughput_passed"] == 0


def test_report_states(monkeypatch):
    chunks = [_chunk(content="a") for _ in range(10)] + [_chunk(finish="stop"), _chunk(usage=_usage(100))]
    client, _ = _serve(monkeypatch, chunks)
    result = pi.throughput_test_round(client)
    md = pi.render_markdown_report({"model": "m", "throughput_test": result})
    assert "| `TPUT` | 111.1 tok/s |" in md
    assert "## Output throughput (`TPUT`)" in md
    assert f"| `TPUT` | *({pi._NO_DATA_NOTE})* |" in pi.render_markdown_report({"model": "m"})
    assert "--no-throughput-test" in pi.render_markdown_report({"model": "m", "throughput_test": None})
    assert "no token count" in pi.render_markdown_report(
        {"model": "m", "throughput_test": pi.throughput_test_round(_serve(monkeypatch, [])[0])})


def test_throughput_only_refreshes_an_existing_report(monkeypatch, tmp_path):
    chunks = [_chunk(content="a") for _ in range(10)] + [_chunk(finish="stop"), _chunk(usage=_usage(100))]
    client, _ = _serve(monkeypatch, chunks)
    monkeypatch.setattr(pi, "make_client", lambda key: client)
    out = tmp_path / "capabilities_m.json"
    out.write_text(json.dumps({"model": "m", "status": "ok", "quote_test": {"kept": True}}))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FAKE_KEY", "k")
    monkeypatch.setattr(sys, "argv", ["probe", "--endpoint", "https://x.example/v1", "--model", "m",
                                      "--key-name", "FAKE_KEY", "--output", str(out), "--throughput-only"])
    # main() repoints the global probe directory at this run; registering the
    # clean value first lets monkeypatch put it back afterwards.
    monkeypatch.setattr(pi, "_PROBE_DIR", None)
    pi.main()
    saved = json.loads(out.read_text())
    assert saved["quote_test"] == {"kept": True}
    assert saved["throughput_test"]["throughput_passed"] == 1
    assert "## Output throughput (`TPUT`)" in (tmp_path / "capabilities_m.md").read_text()
    # The round's transcript is filed under the run's own probe directory.
    assert json.loads((tmp_path / "probes" / "m" / "throughput_basic.json").read_text())["pass"] is True
    shutil.rmtree(tmp_path / "probes")
