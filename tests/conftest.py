import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config  # noqa: E402
from app.data_store import DataStore  # noqa: E402


@pytest.fixture()
def store():
    """Fresh copy of the workbook per test (orders mutate in-memory stock)."""
    return DataStore(config.DATA_PATH)


@pytest.fixture(autouse=True)
def tmp_outputs(tmp_path, monkeypatch):
    (tmp_path / "orders").mkdir()
    (tmp_path / "calls").mkdir()
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    return tmp_path
