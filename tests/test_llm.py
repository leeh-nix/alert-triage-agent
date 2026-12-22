"""Tests for the LLM wrapper. No network: Gemini conversions are checked offline."""

from __future__ import annotations

import anyio
import pytest
from google.genai import types

from netops.agent.answer import TriageReport
from netops.agent.llm import FakeChat, GeminiChat, Message, ToolCall, fake_tool_call


def test_fake_chat_replays_script_and_records_requests():
    chat = FakeChat([fake_tool_call("list_active_alarms"),
                     lambda req: Message(role="assistant", text=f"saw {len(req['messages'])}")])

    async def go():
        first = await chat.generate(system="s", messages=[Message(role="user", text="hi")])
        second = await chat.generate(system="s", messages=[Message(role="user", text="a"),
                                                           Message(role="user", text="b")])
        return first, second

    first, second = anyio.run(go)
    assert first.message.tool_calls[0].name == "list_active_alarms"
    assert second.message.text == "saw 2"
    assert len(chat.requests) == 2


def test_fake_chat_fails_loudly_when_script_runs_out():
    chat = FakeChat([])
    with pytest.raises(AssertionError, match="ran out"):
        anyio.run(lambda: chat.generate(system="s", messages=[]))


def test_gemini_needs_an_api_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        GeminiChat()


def test_gemini_model_comes_from_env(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test-model")
    assert GeminiChat(api_key="test-key").name == "gemini-test-model"


@pytest.fixture
def gemini():
    return GeminiChat(api_key="test-key")  # building the client makes no request


def test_conversation_converts_to_alternating_gemini_turns(gemini):
    sig = "c2lnbmF0dXJl"  # base64("signature")
    messages = [
        Message(role="user", text="triage please"),
        Message(role="assistant", text="plan: look at alarms", text_signature=sig, tool_calls=[
            ToolCall(id="c1", name="list_active_alarms", args={}, provider_id="g1", signature=sig),
            ToolCall(id="c2", name="get_link", args={"link_id": "L2"}),
        ]),
        Message(role="tool", tool_call_id="c1", tool_name="list_active_alarms", text='{"total": 4}'),
        Message(role="tool", tool_call_id="c2", tool_name="get_link", text="No link", is_error=True),
        Message(role="user", text="write the report"),
    ]
    contents = gemini.to_contents(messages)

    assert [c.role for c in contents] == ["user", "model", "user"]
    model = contents[1]
    assert model.parts[0].text == "plan: look at alarms" and model.parts[0].thought_signature == b"signature"
    assert model.parts[1].function_call.name == "list_active_alarms"
    assert model.parts[1].function_call.id == "g1"            # the provider's own ID goes back
    assert model.parts[1].thought_signature == b"signature"   # and so does the signature
    results = contents[2].parts
    assert results[0].function_response.response == {"output": {"total": 4}}  # JSON parsed back
    assert results[0].function_response.id == "g1"
    assert results[1].function_response.response == {"error": "No link"}
    assert results[2].text == "write the report"  # prompt joins the tool-result turn


def test_response_converts_to_neutral_message(gemini):
    response = types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(
        role="model", parts=[
            types.Part(text="thinking...", thought=True),
            types.Part(text="Looking at alarms.", thought_signature=b"sig"),
            types.Part(function_call=types.FunctionCall(name="get_neighbors", args={"ne_id": "AGG1"}),
                       thought_signature=b"sig2"),
        ]))])
    msg = gemini.from_response(response)
    assert msg.text == "Looking at alarms."          # thought parts are dropped
    assert msg.text_signature == "c2ln"
    [call] = msg.tool_calls
    assert call.name == "get_neighbors" and call.args == {"ne_id": "AGG1"}
    assert call.id.startswith("call-") and call.provider_id is None
    assert call.signature == "c2lnMg=="


def test_empty_response_is_an_empty_message(gemini):
    msg = gemini.from_response(types.GenerateContentResponse(candidates=[]))
    assert msg.text == "" and msg.tool_calls == []


def test_report_schema_is_valid_json_schema_for_gemini():
    """Gemini gets the report's JSON Schema; it must at least be a plain object schema."""
    schema = TriageReport.model_json_schema()
    assert schema["type"] == "object" and "root_causes" in schema["properties"]


def _capture_config(gemini, monkeypatch):
    seen = {}

    async def fake_generate_content(*, model, contents, config):
        seen["config"] = config
        return types.GenerateContentResponse(candidates=[])

    monkeypatch.setattr(gemini._client.aio.models, "generate_content", fake_generate_content)
    return seen


def test_require_tool_call_sets_function_calling_mode_any(gemini, monkeypatch):
    from netops.agent.llm import ToolDecl
    seen = _capture_config(gemini, monkeypatch)
    decl = ToolDecl(name="list_active_alarms", description="d", parameters={"type": "object"})

    anyio.run(lambda: gemini.generate(system="s", messages=[Message(role="user", text="x")],
                                      tools=[decl], require_tool_call=True))
    assert seen["config"].tool_config.function_calling_config.mode == types.FunctionCallingConfigMode.ANY

    anyio.run(lambda: gemini.generate(system="s", messages=[Message(role="user", text="x")], tools=[decl]))
    assert seen["config"].tool_config is None                      # default: the model may answer in text
    assert seen["config"].automatic_function_calling.disable is True
