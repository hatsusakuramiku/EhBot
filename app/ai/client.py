"""One OpenAI-compatible chat completion, and the errors it can raise.

Transport only: it is handed a base URL, a key, a model and the messages, and it
returns the assistant's text. Which key to use, which model to try next and what
to do with a failure is `app/ai/service.py` -- that separation is what lets the
rotation and fallback rules be tested without a network stack, and this class be
tested with one.

Compatible rather than OpenAI-specific on purpose: the same shape covers
OpenAI, DeepSeek, OpenRouter and the local servers (Ollama, LM Studio) an
operator may prefer precisely because nothing leaves the host. `response_format`
is deliberately not sent -- several of those servers reject unknown fields, and
the prompt already asks for JSON; the parser is lenient instead.

The request body is `{"model", "messages"}` and nothing else unless the
provider or the model says so (see `AiRequestParams`). Sending a fixed
`temperature`/`max_tokens` is what made one class of model impossible to
configure: OpenAI's reasoning models reject `temperature` outright and want
`max_completion_tokens` instead, and a compatible gateway is free to 400 on any
field it does not know. 「不填就不发」 is the only default that does not lie about
what the endpoint accepts.
"""

from __future__ import annotations

import json
import re
from typing import Any, Sequence

import httpx

from app.ai.errors import AiError
from app.ai.models import AiRequestParams


#: The endpoint answered with a key it will not accept.
AI_AUTH = "AI_AUTH"
#: 429: this key is over its quota or rate. Rotate, cool down.
AI_RATE_LIMIT = "AI_RATE_LIMIT"
#: 404 / "model not found": this model name is wrong or gone. Next model.
AI_MODEL_MISSING = "AI_MODEL_MISSING"
#: The request did not finish inside the provider's timeout.
AI_TIMEOUT = "AI_TIMEOUT"
#: DNS/TCP/TLS: the address is unreachable.
AI_UNREACHABLE = "AI_UNREACHABLE"
#: 5xx: the provider is having a moment, not the configuration.
AI_SERVER_ERROR = "AI_SERVER_ERROR"
#: Any other 4xx: the body or the parameters were refused.
AI_REQUEST_REJECTED = "AI_REQUEST_REJECTED"
#: A 200 whose body is not a chat completion we can read.
AI_BAD_RESPONSE = "AI_BAD_RESPONSE"
#: 400 that names a request parameter: the endpoint is fine, the body is not.
#: Its own code because the fix is 「到该模型的高级参数里关掉/替换它」 rather than
#: 「检查地址、Key 或模型名」, and the page must not send the operator to the wrong
#: half of the form.
AI_PARAM_REJECTED = "AI_PARAM_REJECTED"

#: Words a provider uses when what it disliked was the *shape* of the request.
#: Deliberately narrow: a 400 that merely mentions a model name is a
#: configuration error and stays `AI_REQUEST_REJECTED`.
_PARAM_REJECTION_HINTS: tuple[str, ...] = (
    "temperature",
    "max_tokens",
    "max_completion_tokens",
    "unsupported parameter",
    "unsupported_parameter",
    "unknown parameter",
    "unknown_parameter",
    "unrecognized",
    "invalid parameter",
    "invalid_parameter",
    "does not support",
    "not supported",
)

#: Vendors that answer *200* with an error object instead of an HTTP status.
#: MiniMax is the one that forced this: its native route
#: (`/v1/text/chatcompletion_v2`) answers 200 with
#: `{"base_resp": {"status_code": 1004, "status_msg": "login fail: …"}}` where
#: its OpenAI-compatible route answers 401 with the same sentence. Without this
#: the body reads as 「AI 返回里没有 choices」, which names neither the fault nor
#: the vendor's own words -- and, worse, does not look like a credential fault,
#: so the key never rotates. Codes are MiniMax's documented set; an unknown
#: non-zero code falls through to `AI_REQUEST_REJECTED` rather than being
#: guessed at.
_HTTP_200_AUTH_CODES = frozenset({1004})
_HTTP_200_KEY_RATE_CODES = frozenset({1002, 1008, 1039})
_HTTP_200_SERVER_CODES = frozenset({1000, 1001, 1013, 1027})


