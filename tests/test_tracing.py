import asyncio
import hashlib
import json
from pathlib import Path
from typing import cast

import pytest
from fakes import FakeChatModel, batch, reply
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool, StructuredTool

from hermes.config import Settings
from hermes.graph import prompts
from hermes.graph.nodes.analyst import analyst
from hermes.graph.nodes.planner import planner
from hermes.graph.nodes.researcher import researcher
from hermes.graph.state import Plan, State
from hermes.tracing import Trace, node, tool_call


@pytest.fixture
def trace(tmp_path: Path) -> Trace:
    settings = Settings(data_dir=tmp_path, llm_model="original", log_level="WARNING")
    return Trace(settings, "test", "goal", ["watchlist_list"])


def measured(message: AIMessage) -> AIMessage:
    message.usage_metadata = {"input_tokens": 10, "output_tokens": 3, "total_tokens": 13}
    return message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields,correction",
    [
        ({}, "missing_intent"),
        ({"intent": None}, "missing_intent"),
        ({"intent": "price"}, "incorrect_intent"),
        ({"intent": "discovery"}, "incorrect_intent"),
        ({"intent": "research"}, None),
    ],
)
async def test_explicit_research_repairs_intent(trace: Trace, fields: dict, correction: str | None):
    from hermes.graph.routing import EQUITY
    from hermes.mcp_runtime import READ_TOOLS

    step = dict(id="stock", objective="Check market", asset="spcx", tool_names=list(EQUITY))
    model = FakeChatModel([reply(in_scope=True, steps=[step], **fields)])
    with trace.activate(), node("planner"):
        update = await planner(
            cast(State, {"goal": "research spacex (spcx)."}), model, list(READ_TOOLS)
        )
    assert model.schema and "intent" in model.schema.model_json_schema()["required"]
    plan = update["plan"]
    assert type(plan) is Plan and plan.intent == "research"
    assert plan.topics == ["context", "catalyst", "risk", "monitor", "news"]
    assert plan.steps[1].asset == "SPCX" and plan.news_query == "SPCX"
    assert not plan.save_requested and not plan.note_requested
    assert len(model.calls) == 1
    attempt = json.loads(trace.path.read_text())["nodes"][0]
    assert attempt.get("intent_correction") == correction and not attempt["schema_error"]


@pytest.mark.asyncio
async def test_missing_intent_without_research_request_still_retries(trace: Trace):
    step = dict(id="list", objective="Review", tool_names=["watchlist_list"])
    model = FakeChatModel([reply(in_scope=True, steps=[step])])
    with trace.activate(), node("planner"):
        update = await planner(cast(State, {"goal": "Show watchlist"}), model, ["watchlist_list"])
    assert not trace.data["nodes"][0].get("schema_error")
    assert update["plan"].intent == "discovery" and not update["plan"].topics
    assert len(model.calls) == 1


@pytest.mark.asyncio
async def test_retry_and_resume(trace: Trace) -> None:
    texts = [
        prompts.planner(["watchlist_list"]),
        prompts.researcher(trace.settings),
        prompts.analyst(),
    ]
    assert trace.data["prompt_hashes"]["planner"] == hashlib.sha256(texts[0].encode()).hexdigest()
    chars = sum(map(len, texts)) + 4 + 500 * trace.settings.max_tool_calls + 8000
    assert trace.data["estimate"]["prompt_tokens"] == chars // 4
    model = FakeChatModel(
        [
            measured(reply(in_scope="sensitive invalid output")),
            measured(reply(in_scope=False, steps=[])),
        ]
    )
    with trace.activate(), node("planner"):
        await planner(cast(State, {"goal": "goal"}), model, [])
    restored = Trace.restore(trace.settings.model_copy(update={"llm_model": "changed"}), "test")
    assert restored.data["llm"]["model"] == "original"
    first, second = restored.data["nodes"]
    assert first["attempt"] == 1 and first["schema_error"] == "Invalid Plan: steps:missing"
    assert second["schema_retry"] and "schema_retry" not in first
    assert second["attempt"] == 2 and not second["schema_error"]
    assert restored.data["usage"] == {"prompt_tokens": 20, "completion_tokens": 6}
    with restored.activate(), node("actor"):
        pass
    assert Trace.restore(trace.settings, "test").data["usage"] == trace.data["usage"]
    assert "sensitive" not in trace.path.read_text()
    log = trace.log.read_text()
    assert "sensitive" not in log and texts[0] not in log
    assert [json.loads(line)["event"] for line in log.splitlines()] == [
        "node.started",
        "llm.started",
        "llm.finished",
        "node.finished",
        "node.started",
        "llm.started",
        "llm.finished",
        "node.finished",
        "node.started",
        "node.finished",
    ]


