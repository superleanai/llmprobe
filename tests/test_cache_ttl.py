"""Tests for the CACH prompt-cache TTL measurement round.

The fake endpoint below is a real cache on a virtual clock: an entry is
warm while (now - its last touch) < its TTL, and time only moves through
time.sleep and per-call latency. Deciding warmth from anything else (a
generation number, a call index) is how a bug that never checked a prefix
older than 30 min passed this suite.
"""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_inference as pi


class FakeCacheEndpoint:
    """Chat endpoint with a prefix cache on a virtual clock.

    ttl(prefix) -> seconds an entry lives after its last touch (sliding, as
    most providers document). provider(n) -> upstream name for call n.
    """

    def __init__(self, ttl, latency=2.0, provider=None, report=True, omit_zero=False):
        self.now = 0.0
        self.ttl, self.latency, self.provider = ttl, latency, provider
        self.report, self.omit_zero = report, omit_zero
        self.touched: dict[str, float] = {}
        self.touches: dict[str, int] = {}
        self.calls: list[dict] = []
        self.ages: list[tuple[str, float]] = []  # (tag, age since previous touch) for checks
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def sleep(self, s):
        self.now += max(s, 0)

    def monotonic(self):
        return self.now

    def create(self, **kw):
        self.calls.append(kw)
        content = kw["messages"][0]["content"]
        if isinstance(content, list):
            content = "".join(block["text"] for block in content)
        prefix, tag = content.split("\n\nQuestion (")[0], content.split("Question (")[1].split(")")[0]
        self.now += self.latency
        last = self.touched.get(prefix)
        if "_check_" in tag:
            self.ages.append((tag, self.now - last))
        warm = last is not None and self.now - last < self.ttl(prefix)
        self.touched[prefix] = self.now
        self.touches[prefix] = self.touches.get(prefix, 0) + 1
        payload = {"prompt_tokens": 2600, "completion_tokens": 3}
        if self.report and not (self.omit_zero and not warm):
            payload["prompt_cache_hit_tokens"] = 2500 if warm else 0
        usage = SimpleNamespace(prompt_tokens=2600, completion_tokens=3, model_dump=lambda: dict(payload))
        dump = {"usage": dict(payload)}
        if self.provider:
            dump["provider"] = self.provider(len(self.calls))
        return SimpleNamespace(usage=usage, model_dump=lambda: dict(dump))


def run(ep: FakeCacheEndpoint, max_seconds: float = 4 * 3600) -> dict:
    with patch.object(pi.time, "sleep", ep.sleep), patch.object(pi.time, "monotonic", ep.monotonic), \
         patch.object(pi, "_CACH_MAX_SECONDS", max_seconds):
        return pi.cache_ttl_test_round(client=ep)


def test_schedule_is_dense_then_sparse_and_capped():
    with patch.object(pi, "_CACH_MAX_SECONDS", 24 * 3600):
        ages = [a / 60 for a in pi._cach_schedule()]
    assert ages[:12] == [5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60]
    assert ages[12:16] == [75, 90, 105, 120]
    assert ages[-1] == 24 * 60 and ages == sorted(ages)
    with patch.object(pi, "_CACH_MAX_SECONDS", 3600):
        assert pi._cach_schedule()[-1] == 3600


def test_fixed_ttl_is_bracketed_by_real_ages():
    ep = FakeCacheEndpoint(ttl=lambda p: 1000)
    result = run(ep)
    assert result["cache_observed"] is True
    assert (result["ttl_min_seconds"], result["ttl_max_seconds"]) == (900, 1200)
    assert result["first_miss_seconds"] == 1200
    assert result["search_strategy"] == "schedule"
    assert [r["warm"] for r in result["survival"][:5]] == [3, 3, 3, 0, 0]
    # every check really happened at its planned age since its own prime
    for tag, age in ep.ages:
        if tag.startswith("gen"):
            planned = int(tag.rsplit("_", 1)[1][:-1])
            assert planned <= age < planned + 30, (tag, age)


def test_ttl_beyond_one_batch_is_found():
    """The batched pass reported 'TTL > ceiling' here: it never checked a
    prefix older than 6 ticks. A 50-min TTL must be bracketed at 45-50."""
    ep = FakeCacheEndpoint(ttl=lambda p: 50 * 60 - 10)
    result = run(ep)
    assert (result["ttl_min_seconds"], result["ttl_max_seconds"]) == (45 * 60, 50 * 60)


def test_long_ttl_uses_sparse_ages():
    ep = FakeCacheEndpoint(ttl=lambda p: 100 * 60)
    result = run(ep)
    assert (result["ttl_min_seconds"], result["ttl_max_seconds"]) == (90 * 60, 105 * 60)


def test_random_eviction_gives_a_survival_curve():
    # replica 0 of every age is evicted after 10 min, the others live 20 min
    def ttl(prefix):
        g = int(prefix.split("(generation ")[1].split(")")[0])
        return 600 if g and (g - 1) % pi._CACH_REPLICAS == 0 else 1200

    result = run(FakeCacheEndpoint(ttl=ttl))
    rows = {r["age_seconds"]: r["warm"] for r in result["survival"]}
    assert rows[300] == 3 and rows[600] == 2 and rows[900] == 2 and rows[1200] == 0
    assert result["first_miss_seconds"] == 600
    assert (result["ttl_min_seconds"], result["ttl_max_seconds"]) == (300, 1200)


