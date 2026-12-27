from pathlib import Path

import pytest

from hermes.config import Settings, load_settings


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HERMES_MAX_TOOL_CALLS", "8")
    monkeypatch.setenv("HERMES_MAX_RESEARCH_ROUNDS", "2")
    return load_settings()
