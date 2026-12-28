"""Thinking cost per LLM call, from the sessions a coding agent already ran."""

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import thinking_cost as tc


def _iso(offset_seconds: float, base: datetime | None = None) -> str:
    """A journal-style millisecond stamp, *offset_seconds* after *base*.

    Without *base*, a module-level instant taken once per test: stamping each record at its own
    "now" lets the clock advance between two records and turns a 10.000 s call into 10.001 s.
    """
    return ((base or _BASE) + timedelta(seconds=offset_seconds)).isoformat(timespec="milliseconds")


_BASE = datetime.now().astimezone()


def _journal(*records: dict) -> str:
    return "".join(json.dumps(r) + "\n" for r in records)


def _transcript(*records: dict) -> str:
    return "".join(json.dumps(r) + "\n" for r in records)


def _msg(role: str, ts: str, content: str = "", **extra) -> dict:
    return {"type": "message", "ts": ts, "msg": {"role": role, "content": content, **extra}}


def _usage(ts: str, completion: int, reasoning: int = 0, prompt: int = 100) -> dict:
    return {
        "type": "usage",
        "ts": ts,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "reasoning_tokens": reasoning,
        "cached_tokens": 0,
    }


def _store(
    tmp_path: Path,
    model: str,
    session: str,
    journal: str,
    transcript: str,
    date: str = "2026-12-28",
    prefix: str = "101010",
) -> Path:
    """Write one session as the agent lays it out: a journal beside a dated transcript."""
    root = tmp_path / "store"
    (root / model / date).mkdir(parents=True, exist_ok=True)
    (root / model / f"{session}_journal.jsonl").write_text(journal)
    (root / model / date / f"{prefix}_{session}.jsonl").write_text(transcript)
    return root


# ── the wall of one call ────────────────────────────────────────────────────────


def test_wall_is_the_time_from_the_completed_history_to_the_response(tmp_path: Path) -> None:
    """A call starts when the history is complete and ends at its assistant message."""
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            {"type": "turn_start", "ts": _iso(-100), "task": "go"},
            _msg("user", _iso(-99.9)),
            _msg("assistant", _iso(-90.5), tool_calls=[{"id": "a"}]),
            _msg("tool", _iso(-90.4)),
            _msg("assistant", _iso(-80.25)),
        ),
        _transcript(
            {"type": "session_start", "ts": _iso(-100)},
            _usage(_iso(-91), 50, 40),
            _usage(_iso(-81), 20, 0),
        ),
    )
    calls = tc.load(["m"], 48, store)
    assert [round(c.wall, 3) for c in calls] == [9.4, 10.15]
    assert [(c.completion, c.reasoning) for c in calls] == [(50, 40), (20, 0)]


def test_a_tool_result_is_the_start_of_the_next_call(tmp_path: Path) -> None:
    """The request after a tool call goes out once the tool's result is in the history."""
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            _msg("user", _iso(-50)),
            _msg("assistant", _iso(-49)),
            _msg("tool", _iso(-40.0)),
            _msg("assistant", _iso(-35.5)),
        ),
        _transcript(_usage(_iso(-50), 10), _usage(_iso(-36), 10)),
    )
    calls = tc.load(["m"], 48, store)
    assert [round(c.wall, 3) for c in calls] == [1.0, 4.5]


def test_the_operator_s_thinking_time_is_not_model_time(tmp_path: Path) -> None:
    """A turn that ends, then a new prompt minutes later: the next call starts at the prompt."""
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            {"type": "turn_start", "ts": _iso(-600), "task": "one"},
            _msg("user", _iso(-600)),
            _msg("assistant", _iso(-590)),
            {"type": "turn_end", "ts": _iso(-589)},
            {"type": "turn_start", "ts": _iso(-60), "task": "two"},
            _msg("user", _iso(-60)),
            _msg("assistant", _iso(-50)),
        ),
        _transcript(_usage(_iso(-591), 10), _usage(_iso(-51), 10)),
    )
    calls = tc.load(["m"], 48, store)
    assert [round(c.wall, 3) for c in calls] == [10.0, 10.0]


# ── what is not a call ─────────────────────────────────────────────────────────


def test_the_loop_diagnostic_is_not_a_model_call(tmp_path: Path) -> None:
    """The agent writes 'Loop detected: ...' itself: no request produced it."""
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            _msg("user", _iso(-30)),
            _msg("assistant", _iso(-20), tool_calls=[{"id": "a"}]),
            _msg("tool", _iso(-19.9)),
            _msg("assistant", _iso(-19.8), "Loop detected: 3 consecutive repetitions"),
            {"type": "turn_end", "ts": _iso(-19.7)},
        ),
        _transcript(_usage(_iso(-21), 10)),
    )
    calls = tc.load(["m"], 48, store)
    assert len(calls) == 1
    assert round(calls[0].wall, 3) == 10.0


