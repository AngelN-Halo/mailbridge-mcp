import pytest


@pytest.fixture(autouse=True)
def private_keys(tmp_path_factory, monkeypatch):
    """Never touch the real key folder."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path_factory.mktemp("data")))
