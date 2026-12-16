import pytest


@pytest.fixture(autouse=True)
def _demo_usage_in_tmp(tmp_path, monkeypatch):
    """Keep the demo's usage log out of the repository during tests."""
    monkeypatch.setenv("DEMO_USAGE_DIR", str(tmp_path / "demo-usage"))
