"""Endpoints that send `content` as a list of thinking and text parts."""
import json
import sys
from pathlib import Path

import httpx
import openai
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import probe_inference as pi


def _thinking(text):
    return {"type": "thinking", "thinking": [{"type": "text", "text": text}]}


def _client(body: bytes, content_type="application/json"):
    transport = httpx.MockTransport(lambda request: httpx.Response(
        200, content=body, headers={"content-type": content_type}))
    return pi.TextContentClient(openai.OpenAI(
        api_key="x", base_url="https://parts.test/v1", http_client=httpx.Client(transport=transport)))


def _reply(content):
    return json.dumps({"id": "1", "object": "chat.completion", "created": 0, "model": "m", "choices": [
        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}]}).encode()


@pytest.mark.parametrize("content, text, reasoning", [
    ([_thinking("hm"), {"type": "text", "text": "42"}], "42", True),
    ([_thinking("hm")], None, True),  # a tool call: thinking, no text
    ("42", "42", False),
    (None, None, False),
])
def test_whole_reply(content, text, reasoning):
    resp = _client(_reply(content)).chat.completions.create(model="m", messages=[])
    assert resp.choices[0].message.content == text
    assert pi._extract_reasoning(resp)["found"] is reasoning


def test_streamed_reply():
    deltas = [{"content": [_thinking("hm")]}, {"content": [{"type": "text", "text": "4"}]}, {"content": "2"}]
    lines = [{"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m",
              "choices": [{"index": 0, "delta": d, "finish_reason": None}]} for d in deltas]
    body = "".join(f"data: {json.dumps(line)}\n\n" for line in lines) + "data: [DONE]\n\n"
    stream = _client(body.encode(), "text/event-stream").chat.completions.create(model="m", messages=[], stream=True)
    assert [c.choices[0].delta.content for c in stream] == [None, "4", "2"]
