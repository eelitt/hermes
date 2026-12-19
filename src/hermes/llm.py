from collections.abc import Callable
from typing import Any

from langchain_core.exceptions import OutputParserException
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_xai import ChatXAI
from pydantic import BaseModel

from hermes.config import Settings


async def structured[T: BaseModel](
    model: Any,
    schema: type[T],
    messages: list[BaseMessage],
    check: Callable[[T], None] | None = None,
) -> T:
    bound = model.with_structured_output(schema)
    for attempt in range(2):
        try:
            result = schema.model_validate(await bound.ainvoke(messages))
            if check:
                check(result)
            return result
        except (ValueError, OutputParserException) as exc:
            if attempt:
                raise ValueError(f"Invalid {schema.__name__}: {exc}") from exc
            messages = [*messages, HumanMessage(content=f"Correct this validation error: {exc}")]
    raise AssertionError("unreachable")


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