def _error_envelope(payload: Any) -> AiClientError | None:
    """A vendor error carried inside a 2xx body, or None when there is none.

    Deliberately narrow: it only fires for the `base_resp` envelope that names
    itself as one. A 200 body without that key is left to `_content_of`, which
    is where 「有没有 choices」 belongs.
    """
    if not isinstance(payload, dict):
        return None
    base = payload.get("base_resp")
    if not isinstance(base, dict):
        return None
    code = base.get("status_code")
    # `bool` is an `int` in Python; a JSON `true` is not a status code.
    if not isinstance(code, int) or isinstance(code, bool) or code == 0:
        return None
    raw = base.get("status_msg")
    detail = str(raw)[:300] if isinstance(raw, str) else ""
    suffix = f"：{detail}" if detail else ""
    if code in _HTTP_200_AUTH_CODES:
        return AiClientError(
            AI_AUTH,
            f"AI 供应商拒绝了这把 API Key（{code}）{suffix}",
            key_fault=True,
        )
    if code in _HTTP_200_KEY_RATE_CODES:
        return AiClientError(
            AI_RATE_LIMIT,
            f"AI 供应商限流或额度不足（{code}）{suffix}",
            key_fault=True,
        )
    if code in _HTTP_200_SERVER_CODES:
        return AiClientError(
            AI_SERVER_ERROR,
            f"AI 供应商服务出错（{code}）{suffix}",
            retryable=True,
        )
    if _mentions_param(detail):
        return AiClientError(
            AI_PARAM_REJECTED, f"AI 供应商不接受这次请求的参数（{code}）{suffix}"
        )
    return AiClientError(
        AI_REQUEST_REJECTED, f"AI 供应商拒绝了这次请求（{code}）{suffix}"
    )


#: Reasoning models like to wrap their thinking in a tag pair before the answer.
#: The parser wants the answer, so the thinking goes before anything looks for a
#: `{` -- a brace inside 「让我想想 {…} 应该是…」 would otherwise be read as the
#: JSON object.
_THINK_BLOCK = re.compile(r"<(think|thinking|reasoning)>.*?</\1>", re.DOTALL | re.IGNORECASE)


