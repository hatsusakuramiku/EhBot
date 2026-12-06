"""The shape MiniMax's own documentation shows, sent through our client.

MiniMax documents OpenAI compatibility as

    POST https://api.minimax.cn/v1/chat/completions
    Authorization: Bearer <key>
    {"model": "MiniMax-M4", "reasoning_effort": "max", "messages": [...]}

`reasoning_effort` is not one of our two named knobs, so it travels in
`extra_body` -- which is what the model's params box is for. This test pins that
the vendor field really reaches the wire, because 「默认参数下无法使用」 is exactly
what a dropped vendor field looks like.
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.ai.client import OpenAiCompatibleClient
from app.ai.models import parse_request_params


@pytest.mark.asyncio
async def test_minimax_style_request() -> None:
    seen: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "{\"ok\": true}"}}]}
        )

    params = parse_request_params('{"reasoning_effort": "max"}')
    client = OpenAiCompatibleClient(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://api.minimax.cn/v1",
        api_key="sk-minimax",
        model="MiniMax-M4",
        timeout_seconds=30,
        max_retries=0,
    )

    await client.complete(
        [{"role": "user", "content": "Hi, how are you?"}], params=params
    )

    assert seen["url"] == "https://api.minimax.cn/v1/chat/completions"
    body = seen["body"]
    assert body["model"] == "MiniMax-M4"
    assert body["reasoning_effort"] == "max"
    assert body["messages"] == [{"role": "user", "content": "Hi, how are you?"}]
    # Our two named knobs stay absent unless the operator set them: sending
    # `"temperature": null` makes some vendors reject the request outright.
    assert "temperature" not in body
    assert "max_tokens" not in body


@pytest.mark.asyncio
async def test_the_max_tokens_knob_is_a_number() -> None:
    seen: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    client = OpenAiCompatibleClient(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://api.minimax.cn/v1",
        api_key="sk-minimax",
        model="MiniMax-M4",
        timeout_seconds=30,
        max_retries=0,
    )
    await client.complete(
        [{"role": "user", "content": "hi"}],
        params=parse_request_params('{"max_tokens": 4096}'),
    )

    assert seen["body"]["max_tokens"] == 4096
