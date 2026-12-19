import json
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage
from pydantic import BaseModel


class FakeChatModel:
    def __init__(self, script: Sequence[AIMessage | Exception]) -> None:
        self.script = iter(script)
        self.calls: list[list[BaseMessage]] = []
        self.schema: type[BaseModel] | None = None
        self.tools: list[dict] = []

    def with_structured_output(self, schema: type[BaseModel]) -> "FakeChatModel":
        self.schema = schema
        return self

    def bind_tools(self, tools: list[dict]) -> "FakeChatModel":
        self.schema = None
        self.tools = tools
        return self

    async def ainvoke(self, messages: list[BaseMessage]) -> Any:
        self.calls.append(messages)
        message = next(self.script)
        if isinstance(message, Exception):
            raise message
        if self.schema:
            return self.schema.model_validate_json(str(message.content))
        return message


def reply(**payload) -> AIMessage:
    return AIMessage(content=json.dumps(payload))


def batch(*calls: tuple[str, dict]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {"name": name, "args": args, "id": str(i)} for i, (name, args) in enumerate(calls)
        ],
    )
