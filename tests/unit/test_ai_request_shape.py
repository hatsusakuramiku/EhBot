"""What we actually put on the wire when a provider is OpenAI-compatible.

The UI reports 「AI_MODEL_MISSING」 for an HTTP 404, and that code is also what a
wrong `base_url` produces: a server that has no `/chat/completions` at the path
we appended answers 404 exactly like a provider that has no such model. This test
pins the request shape so those two causes can be told apart from the outside --
URL, auth header, and a body that carries no `null` parameters.
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.ai.client import OpenAiCompatibleClient


def build(handler) -> OpenAiCompatibleClient:
    return OpenAiCompatibleClient(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://api.example.test/v1",
        api_key="sk-test-key",
        model="example-model",
        timeout_seconds=5,
        max_retries=1,
    )


@pytest.mark.asyncio
async def test_the_request_is_a_plain_chat_completion() -> None:
    seen: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["content_type"] = request.headers.get("content-type")
        seen["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}}]},
        )

    client = build(handler)
    text = await client.complete([{"role": "user", "content": "hi"}])

    assert text == "ok"
    assert seen["url"] == "https://api.example.test/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-test-key"
    assert seen["content_type"] == "application/json"
    body = seen["body"]
    assert body["model"] == "example-model"
    assert body["messages"] == [{"role": "user", "content": "hi"}]
    # Nothing else: an unset parameter must not travel as null, because several
    # providers reject `"temperature": null` outright.
    assert set(body) == {"model", "messages"}


@pytest.mark.asyncio
async def test_a_trailing_slash_in_the_base_url_does_not_double_up() -> None:
    seen: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    client = OpenAiCompatibleClient(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://api.example.test/v1/",
        api_key="sk-test-key",
        model="example-model",
        timeout_seconds=5,
        max_retries=0,
    )
    await client.complete([{"role": "user", "content": "hi"}])

    assert seen["url"] == "https://api.example.test/v1/chat/completions"


@pytest.mark.asyncio
async def test_a_404_is_reported_as_a_missing_model() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": {"message": "model not found"}})

    client = build(handler)
    with pytest.raises(Exception) as caught:
        await client.complete([{"role": "user", "content": "hi"}])

    assert getattr(caught.value, "code", "") == "AI_MODEL_MISSING"
