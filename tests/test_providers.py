import pytest
from unittest.mock import patch


def test_icloud(monkeypatch):
    from mailbridge import mail

    monkeypatch.setenv("MAIL_PROVIDER", "icloud")
    monkeypatch.setenv("MAIL_ADDRESS", "fixture@me.com")
    monkeypatch.setenv("MAIL_PASSWORD", "synthetic")
    with patch.object(mail.imaplib, "IMAP4_SSL") as factory:
        factory.return_value.capability.return_value = ("OK", [b"IMAP4rev1"])
        mail.open_imap()
        assert factory.call_args.args == ("imap.mail.me.com", 993)
        factory.return_value.login.assert_called_once_with("fixture", "synthetic")
        assert factory.call_args.kwargs["ssl_context"].check_hostname


@pytest.mark.parametrize(
    "provider,host,expected",
    [
        ("yahoo", "", "imap.mail.yahoo.com"),
        ("gmail", "", "imap.gmail.com"),
        ("imap", "inbox.example.org", "inbox.example.org"),
        ("mailinabox", "box.example.org", "box.example.org"),
    ],
)
def test_endpoints(provider, host, expected):
    from mailbridge.providers import settings

    cfg = settings(
        dict(MAIL_PROVIDER=provider, MAIL_ADDRESS="user@example.org", MAIL_HOST=host)
    )
    assert (
        cfg.host == expected
        and cfg.login == "user@example.org"
        and cfg.smtp_port == 465
    )


@pytest.mark.parametrize(
    "provider,host",
    [
        ("imap", ""),
        ("imap", "http://wrong.invalid"),
        ("imap", "server:143"),
        ("imap", "mail.invalid\n"),
        ("imap", "127.0.0.1"),
        ("icloud", "elsewhere.invalid"),
        ("yahoo", "other.invalid"),
        ("gmail", "other.invalid"),
        ("exchange", ""),
    ],
)
def test_invalid(provider, host):
    from mailbridge.providers import settings

    with pytest.raises(ValueError):
        settings(
            dict(
                MAIL_PROVIDER=provider, MAIL_HOST=host, MAIL_ADDRESS="user@example.org"
            )
        )


def test_tls_before_auth(monkeypatch):
    from mailbridge import mail, providers

    monkeypatch.setenv("MAIL_PROVIDER", "icloud")
    monkeypatch.setenv("MAIL_ADDRESS", "fixture@mac.com")
    monkeypatch.setenv("MAIL_PASSWORD", "fake")
    with (
        patch.object(providers.smtplib, "SMTP") as smtp,
        patch.object(providers.smtplib, "SMTP_SSL") as wrong,
    ):
        client = smtp.return_value.__enter__.return_value
        client.starttls.side_effect = RuntimeError("TLS refused")
        with pytest.raises(RuntimeError):
            mail.smtp_send(
                dict(
                    id="id",
                    recipient="to@example.invalid",
                    subject="s",
                    body="b",
                    in_reply_to="",
                    references_header="",
                )
            )
        assert smtp.call_args.args == ("smtp.mail.me.com", 587)
        client.login.assert_not_called()
        wrong.assert_not_called()


@pytest.mark.parametrize(
    "provider,host",
    [
        ("imap", "mail.example.org"),
        ("mailinabox", "box.example.org"),
        ("icloud", ""),
        ("gmail", ""),
        ("yahoo", ""),
    ],
)
def test_profile(provider, host, tmp_path, monkeypatch):
    from mailbridge import setup, mail, providers

    p = tmp_path / "profile"
    secret = "demo $dollar # quote' & =!"
    setup.create(
        p, "user@example.org", secret, 48121, set(), provider=provider, host=host
    )
    data = setup.profile(p)
    assert data["MAIL_PROVIDER"] == provider and data["ALLOW_DIRECT_SEND"] == "false"
    assert secret not in (p / ".env").read_text()
    for k, v in data.items():
        monkeypatch.setenv(k, v)
    assert mail.credentials() == ("user@example.org", secret)
    assert providers.settings().binding.startswith(provider + "|")
    setup.configure(p, {"ALLOW_REPLY"})
    assert setup.profile(p)["MAIL_PROVIDER"] == provider