# ── compaction ─────────────────────────────────────────────────────────────────


def test_the_response_that_triggered_a_compaction_is_a_call_that_includes_it(
    tmp_path: Path,
) -> None:
    """Its request was sent before the compaction and its message is appended after the reset,
    so its wall holds the two compaction requests too; it is flagged."""
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            _msg("user", _iso(-100)),
            _msg("assistant", _iso(-90), tool_calls=[{"id": "a"}]),
            _msg("tool", _iso(-89.9)),
            {"type": "reset_messages", "reason": "compaction", "ts": _iso(-20), "messages": []},
            _msg("assistant", _iso(-19.9), tool_calls=[{"id": "b"}]),
            _msg("tool", _iso(-19.8)),
            _msg("assistant", _iso(-10)),
        ),
        _transcript(
            _usage(_iso(-91), 10),
            _usage(_iso(-21), 500, 450),
            {"type": "compaction", "ts": _iso(-20)},
            _usage(_iso(-11), 10),
        ),
    )
    calls = tc.load(["m"], 48, store)
    assert [round(c.wall, 3) for c in calls] == [10.0, 70.0, 9.8]
    assert [c.compaction for c in calls] == [False, True, False]
    assert calls[1].reasoning == 450


def test_a_reset_that_is_not_a_compaction_starts_the_next_call(tmp_path: Path) -> None:
    """A merged user message replaces the history between two requests."""
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            _msg("user", _iso(-100)),
            _msg("assistant", _iso(-90)),
            {"type": "reset_messages", "reason": "user_merge", "ts": _iso(-50), "messages": []},
            _msg("assistant", _iso(-40)),
        ),
        _transcript(_usage(_iso(-91), 10), _usage(_iso(-41), 10)),
    )
    calls = tc.load(["m"], 48, store)
    assert [round(c.wall, 3) for c in calls] == [10.0, 10.0]
    assert [c.compaction for c in calls] == [False, False]


# ── requests without a response ─────────────────────────────────────────────────


def test_a_request_that_hit_the_completion_cap_is_reported_apart(tmp_path: Path) -> None:
    """It leaves an error record in the transcript and nothing in the journal."""
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            {"type": "turn_start", "ts": _iso(-400), "task": "go"},
            _msg("user", _iso(-400)),
            {"type": "turn_end", "ts": _iso(-99)},
        ),
        _transcript(
            {
                "type": "error",
                "error_class": "CompletionTimeoutError",
                "elapsed_s": 300.17,
                "ts": _iso(-100),
            }
        ),
    )
    entries = tc.load(["m"], 48, store)
    assert [type(e).__name__ for e in entries] == ["TimedOut"]
    assert entries[0].wall == 300.17
    assert entries[0].as_dict()["kind"] == "timed_out"


def test_another_error_is_not_a_timed_out_request(tmp_path: Path) -> None:
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            {"type": "turn_start", "ts": _iso(-400), "task": "go"},
            _msg("user", _iso(-400)),
            {"type": "turn_end", "ts": _iso(-99)},
        ),
        _transcript(
            {"type": "error", "error_class": "HTTPStatusError", "elapsed_s": 0.2, "ts": _iso(-100)}
        ),
    )
    assert tc.load(["m"], 48, store) == []


# ── the window and the layout of the store ─────────────────────────────────────


def test_only_calls_that_ended_in_the_window_are_reported(tmp_path: Path) -> None:
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            _msg("user", _iso(-80 * 3600)),
            _msg("assistant", _iso(-80 * 3600 + 5)),
            _msg("tool", _iso(-10)),
            _msg("assistant", _iso(-5)),
        ),
        _transcript(_usage(_iso(-80 * 3600 + 4), 10), _usage(_iso(-6), 10)),
    )
    calls = tc.load(["m"], 48, store)
    assert [round(c.wall, 3) for c in calls] == [5.0]


