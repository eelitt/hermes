import os
from pathlib import Path

from pydantic import Field, PrivateAttr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HERMES_", env_file=".env")

    llm_model: str = ""
    llm_reasoning_effort: str = "medium"
    llm_temperature: float = 0.1
    log_level: str = "INFO"
    pricing_file: Path | None = None
    otel_enabled: bool = False
    otel_eval_enabled: bool = False
    otel_service: str = Field(default="hermes", validation_alias="OTEL_SERVICE_NAME")
    otel_endpoint: str | None = Field(
        default=None, validation_alias="OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"
    )
    otel_headers: str | None = Field(
        default=None, validation_alias="OTEL_EXPORTER_OTLP_TRACES_HEADERS", repr=False, exclude=True
    )

    xai_api_key: str = Field(default="", validation_alias="XAI_API_KEY", repr=False)
    openai_api_key: str = Field(
        default="", validation_alias="OPENAI_API_KEY", repr=False, exclude=True
    )
    _benchmark_provider: str | None = PrivateAttr(default=None)
    tavily_api_key: str = Field(default="", validation_alias="TAVILY_API_KEY", repr=False)
    coingecko_api_key: str = Field(default="", validation_alias="COINGECKO_API_KEY", repr=False)
    edgar_user_agent: str = Field(default="", validation_alias="EDGAR_USER_AGENT")
    github_personal_access_token: str = Field(
        default="", validation_alias="GITHUB_PERSONAL_ACCESS_TOKEN", repr=False
    )

    data_dir: Path = Path("./data")
    ui_host: str = "127.0.0.1"
    ui_port: int = 8765
    auto_approve: bool = False
    max_research_rounds: int = 2
    max_tool_calls: int = 8
    deep_max_tool_calls: int = Field(default=12, ge=1, le=12)
    model_timeout_seconds: float = 60
    tool_timeout_seconds: float = 30
    langgraph_strict_msgpack: bool = Field(
        default=True, validation_alias="LANGGRAPH_STRICT_MSGPACK"
    )

    @field_validator("langgraph_strict_msgpack")
    @classmethod
    def require_strict_loading(cls, value: bool) -> bool:
        if not value:
            raise ValueError("LANGGRAPH_STRICT_MSGPACK must be true")
        return value


def load_settings() -> Settings:
    """Call before importing LangGraph, which reads the process environment at import."""
    settings = Settings()
    os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"
    return settings
