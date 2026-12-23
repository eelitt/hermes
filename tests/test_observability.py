import json
import os
from pathlib import Path

import pytest
from fakes import FakeChatModel, reply
from observability_demo import seed
from test_api import api

from hermes import pricing, runs, telemetry
from hermes.config import Settings
from hermes.llm import record_usage
from hermes.observability import aggregate, evaluations, operations, timeline
from hermes.tracing import Trace, atomic_json, llm_call, node, tool_call


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    return Settings(
        data_dir=tmp_path,
        llm_model="scripted",
        otel_enabled=False,
        auto_approve=False,
        log_level="WARNING",
        pricing_file=None,
    )


def test_prices_and_privacy(settings: Settings) -> None:
    settings.pricing_file = settings.data_dir / "rates.json"
    settings.pricing_file.write_text(
        json.dumps(
            dict(
                models={"scripted": {"input": 2, "cached_input": 1, "output": 3}},
                tools={"crypto_quote": "0.001"},
            )
        )
    )
    trace = Trace(settings, "abc", "private goal", [])
    message = reply(secret="private model")
    message.usage_metadata = {
        "input_tokens": 10,
        "output_tokens": 4,
        "total_tokens": 14,
        "input_token_details": {"cache_read": 5},
        "output_token_details": {"reasoning": 2},
    }
    with trace.activate(), node("researcher"):
        with llm_call() as model:
            record_usage(model, message)
        for name in ("crypto_quote", "crypto_profile"):
            with tool_call(name, model_id=model["span_id"]) as call:
                call.update(ok=True, payload={"price_usd": 42, "body": "private snippet"})
        for ticks in [0, 45]:
            message.response_metadata = {"token_usage": {"cost_in_usd_ticks": ticks}}
            with llm_call() as other:
                record_usage(other, message)
        with llm_call():
            pass
    settings.pricing_file.unlink()
    view = timeline(Trace.restore(settings, "abc").data)
    assert "private" not in json.dumps(view)
    parent, first, quote, profile, zero, actual, unknown = view["spans"]
    assert quote["model_id"] == profile["model_id"] == first["id"]
    assert quote["preview"] == {"price_usd": 42}
    assert first["rates"]["input"] == "2" and first["cost_ticks"] == 270000
    assert first["reasoning_tokens"] == 2
    assert zero["pricing"] == "actual" and zero["cost_ticks"] == 0
    assert actual["cost_ticks"] == 45 and unknown["cost_ticks"] is None
    assert parent["cost"] == view["cost"]
    assert view["cost"]["known_ticks"] == 10270045
    assert view["cost"]["usage_incomplete"] and view["cost"]["unpriced"] == 2
    assert aggregate([view])["nodes"][0]["known_ticks"] == 10270045


@pytest.mark.parametrize(
    "usage,counts,ticks",
    [
        ({"prompt_tokens": 20}, (20, None), None),
        ({"completion_tokens": 2, "cost_in_usd_ticks": 9}, (None, 2), 9),
        ({"prompt_tokens": 0, "completion_tokens": 0}, (0, 0), 0),
        (
            {
                "prompt_tokens": 10,
                "completion_tokens": 2,
                "prompt_tokens_details": {"cached_tokens": 5},
                "completion_tokens_details": {"reasoning_tokens": 2},
            },
            (10, 4),
            270000,
        ),
        (None, (None, None), None),
    ],
)
def test_adapter_usage(usage, counts, ticks):
    from langchain_core.messages import AIMessage
    from langchain_xai import ChatXAI
    from openai.types.chat import ChatCompletion

    model = ChatXAI.model_validate(dict(model="grok-test", api_key="offline"))
    response = ChatCompletion.model_construct(
        id="demo",
        object="chat.completion",
        created=1,
        model="grok-test",
        choices=[dict(index=0, finish_reason="stop", message=dict(role="assistant", content="hi"))],
        usage=usage,
    )
    result = model._create_chat_result(response)
    message = result.generations[0].message
    assert isinstance(message, AIMessage)
    message.response_metadata.update(result.llm_output or {})
    call = dict(kind="model", model="grok-test")
    record_usage(call, message)
    pricing.price(call, {"models": {"grok-test": {"input": 2, "output": 3, "cached_input": 1}}})
    assert (call.get("prompt_tokens"), call.get("completion_tokens")) == counts
    assert call["cost_ticks"] == ticks
    assert pricing.totals([call])["usage_incomplete"] == (None in counts)


