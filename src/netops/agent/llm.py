"""LLM provider wrapper (docs/PLAN.md §3, §4).

The agent graph never imports a provider SDK. It talks to a ``ChatModel``:
one async method, ``generate``, that takes provider-neutral messages and tool
declarations and returns one assistant ``Message``. Two implementations:

* ``GeminiChat``: the real thing, over ``google-genai`` (written against 3.12).
* ``FakeChat``: replays scripted replies, so graph tests run offline, fast and
  deterministic, with no API key.

Swapping in Ollama later means writing one more class with the same method.

Why our own message types instead of LangChain's: the graph only needs four
fields (role, text, tool calls, tool result), and owning them keeps the state
easy to print, log and explain. The cost is writing the Gemini conversion
below ourselves, about 60 lines.
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from collections.abc import Iterable, Sequence
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"


# --- Provider-neutral types ---------------------------------------------------------


class ToolCall(BaseModel):
    """One tool call the model asked for."""

    id: str = Field(description="Our ID for the call; tool results quote it back.")
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    # Provider details we must echo back unchanged on the next request.
    provider_id: str | None = None
    signature: str | None = None  # base64 of Gemini's thought_signature


class Message(BaseModel):
    """One turn of the conversation.

    * ``user``: our prompts (the question, the reflect and report instructions).
    * ``assistant``: the model's reply: free text and/or tool calls.
    * ``tool``: the result of one tool call, matched by ``tool_call_id``.
    """

    role: Literal["user", "assistant", "tool"]
    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None
    tool_name: str | None = None
    is_error: bool = False
    text_signature: str | None = None  # base64 thought_signature on a text part


class ToolDecl(BaseModel):
    """A tool the model may call: name, description, JSON Schema of the arguments."""

    name: str
    description: str
    parameters: dict[str, Any]


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(input_tokens=self.input_tokens + other.input_tokens,
                     output_tokens=self.output_tokens + other.output_tokens)


class LLMResponse(BaseModel):
    message: Message
    usage: Usage = Field(default_factory=Usage)


class ChatModel(Protocol):
    """What the graph needs from an LLM."""

    name: str

    async def generate(
        self,
        *,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolDecl] = (),
        response_schema: type[BaseModel] | None = None,
        require_tool_call: bool = False,
    ) -> LLMResponse:
        """Return the next assistant message.

        With ``tools``, the model may answer with tool calls; with
        ``require_tool_call`` as well, it must call at least one. With
        ``response_schema``, it must answer with JSON text matching the schema
        (the caller still validates it: providers do not always comply).
        """
        ...


# --- Fake model for tests -----------------------------------------------------------


class FakeChat:
    """Replays a script of replies, one per ``generate`` call.

    Each script item is either a ``Message`` or a callable taking the request
    and returning one, for tests that need to react to what the graph sent.
    Every request is kept in ``self.requests`` so tests can check what the
    model was shown (for example, that tool results reached it).
    """

    name = "fake"

    def __init__(self, script: Iterable[Any]):
        self._script = list(script)
        self.requests: list[dict[str, Any]] = []

    async def generate(self, *, system, messages, tools=(), response_schema=None,
                       require_tool_call=False) -> LLMResponse:
        request = {"system": system, "messages": list(messages), "tools": list(tools),
                   "response_schema": response_schema, "require_tool_call": require_tool_call}
        self.requests.append(request)
        if not self._script:
            raise AssertionError(f"FakeChat ran out of scripted replies after {len(self.requests) - 1}")
        item = self._script.pop(0)
        message = item(request) if callable(item) else item
        return LLMResponse(message=message, usage=Usage(input_tokens=10, output_tokens=5))


def fake_tool_call(name: str, **args: Any) -> Message:
    """Shorthand for a scripted assistant turn that calls one tool."""
    return Message(role="assistant", tool_calls=[ToolCall(id=new_call_id(), name=name, args=args)])


def new_call_id() -> str:
    return f"call-{uuid.uuid4().hex[:8]}"


# --- Gemini -----------------------------------------------------------------------------


def _b64(raw: bytes | None) -> str | None:
    return None if raw is None else base64.b64encode(raw).decode("ascii")


def _unb64(text: str | None) -> bytes | None:
    return None if text is None else base64.b64decode(text)


class GeminiChat:
    """``ChatModel`` over the Gemini API (``google-genai``).

    Two Gemini details shape this class:

    * **Thought signatures.** Gemini 3 models attach an opaque
      ``thought_signature`` to parts of a reply, and the API rejects a
      function-calling conversation that does not send them back. We keep each
      one (base64) on the neutral ``ToolCall``/``Message`` and restore it.
    * **Tool results** go back as ``function_response`` parts in a ``user``
      turn; consecutive results are grouped into one turn, in call order.
    """

    def __init__(self, model: str | None = None, api_key: str | None = None,
                 temperature: float = 0.0, timeout_s: float = 120.0):
        # Imported here so tests and the rest of the package never need the SDK.
        from google import genai
        from google.genai import types

        self._types = types
        key = api_key or os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set: put it in .env (see .env.example)")
        self.name = model or os.environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
        self._temperature = temperature
        self._client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(
                timeout=int(timeout_s * 1000),
                # The SDK retries 408/429/5xx with exponential backoff; free-tier
                # rate limits make 429s common during an evaluation run.
                retry_options=types.HttpRetryOptions(attempts=5, initial_delay=2.0, max_delay=60.0),
            ),
        )

    async def generate(self, *, system, messages, tools=(), response_schema=None,
                       require_tool_call=False) -> LLMResponse:
        t = self._types
        config = t.GenerateContentConfig(
            system_instruction=system,
            temperature=self._temperature,
            # We run tools ourselves (through guardrails), never the SDK.
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),
        )
        if tools:
            config.tools = [t.Tool(function_declarations=[
                t.FunctionDeclaration(name=d.name, description=d.description,
                                      parameters_json_schema=d.parameters)
                for d in tools])]
            if require_tool_call:
                # Mode ANY: the model must answer with function calls, not text.
                config.tool_config = t.ToolConfig(
                    function_calling_config=t.FunctionCallingConfig(mode=t.FunctionCallingConfigMode.ANY))
        if response_schema is not None:
            config.response_mime_type = "application/json"
            config.response_json_schema = response_schema.model_json_schema()

        response = await self._client.aio.models.generate_content(
            model=self.name, contents=self.to_contents(messages), config=config)
        usage = response.usage_metadata
        return LLMResponse(
            message=self.from_response(response),
            usage=Usage(input_tokens=(usage.prompt_token_count or 0) if usage else 0,
                        output_tokens=(usage.candidates_token_count or 0) if usage else 0),
        )

    # Conversions are methods (not hidden in generate) so tests can check them
    # without calling the API.

    def to_contents(self, messages: Sequence[Message]) -> list[Any]:
        t = self._types
        contents: list[Any] = []
        for m in messages:
            if m.role == "user":
                part = t.Part(text=m.text)
                # A prompt right after tool results joins their turn: Gemini
                # expects user and model turns to alternate.
                if contents and contents[-1].role == "user":
                    contents[-1].parts.append(part)
                else:
                    contents.append(t.Content(role="user", parts=[part]))
            elif m.role == "assistant":
                parts = []
                if m.text:
                    parts.append(t.Part(text=m.text, thought_signature=_unb64(m.text_signature)))
                for c in m.tool_calls:
                    parts.append(t.Part(
                        function_call=t.FunctionCall(id=c.provider_id, name=c.name, args=c.args),
                        thought_signature=_unb64(c.signature)))
                contents.append(t.Content(role="model", parts=parts or [t.Part(text="")]))
            else:  # tool result
                body = {"error": m.text} if m.is_error else {"output": _maybe_json(m.text)}
                part = t.Part(function_response=t.FunctionResponse(
                    id=_provider_id_for(m.tool_call_id, messages), name=m.tool_name, response=body))
                if contents and contents[-1].role == "user":
                    contents[-1].parts.append(part)
                else:
                    contents.append(t.Content(role="user", parts=[part]))
        return contents

    def from_response(self, response: Any) -> Message:
        candidates = response.candidates or []
        parts = (candidates[0].content.parts if candidates and candidates[0].content else None) or []
        texts: list[str] = []
        text_signature = None
        calls: list[ToolCall] = []
        for p in parts:
            if p.function_call is not None:
                fc = p.function_call
                calls.append(ToolCall(id=new_call_id(), name=fc.name or "", args=dict(fc.args or {}),
                                      provider_id=fc.id, signature=_b64(p.thought_signature)))
            elif p.text is not None and not p.thought:
                texts.append(p.text)
                text_signature = text_signature or _b64(p.thought_signature)
        return Message(role="assistant", text="".join(texts), tool_calls=calls,
                       text_signature=text_signature)


def _maybe_json(text: str) -> Any:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text


def _provider_id_for(call_id: str | None, messages: Sequence[Message]) -> str | None:
    """The provider's own ID for our call ``call_id`` (Gemini may not give one)."""
    for m in messages:
        for c in m.tool_calls:
            if c.id == call_id:
                return c.provider_id
    return None
