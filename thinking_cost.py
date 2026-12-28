#!/usr/bin/env python3
"""Thinking cost of a model, per LLM call, from the sessions a coding agent already ran.

Reads the agentknit transcript store and reports, per model, how much wall clock and how many
reasoning tokens its calls spent: the whole distribution, not an average.

Two files describe one session, and both are needed:

* the transcript, `<store>/<model>/<date>/<HHMMSS>_<session>.jsonl`, written by the agent loop.
  Its `usage` record carries the token counts of one response (prompt, completion, reasoning,
  cached) but is stamped to the second;
* the journal, `<store>/<model>/<session>_journal.jsonl`, the durable write-ahead log, stamped to
  the millisecond. It records when each message enters the history: a `message` whose role is
  `tool` or `user` means the history is complete and the request goes out right after, a
  `message` whose role is `assistant` means the response is back.

So the wall of a call is the time from the last message before it to its own assistant message.
That is the whole request: queueing, prompt processing, reasoning and the visible answer. The
store holds no timestamp for the first token or for the switch from reasoning to content, so
thinking time is not separated from the rest of a call; it is identified by its reasoning tokens.

The two files are paired in write order, one `usage` record per assistant message. A timestamp
join would mispair about one call in a hundred: the transcript stamps are truncated to the
second and a fast model makes several calls per second.

Three things need care:

* **Compaction.** The response that triggers a compaction is logged, then the history is replaced
  (`reset_messages`, reason `compaction`), then that response is appended to the compacted
  history. Its wall therefore also contains the two compaction requests, whose own usage the
  agent does not log. Such calls are flagged `compaction`.
* **Agent-written messages.** The loop diagnostic ("Loop detected: ...") is an assistant message
  no model produced: it is not a call.
* **Requests without a response.** A request that hit the agent's completion cap produces an
  `error` record in the transcript and nothing in the journal. Its time is reported apart, as
  `timed_out`.

Usage:

    python3 thinking_cost.py                          # every model seen in the last 48 h
    python3 thinking_cost.py --models zai-glm-5-4 --hours 24
    python3 thinking_cost.py --json                   # the per-call table, one JSON array
    python3 thinking_cost.py --store ~/.local/share/agent_probe

The store is read as it is being written: a session that is running when the command starts
contributes the calls it has completed by then.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_STORE = Path(
    os.environ.get("AGENTKNIT_LOG_BASE") or Path.home() / ".local" / "share" / "agent_probe"
)
DEFAULT_HOURS = 48.0

# The agent writes this diagnostic itself when a tool-call cycle repeats: an assistant
# message that no model produced.
_LOOP_DIAGNOSTIC_PREFIX = "Loop detected: "

# Wall buckets of the histogram, in seconds: (upper bound, label). The last one is open.
_WALL_BUCKETS: tuple[tuple[float, str], ...] = (
    (1, "<1s"),
    (2, "1-2s"),
    (3, "2-3s"),
    (5, "3-5s"),
    (10, "5-10s"),
    (20, "10-20s"),
    (30, "20-30s"),
    (60, "30-60s"),
    (120, "1-2min"),
    (300, "2-5min"),
    (float("inf"), ">5min"),
)

# Reasoning-size buckets of a thinking call, in tokens: (upper bound, label).
_REASONING_BUCKETS: tuple[tuple[float, str], ...] = (
    (100, "1-99"),
    (1000, "100-999"),
    (5000, "1k-5k"),
    (10000, "5k-10k"),
    (20000, "10k-20k"),
    (float("inf"), ">20k"),
)


class Call:
    """One request a model answered.

    ``model`` is the model that answered. It is the store's directory for a session run on one
    model; for a session run on a best-effort tier that directory names the tier, and the model
    is read from the ``backend`` stamp of the usage record (``{'model': ...}``).
    """

    __slots__ = (
        "model",
        "session",
        "ts",
        "wall",
        "prompt",
        "completion",
        "reasoning",
        "cached",
        "compaction",
    )

    def __init__(
        self,
        model: str,
        session: str,
        ts: str,
        wall: float,
        usage: dict[str, Any],
        compaction: bool,
    ) -> None:
        self.model = model
        self.session = session
        self.ts = ts
        self.wall = wall
        self.prompt = int(usage.get("prompt_tokens") or 0)
        self.completion = int(usage.get("completion_tokens") or 0)
        self.reasoning = int(usage.get("reasoning_tokens") or 0)
        self.cached = int(usage.get("cached_tokens") or 0)
        self.compaction = compaction
        answered_by = usage.get("backend")
        if isinstance(answered_by, dict) and answered_by.get("model"):
            self.model = str(answered_by["model"])

    @property
    def thinks(self) -> bool:
        return self.reasoning > 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "session": self.session,
            "ts": self.ts,
            "kind": "call",
            "wall": round(self.wall, 3),
            "prompt_tokens": self.prompt,
            "completion_tokens": self.completion,
            "reasoning_tokens": self.reasoning,
            "cached_tokens": self.cached,
            "compaction": self.compaction,
        }


class TimedOut:
    """A request that hit the agent's completion cap and got no response."""

    __slots__ = ("model", "session", "ts", "wall")

    def __init__(self, model: str, session: str, ts: str, wall: float) -> None:
        self.model = model
        self.session = session
        self.ts = ts
        self.wall = wall

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "session": self.session,
            "ts": self.ts,
            "kind": "timed_out",
            "wall": round(self.wall, 3),
        }


