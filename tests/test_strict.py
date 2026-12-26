"""STRICT: which optional request fields an endpoint refuses."""
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_inference as pi

OK = {"choices": [{"message": {"role": "assistant", "content": "OK"}}]}
ALL = ["user", "prompt_cache_key", "unknown_message_key", "temperature_0"]


class _Response(io.BytesIO):
    status = 200


@pytest.fixture
def serve(monkeypatch):
    """Replace the network with a server answering `reply(payload)`."""
    def start(reply):
        seen = []

        def urlopen(req, timeout):
            assert req.full_url == "https://x.example/v1/chat/completions"
            payload = json.loads(req.data)
            seen.append(payload)
            status, body = reply(payload)
            raw = json.dumps(body).encode()
            if status >= 400:
                raise urllib.error.HTTPError(req.full_url, status, "", {}, io.BytesIO(raw))
            return _Response(raw)

        monkeypatch.setattr(pi.urllib.request, "urlopen", urlopen)
        monkeypatch.setattr(pi, "ENDPOINT", "https://x.example/v1")
        monkeypatch.setattr(pi, "MODEL", "m")
        monkeypatch.setattr(pi, "_STRICT_RETRY_DELAY", 0)
        return seen

    return start


def _refuse(field, status=400):
    return status, {"error": {"message": f"Unsupported parameter: {field}"}}


def _strict(payload):
    for field in ("user", "prompt_cache_key", "temperature"):
        if field in payload:
            return _refuse(field)
    if set(payload["messages"][0]) - {"role", "content"}:
        return _refuse(pi._STRICT_UNKNOWN_KEY, 422)
    return 200, OK


def test_lenient_endpoint_refuses_nothing(serve):
    seen = serve(lambda p: (200, OK))
    result = pi.strict_test_round("k")
    assert result["accepted"] == ALL
    assert result["refused"] == result["inconclusive"] == []
    # One control, then exactly one deviation from it per request.
    control, *probes = seen
    assert set(control) == {"model", "messages"}
    assert set(control["messages"][0]) == {"role", "content"}
    assert [set(p) - set(control) for p in probes] == [
        {"user"}, {"prompt_cache_key"}, set(), {"temperature"}]
    assert pi._STRICT_UNKNOWN_KEY in probes[2]["messages"][0]
    assert probes[3]["temperature"] == 0


def test_strict_endpoint_refuses_everything_with_verbatim_errors(serve):
    serve(_strict)
    result = pi.strict_test_round("k")
    assert result["refused"] == ALL
    assert result["fields"]["user"]["status"] == 400
    assert result["fields"]["user"]["error"] == "Unsupported parameter: user"
    assert result["fields"]["unknown_message_key"]["status"] == 422


def test_only_the_offending_field_is_refused(serve):
    serve(lambda p: _refuse("temperature") if "temperature" in p else (200, OK))
    result = pi.strict_test_round("k")
    assert result["refused"] == ["temperature_0"]
    assert result["accepted"] == ALL[:3]


def test_failing_control_gives_no_verdict(serve):
    seen = serve(lambda p: (401, {"error": {"message": "bad key"}}))
    result = pi.strict_test_round("k")
    assert set(result) == {"error"}
    assert "bad key" in result["error"]
    assert len(seen) == 1


def test_server_error_is_inconclusive_after_one_retry(serve):
    seen = serve(lambda p: (503, {"error": "overloaded"}) if "user" in p else (200, OK))
    result = pi.strict_test_round("k")
    assert result["inconclusive"] == ["user"]
    assert "user" not in result["refused"] + result["accepted"]
    assert sum("user" in p for p in seen) == 2


def test_error_body_under_http_200_is_a_refusal(serve):
    serve(lambda p: (200, {"error": {"message": "no user", "code": 400}})
          if "user" in p else (200, OK))
    assert pi.strict_test_round("k")["refused"] == ["user"]


def test_rate_limit_raises_so_the_previous_result_is_kept(serve):
    serve(lambda p: (429, {"error": "slow down"}))
    with pytest.raises(RuntimeError) as e:
        pi.strict_test_round("k")
    assert pi._keep_previous_result(e.value, {"strict_test": {"refused": []}}, "strict_test")


def test_script_target_does_not_apply(monkeypatch):
    monkeypatch.setattr(pi, "ENDPOINT", "script:/x.py")
    assert "does not apply" in pi.strict_test_round("")["error"]


def test_report_states(serve):
    serve(_strict)
    md = pi.render_markdown_report({"model": "m", "strict_test": pi.strict_test_round("k")})
    assert "| `STRICT` | refuses `user`, `prompt_cache_key`, " in md
    assert "Unsupported parameter: prompt_cache_key" in md
    assert f"| `STRICT` | *({pi._NO_DATA_NOTE})* |" in pi.render_markdown_report({"model": "m"})
    assert "--no-strict-test" in pi.render_markdown_report({"model": "m", "strict_test": None})
    assert "boom" in pi.render_markdown_report({"model": "m", "strict_test": {"error": "boom"}})


def test_strict_only_keeps_good_result_on_failure(serve, monkeypatch, tmp_path):
    serve(lambda p: (429, {"error": "slow down"}))
    out = tmp_path / "capabilities_m.json"
    good = {"fields": {}, "accepted": ALL, "refused": [], "inconclusive": []}
    out.write_text(json.dumps({"model": "m", "strict_test": good}))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FAKE_KEY", "k")
    monkeypatch.setattr(sys, "argv", ["probe", "--endpoint", pi.ENDPOINT, "--model", "m",
                                      "--key-name", "FAKE_KEY", "--output", str(out),
                                      "--strict-only"])
    pi.main()
    assert json.loads(out.read_text())["strict_test"] == good
