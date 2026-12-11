import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, database  # noqa: E402
from app.offline import OfflineLLM  # noqa: E402
from app import prompts as prompts_module  # noqa: E402


@pytest.fixture()
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    database.init_db(path, seed=True)
    return path


@pytest.fixture()
def llm():
    return OfflineLLM()


@pytest.fixture()
def prompt_set():
    return prompts_module.load()