def _records(path: Path) -> list[dict[str, Any]]:
    """Every JSON record of a transcript or journal file; a torn last line is skipped."""
    out = []
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def _journal_calls(records: list[dict[str, Any]]) -> list[tuple[str, str, bool]]:
    """The model calls of a journal, in order: (end, start, wall includes a compaction).

    A call ends at an assistant message and starts at the last message before it. A
    `reset_messages` that is not a compaction sits between two requests, so the next request
    starts there. A turn starts at its `turn_start` record; after a `turn_end` nothing starts
    until the next turn.
    """
    ends = []
    start = None
    pending_compaction = False
    for rec in records:
        kind = rec.get("type")
        if kind == "message":
            role = (rec.get("msg") or {}).get("role")
            if role == "assistant":
                content = str((rec.get("msg") or {}).get("content") or "")
                if start is not None and not content.startswith(_LOOP_DIAGNOSTIC_PREFIX):
                    ends.append((rec["ts"], start, pending_compaction))
                pending_compaction = False
                start = rec["ts"]
            else:
                start = rec["ts"]
        elif kind == "reset_messages":
            if rec.get("reason") == "compaction":
                # The response that triggered the compaction is appended after this record: its
                # request was sent after the last message that preceded the compaction, which
                # stays the start.
                pending_compaction = True
            else:
                start = rec["ts"]
        elif kind == "turn_start":
            start = rec["ts"]
        elif kind == "turn_end":
            start = None
    return ends


