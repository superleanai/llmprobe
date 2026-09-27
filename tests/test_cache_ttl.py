"""Tests for the CACH prompt-cache TTL measurement round."""
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_inference as pi


def _resp(prompt_tokens, cached, provider=None):
    payload = {"prompt_tokens": prompt_tokens, "completion_tokens": 3}
    if cached is not None:
        payload["prompt_cache_hit_tokens"] = cached
    usage = SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=3,
        model_dump=lambda: dict(payload),
    )
    dump = {"usage": dict(payload)}
    if provider is not None:
        dump["provider"] = provider
    return SimpleNamespace(usage=usage, model_dump=lambda: dict(dump))


def _client(responses, calls=None):
    """A duck-typed client whose chat.completions.create pops canned responses."""
    def create(**kw):
        if calls is not None:
            calls.append(kw)
        return responses.pop(0)
    completions = SimpleNamespace(create=create)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions))


def test_cached_tokens_extraction_variants():
    assert pi._cach_cached_tokens(_resp(100, 42)) == 42
    # prompt_tokens_details.cached_tokens fallback
    usage = SimpleNamespace(model_dump=lambda: {
        "prompt_tokens": 100,
        "prompt_tokens_details": {"cached_tokens": 77},
    })
    assert pi._cach_cached_tokens(SimpleNamespace(usage=usage)) == 77
    # no cache fields at all
    usage = SimpleNamespace(model_dump=lambda: {"prompt_tokens": 100})
    assert pi._cach_cached_tokens(SimpleNamespace(usage=usage)) is None
    assert pi._cach_cached_tokens(SimpleNamespace(usage=None)) is None


def test_ttl_bracketed_in_a_single_pass_with_confirmation():
    # batch=[gen1,gen2,gen3] all primed upfront; gen1 checkpoint (300s) warm;
    # gen2 checkpoint (600s) cold -> bracket [300,600]; confirmation reuses
    # the already-primed gen3 at 900s, expected cold.
    responses = [
        _resp(2600, 0),      # prime (gen0)
        _resp(2600, 2500),   # confirm_0s (gen0): warm
        _resp(2600, 2500),   # gen1_prime
        _resp(2600, 2500),   # gen2_prime
        _resp(2600, 2500),   # gen3_prime
        _resp(2600, 2500),   # gen1_check_300s: warm
        _resp(2600, 0),      # gen2_check_600s: cold -> hi=600
        _resp(2600, 0),      # gen3_check_900s (confirmation, already primed): cold
    ]
    with patch.object(pi, "_CACH_BATCH_SIZE", 3), patch.object(pi.time, "sleep", lambda s: None):
        result = pi.cache_ttl_test_round(client=_client(responses))

    assert result["cache_observed"] is True
    assert result["ttl_min_seconds"] == 300
    assert result["ttl_max_seconds"] == 600
    assert result["search_strategy"] == "single-pass"
    assert result["tick_seconds"] == pi._CACH_TICK_SECONDS
    assert result["confirmation"]["warm"] is False
    assert result["confirmation"]["checkpoint_seconds"] == 900
    assert set(result["samples"]) == {
        "prime", "confirm_0s",
        "gen1_prime", "gen2_prime", "gen3_prime",
        "gen1_check_300s", "gen2_check_600s", "gen3_check_900s",
    }


def test_each_checkpoint_prefix_is_touched_at_most_twice():
    """Every generation must be primed once and checked once -- never
    re-touched -- so a sliding/idle-timeout cache can't be refreshed by our
    own measurement."""
    responses = [
        _resp(2600, 0), _resp(2600, 2500),   # prime, confirm_0s
        _resp(2600, 2500), _resp(2600, 2500), _resp(2600, 2500),  # gen1/2/3_prime (batch)
        _resp(2600, 0),      # gen1_check_300s: cold -> hi=300
        _resp(2600, 0),      # gen2_check_600s (confirmation, already primed): cold
    ]
    seen_content: dict[str, int] = {}
    calls: list[dict] = []
    with patch.object(pi, "_CACH_BATCH_SIZE", 3), patch.object(pi.time, "sleep", lambda s: None):
        result = pi.cache_ttl_test_round(client=_client(responses, calls))
    for call in calls:
        content = call["messages"][0]["content"].split("\n\nQuestion")[0]
        seen_content[content] = seen_content.get(content, 0) + 1
    # gen0's prefix is touched twice (prime + confirm_0s); every later
    # generation's prefix is touched at most twice (its own prime + at most
    # its own single check -- gen3 is primed as part of the batch but never
    # checked at all, since the search stops at gen2's confirmation).
    assert all(count <= 2 for count in seen_content.values())
    assert result["ttl_min_seconds"] == 0
    assert result["ttl_max_seconds"] == 300


def test_no_cache_reported_is_informational_error():
    responses = [_resp(2600, None),  # prime
                 _resp(2600, None)]  # immediate re-send: still no cached tokens
    with patch.object(pi.time, "sleep", lambda s: None):
        result = pi.cache_ttl_test_round(client=_client(responses))

    assert result["cache_observed"] is False
    assert "error" in result


def test_no_cache_reuse_on_immediate_resend_reports_no_ttl():
    """A cold 0-delay re-send means the prefix is never served from cache, so no
    TTL may be claimed (this is what an unpinned load-balanced endpoint looks like)."""
    responses = [_resp(2600, 0, provider="SiliconFlow"),
                 _resp(2600, 0, provider="Morph")]
    with patch.object(pi.time, "sleep", lambda s: None):
        result = pi.cache_ttl_test_round(client=_client(responses))

    assert result["cache_observed"] is False
    assert result["ttl_min_seconds"] is None
    assert result["ttl_max_seconds"] is None
    assert result["provider"] == "SiliconFlow"


