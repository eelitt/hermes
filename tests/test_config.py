import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / ".env.example"


def run_clean(directory: Path, code: str, **overrides: str) -> str:
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "TEMP", "PATH") if key in os.environ}
    return subprocess.check_output(
        [sys.executable, "-I", "-c", code], cwd=directory, env=env | overrides, text=True
    )


def test_offline_cli(tmp_path: Path) -> None:
    output = run_clean(tmp_path, "from hermes.cli import app; app()")
    assert "Hermes" in output


def test_strict_checkpoint_defaults_and_template(tmp_path: Path) -> None:
    probe = """
import os
from hermes.config import load_settings

settings = load_settings()
assert settings.max_tool_calls == 8 and settings.deep_max_tool_calls == 20
assert not settings.xai_api_key and not settings.llm_model
assert os.environ["LANGGRAPH_STRICT_MSGPACK"] == "true"

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import BaseModel

class Probe(BaseModel):
    value: int

serde = AsyncSqliteSaver.serde
payload = serde.dumps_typed(Probe(value=1))
assert serde.loads_typed(payload) == {"value": 1}
print(settings.model_dump_json())
"""
    defaults = run_clean(tmp_path, probe)
    shutil.copyfile(TEMPLATE, tmp_path / ".env")
    assert run_clean(tmp_path, probe) == defaults


@pytest.mark.parametrize("source", ["file", "environment"])
def test_false_rejected_before_checkpoint_import(tmp_path: Path, source: str) -> None:
    env = {}
    if source == "file":
        (tmp_path / ".env").write_text("LANGGRAPH_STRICT_MSGPACK=false\n")
    else:
        env["LANGGRAPH_STRICT_MSGPACK"] = "false"

    run_clean(
        tmp_path,
        """
import sys
from pydantic import ValidationError
from hermes.config import load_settings

try:
    load_settings()
except ValidationError as exc:
    assert "LANGGRAPH_STRICT_MSGPACK must be true" in str(exc)
    assert "langgraph.checkpoint" not in sys.modules
else:
    raise AssertionError("Strict loading was disabled")
""",
        **env,
    )
