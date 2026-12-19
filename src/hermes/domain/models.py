from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

type ShortText = Annotated[str, Field(min_length=1, max_length=300)]
type ResearchText = Annotated[str, Field(min_length=1, max_length=2000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class WatchKey(Input):
    asset_type: Literal["crypto", "equity"]
    symbol: str = Field(min_length=1, max_length=20)

    @field_validator("symbol", mode="before")
    @classmethod
    def uppercase(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value


class WatchList(Input):
    limit: int = 20
    keys: list[WatchKey] | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("keys")
    @classmethod
    def distinct(cls, keys: list[WatchKey] | None) -> list[WatchKey] | None:
        if keys and len({(k.asset_type, k.symbol) for k in keys}) != len(keys):
            raise ValueError("Watchlist keys must be distinct")
        return keys


class Write(Input):
    source_run_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    action_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}:(0|[1-9][0-9]*)$")

    @model_validator(mode="after")
    def matching_run(self) -> Self:
        if not self.action_id.startswith(self.source_run_id + ":"):
            raise ValueError("action_id must belong to source_run_id")
        return self


class WatchAdd(Write, WatchKey):
    name: str = Field(min_length=1, max_length=120)
    thesis: ResearchText
    entry_criteria: ResearchText
    flip_if: ShortText
    coin_id: str | None = Field(default=None, pattern=r"^[a-z0-9-]{1,80}$")
    risks: list[ShortText] = Field(min_length=1, max_length=8)
    confidence: Literal["low", "medium", "high"]

    @model_validator(mode="after")
    def check_coin(self) -> Self:
        if self.asset_type == "crypto" and self.coin_id is None:
            raise ValueError("Crypto requires coin_id")
        if self.asset_type == "equity" and "coin_id" in self.model_fields_set:
            raise ValueError("Omit coin_id for equities")
        return self


class NoteSave(Write):
    title: str = Field(min_length=1, max_length=160)
    body_markdown: str = Field(max_length=50_000)
    tags: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(max_length=8)


class Export(Write):
    title: str = Field(min_length=1, pattern=r"^[^\r\n]+$")
    body_markdown: str

    @model_validator(mode="after")
    def headings(self) -> Self:
        lines = iter(self.body_markdown.splitlines())
        if next(lines, None) != f"# {self.title}":
            raise ValueError("Export must start with the supplied title")
        for section in (
            "Goal",
            "Summary",
            "Evidence",
            "Candidates",
            "Risks",
            "Actions taken",
            "Gaps",
        ):
            if f"## {section}" not in lines:
                raise ValueError(f"Missing or out of order: ## {section}")
        return self


def error(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}