def load_session(
    model: str, session: str, journal: Path, transcripts: list[Path], cut: datetime
) -> list[Call | TimedOut]:
    """The calls and the timed-out requests of one session that ended at or after *cut*."""
    usages: list[dict[str, Any]] = []
    timed_out: list[TimedOut] = []
    for path in transcripts:
        for rec in _records(path):
            if rec.get("type") == "usage":
                usages.append(rec)
            elif (
                rec.get("type") == "error"
                and rec.get("error_class") == "CompletionTimeoutError"
                and datetime.fromisoformat(rec["ts"]) >= cut
            ):
                timed_out.append(
                    TimedOut(model, session, rec["ts"], float(rec.get("elapsed_s") or 0))
                )
    # A session resumed in a new process gets a new transcript; the journal is shared.
    usages.sort(key=lambda rec: rec["ts"])

    ends = _journal_calls(_records(journal))
    if len(ends) != len(usages):
        # Either the session is running and its transcript is one record ahead of its journal,
        # or the journal holds the calls of an earlier process whose transcript is gone. The
        # surplus is at the start of the journal, the lag at its end.
        surplus = len(ends) - len(usages)
        print(
            f"{model} {session}: {len(ends)} calls for {len(usages)} usage records "
            f"(difference {surplus})",
            file=sys.stderr,
        )
        if surplus > 0:
            ends = ends[surplus:]
        else:
            usages = usages[: len(ends)]

    out: list[Call | TimedOut] = []
    for (end, start, compaction), usage in zip(ends, usages, strict=True):
        if datetime.fromisoformat(end) >= cut:
            out.append(
                Call(
                    model,
                    session,
                    end,
                    (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds(),
                    usage,
                    compaction,
                )
            )
    out.extend(timed_out)
    return out


def load(models: list[str] | None, hours: float, store: Path) -> list[Call | TimedOut]:
    """Every call and timed-out request of *models* that ended in the last *hours*."""
    cut = datetime.now().astimezone() - timedelta(hours=hours)
    if models is None:
        models = sorted(p.name for p in store.iterdir() if p.is_dir())
    out: list[Call | TimedOut] = []
    for model in models:
        for journal in sorted(store.glob(f"{model}/*_journal.jsonl")):
            if datetime.fromtimestamp(journal.stat().st_mtime).astimezone() < cut:
                continue
            session = journal.name[: -len("_journal.jsonl")]
            transcripts = sorted(store.glob(f"{model}/*/*_{session}.jsonl"))
            out.extend(load_session(model, session, journal, transcripts, cut))
    return out


# ── distributions ───────────────────────────────────────────────────────────────

_QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90, 0.99)
_QUANTILE_NAMES = ("p10", "p25", "p50", "p75", "p90", "p99")


def _quantiles(values: list[float]) -> list[float]:
    ordered = sorted(values)
    return [ordered[min(len(ordered) - 1, int(len(ordered) * q))] for q in _QUANTILES]


def _row(label: str, values: list[float], fmt: str = "{:.0f}") -> str:
    if not values:
        return f"  {label:<30} (none)"
    cells = [fmt.format(v) for v in _quantiles(values)]
    return (
        f"  {label:<30} "
        + "  ".join(f"{name} {cell:>8}" for name, cell in zip(_QUANTILE_NAMES, cells, strict=True))
        + f"  max {fmt.format(max(values)):>8}  mean {fmt.format(statistics.mean(values)):>8}"
    )


def _bucketize(values: list[float], buckets: tuple[tuple[float, str], ...]) -> list[int]:
    counts = [0] * len(buckets)
    for v in values:
        for i, (upper, _) in enumerate(buckets):
            if v < upper:
                counts[i] += 1
                break
    return counts


def _histogram(
    values: list[float], buckets: tuple[tuple[float, str], ...], width: int = 50
) -> list[str]:
    counts = _bucketize(values, buckets)
    peak = max(counts) or 1
    return [
        f"    {label:>9} {n:6d} {n / len(values) * 100:5.1f}% {'█' * (width * n // peak)}"
        for (_, label), n in zip(buckets, counts, strict=True)
    ]


def _share_top(values: list[float], fraction: float) -> float:
    """Share of the sum held by the largest ``fraction`` of *values* (0 when the sum is 0)."""
    if not values or sum(values) == 0:
        return 0.0
    ordered = sorted(values, reverse=True)
    top = ordered[: max(1, int(len(ordered) * fraction))]
    return sum(top) / sum(ordered)


