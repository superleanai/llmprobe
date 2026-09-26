"""Tests for the tool-definition memory probe (TMEM) and its rendering."""
import json
import sys
from pathlib import Path

import httpx
import openai

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_inference as pi


def _bad_request(msg: str) -> openai.BadRequestError:
    req = httpx.Request("POST", "https://api.example/chat/completions")
    resp = httpx.Response(400, request=req, json={"error": {"message": msg}})
    return openai.BadRequestError(message=msg, response=resp, body=resp.json())


# -- fake plumbing -------------------------------------------------------------

def _completion(message: dict) -> "openai.types.chat.ChatCompletion":
    return openai.types.chat.ChatCompletion.model_validate({
        "id": "t", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
    })


def _tool_call_msg(name: str, args: dict) -> dict:
    return {"role": "assistant", "content": None, "tool_calls": [{
        "id": "c1", "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }]}


class _ScriptedClient:
    """Answers in order; records each request's tools/tool_choice."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

        class _Completions:
            def create(inner, **kwargs):
                self.requests.append(kwargs)
                if not self.replies:
                    raise AssertionError("more requests than scripted replies")
                reply = self.replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply

        class _Chat:
            completions = _Completions()

        self.chat = _Chat()


# -- verdict -------------------------------------------------------------------

def test_structured_call_without_tools_is_remembered():
    client = _ScriptedClient([_completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-4471-A"})),
        
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-9902-C"})),
        
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-9902-C"})),
        
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-9902-C"})),
    ])
    result = pi.tool_memory_test_round(client)

    assert result["verdict"] == "remembered"
    # turn-2 memory leg really omitted the tools field
    memory_req = client.requests[1]
    assert memory_req["messages"][-1]["content"] == pi._TMEM_MEMORY_PROMPT
    assert not memory_req.get("tools")
    # the control leg (request 3) resent them; the stub leg (request 2) sent only the name
    assert client.requests[3].get("tools") == pi._TMEM_TOOL
    stub_tools = client.requests[2]["tools"]
    assert stub_tools and "parameters" not in stub_tools[0]["function"]


def test_plain_text_without_tools_is_forgotten():
    client = _ScriptedClient([_completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-4471-A"})),
        
        _completion({"role": "assistant",
                     "content": "I cannot look that up without a tool."}),
        
        _completion({"role": "assistant",
                     "content": "I cannot look that up without a tool."}),
        
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-9902-C"})),
    ])
    result = pi.tool_memory_test_round(client)

    assert result["verdict"] == "forgotten"
    legs = result["legs"]
    assert legs["memory"]["accepted"] and not legs["memory"]["inline_call"]
    assert legs["control"]["structured_call"]


def test_4xx_on_the_toolless_history_is_rejected():
    client = _ScriptedClient([
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-4471-A"})),
        _bad_request("tool_calls require tools"),
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-9902-C"})),
    ])
    result = pi.tool_memory_test_round(client)

    assert result["verdict"] == "rejected"
    assert "tool_calls require tools" in result["legs"]["memory"]["error"]


def test_call_imitated_in_content_is_inline():
    client = _ScriptedClient([_completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-4471-A"})),
        
        _completion({"role": "assistant",
                     "content": '<tool_call>{"name": "package_tracker_lookup", '
                                '"arguments": {"tracking_number": "TRK-9902-C"}}</tool_call>'}),
        
        _completion({"role": "assistant",
                     "content": '<tool_call>{"name": "package_tracker_lookup", '
                                '"arguments": {"tracking_number": "TRK-9902-C"}}</tool_call>'}),
        
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-9902-C"})),
    ])
    result = pi.tool_memory_test_round(client)

    assert result["verdict"] == "inline"
    inline = result["legs"]["memory"]["inline_call"]
    assert inline["name"] == "package_tracker_lookup"
    assert not result["legs"]["memory"]["structured_call"]


def test_private_markup_invoke_is_still_an_inline_call():
    """DeepSeek answers with its internal DSML envelope when tools are omitted."""
    client = _ScriptedClient([_completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-4471-A"})),
        
        _completion({"role": "assistant",
                     "content": '<｜DSML｜ calls>\n<｜DSML｜ invoke name='
                                '"package_tracker_lookup">\n</｜DSML｜ invoke>\n'
                                '</｜DSML｜ calls>'}),
        
        _completion({"role": "assistant",
                     "content": '<｜DSML｜ calls>\n<｜DSML｜ invoke name='
                                '"package_tracker_lookup">\n</｜DSML｜ invoke>\n'
                                '</｜DSML｜ calls>'}),
        
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-9902-C"})),
    ])
    result = pi.tool_memory_test_round(client)

    assert result["verdict"] == "inline"
    inline = result["legs"]["memory"]["inline_call"]
    assert inline["name"] == "package_tracker_lookup"
    assert inline["style"] == "invoke-xml"


def test_failing_control_leg_is_an_error_not_a_memory_verdict():
    client = _ScriptedClient([_completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-4471-A"})),
        
        _completion({"role": "assistant", "content": "no call"}),
        
        _completion({"role": "assistant", "content": "no call"}),
        
        _completion({"role": "assistant", "content": "no call either"}),
    ])
    result = pi.tool_memory_test_round(client)

    assert result["verdict"] == "error"
    assert result["legs"]["control"]["accepted"]
    assert not result["legs"]["control"]["structured_call"]


def test_seed_failure_after_retry_is_reported_as_error():
    client = _ScriptedClient([
        _completion({"role": "assistant", "content": "I will not call anything."}),
        _completion({"role": "assistant", "content": "still no call"}),
    ])
    result = pi.tool_memory_test_round(client)

    assert result["verdict"] == "error"
    assert result["error"]
    # the retry used tool_choice required
    assert client.requests[1]["tool_choice"] == "required"


def test_history_replays_the_seed_call_verbatim():
    client = _ScriptedClient([_completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-4471-A"})),
        
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-9902-C"})),
        
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-9902-C"})),
        
        _completion(_tool_call_msg("package_tracker_lookup",
                                   {"tracking_number": "TRK-9902-C"})),
    ])
    pi.tool_memory_test_round(client)

    history = client.requests[1]["messages"]
    assistant = [m for m in history if m["role"] == "assistant"][0]
    assert assistant["tool_calls"][0]["function"]["name"] == "package_tracker_lookup"
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == \
        {"tracking_number": "TRK-4471-A"}
    tool_msgs = [m for m in history if m["role"] == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0]["tool_call_id"] == assistant["tool_calls"][0]["id"]


# -- rendering -----------------------------------------------------------------

def test_markdown_report_renders_the_tmem_section():
    report = pi.render_markdown_report({
        "model": "test-model",
        "tmem_test": {
            "verdict": "remembered",
            "legs": {
                "seed": {"accepted": True, "tools_sent": True,
                         "structured_call": {"name": "package_tracker_lookup",
                                             "arguments": {}}},
                "memory": {"accepted": True, "tools_sent": False,
                           "structured_call": {"name": "package_tracker_lookup",
                                               "arguments": {}}},
                "control": {"accepted": True, "tools_sent": True,
                            "structured_call": {"name": "package_tracker_lookup",
                                                "arguments": {}}},
            },
        },
    })

    assert "| `TMEM` | **remembered**" in report
    assert "## Tool-definition memory (`TMEM`)" in report
    assert "| memory | no | structured tool_call |" in report


def test_markdown_distinguishes_never_run_from_skipped():
    absent = pi.render_markdown_report({"model": "m"})
    assert "| `TMEM` | *(no data, please rerun the probing)* |" in absent
    skipped = pi.render_markdown_report({"model": "m", "tmem_test": None})
    assert "| `TMEM` | *(not run — rerun without `--no-tmem-test`)* |" in skipped


def test_cell_and_summary_strings():
    assert "remembered" in pi._tmem_cell({"verdict": "remembered"})
    assert "resent" in pi._tmem_cell({"verdict": "forgotten"})
    assert "structured tool_call" in pi._tmem_summary_line({"verdict": "remembered"})
