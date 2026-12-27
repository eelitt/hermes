import asyncio
from collections.abc import Callable
from typing import Any

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_openai import ChatOpenAI
from langchain_xai import ChatXAI
from pydantic import BaseModel, ValidationError

from hermes.config import Settings
from hermes.tracing import llm_call, model_timeout


class PlanError(ValueError):
    """Planner constraint with a static, safe diagnostic code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def validation_code(exc: Exception) -> str:
    if isinstance(exc, PlanError):
        return exc.code
    if isinstance(exc, ValidationError):
        error = exc.errors(include_input=False, include_context=False)[0]
        location = ".".join(map(str, error["loc"]))
        return f"{location or 'model'}:{error['type']}"
    return type(exc).__name__


def record_usage(call: dict, message: AIMessage) -> None:
    metadata = message.response_metadata.get("token_usage")
    if isinstance(metadata, dict):
        call["reported_ticks"] = metadata.get("cost_in_usd_ticks")
    if usage := message.usage_metadata:
        for key, group, detail in (
            ("cached_tokens", "input_token_details", "cache_read"),
            ("reasoning_tokens", "output_token_details", "reasoning"),
        ):
            value = (usage.get(group) or {}).get(detail)
            if type(value) is int and value >= 0:
                call[key] = value
        # ChatXAI normalizes omitted counts to zero and includes reasoning in output.
        for raw, normalized in (
            ("prompt_tokens", "input_tokens"),
            ("completion_tokens", "output_tokens"),
        ):
            count = usage.get(normalized)
            reported = metadata.get(raw) if isinstance(metadata, dict) else count
            call[raw] = (
                count
                if type(reported) is int and reported >= 0 and type(count) is int and count >= 0
                else None
            )


async def structured[T: BaseModel](
    model: Any,
    schema: type[T],
    messages: list[BaseMessage],
    check: Callable[[T], None] | None = None,
) -> T:
    if isinstance(model, ChatOpenAI):
        bound = model.with_structured_output(schema, include_raw=True, method="function_calling")
    else:
        bound = model.with_structured_output(schema, include_raw=True)
    for attempt in range(2):
        with llm_call(retry=bool(attempt), structured=True) as call:
            try:
                async with asyncio.timeout(model_timeout()):
                    response = await bound.ainvoke(messages)
                record_usage(call, response["raw"])
                if error := response["parsing_error"]:
                    if isinstance(error, (ValueError, OutputParserException)):
                        raise error
                    raise ValueError(str(error)) from error
                result = schema.model_validate(response["parsed"])
                if check:
                    check(result)
                return result
            except (ValueError, OutputParserException) as exc:
                name = schema.model_config.get("title") or schema.__name__
                failure = f"Invalid {name}: {validation_code(exc)}"
                call["schema_error"] = failure
                messages = [
                    *messages,
                    HumanMessage(content=f"Correct this validation error: {exc}"),
                ]
    raise ValueError(failure)


def get_chat_model(settings: Settings) -> ChatXAI:
    if not settings.xai_api_key:
        raise ValueError("Missing XAI_API_KEY")
    if not settings.llm_model:
        raise ValueError("Missing HERMES_LLM_MODEL")
    return ChatXAI.model_validate(
        {
            "model": settings.llm_model,
            "api_key": settings.xai_api_key,
            "temperature": settings.llm_temperature,
            "reasoning_effort": settings.llm_reasoning_effort,
            "timeout": settings.model_timeout_seconds,
            "max_retries": 0,
        }
    )
