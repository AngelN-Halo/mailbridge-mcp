import base64
import os
import sys
from pathlib import Path

import pytest
from mailbridge import control, mail, setup, vault

SECRET = "demo $dollar # quote' & =!"


@pytest.fixture
def saved(tmp_path):
    p = tmp_path / "profile"
    setup.create(
        p,
        "user@example.org",
        SECRET,
        48121,
        set(),
        provider="imap",
        host="mail.example.org",
    )
    return p


def load(monkeypatch, p):
    for k, v in setup.profile(p).items():
        monkeypatch.setenv(k, v)


def edit(p, **changes):
    rows = dict(r.split("=", 1) for r in (p / ".env").read_text().splitlines())
    rows.update(changes)
    (p / ".env").write_text(
        "".join(f"{k}={v}\n" for k, v in rows.items() if v is not None)
    )


def old_format(p):
    edit(
        p,
        MAIL_SECRET=None,
        KEY_FILE=None,
        MAIL_PASSWORD_B64=base64.urlsafe_b64encode(SECRET.encode()).decode(),
    )


def test_nothing_readable_in_profile(saved, monkeypatch):
    text = "".join(f.read_text() for f in saved.iterdir())
    data = setup.profile(saved)
    assert SECRET not in text and "PASSWORD" not in text
    assert base64.urlsafe_b64encode(SECRET.encode()).decode() not in text
    key = Path(data["KEY_FILE"])
    assert not key.is_relative_to(saved) and key.read_text().strip() not in text
    assert key.stat().st_mode & 0o077 == 0 and key.parent.stat().st_mode & 0o077 == 0
    load(monkeypatch, saved)
    assert mail.credentials() == ("user@example.org", SECRET)


def test_each_profile_has_its_own_key(saved, tmp_path):
    other = tmp_path / "other"
    setup.create(
        other,
        "user@example.org",
        SECRET,
        48122,
        set(),
        provider="imap",
        host="mail.example.org",
    )
    a, b = setup.profile(saved), setup.profile(other)
    assert a["KEY_FILE"] != b["KEY_FILE"] and a["MAIL_SECRET"] != b["MAIL_SECRET"]


@pytest.mark.parametrize(
    "change",
    [
        dict(MAIL_HOST="evil.example.org"),
        dict(MAIL_ADDRESS="other@example.org"),
        dict(MAIL_PROVIDER="mailinabox"),
    ],
)
def test_secret_is_locked_to_its_server(saved, monkeypatch, change):
    edit(saved, **change)
    load(monkeypatch, saved)
    with pytest.raises(ValueError, match="unlock"):
        mail.credentials()


def test_missing_or_shared_key_is_refused(saved, monkeypatch):
    load(monkeypatch, saved)
    key = Path(setup.profile(saved)["KEY_FILE"])
    key.chmod(0o644)
    with pytest.raises(ValueError, match="key"):
        mail.credentials()
    key.unlink()
    with pytest.raises(ValueError, match="key") as caught:
        mail.credentials()
    assert SECRET not in str(caught.value)


def test_key_inside_profile_is_refused(saved):
    edit(saved, KEY_FILE=str(saved / "key"))
    with pytest.raises(ValueError):
        setup.profile(saved)


def test_permission_change_keeps_secret(saved, monkeypatch):
    before = setup.profile(saved)["MAIL_SECRET"]
    setup.configure(saved, {"ALLOW_HTML_READ"})
    assert setup.profile(saved)["MAIL_SECRET"] == before
    load(monkeypatch, saved)
    assert mail.credentials()[1] == SECRET


def test_older_profile_works_and_converts(saved, monkeypatch, capsys):
    old_format(saved)
    token = (saved / "client-token").read_text()
    load(monkeypatch, saved)
    assert mail.credentials()[1] == SECRET
    monkeypatch.setattr(sys, "argv", ["x", "encrypt", "--profile", str(saved)])
    control.main()
    assert "PASSWORD" not in (saved / ".env").read_text()
    assert (saved / "client-token").read_text() == token
    assert (saved / ".env").stat().st_mode & 0o077 == 0
    monkeypatch.delenv("MAIL_PASSWORD_B64")
    load(monkeypatch, saved)
    assert mail.credentials()[1] == SECRET
    assert SECRET not in capsys.readouterr().out
    before = (saved / ".env").read_bytes()
    control.main()
    assert (saved / ".env").read_bytes() == before


def test_failed_conversion_changes_nothing(saved, monkeypatch):
    old_format(saved)
    before = (saved / ".env").read_bytes()
    monkeypatch.setattr(vault, "unlock", lambda *a: "different")
    with pytest.raises(ValueError):
        setup.encrypt(saved)
    assert (saved / ".env").read_bytes() == before


def test_docker_gets_key_only_through_control(saved, monkeypatch):
    seen = {}
    monkeypatch.setenv("MAIL_KEY", "ambient")
    monkeypatch.setattr(
        control.subprocess, "run", lambda argv, **kw: seen.update(kw, argv=argv)
    )
    control.compose(saved, "up")
    key = Path(setup.profile(saved)["KEY_FILE"]).read_text().strip()
    assert seen["env"]["MAIL_KEY"] == key and key not in " ".join(seen["argv"])
    load(monkeypatch, saved)
    monkeypatch.setenv("KEY_FILE", "/not/in/container")
    monkeypatch.setenv("MAIL_KEY", key)
    assert mail.credentials()[1] == SECRET


def test_mailbox_password_can_be_replaced(saved, monkeypatch):
    setup.replace_secret(saved, "new-secret")
    load(monkeypatch, saved)
    assert mail.credentials()[1] == "new-secret"
    assert len(os.listdir(Path(setup.profile(saved)["KEY_FILE"]).parent)) == 1
