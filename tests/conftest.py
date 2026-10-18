import pytest

from radiohost import stats


@pytest.fixture(autouse=True)
def stats_file(tmp_path, monkeypatch):
    """Tests never write into the real statistics."""
    monkeypatch.setattr(stats, "FILE", tmp_path / "stats.jsonl")
    return stats.FILE