def test_still_warm_at_ceiling_reports_lower_bound_only():
    responses = [_resp(2600, 0), _resp(2600, 2500)]  # prime, confirm_0s
    n_checkpoints = int(pi._CACH_MAX_SECONDS // pi._CACH_TICK_SECONDS)
    for _ in range(n_checkpoints):
        responses += [_resp(2600, 2500), _resp(2600, 2500)]  # gen_prime, gen_check: warm
    with patch.object(pi.time, "sleep", lambda s: None):
        result = pi.cache_ttl_test_round(client=_client(responses))

    assert result["ttl_max_seconds"] is None
    assert result["measured_ttl_seconds"] is None
    assert result["search_strategy"] == "single-pass"


def test_provider_is_pinned_on_every_resend():
    """OpenRouter-style load balancing must be neutralised: every re-send carries
    the provider that primed the cache, and the reported provider is recorded."""
    calls: list[dict] = []
    responses = [
        _resp(2600, 0, provider="Novita"),    # prime
        _resp(2600, 2500, provider="Novita"), # confirm_0s: warm
        _resp(2600, 2500, provider="Novita"), # gen1_prime
        _resp(2600, 2500, provider="Novita"), # gen2_prime
        _resp(2600, 2500, provider="Novita"), # gen3_prime
        _resp(2600, 0, provider="Novita"),    # gen1_check_300s: cold -> hi=300
        _resp(2600, 0, provider="Novita"),    # gen2_check_600s (confirmation): cold
    ]
    with patch.object(pi, "_CACH_BATCH_SIZE", 3), patch.object(pi.time, "sleep", lambda s: None):
        result = pi.cache_ttl_test_round(client=_client(responses, calls))

    assert result["provider"] == "Novita"
    assert result["provider_pinned"] == "Novita"
    # the prime call carries no pin; every later call pins the primed provider
    assert "extra_body" not in calls[0]
    for call in calls[1:]:
        assert call["extra_body"] == {"provider": {"order": ["Novita"],
                                                   "allow_fallbacks": False}}
    assert result["samples"]["gen1_check_300s"]["provider"] == "Novita"


def test_provider_switch_despite_pin_is_not_a_ttl():
    """A cache miss served by a *different* upstream says nothing about expiry."""
    responses = [_resp(2600, 0, provider="SiliconFlow"),
                 _resp(2600, 2500, provider="SiliconFlow"),   # confirm: warm
                 _resp(2600, 0, provider="GMICloud")]         # gen1_prime: other upstream
    with patch.object(pi.time, "sleep", lambda s: None):
        result = pi.cache_ttl_test_round(client=_client(responses))

    assert result["cache_observed"] is False
    assert result["provider_mismatch"] == {"expected": "SiliconFlow", "got": "GMICloud"}
    assert result["ttl_min_seconds"] is None and result["ttl_max_seconds"] is None


def test_cach_provider_extraction():
    assert pi._cach_provider(_resp(10, 0, provider="Morph")) == "Morph"
    assert pi._cach_provider(_resp(10, 0)) is None


def test_prefix_is_large_deterministic_and_distinct_per_generation():
    a = pi._cach_build_prefix(0)
    b = pi._cach_build_prefix(0)
    assert a == b
    assert len(a) // 4 >= pi._CACH_TOKEN_TARGET
    assert pi._cach_build_prefix(1) != pi._cach_build_prefix(0)


def test_wall_clock_cost_is_linear_not_quadratic():
    """Regression test for a real bug: priming each generation lazily, right
    before its own wait, made the delay-since-its-own-prime keep growing
    while generations were primed sequentially, so cumulative wall time was
    the *sum* of every checkpoint tried so far (quadratic in the number of
    ticks) instead of just the largest one (linear). This test uses REAL,
    unmocked time.sleep with a tiny tick, because mocking sleep to a no-op
    (as every other test in this file does, deliberately, to run instantly)
    hides this exact class of bug -- it's how the quadratic version shipped
    and passed the whole suite in the first place."""
    true_ttl_ticks = 7  # cold at/after this many seconds since a generation's own prime

    def resp_for(tag: str):
        if tag in ("prime", "confirm_0s") or tag.endswith("_prime"):
            cached = 2500 if tag == "confirm_0s" else 0
        else:
            generation = int(re.search(r"gen(\d+)_check", tag).group(1))
            cached = 2500 if generation * pi._CACH_TICK_SECONDS < true_ttl_ticks else 0
        payload = {"prompt_tokens": 2600, "completion_tokens": 3,
                  "prompt_cache_hit_tokens": cached}
        usage = SimpleNamespace(prompt_tokens=2600, completion_tokens=3,
                                model_dump=lambda: dict(payload))
        return SimpleNamespace(usage=usage, model_dump=lambda: {"usage": dict(payload)})

    def create(**kw):
        content = kw["messages"][0]["content"]
        tag = content.split("Question (")[1].split(")")[0]
        return resp_for(tag)

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    with patch.object(pi, "_CACH_TICK_SECONDS", 1), \
         patch.object(pi, "_CACH_BATCH_SIZE", 3), \
         patch.object(pi, "_CACH_MAX_SECONDS", 30):
        t0 = time.monotonic()
        result = pi.cache_ttl_test_round(client=client)
        elapsed = time.monotonic() - t0

    assert result["ttl_min_seconds"] == 6
    assert result["ttl_max_seconds"] == 7
    # linear cost: ~7 ticks to reach cold plus 1 confirmation tick, ~8s total.
    # the quadratic bug this guards against would cost 1+2+...+8 = 36s here.
    assert elapsed < 15, f"wall time {elapsed:.1f}s looks quadratic, not linear"