def test_a_journal_untouched_since_the_window_is_not_read(tmp_path: Path) -> None:
    """The journal's modification time is the cheap test; a call that ended inside the window
    is still reported when the journal was last written before it."""
    old = tmp_path / "store" / "m"
    old.mkdir(parents=True)
    journal = old / "s1_journal.jsonl"
    journal.write_text(
        _journal(_msg("user", _iso(-80 * 3600)), _msg("assistant", _iso(-80 * 3600 + 10)))
    )
    os.utime(journal, ((datetime.now() - timedelta(hours=79)).timestamp(),) * 2)
    assert tc.load(["m"], 48, tmp_path / "store") == []
    # the same journal, written again inside the window: its old calls stay outside the window
    journal.write_text(
        _journal(
            _msg("user", _iso(-80 * 3600)),
            _msg("assistant", _iso(-80 * 3600 + 10)),
            _msg("tool", _iso(-10)),
            _msg("assistant", _iso(-5)),
        )
    )
    (tmp_path / "store" / "m" / "2026-12-28").mkdir()
    (tmp_path / "store" / "m" / "2026-12-28" / "101010_s1.jsonl").write_text(
        _transcript(_usage(_iso(-80 * 3600 + 9), 10), _usage(_iso(-6), 20))
    )
    calls = tc.load(["m"], 48, tmp_path / "store")
    assert [(round(c.wall, 3), c.completion) for c in calls] == [(5.0, 20)]


def test_a_session_resumed_in_a_new_process_keeps_one_journal_and_two_transcripts(
    tmp_path: Path,
) -> None:
    """Each process writes its own transcript; the usage records are merged in time order."""
    root = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            _msg("user", _iso(-100)),
            _msg("assistant", _iso(-90)),
            {"type": "turn_end", "ts": _iso(-89)},
            {"type": "turn_start", "ts": _iso(-50), "task": "again"},
            _msg("user", _iso(-50)),
            _msg("assistant", _iso(-40)),
        ),
        _transcript(_usage(_iso(-91), 10)),
        date="2026-12-27",
        prefix="090000",
    )
    (root / "m" / "2026-12-28").mkdir()
    (root / "m" / "2026-12-28" / "101010_s1.jsonl").write_text(_transcript(_usage(_iso(-41), 20)))
    calls = tc.load(["m"], 48, store=root)
    assert [(round(c.wall, 3), c.completion) for c in calls] == [(10.0, 10), (10.0, 20)]


def test_a_journal_whose_earlier_transcript_is_gone_pairs_the_calls_it_can_account_for(
    tmp_path: Path,
) -> None:
    """Two calls in the journal, one usage record left: the first call has no transcript."""
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            _msg("user", _iso(-100)),
            _msg("assistant", _iso(-90)),
            _msg("tool", _iso(-89.9)),
            _msg("assistant", _iso(-80)),
        ),
        _transcript(_usage(_iso(-81), 10)),
    )
    calls = tc.load(["m"], 48, store)
    assert len(calls) == 1
    assert (round(calls[0].wall, 3), calls[0].completion) == (9.9, 10)


def test_a_running_session_whose_transcript_is_one_record_ahead_is_paired_on_its_calls(
    tmp_path: Path,
) -> None:
    """The usage record precedes the assistant message: a live session can show one more."""
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(
            _msg("user", _iso(-100)),
            _msg("assistant", _iso(-90)),
            _msg("tool", _iso(-89.9)),
            _msg("assistant", _iso(-80)),
        ),
        _transcript(_usage(_iso(-91), 10), _usage(_iso(-81), 20), _usage(_iso(-70), 99)),
    )
    calls = tc.load(["m"], 48, store)
    assert [(round(c.wall, 3), c.completion) for c in calls] == [(10.0, 10), (9.9, 20)]


def test_a_torn_last_line_is_ignored(tmp_path: Path) -> None:
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(_msg("user", _iso(-100)), _msg("assistant", _iso(-90)))
        + '{"type": "message", "ts": "2026-12-28T0',
        _transcript(_usage(_iso(-91), 10)) + '{"type": "usage", "ts"',
    )
    calls = tc.load(["m"], 48, store)
    assert len(calls) == 1


def test_a_call_is_reported_under_the_model_that_answered_not_the_tier_that_was_asked(
    tmp_path: Path,
) -> None:
    """A best-effort tier's directory names the tier; usage records stamp the answering model."""
    store = _store(
        tmp_path,
        "best-effort-medium",
        "s1",
        _journal(_msg("user", _iso(-100)), _msg("assistant", _iso(-90))),
        _transcript(
            {
                **_usage(_iso(-91), 10),
                "backend": {"backend": "x-completions.py --model m", "model": "m"},
            }
        ),
    )
    calls = tc.load(["best-effort-medium"], 48, store)
    assert [c.model for c in calls] == ["m"]
    assert calls[0].as_dict()["model"] == "m"