def report(model: str, calls: list[Call], timed_out: list[TimedOut]) -> str:
    """The thinking-cost report of one model, as text."""
    thinking = [c for c in calls if c.thinks]
    plain = [c for c in calls if not c.thinks]
    compaction = [c for c in calls if c.compaction]
    wall = sum(c.wall for c in calls)
    completion = sum(c.completion for c in calls)
    reasoning = sum(c.reasoning for c in calls)
    sessions = len({c.session for c in calls})
    lines = [
        f"\n===== {model}: {len(calls)} calls in {sessions} session{'s' if sessions != 1 else ''}"
    ]
    if calls:
        lines.append(f"      {min(c.ts for c in calls)[:16]} .. {max(c.ts for c in calls)[:16]}")
    lines += [
        f"  wall {wall / 60:.1f} min = thinking calls {sum(c.wall for c in thinking) / 60:.1f} min"
        f" + no-reasoning calls {sum(c.wall for c in plain) / 60:.1f} min"
        f"   (+ {sum(t.wall for t in timed_out) / 60:.1f} min in {len(timed_out)}"
        f" requests that got no response)",
        f"  of which {len(compaction)} calls whose wall includes the compaction requests:"
        f" {sum(c.wall for c in compaction) / 60:.1f} min (their own usage is not logged)",
        f"  reasoning {reasoning:,} tok = {reasoning / completion * 100 if completion else 0:.1f}%"
        f" of {completion:,} completion; {len(thinking)} calls think"
        f" ({len(thinking) / len(calls) * 100 if calls else 0:.1f}%)",
    ]
    if not calls:
        return "\n".join(lines)
    lines += [
        f"  calls that think ({len(thinking)}):",
        _row("wall s", [c.wall for c in thinking], "{:.1f}"),
        _row("reasoning tokens", [c.reasoning for c in thinking]),
        _row("reasoning % of completion", [c.reasoning / c.completion * 100 for c in thinking]),
        _row(
            "reasoning tokens per wall s", [c.reasoning / c.wall for c in thinking if c.wall >= 1]
        ),
        f"  calls with no reasoning ({len(plain)}):",
        _row("wall s", [c.wall for c in plain], "{:.1f}"),
        _row("completion tokens", [c.completion for c in plain]),
        f"  share of wall: top 1% of calls {_share_top([c.wall for c in calls], 0.01) * 100:.0f}%,"
        f" top 10% {_share_top([c.wall for c in calls], 0.10) * 100:.0f}%",
        f"  share of reasoning tokens: top 1% of calls"
        f" {_share_top([c.reasoning for c in calls], 0.01) * 100:.0f}%,"
        f" top 10 calls {_share_top([c.reasoning for c in calls], 10 / len(calls)) * 100:.0f}%",
        "  thinking calls by reasoning size:",
    ]
    lower: float = 1
    for upper, label in _REASONING_BUCKETS:
        group = [c for c in thinking if lower <= c.reasoning < upper]
        lower = upper
        if group:
            lines.append(
                f"    {label:>9} {len(group):4d} calls ({len(group) / len(thinking) * 100:5.1f}%)"
                f"  wall {sum(c.wall for c in group) / 60:6.1f} min"
                f"  reasoning {sum(c.reasoning for c in group):9,d}"
            )
    lines.append("  wall per call, all calls:")
    lines.extend(_histogram([c.wall for c in calls], _WALL_BUCKETS))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="thinking_cost.py",
        description="Thinking cost per LLM call, per model, from the sessions a coding agent "
        "already ran: wall clock and reasoning tokens, whole distribution.",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        metavar="MODEL",
        help="model directories of the store to read (default: every one)",
    )
    parser.add_argument(
        "--hours",
        type=float,
        default=DEFAULT_HOURS,
        metavar="N",
        help=f"window, in hours, ending now (default: {DEFAULT_HOURS:g})",
    )
    parser.add_argument(
        "--store",
        type=Path,
        default=DEFAULT_STORE,
        metavar="DIR",
        help="the agent's transcript store (default: $AGENTKNIT_LOG_BASE, else "
        "~/.local/share/agent_probe)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="print the per-call table as one JSON array instead of the report",
    )
    args = parser.parse_args(argv)

    entries = load(args.models, args.hours, args.store)
    if args.as_json:
        json.dump([e.as_dict() for e in entries], sys.stdout)
        print()
        return 0
    calls = [e for e in entries if isinstance(e, Call)]
    timed_out = [e for e in entries if isinstance(e, TimedOut)]
    by_model: Counter[str] = Counter()
    for entry in entries:
        by_model[entry.model] += 1
    print(
        f"{len(calls)} calls and {len(timed_out)} unanswered requests in the last "
        f"{args.hours:g} h, in {len(by_model)} model{'s' if len(by_model) != 1 else ''}"
    )
    for model in sorted(by_model):
        print(
            report(
                model,
                [c for c in calls if c.model == model],
                [t for t in timed_out if t.model == model],
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
