"""Direct invocation charges in units of 10^-10 USD."""

import json
import logging
from decimal import Decimal, DecimalException
from pathlib import Path

TICKS = 10**10


def load_rates(path: Path | None) -> dict:
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"), parse_float=str)
        if isinstance(data, dict) and all(
            isinstance(data.get(k, {}), dict) for k in ("models", "tools")
        ):
            for group in ("models", "tools"):
                for index, (name, value) in enumerate(list(data.get(group, {}).items()), 1):
                    try:
                        if group == "models":
                            _rate(value["input"])
                            _rate(value["output"])
                            _rate(value.get("cached_input", value["input"]))
                        else:
                            _rate(value)
                    except (DecimalException, KeyError, TypeError, ValueError):
                        del data[group][name]
                        logging.getLogger("hermes").warning(
                            "Invalid pricing in %s entry %d. Charge unavailable.", group, index
                        )
            return data
    except (OSError, ValueError):
        pass
    logging.getLogger("hermes").warning("Pricing unavailable. Check HERMES_PRICING_FILE.")
    return {}


def _rate(value: object) -> Decimal:
    n = Decimal(str(value))
    if not n.is_finite() or not 0 <= n <= 10**9:
        raise ValueError
    return n


def price(span: dict, rates: dict) -> None:
    span.update(cost_ticks=None, pricing="unknown")
    if span["kind"] == "model":
        ticks = span.pop("reported_ticks", None)
        if type(ticks) is int and ticks >= 0:
            span.update(cost_ticks=ticks, pricing="actual")
            return
    elif span["server"] == "local":
        span.update(cost_ticks=0, pricing="local")
        return
    try:
        if span["kind"] == "tool":
            fee = _rate(rates["tools"][span["name"]])
            applied = {"per_call": str(fee)}
        else:
            card = rates["models"][span["model"]]
            prompt, output = span["prompt_tokens"], span["completion_tokens"]
            cached = span.get("cached_tokens", 0)
            if not 0 <= cached <= prompt or output < 0:
                return
            base, out = _rate(card["input"]), _rate(card["output"])
            cache = _rate(card.get("cached_input", base))
            fee = ((prompt - cached) * base + cached * cache + output * out) / 10**6
            applied = {"input": str(base), "cached_input": str(cache), "output": str(out)}
        span.update(cost_ticks=round(fee * TICKS), pricing="estimated", rates=applied)
    except (DecimalException, KeyError, TypeError, ValueError, AttributeError):
        return


def totals(spans: list[dict], *, incomplete: bool = False, partial_usage: bool = False) -> dict:
    calls = [s for s in spans if s["kind"] in ("model", "tool")]
    models = [s for s in calls if s["kind"] == "model"]
    actual = sum(s["cost_ticks"] for s in calls if s.get("pricing") == "actual")
    estimated = sum(s["cost_ticks"] for s in calls if s.get("pricing") == "estimated")
    unknown = sum(s.get("cost_ticks") is None for s in calls)
    return dict(
        reported_calls=sum(s.get("pricing") == "actual" for s in calls),
        estimated_calls=sum(s.get("pricing") == "estimated" for s in calls),
        actual_ticks=actual,
        estimated_ticks=estimated,
        known_ticks=actual + estimated if len(calls) > unknown else None,
        unpriced=unknown,
        calls=len(calls),
        model_calls=len(models),
        coverage_incomplete=incomplete,
        usage_incomplete=partial_usage
        or any(s.get(k) is None for s in models for k in ("prompt_tokens", "completion_tokens")),
    )