def test_rates_and_atomic_failure(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    path = settings.data_dir / "rates.json"
    atomic_json(
        path,
        {
            "models": {"bad": {"input": "private"}, "ok": {"input": 1, "output": 3}},
            "tools": {"bad": -1, "ok": 0},
        },
    )
    warnings = []
    monkeypatch.setattr(
        pricing.logging.getLogger("hermes"), "warning", lambda *a: warnings.append(a)
    )
    rates = pricing.load_rates(path)
    assert len(warnings) == 2 and "private" not in repr(warnings)
    assert list(rates["models"]) == list(rates["tools"]) == ["ok"]
    original = path.read_bytes()

    def interrupt(*args):
        raise OSError

    monkeypatch.setattr(os, "replace", interrupt)
    with pytest.raises(OSError):
        atomic_json(path, {"other": True})
    assert path.read_bytes() == original and list(settings.data_dir.iterdir()) == [path]


def test_interrupted_segments_and_model_filter(settings: Settings):
    t = Trace(settings, "mixed", "goal", [])
    t.begin("run", "execute")
    t.save()
    t = Trace.restore(settings.model_copy(update={"llm_model": "changed"}), "mixed")
    t.data.update(usage_baseline={"prompt_tokens": 8, "completion_tokens": 3})
    with t.activate(), t.executing(), node("researcher"), llm_call() as call:
        call.update(prompt_tokens=5, completion_tokens=2)
        t.data["status"] = "completed"
    result = operations(settings.data_dir, {"mixed": t.data}, {"model": "changed"})
    assert result["usage"] == {"prompt_tokens": 13, "completion_tokens": 5}
    assert result["latency"]["n"] == 0 and result["timing_incomplete"] == 1
    assert result["runs"][0]["active_ms"] is None
    assert result["runs"][0]["known_active_ms"] is not None


@pytest.mark.asyncio
async def test_demo_and_routes(settings: Settings) -> None:
    trace = await seed(settings)
    assert trace["status"] == "completed"
    paths = ["/runs/demo/trace", "/observability/metrics", "/evaluations"]
    async with api(
        settings, [], FakeChatModel([]), dist=settings.data_dir.parent / "dist"
    ) as client:
        for path in paths:
            assert (await client.get(path, headers={"Authorization": "wrong"})).status_code == 401
            assert (await client.get(path, headers={"Origin": "http://bad"})).status_code == 403
        view = (await client.get(paths[0])).json()
        assert "body_markdown" not in json.dumps(view) and "payload" not in json.dumps(view)
        assert any(s.get("preview") == {"price_usd": 42} for s in view["spans"])
        metrics = (await client.get(paths[1] + "?tool=crypto_quote&status=completed")).json()
        assert metrics["manual"] == metrics["approved"] == 2 and not metrics["automatic"]
        assert metrics["retries"] == 1 and metrics["requests"] == 3
        assert metrics["depths"] == {"2": 1} and metrics["latency"]["n"] == 1
        quote = next(t for t in metrics["tools"] if t["name"] == "crypto_quote")
        assert quote["success"] == 1 and quote["confirmed"] == 2
        assert (await client.get(paths[1] + "?model=absent")).json()["terminal"] == 0
        assert (await client.get(paths[1] + "?days=-1")).status_code == 400
        new, old = (await client.get(paths[2])).json()
        assert old["passed"] == 1 and new["passed"] == 0
        detail = (await client.get("/evaluations/" + new["id"])).json()
        assert detail["results"]["demo-watch"]["timeline"] == view
        assert (await client.get("/evaluations/unknown")).status_code == 404


def test_legacy_and_decision_metrics(settings: Settings) -> None:
    trace = Trace(settings, "old", "private", [])
    trace.data.pop("trace_version")
    trace.data["nodes"] = [dict(name="planner", usage_incomplete=True)]
    trace.data["tool_calls"] = [dict(name="search_web", ok=False, payload="private")]
    view = timeline(trace.data)
    assert view["legacy"] and "private" not in json.dumps(view)
    assert view["cost"]["known_ticks"] is None
    assert view["cost"]["usage_incomplete"] and view["cost"]["coverage_incomplete"]
    trace.data["actions"] = [
        dict(action_id=str(i), tool_name="note_save", decision=mode, status=status)
        for i, (mode, status) in enumerate(
            [("automatic", "completed"), ("manual", "rejected"), (None, "proposed")]
        )
    ]
    for _ in range(2):
        trace.approvals({"action_id": "2"})
    metrics = aggregate([timeline(trace.data)])
    assert metrics["manual"] == metrics["automatic"] == 1 and not metrics["approved"]
    assert metrics["wait"]["n"] == 0 and metrics["cost"]["usage_incomplete"]
    folder = settings.data_dir / "evals"
    folder.mkdir()
    key = "20261201T000000000000Z"
    (folder / (key + ".json")).write_text(
        json.dumps({"task": {"llm": {"model": "old"}, "latency_ms": 10}})
    )
    assert evaluations(settings.data_dir, None)[0]["legacy"]


@pytest.mark.asyncio
async def test_history_isolation(settings: Settings, monkeypatch: pytest.MonkeyPatch):
    await seed(settings, comparisons=True)
    root = settings.data_dir
    broken = root / "runs/demo.json"
    broken.write_bytes(b'{"private":')
    (root / "evals/20000101T000000000000Z.json").write_bytes(b"[]")
    runs.enqueue(settings, "healthy", "test")

    def deny(*args):
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(Path, "with_suffix", deny)
        async with runs.serving(settings, []) as session:
            assert session.history["demo"]["preservation_failed"]
            assert "healthy" in session.history
        assert broken.read_bytes() == b'{"private":'
    for _ in range(2):
        async with api(settings, [], FakeChatModel([]), dist=root.parent / "dist") as client:
            response = await client.get("/evaluations")
            assert response.headers["X-Hermes-Unreadable-Reports"] == "1"
            new, old = response.json()
            assert new["cost"]["coverage_incomplete"]
            tasks = (await client.get("/evaluations/" + new["id"])).json()["results"]
            before = (await client.get("/evaluations/" + old["id"])).json()["results"]
            assert tasks.keys() - before.keys() == {"demo-added"}
            assert before.keys() - tasks.keys() == {"demo-removed"}
            assert tasks["demo-recovery"]["passed"] and not before["demo-recovery"]["passed"]
            view = (await client.get("/runs/demo/trace")).json()
            assert view["history_incomplete"] and view["status"] == "completed"
            assert view["usage"]["prompt_tokens"] == 700
            assert "private" not in json.dumps(view)
            assert (await client.get("/observability/metrics")).json()["terminal"] == 2
    (backup,) = (root / "runs").glob("demo.*.corrupt")
    assert backup.read_bytes() == b'{"private":'


def test_export(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    memory = pytest.importorskip("opentelemetry.sdk.trace.export.in_memory_span_exporter")
    exporter = memory.InMemorySpanExporter()
    otlp = pytest.importorskip("opentelemetry.exporter.otlp.proto.http.trace_exporter")
    monkeypatch.setattr(otlp, "OTLPSpanExporter", lambda **kw: exporter)
    telemetry._provider.cache_clear()
    settings.otel_enabled = True
    trace = Trace(settings, "private_id", "private goal", [])
    provider = telemetry._provider(
        settings.otel_service, settings.otel_endpoint, settings.otel_headers
    )
    assert provider is not None
    try:
        with trace.activate(), trace.executing(), node("researcher"):
            with llm_call() as call:
                call.update(prompt_tokens=5, completion_tokens=2, reported_ticks=75)
            with tool_call(
                "crypto_quote", model_id=call["span_id"], step_id="private step"
            ) as tool:
                tool.update(ok=True, payload={"text": "private result"})
        restored = Trace.restore(settings, "private_id")
        with restored.activate(), restored.executing(), node("actor"):
            pass
        provider.force_flush()
        spans = exporter.get_finished_spans()
        assert len(spans) == 6
        assert len({s.context.trace_id for s in spans}) == 1
        assert "private" not in "".join(s.to_json() for s in spans)
        assert spans[1].links[0].context.span_id == spans[0].context.span_id
        assert spans[0].attributes["hermes.cost_ticks"] == 75
        assert spans[-1].links[0].context.span_id == spans[3].context.span_id

        def broken(*args):
            raise RuntimeError("private exporter")

        monkeypatch.setattr(telemetry, "_provider", broken)
        with restored.activate(), node("actor"):
            pass
    finally:
        provider.shutdown()
        monkeypatch.undo()
        telemetry._provider.cache_clear()
