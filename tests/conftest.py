import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """An empty data folder with the real station registry; all paths point here."""
    (tmp_path / "registry").mkdir()
    shutil.copy(ROOT / "data" / "registry" / "stations.csv", tmp_path / "registry" / "stations.csv")
    monkeypatch.setenv("RASTACLEAR_DATA", str(tmp_path))
    monkeypatch.setattr("time.sleep", lambda s: None)
    return tmp_path
