"""Optional, isolated OTLP pipeline. No automatic instrumentation or content capture."""

import logging
import uuid
from contextvars import ContextVar
from datetime import datetime
from functools import lru_cache
from importlib import import_module

from hermes.config import Settings

_log = logging.getLogger("hermes")
_ids: ContextVar[tuple[int, int]] = ContextVar("hermes_otel_ids")


@lru_cache(maxsize=1)
def _provider(service: str, endpoint: str | None, headers: str | None):
    try:
        sdk = import_module("opentelemetry.sdk.trace")
        processors = import_module("opentelemetry.sdk.trace.export")
        exporter = import_module("opentelemetry.exporter.otlp.proto.http.trace_exporter")
        resources = import_module("opentelemetry.sdk.resources")

        class Ids(sdk.IdGenerator):
            def generate_trace_id(self):
                return _ids.get()[0]

            def generate_span_id(self):
                return _ids.get()[1]

        provider = sdk.TracerProvider(
            resource=resources.Resource({"service.name": service}),
            id_generator=Ids(),
        )

        # Collector and transport errors may contain response bodies or headers.
        class SafeLog(logging.Filter):
            def filter(self, record: logging.LogRecord) -> bool:
                record.msg, record.args, record.exc_info = (
                    "OTLP transport diagnostic. Check the collector.",
                    (),
                    None,
                )
                return True

        for name in (exporter.__name__, "opentelemetry.util.re"):
            logging.getLogger(name).addFilter(SafeLog())
        parsed = (
            import_module("opentelemetry.util.re").parse_env_headers(headers, liberal=True)
            if headers
            else None
        )
        provider.add_span_processor(
            processors.BatchSpanProcessor(
                exporter.OTLPSpanExporter(timeout=2, endpoint=endpoint, headers=parsed),
                max_queue_size=512,
                max_export_batch_size=64,
            )
        )
        return provider
    except Exception:
        _log.warning("OTLP unavailable. Check the observability group and OTLP settings.")
        return None


def start(data: dict, span: dict) -> None:
    if "trace_id" not in data:
        data["trace_id"] = uuid.uuid4().hex
    if span["kind"] == "run":
        span["previous_id"] = next(
            (s["id"] for s in reversed(data["spans"][:-1]) if s["kind"] == "run"), None
        )


def _ns(value: str) -> int:
    return int(datetime.fromisoformat(value).timestamp() * 1_000_000_000)


def emit(data: dict, span: dict, settings: Settings) -> None:
    try:
        provider = _provider(settings.otel_service, settings.otel_endpoint, settings.otel_headers)
        if provider is None or not data.get("trace_id"):
            return
        ot = import_module("opentelemetry.trace")
        trace_id = int(data["trace_id"], 16)

        def context(key: str):
            return ot.SpanContext(trace_id, int(key[:16], 16), False, ot.TraceFlags(1))

        parent = span.get("parent_id")
        ctx = import_module("opentelemetry.context").Context()
        if parent:
            ctx = ot.set_span_in_context(ot.NonRecordingSpan(context(parent)), ctx)
        links = [ot.Link(context(span[k])) for k in ("previous_id", "model_id") if span.get(k)]
        attrs = {
            "hermes." + key: span[key]
            for key in (
                "status",
                "kind",
                "research_round",
                "attempt",
                "phase",
                "cost_ticks",
                "pricing",
                "cached_tokens",
                "reasoning_tokens",
                "mode",
                "access",
                "server",
                "source",
                "retry",
            )
            if span.get(key) is not None
        }
        for key, attr in (
            ("model", "gen_ai.request.model"),
            ("prompt_tokens", "gen_ai.usage.input_tokens"),
            ("completion_tokens", "gen_ai.usage.output_tokens"),
        ):
            if span.get(key) is not None:
                attrs[attr] = span[key]
        if span.get("error_code") in (
            "timeout",
            "schema",
            "cancelled",
            "upstream",
            "uncertain",
            "invalid_input",
            "not_found",
            "rate_limited",
            "empty_results",
            "access_challenge",
            "disallowed",
        ):
            attrs["error.type"] = span["error_code"]
        if span["kind"] == "tool":
            attrs["gen_ai.tool.name"] = span["name"]
        token = _ids.set((trace_id, int(span["id"][:16], 16)))
        try:
            exported = provider.get_tracer("hermes").start_span(
                f"hermes.{span['kind']}.{span['name']}",
                context=ctx,
                attributes=attrs,
                start_time=_ns(span["started_at"]),
                links=links,
            )
            if span["status"] in {"failed", "timeout", "schema", "upstream", "uncertain"}:
                exported.set_status(ot.StatusCode.ERROR)
            exported.end(end_time=_ns(span["finished_at"]))
        finally:
            _ids.reset(token)
    except Exception:
        _log.warning("OTLP span dropped.")