class AiClientError(AiError):
    """A failed request, classified by what the caller should do about it.

    `key_fault` means 「换个 Key」 (the credential is the problem), `retryable`
    means 「同一把 Key 再试一次说不定就好了」 (transient). The two are separate because
    a timeout is worth one retry but not a new key, and a 401 is worth a new
    key but never a retry.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        key_fault: bool = False,
        retryable: bool = False,
        status: int | None = None,
        #: What was requested, in our own words (endpoint and model). Safe to
        #: store and show: it never contains the provider's response body, so
        #: the 「不要把上游原文写进数据库」 rule still holds.
        hint: str | None = None,
    ) -> None:
        super().__init__(code, message)
        self.key_fault = key_fault
        self.retryable = retryable
        self.status = status
        self.hint = hint


def _provider_message(response: httpx.Response) -> str:
    """The provider's own sentence about a refusal, if it sent one.

    Never includes request headers, so the key cannot ride out this way; the
    text is truncated because some providers answer a 400 with a page of HTML.
    """
    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError):
        return ""
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return str(error["message"])[:300]
        if isinstance(error, str):
            return error[:300]
    return ""


def _content_of(payload: Any) -> str:
    """The assistant text out of a chat completion, or a refusal.

    `content` is a string for every OpenAI-shaped server we care about, but the
    multimodal shape (a list of parts) exists and answering 「bad response」 for
    a body that plainly carries text would be wrong.
    """
    if not isinstance(payload, dict):
        raise AiClientError(AI_BAD_RESPONSE, "AI 返回的不是 JSON 对象")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise AiClientError(AI_BAD_RESPONSE, "AI 返回里没有 choices")
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return _strip_thinking(content)
    if isinstance(content, list):
        parts = [
            part.get("text")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ]
        if parts:
            return _strip_thinking("".join(parts))
    raise AiClientError(AI_BAD_RESPONSE, "AI 返回里没有可读的文本内容")


def _strip_thinking(text: str) -> str:
    """Drop `<think>…</think>` blocks (and its siblings) from an answer.

    Only the outermost tag pairs are removed, and the text outside them is kept
    -- a model that thinks out loud and then answers is answering, and the
    answer is what the caller asked for.
    """
    return _THINK_BLOCK.sub("", text)


def _delta_of(payload: Any) -> str:
    """The incremental text out of one SSE chunk of a chat completion.

    The streaming shape mirrors the buffered one one level down: `choices[0]
    .message.content` becomes `choices[0].delta.content`. A chunk with no text --
    a role-only opening, a keep-alive, a final `finish_reason` marker -- yields
    the empty string rather than a refusal, because 「这一块没有文字」 is normal in
    a stream and only a stream with *no* text at all is a bad response.
    """
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    delta = first.get("delta") if isinstance(first, dict) else None
    if not isinstance(delta, dict):
        return ""
    content = delta.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


async def _collect_stream(response: httpx.Response) -> str:
    """Read an SSE chat-completion stream to its end and return the whole text.

    Line-oriented rather than byte-oriented: the OpenAI streaming format is one
    `data: {json}` per event, ended by `data: [DONE]`, and every compatible
    server (including the local ones) follows it. Anything that is not a `data:`
    line -- the `event:`/`id:` fields some servers add, comments, blank
    separators -- is skipped, so a server being chatty is not a failure.
    """
    chunks: list[str] = []
    async for line in response.aiter_lines():
        text = line.strip()
        if not text.startswith("data:"):
            continue
        data = text[5:].strip()
        if data == "[DONE]":
            break
        try:
            payload = json.loads(data)
        except (ValueError, json.JSONDecodeError):
            continue
        chunks.append(_delta_of(payload))
    joined = "".join(chunks)
    if not joined.strip():
        raise AiClientError(
            AI_BAD_RESPONSE, "AI 的流式返回里没有可读的文本内容"
        )
    return joined


def _classify_status(
    status: int, detail: str = "", *, url: str = "", model: str = ""
) -> AiClientError:
    """Map an HTTP failure onto the code that decides what happens next."""
    suffix = f"：{detail}" if detail else ""
    if status in (401, 403):
        return AiClientError(
            AI_AUTH,
            f"AI 供应商拒绝了这把 API Key（HTTP {status}）{suffix}",
            key_fault=True,
            status=status,
        )
    if status == 429:
        return AiClientError(
            AI_RATE_LIMIT,
            f"AI 供应商限流或额度用尽（HTTP 429）{suffix}",
            key_fault=True,
            status=status,
        )
    if status == 404:
        where = f"URL {url}" if url else ""
        which = f"model={model}" if model else ""
        named = "; ".join(part for part in (where, which) if part)
        return AiClientError(
            AI_MODEL_MISSING,
            f"AI 供应商没有这个模型（HTTP 404）{suffix}"
            + (f" [{named}]" if named else ""),
            status=status,
            hint=named or None,
        )
    if status >= 500:
        return AiClientError(
            AI_SERVER_ERROR,
            f"AI 供应商服务出错（HTTP {status}）{suffix}",
            retryable=True,
            status=status,
        )
    if status == 400 and _mentions_param(detail):
        return AiClientError(
            AI_PARAM_REJECTED,
            f"AI 供应商不接受这次请求的参数（HTTP 400）{suffix}",
            status=status,
        )
    return AiClientError(
        AI_REQUEST_REJECTED,
        f"AI 供应商拒绝了这次请求（HTTP {status}）{suffix}",
        status=status,
    )


def _mentions_param(detail: str) -> bool:
    """Whether a 400 body is complaining about a field we sent.

    A 400 with no readable body is left as `AI_REQUEST_REJECTED`: guessing
    「大概是参数」 from an empty string would send an operator to the params box
    for a problem that is in the address.
    """
    text = (detail or "").lower()
    if not text:
        return False
    return any(hint in text for hint in _PARAM_REJECTION_HINTS)


class OpenAiCompatibleClient:
    """POST one `/chat/completions` and return the assistant's text."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 30.0,
        max_retries: int = 1,
        extra_headers: dict[str, Any] | None = None,
    ) -> None:
        self._http = http_client
        self._base_url = (base_url or "").strip().rstrip("/")
        self._api_key = api_key
        self._model = model
        self._timeout = float(timeout_seconds)
        self._max_retries = max(0, int(max_retries))
        #: Headers the provider's page adds on top of the two we always send.
        #: Values are non-secret by construction (the page refuses to store a
        #: key here -- a credential belongs in the key list, where it is
        #: encrypted and never rendered back).
        self._extra_headers = dict(extra_headers or {})

    async def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        params: AiRequestParams | None = None,
        stream: bool = False,
    ) -> str:
        """Ask the model, retrying only what a retry can fix.

        The retry loop is here and not in the caller because it is about this
        *request*: a timeout or a 5xx may pass on the second try, the same way,
        with the same key. A 401 will not, and a 429 needs a different key --
        both are handed back for the service to rotate.

        `stream` changes the transport and nothing else: the same prompt, the
        same text back, gathered from the SSE parts instead of read out of one
        JSON body. A provider that ignores the flag and answers with a plain
        body is read the plain way, so turning it on cannot break a server that
        does not implement it.

        The response is streamed for its *transfer*; the whole text is still
        returned. This module owns 「how to talk to the provider」, and its caller
        wants an answer, not a channel.
        """
        body: dict[str, Any] = {
            "model": self._model,
            "messages": list(messages),
        }
        if params is not None:
            if params.temperature is not None:
                body["temperature"] = float(params.temperature)
            if params.max_tokens is not None:
                body["max_tokens"] = int(params.max_tokens)
            body.update(params.extra_body)
        if stream:
            body["stream"] = True
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            **self._extra_headers,
        }
        last: AiClientError | None = None
        for attempt in range(self._max_retries + 1):
            try:
                status, detail, text = await self._post(
                    url, body, headers, stream=stream
                )
            except httpx.TimeoutException:
                last = AiClientError(
                    AI_TIMEOUT,
                    f"请求 AI 供应商超过 {self._timeout:.0f} 秒未完成",
                    retryable=True,
                )
            except httpx.HTTPError as exc:
                last = AiClientError(
                    AI_UNREACHABLE,
                    f"无法连接 AI 供应商：{type(exc).__name__}",
                    retryable=True,
                )
            else:
                if status >= 400:
                    last = _classify_status(status, detail, url=url, model=self._model)
                else:
                    return text
            if not last.retryable or attempt >= self._max_retries:
                break
        assert last is not None
        raise last

    async def _post(
        self,
        url: str,
        body: dict[str, Any],
        headers: dict[str, str],
        *,
        stream: bool,
    ) -> tuple[int, str, str]:
        """One HTTP round trip as `(status, provider_detail, assistant_text)`.

        Two code paths because `httpx` needs two: a buffered `post` for the
        ordinary case, and `stream` -- which must be opened, consumed and closed
        inside one `async with` -- for SSE. Both are normalised here so the
        retry loop has one place to classify a failure.

        A streaming request that comes back with a non-SSE content type is read
        as an ordinary JSON body on purpose: some gateways answer that way, and
        「it ignored my flag」 must not read as 「the provider is broken」.

        A body that is neither readable JSON nor readable SSE raises
        `AI_BAD_RESPONSE` here rather than being retried: the same bytes would
        come back, and the caller's next move is another model, not another try.
        """
        if not stream:
            response = await self._http.post(
                url, json=body, headers=headers, timeout=self._timeout
            )
            if response.status_code >= 400:
                return response.status_code, _provider_message(response), ""
            return response.status_code, "", _read_json_text(response)
        async with self._http.stream(
            "POST", url, json=body, headers=headers, timeout=self._timeout
        ) as response:
            if response.status_code >= 400:
                await response.aread()
                return response.status_code, _provider_message(response), ""
            content_type = response.headers.get("content-type", "")
            if "text/event-stream" in content_type:
                return response.status_code, "", await _collect_stream(response)
            await response.aread()
            return response.status_code, "", _read_json_text(response)


def _read_json_text(response: httpx.Response) -> str:
    """The assistant text out of a buffered response, or a refusal."""
    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise AiClientError(AI_BAD_RESPONSE, "AI 返回的不是 JSON") from exc
    envelope = _error_envelope(payload)
    if envelope is not None:
        raise envelope
    return _content_of(payload)


__all__ = [
    "AI_AUTH",
    "AI_BAD_RESPONSE",
    "AI_MODEL_MISSING",
    "AI_PARAM_REJECTED",
    "AI_RATE_LIMIT",
    "AI_REQUEST_REJECTED",
    "AI_SERVER_ERROR",
    "AI_TIMEOUT",
    "AI_UNREACHABLE",
    "AiClientError",
    "OpenAiCompatibleClient",
]