def test_choice(monkeypatch):
    from mailbridge import setup

    inputs = iter(["4", "box.example.org", "y"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    assert setup.choose_provider()["host"] == "box.example.org"
    inputs = iter(["5", "wrong.example.org", "no"])
    with pytest.raises(SystemExit):
        setup.choose_provider()


def test_native_mode_and_capabilities(monkeypatch):
    from mailbridge import server, native

    monkeypatch.setenv("MAIL_PROVIDER", "icloud")
    monkeypatch.setenv("MAIL_ADDRESS", "user@icloud.com")
    monkeypatch.setenv("DRAFT_STORAGE", "native")
    monkeypatch.setenv("ALLOW_DIRECT_SEND", "true")
    monkeypatch.setenv("ALLOW_REPLY", "true")
    monkeypatch.setenv("ALLOW_SAVE_DRAFTS", "true")
    assert native.native_mode()
    data = server.get_capabilities()
    assert (
        data["provider"] == "icloud"
        and data["send"] is False
        and data["drafts"] is True
    )
    assert "@" not in str(data)
    with pytest.raises(ValueError, match="mail app"):
        server.send_reply("example")


def test_special(monkeypatch):
    from mailbridge import providers, reading

    monkeypatch.setenv("MAIL_PROVIDER", "imap")
    monkeypatch.setattr(
        reading,
        "list_folders",
        lambda: dict(
            folders=[
                dict(name="Storage", flags=[r"\Archive"]),
                dict(name="Old", flags=[r"\Trash"]),
            ]
        ),
    )
    assert (
        providers.special("Archive") == "Storage"
        and providers.special("Trash") == "Old"
    )
    with pytest.raises(ValueError):
        providers.special("Drafts")


def test_offline_wizard(tmp_path, monkeypatch, capsys):
    from mailbridge import control, setup
    import sys

    p = tmp_path / "local"
    monkeypatch.setattr(sys, "argv", ["mailbridge", "desktop", "--profile", str(p)])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(control.getpass, "getpass", lambda _: "synthetic")
    inputs = iter(["2", "y", "fixture@icloud.com", "assistant", "n", "y"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    control.main()
    assert setup.profile(p)["APPLE_LOGIN"] == "full"
    assert "desktop.py" in capsys.readouterr().out


def test_reject_tampered_readonly(tmp_path):
    from mailbridge import setup

    p = tmp_path / "profile"
    setup.create(p, "demo@example.org", "test", 48121, set())
    f = p / ".env"
    f.write_text(f.read_text().replace("MAIL_READ_ONLY=true", "MAIL_READ_ONLY=false"))
    with pytest.raises(ValueError):
        setup.profile(p)


def test_no_ambient_send(monkeypatch):
    from mailbridge import server

    monkeypatch.delenv("ALLOW_DIRECT_SEND", raising=False)
    monkeypatch.delenv("DRAFT_STORAGE", raising=False)
    assert not server.get_capabilities()["send"]
    with pytest.raises(ValueError, match="disabled"):
        server.send_reply("id")


def _folders(monkeypatch, provider, *rows):
    from mailbridge import reading

    monkeypatch.setenv("MAIL_PROVIDER", provider)
    listed = [{"name": n, "flags": f} for n, f in rows]
    monkeypatch.setattr(reading, "list_folders", lambda: {"folders": listed})


def test_icloud_folders_without_labels(monkeypatch):
    from mailbridge.providers import special

    rows = [("INBOX", []), ("Drafts", []), ("Archive", []), ("Deleted Messages", [r"\Trash"])]
    _folders(monkeypatch, "icloud", *rows)
    assert [special(r) for r in ("Drafts", "Archive", "Trash")] == ["Drafts", "Archive", "Deleted Messages"]
    _folders(monkeypatch, "imap", *rows)
    with pytest.raises(ValueError, match="uniquely"):
        special("Drafts")


def test_icloud_label_wins_and_new_mailbox_is_explained(monkeypatch):
    from mailbridge.providers import special

    _folders(monkeypatch, "icloud", ("Drafts", []), ("Real", [r"\Drafts"]))
    assert special("Drafts") == "Real"
    for rows in ([("INBOX", [r"\Noinferiors"])], [("Drafts", [r"\Noselect"])]):
        _folders(monkeypatch, "icloud", *rows)
        with pytest.raises(ValueError, match="icloud.com/mail"):
            special("Drafts")


def test_draft_failure_says_why_when_nothing_was_saved(monkeypatch):
    from mailbridge import native, store

    def fail(key):
        raise ValueError("open icloud.com/mail once")

    monkeypatch.setattr(native, "save_native_draft", fail)
    for state, shown in (("pending", True), ("native_unknown", False)):
        monkeypatch.setattr(store, "get_draft", lambda key, state=state: {"state": state})
        with pytest.raises(RuntimeError) as caught:
            native.auto_save("abc")
        assert ("icloud.com/mail" in str(caught.value)) is shown


def test_gmail_setup_accepts_password_as_google_shows_it(monkeypatch):
    from mailbridge import setup

    inputs = iter(["3", "fixture@gmail.com"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    monkeypatch.setattr(setup.getpass, "getpass", lambda _: "abcd efgh\xa0ijkl mnop ")
    user, password, options = setup.prompt()
    assert (user, password) == ("fixture@gmail.com", "abcdefghijklmnop")
    assert options["provider"] == "gmail"


def test_gmail_archive_is_all_mail(monkeypatch):
    from mailbridge.providers import special

    rows = [
        ("[Gmail]", [r"\Noselect"]),
        ("[Gmail]/All Mail", [r"\All"]),
        ("[Gmail]/Drafts", [r"\Drafts"]),
        ("[Gmail]/Trash", [r"\Trash"]),
    ]
    _folders(monkeypatch, "gmail", *rows)
    assert [special(r) for r in ("Drafts", "Archive", "Trash")] == [
        "[Gmail]/Drafts",
        "[Gmail]/All Mail",
        "[Gmail]/Trash",
    ]
    _folders(monkeypatch, "imap", *rows)
    with pytest.raises(ValueError, match="Archive"):
        special("Archive")
