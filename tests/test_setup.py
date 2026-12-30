import pytest


def test_account_setup(tmp_path):
    from mailbridge import setup

    first = tmp_path / "a"
    second = tmp_path / "b"
    for directory, port in [(first, 18121), (second, 18122)]:
        setup.create(
            directory, "user@example.org", "synthetic-password", port, {"ALLOW_COMPOSE"}
        )
        assert directory.stat().st_mode & 0o077 == 0
        env = directory / ".env"
        assert (
            "DRAFT_STORAGE=native" in env.read_text()
            and "ALLOW_DIRECT_SEND=false" in env.read_text()
        )
        assert env.stat().st_mode & 0o077 == 0
        assert (
            "ALLOW_COMPOSE=true" in env.read_text()
            and "ALLOW_MOVE=true" not in env.read_text()
        )
        assert "synthetic-password" not in (directory / "client-token").read_text()
        assert (directory / "client-token").stat().st_mode & 0o077 == 0
        with pytest.raises(FileExistsError):
            setup.create(
                directory, "user@example.org", "synthetic-password", port, set()
            )
    assert (first / "client-token").read_bytes() != (
        second / "client-token"
    ).read_bytes()
    assert (first / ".env").read_text().splitlines()[0] != (
        second / ".env"
    ).read_text().splitlines()[0]


@pytest.mark.parametrize(
    "field,value",
    [
        ("port", 0),
        ("username", "bad\nNAME=value"),
        ("password", "secret\nALLOW_MOVE=true"),
        ("features", {"ALLOW_DELETE"}),
    ],
)
def test_refuse(tmp_path, field, value):
    from mailbridge import setup

    params = {
        "username": "me@example.org",
        "password": "test",
        "port": 18000,
        "features": set(),
    }
    params[field] = value
    with pytest.raises(ValueError):
        setup.create(tmp_path / "x", **params)
    assert not (tmp_path / "x").exists()
