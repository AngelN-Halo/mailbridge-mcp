from mailbridge import setup
import pytest


def test_read_only(monkeypatch):
    from mailbridge import server

    monkeypatch.setenv("MAIL_READ_ONLY", "true")
    from unittest.mock import MagicMock

    target = MagicMock()
    target._tool_manager.list_tools.return_value = server.mcp._tool_manager.list_tools()
    server.restrict_tools(target)
    removed = {call.args[0] for call in target.remove_tool.call_args_list}
    assert {
        "discard_draft",
        "update_draft",
        "send_reply",
        "draft_forward",
        "trash_message",
    } <= removed
    assert not removed & {"get_message", "list_folders"}


def test_install(tmp_path, monkeypatch):
    from mailbridge import control
    import subprocess

    calls = []
    monkeypatch.setenv("ACCOUNT_FILE", "/wrong")
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "wrong")

    def command(argv, **kw):
        assert (
            "ACCOUNT_FILE" not in kw["env"] and "COMPOSE_PROJECT_NAME" not in kw["env"]
        )
        assert "synthetic" not in str(argv)
        calls.append(argv)

    monkeypatch.setattr(subprocess, "run", command)
    p = tmp_path / "new"
    setup.create(p, "user@example.org", "synthetic", 48121, set())
    control.apply(p)
    assert (
        calls[0][-2:] == ["config", "--quiet"]
        and "up" in calls[1]
        and "--wait" in calls[1]
    )
    assert str(p / ".env") in calls[1]
    (p / "client-token").write_text("wrong")
    with pytest.raises(ValueError):
        control.apply(p)
    assert len(calls) == 2


def test_permissions(tmp_path):
    p = tmp_path / "me"
    setup.create(p, "user@example.org", "synthetic", 48121, set())
    token = (p / "client-token").read_bytes()
    env = p / ".env"
    before = env.read_bytes()
    setup.configure(p, setup.PRESETS["assistant"])
    assert (
        "ALLOW_REPLY=true" in env.read_text() and "ALLOW_MOVE=false" in env.read_text()
    )
    assert (p / "client-token").read_bytes() == token
    assert env.stat().st_mode & 0o077 == 0
    setup.configure(p, setup.PRESETS["read"])
    assert before == env.read_bytes()
    with pytest.raises(ValueError):
        setup.configure(p, {"ALLOW_BULK_TRASH"})
    assert before == env.read_bytes()