def test_every_model_directory_is_read_when_none_is_named(tmp_path: Path) -> None:
    for model in ("a-model", "b-model"):
        _store(
            tmp_path,
            model,
            f"{model}-s",
            _journal(_msg("user", _iso(-100)), _msg("assistant", _iso(-90))),
            _transcript(_usage(_iso(-91), 10)),
        )
    assert sorted(c.model for c in tc.load(None, 48, tmp_path / "store")) == ["a-model", "b-model"]


# ── the report ──────────────────────────────────────────────────────────────────


def _call(wall: float, completion: int, reasoning: int = 0, compaction: bool = False) -> tc.Call:
    return tc.Call(
        "m",
        "s",
        _iso(-wall),
        wall,
        {"completion_tokens": completion, "reasoning_tokens": reasoning},
        compaction,
    )


def test_the_report_splits_wall_between_thinking_and_other_calls(capsys) -> None:
    text = tc.report(
        "m",
        [_call(10.0, 100, 90), _call(2.0, 50), _call(3.0, 50, 5, compaction=True)],
        [tc.TimedOut("m", "s", _iso(-1), 300.0)],
    )
    assert "wall 0.2 min = thinking calls 0.2 min + no-reasoning calls 0.0 min" in text
    assert "(+ 5.0 min in 1 requests that got no response)" in text
    assert "1 calls whose wall includes the compaction requests: 0.1 min" in text
    assert "reasoning 95 tok = 47.5% of 200 completion; 2 calls think (66.7%)" in text


def test_the_report_of_a_model_without_calls_does_not_crash() -> None:
    text = tc.report("m", [], [tc.TimedOut("m", "s", _iso(-1), 300.0)])
    assert "===== m: 0 calls in 0 sessions" in text
    assert "(+ 5.0 min in 1 requests that got no response)" in text


def test_the_histogram_spreads_over_the_widest_bucket() -> None:
    lines = tc._histogram([0.5, 1.5, 1.5, 1.5, 400.0], tc._WALL_BUCKETS)
    assert [line.split()[0] for line in lines][:2] == ["<1s", "1-2s"]
    assert lines[1].count("█") == 50  # the fullest bucket spans the whole width
    assert lines[0].count("█") == 16  # 1 of 3 calls: a third of that width
    assert lines[-1].split()[0] == ">5min"


def test_the_share_of_the_largest_calls_is_a_share_of_the_sum() -> None:
    assert tc._share_top([1.0] * 99 + [99.0], 0.01) == pytest.approx(0.5)
    assert tc._share_top([], 0.01) == 0.0
    assert tc._share_top([0.0, 0.0], 0.5) == 0.0


def test_quantiles_of_a_small_sample_are_values_of_that_sample() -> None:
    assert tc._quantiles([3.0, 1.0, 2.0]) == [1.0, 1.0, 2.0, 3.0, 3.0, 3.0]
    assert tc._row("x", []).endswith("(none)")


def test_json_output_is_one_array_with_the_calls_and_the_unanswered_requests(
    capsys, tmp_path: Path
) -> None:
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(_msg("user", _iso(-100)), _msg("assistant", _iso(-90))),
        _transcript(
            _usage(_iso(-91), 10, 4),
            {
                "type": "error",
                "error_class": "CompletionTimeoutError",
                "elapsed_s": 300.0,
                "ts": _iso(-50),
            },
        ),
    )
    assert tc.main(["--store", str(store), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [e["kind"] for e in out] == ["call", "timed_out"]
    assert out[0] == {
        "model": "m",
        "session": "s1",
        "ts": out[0]["ts"],
        "kind": "call",
        "wall": 10.0,
        "prompt_tokens": 100,
        "completion_tokens": 10,
        "reasoning_tokens": 4,
        "cached_tokens": 0,
        "compaction": False,
    }
    assert out[1]["wall"] == 300.0


def test_the_text_report_names_the_model_and_its_calls(capsys, tmp_path: Path) -> None:
    store = _store(
        tmp_path,
        "m",
        "s1",
        _journal(_msg("user", _iso(-100)), _msg("assistant", _iso(-90))),
        _transcript(_usage(_iso(-91), 10, 4)),
    )
    assert tc.main(["--store", str(store)]) == 0
    out = capsys.readouterr().out
    assert "1 calls and 0 unanswered requests in the last 48 h, in 1 model" in out
    assert "===== m: 1 calls in 1 session" in out
    assert "wall 0.2 min = thinking calls 0.2 min + no-reasoning calls 0.0 min" in out