@pytest.mark.asyncio
async def test_research_and_checker(trace: Trace) -> None:
    async def watch() -> dict:
        raise TimeoutError

    async def quote(coin_id: str) -> dict:
        return {
            "ok": True,
            "data": {
                "coin_id": coin_id,
                "symbol": "BTC",
                "name": "Bitcoin",
                "price_usd": 42,
            },
        }

    reads: dict[str, BaseTool] = {
        "watchlist_list": StructuredTool.from_function(coroutine=watch, description="watch"),
        "crypto_quote": StructuredTool.from_function(coroutine=quote, description="coin"),
    }
    model = FakeChatModel(
        [
            TimeoutError(),
            measured(batch(("crypto_quote", {"coin_id": "bitcoin"}))),
            measured(batch()),
            reply(summary="summary", briefs=[], needs_more_research=True),
        ]
    )
    state = cast(
        State,
        dict(
            goal="goal",
            plan=Plan(in_scope=True, steps=[]),
            notes=[],
            reads_used=0,
            research_turns_used=0,
            research_rounds=0,
        ),
    )
    trace.settings.max_tool_calls = 4
    with trace.activate(), node("researcher"):
        state.update(await researcher(state, model, reads, trace.settings))
    with trace.activate(), node("analyst"):
        await analyst(state, model, trace.settings, "test")
    data = Trace.restore(trace.settings, "test").data
    assert [call["error_code"] for call in data["tool_calls"]] == ["timeout", None, "timeout"]
    assert all(call["research_round"] == 1 for call in data["tool_calls"])
    assert data["nodes"][0]["prompt_tokens"] == 20
    assert data["nodes"][0]["usage_incomplete"] and data["nodes"][0]["error_code"] == "timeout"
    assert data["nodes"][1]["prompt_tokens"] is None
    assert data["checker"] == {
        "facts_filled": 1,
        "briefs_added": 1,
        "watches_demoted": 0,
        "export_inserted": True,
        "needs_more_research_forced_false": True,
    }
    assert trace.log.read_text().count('"error_code": "timeout"') == 3


def test_uncertain_write_and_cancelled_read(trace: Trace) -> None:
    with trace.activate():
        with pytest.raises(TimeoutError), tool_call("note_save", action_id="test:0"):
            pending = Trace.restore(trace.settings, "test").data["tool_calls"][0]
            assert pending["ok"] is None and pending["action_id"] == "test:0"
            raise TimeoutError("secret")
        with pytest.raises(asyncio.CancelledError), tool_call("crypto_quote", research_round=1):
            raise asyncio.CancelledError
        with tool_call("note_save", action_id="test:0") as result:
            result.update(ok=True, error_code=None, payload={"text": ["x" * 1400]})
    with tool_call("not_traced"):
        pass
    write, read, replay = Trace.restore(trace.settings, "test").data["tool_calls"]
    assert write["ok"] is None and write["error_code"] == "timeout"
    assert read["ok"] is False and read["error_code"] == "cancelled"
    assert replay["payload"]["text"] == ["x" * 1200]
    assert "secret" not in trace.path.read_text()
    assert "payload" not in trace.log.read_text()