def test_each_prefix_is_touched_at_most_twice():
    """Primed once, checked once: a sliding cache can't be refreshed by us."""
    ep = FakeCacheEndpoint(ttl=lambda p: 1000)
    run(ep)
    assert all(n <= 2 for n in ep.touches.values())


def test_still_warm_at_ceiling_reports_lower_bound_only():
    result = run(FakeCacheEndpoint(ttl=lambda p: 10 ** 9), max_seconds=3600)
    assert result["ttl_min_seconds"] == 3600
    assert result["ttl_max_seconds"] is None and result["measured_ttl_seconds"] is None


def test_wall_time_is_linear():
    ep = FakeCacheEndpoint(ttl=lambda p: 1000)
    run(ep)
    # all cold at 1200 and 1500 -> stop at ~1500 s plus priming, not the ceiling
    assert ep.now < 1500 + 600


def test_missing_cached_field_after_confirm_is_a_miss():
    """Azure and Kimi omit cached_tokens instead of reporting 0."""
    result = run(FakeCacheEndpoint(ttl=lambda p: 1000, omit_zero=True))
    assert (result["ttl_min_seconds"], result["ttl_max_seconds"]) == (900, 1200)


def test_no_cache_reported_is_informational_error():
    result = run(FakeCacheEndpoint(ttl=lambda p: 1000, report=False))
    assert result["cache_observed"] is False
    assert "error" in result


def test_no_cache_reuse_on_immediate_resend_reports_no_ttl():
    result = run(FakeCacheEndpoint(ttl=lambda p: 0, provider=lambda n: "SiliconFlow"))
    assert result["cache_observed"] is False
    assert result["ttl_min_seconds"] is None and result["ttl_max_seconds"] is None
    assert result["provider"] == "SiliconFlow"


def test_provider_is_pinned_on_every_resend():
    ep = FakeCacheEndpoint(ttl=lambda p: 1000, provider=lambda n: "Novita")
    result = run(ep)
    assert result["provider"] == "Novita" and result["provider_pinned"] == "Novita"
    assert "extra_body" not in ep.calls[0]
    for call in ep.calls[1:]:
        assert call["extra_body"] == {"provider": {"order": ["Novita"], "allow_fallbacks": False}}


def test_cache_control_and_extra_body_on_every_call():
    ep = FakeCacheEndpoint(ttl=lambda p: 1000, provider=lambda n: "Anthropic")
    ttl = {"type": "ephemeral", "ttl": "1h"}
    with patch.object(pi, "_CACH_CACHE_CONTROL", ttl), \
         patch.object(pi, "_CACH_EXTRA_BODY", {"prompt_cache_retention": "24h"}):
        result = run(ep)
    assert (result["ttl_min_seconds"], result["ttl_max_seconds"]) == (900, 1200)
    for call in ep.calls:
        prefix_block, question = call["messages"][0]["content"]
        assert prefix_block["cache_control"] == ttl and "cache_control" not in question
        assert call["extra_body"]["prompt_cache_retention"] == "24h"
    assert ep.calls[1]["extra_body"]["provider"]["order"] == ["Anthropic"]


def test_provider_switch_despite_pin_is_not_a_ttl():
    ep = FakeCacheEndpoint(ttl=lambda p: 1000, provider=lambda n: "SiliconFlow" if n <= 2 else "GMICloud")
    result = run(ep)
    assert result["cache_observed"] is False
    assert result["provider_mismatch"] == {"expected": "SiliconFlow", "got": "GMICloud"}


def test_cached_tokens_extraction_variants():
    usage = SimpleNamespace(model_dump=lambda: {"prompt_tokens": 100, "prompt_cache_hit_tokens": 42})
    assert pi._cach_cached_tokens(SimpleNamespace(usage=usage)) == 42
    usage = SimpleNamespace(model_dump=lambda: {"prompt_tokens": 100,
                                                "prompt_tokens_details": {"cached_tokens": 77}})
    assert pi._cach_cached_tokens(SimpleNamespace(usage=usage)) == 77
    usage = SimpleNamespace(model_dump=lambda: {"prompt_tokens": 100})
    assert pi._cach_cached_tokens(SimpleNamespace(usage=usage)) is None
    assert pi._cach_cached_tokens(SimpleNamespace(usage=None)) is None


def test_cach_provider_extraction():
    resp = SimpleNamespace(model_dump=lambda: {"provider": "Morph"})
    assert pi._cach_provider(resp) == "Morph"
    assert pi._cach_provider(SimpleNamespace(model_dump=dict)) is None


def test_prefix_is_large_deterministic_and_distinct_per_generation():
    a = pi._cach_build_prefix(0)
    assert a == pi._cach_build_prefix(0)
    assert len(a) // 4 >= pi._CACH_TOKEN_TARGET
    assert pi._cach_build_prefix(1) != a
